"""Struct layouts and ioctl numbers against <linux/cec.h> and the Go library's values."""

from __future__ import annotations

import errno
import os
import pathlib
import sys

import pytest

from cec_playback import (
    INVALID_PHYS_ADDR,
    Adapter,
    CECError,
    LogicalAddr,
    Msg,
    Opcode,
    PhysAddr,
    UnsupportedPlatformError,
    _adapter,
    read_phys_addr,
)
from cec_playback import _abi as abi


def test_struct_sizes() -> None:
    assert abi.CEC_MSG.size == 56  # 55 bytes of fields + 1 byte tail padding
    assert abi.CEC_LOG_ADDRS.size == 92  # 91 bytes of fields + 1 byte tail padding
    assert abi.CEC_EVENT.size == 80
    assert abi.CEC_PHYS_ADDR.size == 2
    assert abi.CEC_MODE.size == 4


def test_struct_field_offsets_match_c_alignment() -> None:
    # Packing with "=" has no implicit alignment, so check the C offsets explicitly.
    # cec_msg: len at 16, msg[] at 32, reply at 48.
    buf = abi.CEC_MSG.pack(0, 0, 0xAABBCCDD, 0, 0, 0, b"\x11" * 16, 0x22, 0, 0, 0, 0, 0, 0)
    assert buf[16:20] == (0xAABBCCDD).to_bytes(4, sys.byteorder)
    assert buf[32:48] == b"\x11" * 16
    assert buf[48] == 0x22
    # cec_log_addrs: log_addr_mask 4, cec_version 6, num_log_addrs 7, vendor_id 8, flags 12,
    # osd_name 16, primary_device_type 31, log_addr_type 35, all_device_types 39, features 43.
    la = abi.playback_log_addrs(b"Living room")
    assert la[0:4] == b"\xff\xff\xff\xff"
    assert la[4:6] == b"\x00\x00"
    assert la[6] == abi.CEC_OP_CEC_VERSION_1_4
    assert la[7] == 1
    assert la[8:12] == b"\xff\xff\xff\xff"
    assert la[12:16] == (1).to_bytes(4, sys.byteorder)
    assert la[16:31] == b"Living room\x00\x00\x00\x00"
    assert la[31:35] == bytes([4, 0, 0, 0])
    assert la[35:39] == bytes([3, 0, 0, 0])
    assert la[39:43] == bytes([0x10, 0, 0, 0])
    assert la[43:92] == bytes(49)


def test_osd_name_is_truncated_and_nul_terminated() -> None:
    la = abi.playback_log_addrs(b"A very long device name")
    assert la[16:31] == b"A very long de\x00"


def test_playback_log_addrs_vendor_id() -> None:
    # Set for match_tv_vendor (Adapter.set_vendor_id); everything else unchanged.
    la = abi.playback_log_addrs(b"Living room", 0x00E091)
    assert la[8:12] == (0x00E091).to_bytes(4, sys.byteorder)
    plain = abi.playback_log_addrs(b"Living room")
    assert la[:8] == plain[:8]
    assert la[12:] == plain[12:]
    assert abi.parse_log_addrs(la).vendor_id == 0x00E091
    assert abi.parse_log_addrs(plain).vendor_id == abi.CEC_VENDOR_ID_NONE
    assert not abi.same_log_addrs_config(la, plain)


def test_truncate_osd_name_on_character_boundary() -> None:
    assert abi.truncate_osd_name("Living room") == b"Living room"
    assert abi.truncate_osd_name("A very long device name") == b"A very long de"
    # "Wohnzimmer TV ü": the ü would straddle the 14-byte limit, so it goes.
    assert abi.truncate_osd_name("Wohnzimmer TV \u00fc") == b"Wohnzimmer TV "
    assert abi.truncate_osd_name("\u00e9" * 10) == "\u00e9".encode() * 7


def test_same_log_addrs_config() -> None:
    want = abi.playback_log_addrs(b"Living room")
    claimed = bytearray(want)
    claimed[0] = 4  # what the kernel fills in after the claim
    claimed[4:6] = (1 << 4).to_bytes(2, sys.byteorder)
    assert abi.same_log_addrs_config(claimed, want)
    assert not abi.same_log_addrs_config(claimed, abi.playback_log_addrs(b"Bedroom"))
    assert not abi.same_log_addrs_config(abi.empty_log_addrs(), abi.empty_log_addrs())


def test_ioctl_numbers() -> None:
    # The values the Go library computes with its ioc() helper (generic _IOC layout),
    # equal to the kernel's _IOR/_IOW/_IOWR('a', nr, type) on x86, arm and arm64.
    assert abi.CEC_ADAP_G_PHYS_ADDR == 0x80026101
    assert abi.CEC_ADAP_G_LOG_ADDRS == 0x805C6103
    assert abi.CEC_ADAP_S_LOG_ADDRS == 0xC05C6104
    assert abi.CEC_TRANSMIT == 0xC0386105
    assert abi.CEC_RECEIVE == 0xC0386106
    assert abi.CEC_DQEVENT == 0xC0506107
    assert abi.CEC_S_MODE == 0x40046109


def test_mode_and_constants() -> None:
    assert abi.CEC_MODE_INITIATOR | abi.CEC_MODE_FOLLOWER == 0x11


def test_parse_log_addrs() -> None:
    assert abi.parse_log_addrs(abi.empty_log_addrs()).primary is None
    la = abi.playback_log_addrs(b"x")
    assert abi.parse_log_addrs(la).primary is None  # invalid until the kernel claims one
    la[0] = 4
    assert abi.parse_log_addrs(la).primary == 4
    la[7] = 0
    assert abi.parse_log_addrs(la).primary is None


def test_transmit_and_receive_round_trip() -> None:
    m = Msg.new(LogicalAddr.PLAYBACK_1, LogicalAddr.BROADCAST, Opcode.ACTIVE_SOURCE, 0x10, 0x00)
    buf = abi.transmit_msg(m)
    assert len(buf) == 56
    assert buf[16:20] == (4).to_bytes(4, sys.byteorder)
    assert buf[32:36] == bytes([0x4F, 0x82, 0x10, 0x00])
    assert abi.parse_received(buf) == m


def test_parse_received_rejects_bad_lengths() -> None:
    assert abi.parse_received(abi.empty_msg()) is None
    buf = abi.empty_msg()
    buf[16:20] = (17).to_bytes(4, sys.byteorder)
    assert abi.parse_received(buf) is None


def test_parse_received_drops_transmit_results() -> None:
    # What CEC_RECEIVE returns on a non-blocking fd after our own CEC_TRANSMIT of
    # 4->0 <Standby>, as seen on vivid: sequence 4, rx_status 0, tx_status OK.
    m = Msg.new(LogicalAddr.PLAYBACK_1, LogicalAddr.TV, Opcode.STANDBY)
    wire = m.encode()
    echo = abi.CEC_MSG.pack(0, 0, len(wire), 0, 4, 0, wire, 0, 0, 0x01, 0, 0, 0, 0)
    assert abi.parse_received(echo) is None
    failed = abi.CEC_MSG.pack(0, 0, len(wire), 0, 4, 0, wire, 0, 0, 0x08, 0, 1, 0, 0)  # NACK
    assert abi.parse_received(failed) is None
    # A frame from the bus: rx_status OK, no tx_status.
    rx = abi.CEC_MSG.pack(0, 0, len(wire), 0, 0, 0, wire, 0, 0x01, 0, 0, 0, 0, 0)
    assert abi.parse_received(rx) == m
    # A reply to a transmit that waited for one: both statuses set, and kept.
    reply = abi.CEC_MSG.pack(0, 0, len(wire), 0, 4, 0, wire, 0, 0x01, 0x01, 0, 0, 0, 0)
    assert abi.parse_received(reply) == m


def test_parse_state_change() -> None:
    ev = abi.empty_event()
    assert abi.parse_state_change(ev) is None  # event 0
    ev[8:12] = abi.CEC_EVENT_STATE_CHANGE_ID.to_bytes(4, sys.byteorder)
    ev[16:18] = (0x1000).to_bytes(2, sys.byteorder)  # phys_addr
    ev[18:20] = (0x0010).to_bytes(2, sys.byteorder)  # log_addr_mask
    assert abi.parse_state_change(ev) == 0x1000
    ev[8:12] = abi.CEC_EVENT_LOST_MSGS_ID.to_bytes(4, sys.byteorder)
    assert abi.parse_state_change(ev) is None


@pytest.mark.skipif(sys.platform == "linux", reason="non-Linux behaviour")
def test_adapter_unsupported_off_linux() -> None:
    with pytest.raises(UnsupportedPlatformError):
        Adapter("/dev/cec0", "Test")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux behaviour")
def test_adapter_missing_device_on_linux() -> None:
    with pytest.raises(FileNotFoundError):
        Adapter("/dev/cec-does-not-exist", "Test")


@pytest.mark.skipif(sys.platform == "linux", reason="non-Linux behaviour")
def test_read_phys_addr_unsupported_off_linux() -> None:
    with pytest.raises(UnsupportedPlatformError):
        read_phys_addr("/dev/cec0")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux behaviour")
def test_read_phys_addr_missing_device_on_linux() -> None:
    with pytest.raises(FileNotFoundError) as info:
        read_phys_addr("/dev/cec-does-not-exist")
    assert info.value.errno == errno.ENOENT


@pytest.mark.skipif(sys.platform != "linux", reason="Linux behaviour")
def test_read_phys_addr_on_a_non_cec_device_wraps_the_ioctl_error() -> None:
    with pytest.raises(CECError, match=r"^cec: read physical address: ") as info:
        read_phys_addr("/dev/null")  # not a CEC device: the ioctl fails with ENOTTY
    assert isinstance(info.value.__cause__, OSError)


class _FakeIoctl:
    """Stands in for the Linux ioctl, and records which fds were closed."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, result: int | OSError) -> None:
        self.result = result
        self.opened: list[int] = []
        self.closed: list[int] = []
        real_open, real_close = os.open, os.close
        monkeypatch.setattr(_adapter, "_SUPPORTED", True)
        monkeypatch.setattr(_adapter, "_ioctl", self.ioctl)

        def fake_open(path: str, flags: int, *args: int) -> int:
            self.flags = flags
            fd = real_open(path, flags, *args)
            self.opened.append(fd)
            return fd

        def fake_close(fd: int) -> None:
            self.closed.append(fd)
            real_close(fd)

        monkeypatch.setattr(os, "open", fake_open)
        monkeypatch.setattr(os, "close", fake_close)

    def ioctl(self, fd: int, request: int, buf: bytearray) -> None:
        assert request == abi.CEC_ADAP_G_PHYS_ADDR == 0x80026101
        if isinstance(self.result, OSError):
            raise self.result
        buf[:] = abi.CEC_PHYS_ADDR.pack(self.result)


@pytest.mark.parametrize("value", [0x0000, 0x1000, 0x2100, 0xFFFF])
def test_read_phys_addr_reads_and_closes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, value: int
) -> None:
    dev = tmp_path / "cec9"
    dev.touch()
    fake = _FakeIoctl(monkeypatch, value)
    pa = read_phys_addr(str(dev))
    assert type(pa) is PhysAddr
    assert pa == value
    assert (pa == INVALID_PHYS_ADDR) == (value == 0xFFFF)
    assert fake.flags & os.O_ACCMODE == os.O_RDONLY
    assert fake.flags & os.O_NONBLOCK
    assert fake.opened
    assert fake.closed == fake.opened


def test_read_phys_addr_wraps_ioctl_error_and_closes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    dev = tmp_path / "cec9"
    dev.touch()
    fake = _FakeIoctl(monkeypatch, OSError(errno.ENOTTY, "Inappropriate ioctl for device"))
    with pytest.raises(CECError, match=r"^cec: read physical address: .*Inappropriate ioctl") as info:
        read_phys_addr(str(dev))
    assert isinstance(info.value.__cause__, OSError)
    assert info.value.__cause__.errno == errno.ENOTTY
    assert fake.opened
    assert fake.closed == fake.opened


def test_read_phys_addr_open_error_is_os_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    fake = _FakeIoctl(monkeypatch, 0x1000)
    with pytest.raises(FileNotFoundError) as info:
        read_phys_addr(str(tmp_path / "missing"))
    assert info.value.errno == errno.ENOENT
    assert fake.closed == []
