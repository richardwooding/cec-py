"""CEC frames: logical and physical addresses, opcodes, and the Msg type."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field

MAX_MSG_SIZE = 16
"""The longest CEC frame, header byte included (CEC_MAX_MSG_SIZE)."""


class CECError(Exception):
    """Base class for errors raised by this package."""


class UnsupportedPlatformError(CECError):
    """Raised when opening an adapter on a platform without the Linux CEC framework."""


class MessageError(CECError, ValueError):
    """Raised for a frame that cannot be encoded or decoded."""


class LogicalAddr(enum.IntEnum):
    """A CEC logical address (0-15)."""

    TV = 0
    RECORDING_1 = 1
    RECORDING_2 = 2
    TUNER_1 = 3
    PLAYBACK_1 = 4
    AUDIO_SYSTEM = 5
    TUNER_2 = 6
    TUNER_3 = 7
    PLAYBACK_2 = 8
    RECORDING_3 = 9
    TUNER_4 = 10
    PLAYBACK_3 = 11
    BACKUP_1 = 12
    BACKUP_2 = 13
    SPECIFIC = 14
    UNREGISTERED = 15
    # Alias: 15 is "unregistered" as an initiator and "broadcast" as a destination.
    BROADCAST = 15


class PhysAddr(int):
    """A CEC physical address such as 1.0.0.0, encoded as 0x1000."""

    __slots__ = ()

    def __new__(cls, value: int) -> PhysAddr:
        if not 0 <= value <= 0xFFFF:
            raise ValueError(f"physical address out of range: {value:#x}")
        return super().__new__(cls, value)

    @classmethod
    def parse(cls, text: str) -> PhysAddr:
        """Parse dotted form, e.g. ``PhysAddr.parse("1.2.0.0") == 0x1200``."""
        parts = text.split(".")
        if len(parts) != 4 or not all(p.isdigit() and int(p) <= 0xF for p in parts):
            raise ValueError(f"invalid physical address: {text!r}")
        a, b, c, d = (int(p) for p in parts)
        return cls(a << 12 | b << 8 | c << 4 | d)

    def __str__(self) -> str:
        return f"{self >> 12}.{(self >> 8) & 0xF}.{(self >> 4) & 0xF}.{self & 0xF}"

    def __repr__(self) -> str:
        return f"PhysAddr({str(self)!r})"

    def to_operands(self) -> bytes:
        """The address as the two big-endian operand bytes CEC uses."""
        return int(self).to_bytes(2, "big")

    @classmethod
    def from_operands(cls, operands: bytes) -> PhysAddr | None:
        """Read a physical address from the first two operand bytes, if present."""
        if len(operands) < 2:
            return None
        return cls(operands[0] << 8 | operands[1])


INVALID_PHYS_ADDR = PhysAddr(0xFFFF)
"""Reported while no HDMI sink is connected."""


class Opcode(enum.IntEnum):
    """CEC opcodes (HDMI-CEC 1.4b / 2.0) that this package names."""

    FEATURE_ABORT = 0x00
    IMAGE_VIEW_ON = 0x04
    TEXT_VIEW_ON = 0x0D
    STANDBY = 0x36
    USER_CONTROL_PRESSED = 0x44
    USER_CONTROL_RELEASED = 0x45
    GIVE_OSD_NAME = 0x46
    SET_OSD_NAME = 0x47
    SET_SYSTEM_AUDIO_MODE = 0x72
    GIVE_SYSTEM_AUDIO_MODE_STATUS = 0x7D
    SYSTEM_AUDIO_MODE_STATUS = 0x7E
    ROUTING_CHANGE = 0x80
    ROUTING_INFORMATION = 0x81
    ACTIVE_SOURCE = 0x82
    GIVE_PHYSICAL_ADDR = 0x83
    REPORT_PHYSICAL_ADDR = 0x84
    REQUEST_ACTIVE_SOURCE = 0x85
    SET_STREAM_PATH = 0x86
    DEVICE_VENDOR_ID = 0x87
    VENDOR_COMMAND = 0x89
    VENDOR_REMOTE_BUTTON_DOWN = 0x8A
    VENDOR_REMOTE_BUTTON_UP = 0x8B
    GIVE_DEVICE_VENDOR_ID = 0x8C
    MENU_REQUEST = 0x8D
    MENU_STATUS = 0x8E
    GIVE_DEVICE_POWER_STATUS = 0x8F
    REPORT_POWER_STATUS = 0x90
    INACTIVE_SOURCE = 0x9D
    CEC_VERSION = 0x9E
    GET_CEC_VERSION = 0x9F
    VENDOR_COMMAND_WITH_ID = 0xA0
    GIVE_FEATURES = 0xA5
    REPORT_FEATURES = 0xA6
    ABORT = 0xFF


class AbortReason(enum.IntEnum):
    """<Feature Abort> reasons."""

    UNRECOGNIZED = 0x00
    REFUSED = 0x04


class PowerStatus(enum.IntEnum):
    """<Report Power Status> operands."""

    ON = 0x00


class MenuState(enum.IntEnum):
    """<Menu Status> operands."""

    ACTIVATED = 0x00
    DEACTIVATED = 0x01


@dataclass(frozen=True)
class Msg:
    """One CEC frame. A Msg with ``opcode=None`` is a poll."""

    initiator: int
    destination: int
    opcode: int | None = None
    operands: bytes = field(default=b"")

    @classmethod
    def new(cls, initiator: int, destination: int, opcode: int, *operands: int) -> Msg:
        """Build a message with an opcode: ``Msg.new(4, 15, Opcode.ACTIVE_SOURCE, 0x10, 0x00)``."""
        return cls(initiator, destination, opcode, bytes(operands))

    @property
    def broadcast(self) -> bool:
        """Whether the message is addressed to everyone."""
        return self.destination == LogicalAddr.BROADCAST

    def encode(self) -> bytes:
        """Serialise to wire bytes (at most 16)."""
        if not (0 <= self.initiator <= 15 and 0 <= self.destination <= 15):
            raise MessageError("logical address out of range")
        header = bytes([self.initiator << 4 | self.destination])
        if self.opcode is None:
            if self.operands:
                raise MessageError("operands without opcode")
            return header
        if not 0 <= self.opcode <= 0xFF:
            raise MessageError(f"opcode out of range: {self.opcode:#x}")
        b = header + bytes([self.opcode]) + bytes(self.operands)
        if len(b) > MAX_MSG_SIZE:
            raise MessageError(f"message too long ({len(b)} bytes)")
        return b

    @classmethod
    def decode(cls, data: bytes) -> Msg:
        """Parse wire bytes."""
        if not data:
            raise MessageError("empty message")
        if len(data) > MAX_MSG_SIZE:
            raise MessageError(f"message too long ({len(data)} bytes)")
        initiator = LogicalAddr(data[0] >> 4)
        destination = LogicalAddr(data[0] & 0xF)
        if len(data) == 1:
            return cls(initiator, destination)
        return cls(initiator, destination, data[1], bytes(data[2:]))

    def __str__(self) -> str:
        if self.opcode is None:
            return f"{self.initiator:X}->{self.destination:X} poll"
        head = f"{self.initiator:X}->{self.destination:X} op={self.opcode:02x}"
        return f"{head} {self.operands.hex(' ')}" if self.operands else head
