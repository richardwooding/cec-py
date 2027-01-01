"""Port of vendor_test.go: the TV-brand quirks."""

from __future__ import annotations

import logging

import pytest

from cec_playback import (
    INVALID_PHYS_ADDR,
    VENDOR_LG,
    VENDOR_PANASONIC,
    VENDOR_PHILIPS,
    VENDOR_SAMSUNG,
    VENDOR_TOSHIBA,
    Device,
    Event,
    EventKind,
    Key,
    LogicalAddr,
    Msg,
    Opcode,
    PhysAddr,
    PowerStatus,
    State,
)
from cec_playback._vendor import vendor_name

from .conftest import CONNECTED, FakeTransport, Recorder, frame, make_device

ME = LogicalAddr.PLAYBACK_1
US = PhysAddr(0x1000).to_operands()
CAPS = bytes([0x10, 0x02, 0xFF, 0xFF, 0x00, 0x05, 0x05, 0x45, 0x55, 0x5C, 0x58, 0x32])
VCMD = Opcode.VENDOR_COMMAND
VCMD_ID = Opcode.VENDOR_COMMAND_WITH_ID
UNREGISTERED = State(PhysAddr(0x1000), LogicalAddr.UNREGISTERED)


class VendorTransport(FakeTransport):
    """A FakeTransport with set_vendor_id."""

    def __init__(self, state: State = CONNECTED) -> None:
        super().__init__(state)
        self.calls: list[int] = []
        self.err: Exception | None = None

    def set_vendor_id(self, vendor_id: int) -> None:
        self.calls.append(vendor_id)
        if self.err is not None:
            raise self.err


def vendor_frame(v: int) -> Msg:
    """The TV's <Device Vendor ID> broadcast for ``v``."""
    return frame(0x0F, Opcode.DEVICE_VENDOR_ID, v >> 16 & 0xFF, v >> 8 & 0xFF, v & 0xFF)


def vendor_device(v: int | None, **kwargs: object) -> tuple[Device, FakeTransport, Recorder]:
    """A connected Device whose TV has reported vendor ``v`` (none if None), with the
    connect traffic and events drained."""
    d, ft, rec = make_device(**kwargs)
    if v is not None:
        d.handle(vendor_frame(v))
    ft.take()
    rec.drain()
    return d, ft, rec


def match_device(**kwargs: object) -> tuple[Device, VendorTransport, Recorder]:
    vt = VendorTransport()
    rec = Recorder()
    d = Device(vt, on_event=rec, **kwargs)  # type: ignore[arg-type]
    d.handle(vt.state())
    vt.take()
    rec.drain()
    return d, vt, rec


def test_vendor_constants() -> None:
    assert VENDOR_SAMSUNG == 0x0000F0
    assert VENDOR_TOSHIBA == 0x000039
    assert VENDOR_PHILIPS == 0x00903E
    assert VENDOR_LG == 0x00E091
    assert VENDOR_PANASONIC == 0x008045


def test_vendor_query_on_connect() -> None:
    ft = FakeTransport(State(INVALID_PHYS_ADDR, LogicalAddr.UNREGISTERED))
    d = Device(ft)
    d.handle(ft.state())
    d.handle(CONNECTED)
    assert ft.take() == [
        Msg.new(ME, LogicalAddr.AUDIO_SYSTEM, Opcode.GIVE_SYSTEM_AUDIO_MODE_STATUS),
        Msg.new(ME, LogicalAddr.TV, Opcode.GIVE_DEVICE_VENDOR_ID),
    ]
    assert ft.take() == []
    assert Msg.new(ME, LogicalAddr.TV, Opcode.GIVE_DEVICE_VENDOR_ID).encode() == bytes([0x40, 0x8C])


def test_tv_vendor_id() -> None:
    d, ft, _ = make_device()
    assert d.tv_vendor_id is None, "vendor known before the TV reported it"
    # From another device: not the TV's.
    d.handle(frame(0x5F, Opcode.DEVICE_VENDOR_ID, 0x00, 0xE0, 0x91))
    assert d.tv_vendor_id is None, "vendor taken from logical address 5"
    # Too short.
    d.handle(frame(0x0F, Opcode.DEVICE_VENDOR_ID, 0x00, 0xE0))
    assert d.tv_vendor_id is None, "vendor taken from a short message"
    d.handle(frame(0x04, Opcode.DEVICE_VENDOR_ID, 0x00, 0xE0, 0x91))  # the reply to our query
    assert d.tv_vendor_id == VENDOR_LG
    assert len(ft.take()) == 2, "only the connect queries"
    # Forgotten on disconnect.
    d.handle(State(INVALID_PHYS_ADDR, LogicalAddr.UNREGISTERED))
    assert d.tv_vendor_id is None, "vendor still known after disconnect"


def test_toshiba_vendor_keys() -> None:
    # No TV-vendor check: the message names its vendor.
    d, ft, rec = vendor_device(None)
    d.handle(frame(0x04, VCMD_ID, 0x00, 0x00, 0x39, 0x44, 0x10))
    d.handle(frame(0x04, VCMD_ID, 0x00, 0x00, 0x39, 0x45))
    d.handle(frame(0x04, VCMD_ID, 0x00, 0x00, 0x39, 0x44, 0x11))
    d.handle(frame(0x04, VCMD_ID, 0x00, 0x00, 0x39, 0x45))
    assert rec.drain() == [
        Event(EventKind.KEY, Key.TOP_MENU, pressed=True),
        Event(EventKind.KEY, Key.TOP_MENU, pressed=False),
        Event(EventKind.KEY, Key.DVD_MENU, pressed=True),
        Event(EventKind.KEY, Key.DVD_MENU, pressed=False),
    ]
    # Other keys, wrong lengths and other vendors' IDs are ignored, and
    # vendor commands are never feature-aborted.
    for f in [
        (0x04, VCMD_ID, 0x00, 0x00, 0x39, 0x44, 0x01),
        (0x04, VCMD_ID, 0x00, 0x00, 0x39, 0x44, 0x10, 0x00),
        (0x04, VCMD_ID, 0x00, 0x00, 0x39, 0x44),
        (0x04, VCMD_ID, 0x00, 0x00, 0x39),
        (0x04, VCMD_ID, 0x00, 0x00, 0xF0, 0x44, 0x10),
        (0x04, VCMD_ID, 0x00, 0x80, 0x45, 0x44, 0x10),
    ]:
        d.handle(frame(*f))
    assert rec.drain() == []
    assert ft.take() == []


def test_key_aliases() -> None:
    # Looked up by name: mypy takes the aliases for members of their own.
    assert Key["TOP_MENU"] is Key.MEDIA_TOP_MENU
    assert Key["DVD_MENU"] is Key.MEDIA_CONTEXT_MENU
    assert str(Key.TOP_MENU) == "MediaTopMenu"
    assert str(Key.DVD_MENU) == "MediaContextMenu"
    assert Key["TOP_MENU"].name == "MEDIA_TOP_MENU"
    assert "TOP_MENU" not in [k.name for k in Key], "aliases are not listed"


def test_philips_repeats() -> None:
    d, _, rec = vendor_device(VENDOR_PHILIPS)

    def press(k: Key) -> None:
        d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, k))

    def release() -> None:
        d.handle(frame(0x04, Opcode.USER_CONTROL_RELEASED))

    # Held navigation, digit, colour and Exit keys: a release before each repeat.
    for k in [Key.UP, Key.LEFT_DOWN, Key.NUMBER_5, Key.BLUE, Key.F5, Key.EXIT]:
        press(k)
        press(k)
        release()
        assert rec.drain() == [
            Event(EventKind.KEY, k, pressed=True),
            Event(EventKind.KEY, k, pressed=False),
            Event(EventKind.KEY, k, pressed=True),
            Event(EventKind.KEY, k, pressed=False),
        ], k
    # Any other key: repeats are dropped (Info "sticks" on a Philips).
    for k in [Key.DISPLAY_INFO, Key.PLAY, Key.ROOT_MENU, Key.BACK]:
        press(k)
        press(k)
        press(k)
        release()
        assert rec.drain() == [
            Event(EventKind.KEY, k, pressed=True),
            Event(EventKind.KEY, k, pressed=False),
        ], k
    # After a release the same key is a new press.
    press(Key.PLAY)
    release()
    press(Key.PLAY)
    release()
    assert len(rec.drain()) == 4


@pytest.mark.parametrize("v", [None, VENDOR_SAMSUNG, VENDOR_LG])
def test_repeats_unchanged_for_other_tvs(v: int | None) -> None:
    # Other TVs keep the plain behaviour: a repeated press is another press event.
    d, _, rec = vendor_device(v)
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, Key.DISPLAY_INFO))
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, Key.DISPLAY_INFO))
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, Key.UP))
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, Key.UP))
    assert rec.drain() == [
        Event(EventKind.KEY, Key.DISPLAY_INFO, pressed=True),
        Event(EventKind.KEY, Key.DISPLAY_INFO, pressed=True),
        Event(EventKind.KEY, Key.DISPLAY_INFO, pressed=False),
        Event(EventKind.KEY, Key.UP, pressed=True),
        Event(EventKind.KEY, Key.UP, pressed=True),
    ]


def test_lg_simplink() -> None:
    d, ft, rec = vendor_device(VENDOR_LG)

    d.handle(frame(0x04, VCMD, 0x01))
    assert ft.take() == [Msg.new(ME, LogicalAddr.TV, VCMD, 0x02, 0x05)]

    d.handle(frame(0x04, VCMD, 0x04, 0x01))
    assert ft.take() == [Msg.new(ME, LogicalAddr.TV, VCMD, 0x05, 0x01)]

    d.handle(frame(0x04, VCMD, 0x0B))
    d.handle(frame(0x04, VCMD, 0xA0))
    assert ft.take() == [
        Msg.new(ME, LogicalAddr.TV, Opcode.REPORT_POWER_STATUS, PowerStatus.ON),
        Msg.new(ME, LogicalAddr.TV, Opcode.REPORT_POWER_STATUS, PowerStatus.ON),
    ]

    assert not d.active, "active before power on"
    d.handle(frame(0x04, VCMD, 0x03, 0x00))
    assert ft.take() == [Msg(ME, LogicalAddr.BROADCAST, Opcode.ACTIVE_SOURCE, US)]
    assert d.active, "not active after the TV's power on"
    assert rec.drain() == [Event(EventKind.ACTIVE_SOURCE)]

    # Broadcast init, connect and power-status requests have no one to
    # answer for; unknown commands, wrong lengths and other initiators are ignored.
    for f in [
        (0x0F, VCMD, 0x01),
        (0x0F, VCMD, 0x04, 0x01),
        (0x0F, VCMD, 0xA0),
        (0x04, VCMD, 0x01, 0x00),
        (0x04, VCMD, 0x04),
        (0x04, VCMD, 0x42),
        (0x54, VCMD, 0x01),
    ]:
        d.handle(frame(*f))
    assert ft.take() == []


def test_panasonic_capabilities() -> None:
    caps = Msg(ME, LogicalAddr.TV, VCMD, CAPS)
    active = Msg(ME, LogicalAddr.BROADCAST, Opcode.ACTIVE_SOURCE, US)
    d, ft, _ = vendor_device(VENDOR_PANASONIC)

    d.handle(frame(0x04, VCMD, 0x10, 0x01, 0x05))
    assert ft.take() == [caps]

    # Power-up broadcast: capabilities, and Active Source only while active.
    d.handle(frame(0x0F, VCMD_ID, 0x00, 0x80, 0x45, 0x20, 0x00))
    assert ft.take() == [caps]

    d.one_touch_play()
    ft.take()
    d.handle(frame(0x0F, VCMD_ID, 0x00, 0x80, 0x45, 0x20, 0x00))
    assert ft.take() == [caps, active]
    d.handle(frame(0x04, VCMD, 0x10, 0x01, 0x03))
    assert ft.take() == [caps, active]

    for f in [
        (0x0F, VCMD, 0x10, 0x01, 0x05),  # broadcast
        (0x04, VCMD, 0x10, 0x01),  # short
        (0x04, VCMD, 0x10, 0x02, 0x05),  # not a request
        (0x0F, VCMD_ID, 0x00, 0x80, 0x45, 0x20, 0x01),  # powered down
        (0x04, VCMD_ID, 0x00, 0x80, 0x45, 0x20, 0x00),  # not broadcast
        (0x5F, VCMD_ID, 0x00, 0x80, 0x45, 0x20, 0x00),  # not the TV
        (0x0F, VCMD_ID, 0x00, 0xE0, 0x91, 0x20, 0x00),  # LG's ID
        (0x54, VCMD, 0x10, 0x01, 0x05),  # not the TV
        (0x04, VCMD_ID, 0x00, 0x80, 0x45),  # nothing after the ID
        (0x04, VCMD_ID, 0x00, 0x80),  # short ID
        (0x0F, VCMD_ID, 0x00, 0x80, 0x45, 0x06, 0x05),  # VL_UNKNOWN1: ignored
        (0x04, VCMD, 0x10, 0x01, 0x05, 0x00),  # long
        (0x04, VCMD, 0x01),  # LG init
        (0x04, VCMD, 0x03, 0x00),  # LG power on
        (0x04, VCMD_ID, 0x00, 0x80, 0x45, 0x44, 0x10),  # Toshiba keys, Panasonic ID
        (0x0F, VCMD_ID, 0x00, 0x80, 0x45, 0x20),  # short power change
        (0x04, VCMD_ID, 0x00, 0x80, 0x45, 0x20, 0x00, 0x00),  # directed
        (0x0F, VCMD_ID, 0x00, 0x80, 0x44, 0x20, 0x00),  # wrong ID
        (0x0F, VCMD_ID, 0x00, 0x80, 0x45, 0x21, 0x00),  # not a power change
        (0x04, VCMD, 0x11, 0x01, 0x05),  # not a request
        (0x04, VCMD_ID),  # empty
        (0x0F, VCMD_ID, 0x00, 0x80, 0x45, 0x20, 0x00, 0x00),  # long power change: answered
    ]:
        d.handle(frame(*f))
    # Only the last one (a power-up with a trailing byte) is answered.
    assert ft.take() == [caps, active]


LG_FRAMES = [
    (0x04, VCMD, 0x01),
    (0x04, VCMD, 0x04, 0x01),
    (0x04, VCMD, 0x03, 0x00),
    (0x04, VCMD, 0x0B),
    (0x04, VCMD, 0xA0),
]
PANASONIC_FRAMES = [
    (0x04, VCMD, 0x10, 0x01, 0x05),
    (0x0F, VCMD_ID, 0x00, 0x80, 0x45, 0x20, 0x00),
]


@pytest.mark.parametrize(
    ("tv", "frames"),
    [
        (None, LG_FRAMES),
        (VENDOR_SAMSUNG, LG_FRAMES),
        (VENDOR_PANASONIC, LG_FRAMES),
        (VENDOR_PHILIPS, LG_FRAMES),
        (None, PANASONIC_FRAMES),
        (VENDOR_SAMSUNG, PANASONIC_FRAMES),
        (VENDOR_LG, PANASONIC_FRAMES),
        (VENDOR_TOSHIBA, PANASONIC_FRAMES),
    ],
)
def test_vendor_replies_only_for_that_tv(tv: int | None, frames: list[tuple[int, ...]]) -> None:
    # The LG and Panasonic replies need the TV to have reported that vendor.
    d, ft, rec = vendor_device(tv)
    for f in frames:
        d.handle(frame(*f))
    assert ft.take() == []
    assert rec.drain() == []
    assert not d.active


def test_match_tv_vendor() -> None:
    d, vt, rec = match_device(match_tv_vendor=True, wake_tv=True)
    assert d.match_tv_vendor
    d.handle(vendor_frame(VENDOR_LG))
    assert vt.calls == [VENDOR_LG]
    # The re-claim drops the address and claims it again: no disconnect, no
    # connect, no second One Touch Play, and the vendor is kept.
    d.handle(UNREGISTERED)
    d.handle(CONNECTED)
    assert rec.drain() == [], "events during the re-claim"
    assert vt.take() == [], "sent during the re-claim"
    assert d.tv_vendor_id == VENDOR_LG
    # The kernel answers the same vendor again: no second re-claim.
    d.handle(vendor_frame(VENDOR_LG))
    assert len(vt.calls) == 1
    # A real unplug during a later re-claim is still reported.
    d.handle(vendor_frame(VENDOR_PANASONIC))
    d.handle(State(INVALID_PHYS_ADDR, LogicalAddr.UNREGISTERED))
    assert rec.drain() == [Event(EventKind.DISCONNECTED)]
    # After reconnecting to the LG TV again, it is claimed again.
    d.handle(CONNECTED)
    d.handle(vendor_frame(VENDOR_LG))
    assert vt.calls == [VENDOR_LG, VENDOR_PANASONIC, VENDOR_LG]


@pytest.mark.parametrize("v", [VENDOR_LG, VENDOR_PANASONIC, VENDOR_TOSHIBA, VENDOR_PHILIPS])
def test_match_tv_vendor_imitated_brands(v: int) -> None:
    d, vt, _ = match_device(match_tv_vendor=True)
    d.handle(vendor_frame(v))
    assert vt.calls == [v]


@pytest.mark.parametrize("v", [VENDOR_SAMSUNG, 0x080046, 0x123456])  # 0x080046: Sony
def test_match_tv_vendor_not_other_brands(v: int) -> None:
    d, vt, _ = match_device(match_tv_vendor=True)
    d.handle(vendor_frame(v))
    assert vt.calls == []


def test_match_tv_vendor_off_by_default() -> None:
    d, vt, _ = match_device()
    assert not d.match_tv_vendor
    d.handle(vendor_frame(VENDOR_LG))
    assert vt.calls == [], "set_vendor_id called without match_tv_vendor"
    assert vt.take() == []


def test_match_tv_vendor_error(caplog: pytest.LogCaptureFixture) -> None:
    d, vt, rec = match_device(match_tv_vendor=True)
    vt.err = OSError("busy")
    with caplog.at_level(logging.WARNING, logger="cec_playback"):
        d.handle(vendor_frame(VENDOR_LG))
    assert "could not claim the TV's vendor ID LG: busy" in caplog.text
    # Not re-claiming: a lost address is a disconnect as usual.
    d.handle(UNREGISTERED)
    assert rec.drain() == [Event(EventKind.DISCONNECTED)]
    # And it tries again next time.
    vt.err = None
    d.handle(CONNECTED)
    d.handle(vendor_frame(VENDOR_LG))
    assert len(vt.calls) == 2


def test_match_tv_vendor_without_setter(caplog: pytest.LogCaptureFixture) -> None:
    # A transport without set_vendor_id: the option does nothing (and logs).
    d, ft, rec = vendor_device(None, match_tv_vendor=True)
    with caplog.at_level(logging.WARNING, logger="cec_playback"):
        d.handle(vendor_frame(VENDOR_LG))
    assert "no set_vendor_id method" in caplog.text
    d.handle(UNREGISTERED)
    assert rec.drain() == [Event(EventKind.DISCONNECTED)]
    assert ft.take() == []


@pytest.mark.parametrize(
    ("v", "want"), [(VENDOR_LG, "LG"), (VENDOR_SAMSUNG, "Samsung"), (0x080046, "0x080046")]
)
def test_vendor_name(v: int, want: str) -> None:
    assert vendor_name(v) == want
