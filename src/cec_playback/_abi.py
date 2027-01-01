"""The kernel ABI from include/uapi/linux/cec.h: struct layouts and ioctl numbers.

Everything here is pure data and packing, so it imports (and is tested) on any
platform. The structs are packed with native byte order and *no* automatic
alignment ("="), with the C compiler's padding spelled out, so the layouts are
the same on 32- and 64-bit kernels.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from ._msg import MAX_MSG_SIZE, MessageError, Msg

MAX_LOG_ADDRS = 4  # CEC_MAX_LOG_ADDRS

# struct cec_msg {
#     __u64 tx_ts; __u64 rx_ts; __u32 len; __u32 timeout; __u32 sequence; __u32 flags;
#     __u8 msg[16]; __u8 reply; __u8 rx_status; __u8 tx_status; __u8 tx_arb_lost_cnt;
#     __u8 tx_nack_cnt; __u8 tx_low_drive_cnt; __u8 tx_error_cnt;
# };  /* 55 bytes of fields, padded to 56 for the __u64 alignment */
CEC_MSG = struct.Struct("=QQIIII16sBBBBBBBx")

# struct cec_log_addrs {
#     __u8 log_addr[4]; __u16 log_addr_mask; __u8 cec_version; __u8 num_log_addrs;
#     __u32 vendor_id; __u32 flags; char osd_name[15];
#     __u8 primary_device_type[4]; __u8 log_addr_type[4];
#     __u8 all_device_types[4]; __u8 features[4][12];
# };  /* 91 bytes of fields, padded to 92 for the __u32 alignment */
CEC_LOG_ADDRS = struct.Struct("=4sHBBII15s4s4s4s48sx")

# struct cec_event {
#     __u64 ts; __u32 event; __u32 flags;
#     union {
#         struct cec_event_state_change state_change;
#         struct cec_event_lost_msgs lost_msgs;
#         __u32 raw[16];
#     };
# };
CEC_EVENT = struct.Struct("=QII64s")

# struct cec_event_state_change { __u16 phys_addr; __u16 log_addr_mask; ... };
CEC_EVENT_STATE_CHANGE = struct.Struct("=HH")

CEC_PHYS_ADDR = struct.Struct("=H")
CEC_MODE = struct.Struct("=I")

# Generic Linux _IOC encoding (asm-generic/ioctl.h), used by x86, arm and arm64.
# MIPS, PowerPC, SPARC and Alpha use different direction bits; see README.
_IOC_NRSHIFT = 0
_IOC_TYPESHIFT = 8
_IOC_SIZESHIFT = 16
_IOC_DIRSHIFT = 30
_IOC_WRITE = 1
_IOC_READ = 2


def _ioc(direction: int, nr: int, size: int) -> int:
    return (
        direction << _IOC_DIRSHIFT | ord("a") << _IOC_TYPESHIFT | nr << _IOC_NRSHIFT | size << _IOC_SIZESHIFT
    )


def _ior(nr: int, size: int) -> int:
    return _ioc(_IOC_READ, nr, size)


def _iow(nr: int, size: int) -> int:
    return _ioc(_IOC_WRITE, nr, size)


def _iowr(nr: int, size: int) -> int:
    return _ioc(_IOC_READ | _IOC_WRITE, nr, size)


CEC_ADAP_G_PHYS_ADDR = _ior(1, CEC_PHYS_ADDR.size)
CEC_ADAP_G_LOG_ADDRS = _ior(3, CEC_LOG_ADDRS.size)
CEC_ADAP_S_LOG_ADDRS = _iowr(4, CEC_LOG_ADDRS.size)
CEC_TRANSMIT = _iowr(5, CEC_MSG.size)
CEC_RECEIVE = _iowr(6, CEC_MSG.size)
CEC_DQEVENT = _iowr(7, CEC_EVENT.size)
CEC_S_MODE = _iow(9, CEC_MODE.size)

CEC_MODE_INITIATOR = 0x1
CEC_MODE_FOLLOWER = 0x1 << 4

CEC_LOG_ADDR_TYPE_PLAYBACK = 3
CEC_OP_PRIM_DEVTYPE_PLAYBACK = 4
CEC_OP_ALL_DEVTYPE_PLAYBACK = 0x10
CEC_OP_CEC_VERSION_1_4 = 5
CEC_VENDOR_ID_NONE = 0xFFFFFFFF
CEC_LOG_ADDRS_FL_ALLOW_UNREG_FALLBACK = 1 << 0
CEC_LOG_ADDR_INVALID = 0xFF

CEC_EVENT_STATE_CHANGE_ID = 1
CEC_EVENT_LOST_MSGS_ID = 2

OSD_NAME_MAX = 14
"""The longest OSD name CEC carries (osd_name[15] holds 14 bytes and a NUL)."""


@dataclass(frozen=True)
class LogAddrs:
    """The fields of struct cec_log_addrs that this package reads."""

    log_addr: bytes
    num_log_addrs: int
    vendor_id: int = CEC_VENDOR_ID_NONE

    @property
    def primary(self) -> int | None:
        """The first claimed logical address, or None if none is claimed."""
        if self.num_log_addrs > 0 and self.log_addr[0] != CEC_LOG_ADDR_INVALID:
            return self.log_addr[0]
        return None


def empty_log_addrs() -> bytearray:
    """A zeroed struct cec_log_addrs (used to read, and to clear claimed addresses)."""
    return bytearray(CEC_LOG_ADDRS.size)


def playback_log_addrs(osd_name: bytes, vendor_id: int = CEC_VENDOR_ID_NONE) -> bytearray:
    """A struct cec_log_addrs asking the kernel to claim one playback address with ``vendor_id``."""
    return bytearray(
        CEC_LOG_ADDRS.pack(
            bytes([CEC_LOG_ADDR_INVALID] * MAX_LOG_ADDRS),
            0,
            CEC_OP_CEC_VERSION_1_4,
            1,
            vendor_id,
            CEC_LOG_ADDRS_FL_ALLOW_UNREG_FALLBACK,
            osd_name[:OSD_NAME_MAX],  # struct pads with NULs to 15 bytes
            bytes([CEC_OP_PRIM_DEVTYPE_PLAYBACK, 0, 0, 0]),
            bytes([CEC_LOG_ADDR_TYPE_PLAYBACK, 0, 0, 0]),
            bytes([CEC_OP_ALL_DEVTYPE_PLAYBACK, 0, 0, 0]),
            b"",
        )
    )


DEFAULT_OSD_NAME = "Linux"
"""The OSD name used when none is given."""


def truncate_osd_name(name: str) -> bytes:
    """``name`` as UTF-8, cut to at most OSD_NAME_MAX bytes on a character boundary."""
    b = name.encode()
    if len(b) <= OSD_NAME_MAX:
        return b
    return b[:OSD_NAME_MAX].decode(errors="ignore").encode()


def same_log_addrs_config(cur: bytes | bytearray, want: bytes | bytearray) -> bool:
    """Whether CEC_ADAP_G_LOG_ADDRS output ``cur`` is the configuration ``want`` asks for.

    Compares what was asked for (version, count, vendor, flags, name, device
    types, features), not what the kernel fills in (the claimed addresses and
    their mask).
    """
    return bytes(cur[6:]) == bytes(want[6:]) and cur[7] > 0


def parse_log_addrs(buf: bytes | bytearray) -> LogAddrs:
    fields = CEC_LOG_ADDRS.unpack(buf)
    return LogAddrs(log_addr=fields[0], num_log_addrs=fields[3], vendor_id=fields[4])


def transmit_msg(msg: Msg) -> bytearray:
    """A struct cec_msg for CEC_TRANSMIT (no reply wanted, default timeout)."""
    wire = msg.encode()
    return bytearray(CEC_MSG.pack(0, 0, len(wire), 0, 0, 0, wire, 0, 0, 0, 0, 0, 0, 0))


def empty_msg() -> bytearray:
    return bytearray(CEC_MSG.size)


def parse_received(buf: bytes | bytearray) -> Msg | None:
    """Decode the frame in a struct cec_msg filled by CEC_RECEIVE, or None if unusable.

    On a non-blocking file descriptor CEC_RECEIVE also returns the *result* of
    each of our own transmits: the frame we sent, with ``tx_status`` set and
    ``rx_status`` zero. Those are not messages from the bus, so they are
    dropped here too. (A reply to a transmit that waited for one carries
    ``rx_status`` and still gets through; the Go library uses the same test.)
    """
    fields = CEC_MSG.unpack(buf)
    length: int = fields[2]
    data: bytes = fields[6]
    rx_status: int = fields[8]
    tx_status: int = fields[9]
    if tx_status != 0 and rx_status == 0:
        return None
    if length == 0 or length > MAX_MSG_SIZE:
        return None
    try:
        return Msg.decode(data[:length])
    except MessageError:
        return None


def empty_event() -> bytearray:
    return bytearray(CEC_EVENT.size)


def parse_state_change(buf: bytes | bytearray) -> int | None:
    """The physical address from a CEC_EVENT_STATE_CHANGE event, or None for other events."""
    _ts, event, _flags, raw = CEC_EVENT.unpack(buf)
    if event != CEC_EVENT_STATE_CHANGE_ID:
        return None
    phys, _mask = CEC_EVENT_STATE_CHANGE.unpack_from(raw)
    return int(phys)
