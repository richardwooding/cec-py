"""A test-only TV for the vivid integration tests: the TV end of a vivid HDMI pair.

It opens the vivid HDMI *input* CEC adapter (which the kernel gives physical
address 0.0.0.0) with raw ioctls, claims the TV logical address and lets the
tests send frames to, and wait for frames from, the playback device under test.
It shares the struct layouts and ioctl numbers in ``cec_playback._abi`` so the
tests exercise them a second time, from the other end of the bus.
"""

from __future__ import annotations

import errno
import os
import select
import struct
import sys
import time
from collections.abc import Callable

from cec_playback import LogicalAddr, Msg, Opcode
from cec_playback import _abi as abi

if sys.platform == "linux":
    import fcntl

    def ioctl(fd: int, request: int, buf: bytearray) -> None:
        fcntl.ioctl(fd, request, buf, True)

else:

    def ioctl(fd: int, request: int, buf: bytearray) -> None:
        raise OSError("vivid tests need Linux")


# From <linux/cec.h>; only the TV needs these, so they live here rather than in _abi.
CEC_LOG_ADDR_TYPE_TV = 0
CEC_OP_PRIM_DEVTYPE_TV = 0
CEC_OP_ALL_DEVTYPE_TV = 0x80
CEC_LOG_ADDR_TYPE_AUDIOSYSTEM = 4
CEC_OP_PRIM_DEVTYPE_AUDIOSYSTEM = 5
CEC_OP_ALL_DEVTYPE_AUDIOSYSTEM = 0x08
CEC_OP_CEC_VERSION_2_0 = 6


def tv_log_addrs(
    osd_name: bytes = b"vivid TV", *, audio_system: bool = False, vendor_id: int = abi.CEC_VENDOR_ID_NONE
) -> bytearray:
    """The TV's configuration, or with ``audio_system`` an audio system's (logical address 5).

    With ``vendor_id`` the kernel broadcasts it with <Device Vendor ID> once
    the address is claimed, and answers <Give Device Vendor ID> with it.
    """
    if audio_system:
        prim, types, all_types = (
            CEC_OP_PRIM_DEVTYPE_AUDIOSYSTEM,
            CEC_LOG_ADDR_TYPE_AUDIOSYSTEM,
            CEC_OP_ALL_DEVTYPE_AUDIOSYSTEM,
        )
    else:
        prim, types, all_types = CEC_OP_PRIM_DEVTYPE_TV, CEC_LOG_ADDR_TYPE_TV, CEC_OP_ALL_DEVTYPE_TV
    return bytearray(
        abi.CEC_LOG_ADDRS.pack(
            bytes([abi.CEC_LOG_ADDR_INVALID] * abi.MAX_LOG_ADDRS),
            0,
            CEC_OP_CEC_VERSION_2_0,
            1,
            vendor_id,
            0,
            osd_name[: abi.OSD_NAME_MAX],
            bytes([prim, 0, 0, 0]),
            bytes([types, 0, 0, 0]),
            bytes([all_types, 0, 0, 0]),
            b"",
        )
    )


class Timeout(AssertionError):
    pass


class TV:
    """The TV end of the bus, claimed as logical address 0.

    With ``audio_system`` the adapter claims logical address 5 instead, so the
    bus has an audio system (a soundbar) on it and no TV. vivid links one HDMI
    output to each input, so there is no third adapter for a separate
    soundbar, and the kernel would not claim TV and audio system together on
    one adapter (EINVAL from CEC_ADAP_S_LOG_ADDRS; ``cec-ctl --tv --audio``
    claims nothing either).

    With ``vendor_id`` the TV claims its address with that vendor ID (see
    :func:`tv_log_addrs`), for the TV-brand tests. An adapter left claimed
    with another vendor ID is claimed afresh, so ``TV(path)`` restores a
    TV with none.
    """

    def __init__(
        self,
        path: str,
        *,
        claim_timeout: float = 10.0,
        audio_system: bool = False,
        vendor_id: int = abi.CEC_VENDOR_ID_NONE,
    ) -> None:
        self.path = path
        self.audio_system = audio_system
        self.vendor_id = vendor_id
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            ioctl(
                self.fd,
                abi.CEC_S_MODE,
                bytearray(abi.CEC_MODE.pack(abi.CEC_MODE_INITIATOR | abi.CEC_MODE_FOLLOWER)),
            )
            self._poll = select.poll()
            self._poll.register(self.fd, select.POLLIN | select.POLLPRI)
            self._claim(claim_timeout)
        except BaseException:
            os.close(self.fd)
            raise
        self.seen: list[Msg] = []
        """Every frame received, including the ones the expect helpers skipped."""

    # -- adapter state ----------------------------------------------------

    def log_addrs(self) -> abi.LogAddrs:
        buf = abi.empty_log_addrs()
        ioctl(self.fd, abi.CEC_ADAP_G_LOG_ADDRS, buf)
        return abi.parse_log_addrs(buf)

    def phys_addr(self) -> int:
        buf = bytearray(abi.CEC_PHYS_ADDR.size)
        ioctl(self.fd, abi.CEC_ADAP_G_PHYS_ADDR, buf)
        return int(abi.CEC_PHYS_ADDR.unpack(buf)[0])

    def _claimed(self) -> bool:
        want = [LogicalAddr.AUDIO_SYSTEM] if self.audio_system else [LogicalAddr.TV]
        la = self.log_addrs()
        return list(la.log_addr[: la.num_log_addrs]) == want and la.vendor_id == self.vendor_id

    def _claim(self, timeout: float) -> None:
        if self._claimed():
            return  # still configured like this from an earlier run
        self._set_log_addrs()
        deadline = time.monotonic() + timeout
        while not self._claimed():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Timeout(f"{self.path}: TV did not claim logical address 0 (have {self.log_addrs()})")
            la = self.log_addrs()
            if la.primary is not None:
                # Claimed, but not what we asked for: right after the TV's
                # address was dropped vivid can still answer polls for it, so
                # the claim falls back (0 -> 14, the way a playback claim goes
                # 4 -> 8). Claim again until it lands.
                self._set_log_addrs()
                continue
            # The claim finishes with a state-change event (POLLPRI); drain it and recheck.
            for _fd, revents in self._poll.poll(max(1, int(min(remaining, 0.1) * 1000))):
                if revents & select.POLLPRI:
                    self._dqevents()

    def _set_log_addrs(self) -> None:
        """Clear the adapter's addresses and ask for ours; EBUSY (still claiming) is retried later."""
        try:
            if self.log_addrs().num_log_addrs > 0:
                ioctl(self.fd, abi.CEC_ADAP_S_LOG_ADDRS, abi.empty_log_addrs())
            ioctl(
                self.fd,
                abi.CEC_ADAP_S_LOG_ADDRS,
                tv_log_addrs(audio_system=self.audio_system, vendor_id=self.vendor_id),
            )
        except OSError as exc:
            if exc.errno != errno.EBUSY:
                raise
            time.sleep(0.05)

    def _dqevents(self) -> None:
        while True:
            try:
                ioctl(self.fd, abi.CEC_DQEVENT, abi.empty_event())
            except BlockingIOError:
                return

    # -- frames -------------------------------------------------------------

    def transmit(self, msg: Msg) -> None:
        """Queue a frame (non-blocking: the kernel reports the result later, and we drop it)."""
        ioctl(self.fd, abi.CEC_TRANSMIT, abi.transmit_msg(msg))

    def send(self, opcode: int, *operands: int, to: int = LogicalAddr.PLAYBACK_1) -> None:
        self.transmit(Msg.new(LogicalAddr.TV, to, opcode, *operands))

    def receive(self, timeout: float) -> Msg | None:
        """The next frame received from the bus, or None after ``timeout`` seconds."""
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            ready = self._poll.poll(max(1, int(remaining * 1000)))
            if not ready:
                return None
            revents = ready[0][1]
            if revents & select.POLLPRI:
                self._dqevents()
            if revents & select.POLLIN:
                buf = abi.empty_msg()
                try:
                    ioctl(self.fd, abi.CEC_RECEIVE, buf)
                except BlockingIOError:
                    continue
                msg = abi.parse_received(buf)  # None for the results of our own transmits
                if msg is not None:
                    self.seen.append(msg)
                    return msg

    def expect(self, pred: Callable[[Msg], bool], timeout: float = 5.0, what: str = "frame") -> Msg:
        """Wait for a frame matching ``pred``, skipping others (the kernel adds its own traffic)."""
        deadline = time.monotonic() + timeout
        skipped: list[str] = []
        while True:
            msg = self.receive(deadline - time.monotonic())
            if msg is None:
                raise Timeout(f"TV: no {what} within {timeout}s; got {skipped or 'nothing'}")
            if pred(msg):
                return msg
            skipped.append(str(msg))

    def expect_op(self, opcode: int, timeout: float = 5.0, *, initiator: int | None = None) -> Msg:
        return self.expect(
            lambda m: m.opcode == opcode and (initiator is None or m.initiator == initiator),
            timeout,
            what=f"opcode {opcode:#04x}",
        )

    def expect_user_control(
        self,
        key: int,
        *,
        initiator: int,
        destination: int = LogicalAddr.TV,
        timeout: float = 5.0,
    ) -> tuple[Msg, Msg]:
        """Wait for <User Control Pressed> ``key`` and then <User Control Released>, both
        from ``initiator`` to ``destination``: what a remote (or a volume method) sends."""

        def is_pair_frame(opcode: int, operands: bytes) -> Callable[[Msg], bool]:
            return lambda m: (
                m.initiator == initiator
                and m.destination == destination
                and m.opcode == opcode
                and m.operands == operands
            )

        pressed = self.expect(
            is_pair_frame(Opcode.USER_CONTROL_PRESSED, bytes([key])),
            timeout,
            what=f"User Control Pressed {int(key):#04x} {initiator:X}->{destination:X}",
        )
        released = self.expect(
            is_pair_frame(Opcode.USER_CONTROL_RELEASED, b""),
            timeout,
            what=f"User Control Released {initiator:X}->{destination:X}",
        )
        return pressed, released

    def drain(self, quiet: float = 0.2) -> list[Msg]:
        """Read frames until the bus has been quiet for ``quiet`` seconds."""
        out: list[Msg] = []
        while (msg := self.receive(quiet)) is not None:
            out.append(msg)
        return out

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


# struct v4l2_control { __u32 id; __s32 value; } and VIDIOC_S_CTRL = _IOWR('V', 28, struct v4l2_control).
V4L2_CONTROL = struct.Struct("=Ii")
VIDIOC_S_CTRL = 3 << 30 | V4L2_CONTROL.size << 16 | ord("V") << 8 | 28  # 0xC008561C
VIVID_CID_HDMI_IS_CONNECTED_TO_0 = 0x00F0F071
"""vivid's "HDMI 000-0 Is Connected To" menu control, on the HDMI input's capture node."""


def set_hdmi_connected_to(
    video_path: str, value: int, control: int = VIVID_CID_HDMI_IS_CONNECTED_TO_0
) -> None:
    """Plug (the menu index of an HDMI output) or unplug (1, "None") vivid's HDMI input."""
    fd = os.open(video_path, os.O_RDWR | os.O_CLOEXEC)
    try:
        ioctl(fd, VIDIOC_S_CTRL, bytearray(V4L2_CONTROL.pack(control, value)))
    finally:
        os.close(fd)


def configure_playback(
    path: str, osd_name: str, want: int = LogicalAddr.PLAYBACK_1, timeout: float = 10.0
) -> None:
    """Leave the playback adapter claimed as ``want`` with the configuration Adapter() asks for.

    ``Adapter`` keeps an identical existing configuration, so the tests start
    from a known logical address. Claiming afresh right after dropping an
    address finds that address still answering polls on vivid, so the claim
    falls back to the next playback address (4 -> 8 -> 4 ...): reclaim until
    it lands on ``want``.
    """
    config = abi.playback_log_addrs(abi.truncate_osd_name(osd_name))
    fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)  # blocking: S_LOG_ADDRS waits for the claim
    try:
        deadline = time.monotonic() + timeout
        while True:
            cur = abi.empty_log_addrs()
            ioctl(fd, abi.CEC_ADAP_G_LOG_ADDRS, cur)
            if abi.same_log_addrs_config(cur, config) and abi.parse_log_addrs(cur).primary == want:
                return
            if time.monotonic() > deadline:
                raise Timeout(f"{path}: could not claim logical address {want}")
            try:
                ioctl(fd, abi.CEC_ADAP_S_LOG_ADDRS, abi.empty_log_addrs())
                ioctl(fd, abi.CEC_ADAP_S_LOG_ADDRS, bytearray(config))
            except OSError as exc:
                # EBUSY: the kernel is still claiming, e.g. right after a replug.
                if exc.errno != errno.EBUSY:
                    raise
                time.sleep(0.05)
    finally:
        os.close(fd)
