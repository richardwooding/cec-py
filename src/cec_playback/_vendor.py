"""TV brands: the vendor-specific messages some TVs use in place of, or on top of, standard CEC.

Everything here follows libcec's vendor command handlers
(``src/libcec/implementations/*CommandHandler.cpp`` in
github.com/Pulse-Eight/libcec), trimmed to what a playback device needs, as
the Go library does. Only Samsung has been tried on a real TV (with the Go
library); the rest are tested against vivid only. :class:`~cec_playback.Device`
uses these; see "TV brands" in the README.
"""

from __future__ import annotations

from ._keys import Key

# IEEE OUI vendor IDs, as carried by <Device Vendor ID> and <Vendor Command With ID>.
VENDOR_SAMSUNG = 0x0000F0
"""Samsung's vendor ID (Anynet+)."""
VENDOR_TOSHIBA = 0x000039
"""Toshiba's vendor ID (Regza Link)."""
VENDOR_PHILIPS = 0x00903E
"""Philips' vendor ID (EasyLink)."""
VENDOR_LG = 0x00E091
"""LG's vendor ID (SimpLink)."""
VENDOR_PANASONIC = 0x008045
"""Panasonic's vendor ID (VIERA Link)."""

# Toshiba (RLCommandHandler.cpp): Top Menu and DVD Menu arrive as
# <Vendor Command With ID> 00 00 39, then 44 <key> for the press and 45 for
# the release.
TOSHIBA_KEY_PRESSED = 0x44  # RL: CEC_OPCODE_USER_CONTROL_PRESSED
TOSHIBA_KEY_RELEASED = 0x45  # RL: CEC_OPCODE_USER_CONTROL_RELEASE
TOSHIBA_TOP_MENU = 0x10  # RL_KEY_TOP_MENU
TOSHIBA_DVD_MENU = 0x11  # RL_KEY_DVD_MENU

# LG SimpLink (SLCommandHandler.cpp), carried in <Vendor Command>.
LG_INIT = 0x01  # SL_COMMAND_INIT
LG_ACK_INIT = 0x02  # SL_COMMAND_ACK_INIT
LG_POWER_ON = 0x03  # SL_COMMAND_POWER_ON
LG_CONNECT_REQUEST = 0x04  # SL_COMMAND_CONNECT_REQUEST
LG_SET_DEVICE_MODE = 0x05  # SL_COMMAND_SET_DEVICE_MODE
LG_REQUEST_RECONNECT = 0x0B  # SL_COMMAND_REQUEST_RECONNECT
LG_REQUEST_POWER_STATUS = 0xA0  # SL_COMMAND_REQUEST_POWER_STATUS
LG_TYPE_HDD_RECORDER = 0x05  # SL_COMMAND_TYPE_HDDRECORDER, sent with the init ack
LG_DEVICE_TYPE_RECORDER = 0x01  # CEC_DEVICE_TYPE_RECORDING_DEVICE, sent as the device mode

# Panasonic (VLCommandHandler.cpp).
PANASONIC_POWER_CHANGE = 0x20  # VL_POWER_CHANGE
PANASONIC_POWERED_UP = 0x00  # VL_POWERED_UP

PANASONIC_CAPABILITIES = bytes([0x10, 0x02, 0xFF, 0xFF, 0x00, 0x05, 0x05, 0x45, 0x55, 0x5C, 0x58, 0x32])
"""The <Vendor Command> libcec sends a Panasonic TV in SendVendorCommandCapabilities,
"vendor command voodoo that will enable more buttons on the remote"."""


def imitated_vendor(v: int) -> bool:
    """Whether ``match_tv_vendor`` claims the TV's vendor ID for a TV of this vendor.

    The brands libcec imitates: its LG, Panasonic, Toshiba and Philips
    handlers call SetVendorId on the primary device. libcec does not imitate
    Samsung, nor does this.
    """
    return v in (VENDOR_LG, VENDOR_PANASONIC, VENDOR_TOSHIBA, VENDOR_PHILIPS)


def vendor_from(ops: bytes) -> int | None:
    """The 3-byte big-endian vendor ID at the start of ``ops``, or None if it is shorter."""
    if len(ops) < 3:
        return None
    return ops[0] << 16 | ops[1] << 8 | ops[2]


def philips_repeatable(k: Key) -> bool:
    """Whether a Philips TV's repeated press of ``k`` is a key held down, rather than a repeat to drop.

    The TV repeats <User Control Pressed> with no release while a key is
    held. These are the "device menu control" keys of CEC 1.3a table 27, as
    PHCommandHandler.cpp's HandleUserControlPressed lists them.
    """
    return k <= Key.LEFT_DOWN or k == Key.EXIT or Key.NUMBER_0 <= k <= Key.NUMBER_9 or Key.BLUE <= k <= Key.F5


def vendor_name(v: int) -> str:
    """A vendor's brand name, or its ID in hex (``0x080046``) for the others."""
    return _NAMES.get(v, f"0x{v:06x}")


_NAMES = {
    VENDOR_SAMSUNG: "Samsung",
    VENDOR_TOSHIBA: "Toshiba",
    VENDOR_PHILIPS: "Philips",
    VENDOR_LG: "LG",
    VENDOR_PANASONIC: "Panasonic",
}
