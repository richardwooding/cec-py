"""Port of device_test.go, plus coverage of the Python-only run loop and asyncio wrapper."""

from __future__ import annotations

import asyncio
import logging
import threading

import pytest

from cec_playback import (
    INVALID_PHYS_ADDR,
    CECError,
    Device,
    Event,
    EventKind,
    Key,
    LogicalAddr,
    MessageError,
    Msg,
    Opcode,
    PhysAddr,
    State,
    VolumeTarget,
)

from .conftest import CONNECTED, FakeTransport, Recorder, frame, make_device

Fixture = tuple[Device, FakeTransport, Recorder]


def test_encode_decode_round_trip() -> None:
    m = Msg.new(LogicalAddr.PLAYBACK_1, LogicalAddr.BROADCAST, Opcode.ACTIVE_SOURCE, 0x10, 0x00)
    b = m.encode()
    assert b == bytes([0x4F, 0x82, 0x10, 0x00])
    assert Msg.decode(b) == m
    with pytest.raises(MessageError):
        Msg.decode(bytes(17))
    with pytest.raises(MessageError):
        Msg.decode(b"")
    assert Msg.decode(bytes([0x04])).opcode is None, "single byte frame is a poll"


def test_encode_errors() -> None:
    with pytest.raises(MessageError):
        Msg(16, 0, Opcode.STANDBY).encode()
    with pytest.raises(MessageError):
        Msg(4, 0, None, b"\x01").encode()
    with pytest.raises(MessageError):
        Msg(4, 0, Opcode.SET_OSD_NAME, bytes(15)).encode()
    assert len(Msg(4, 0, Opcode.SET_OSD_NAME, bytes(14)).encode()) == 16


def test_msg_str() -> None:
    assert str(Msg.decode(bytes([0x04]))) == "0->4 poll"
    assert str(Msg.new(4, 15, Opcode.ACTIVE_SOURCE, 0x10, 0x00)) == "4->F op=82 10 00"
    assert str(Msg.new(4, 0, Opcode.STANDBY)) == "4->0 op=36"


def test_phys_addr_str() -> None:
    assert str(PhysAddr(0x1200)) == "1.2.0.0"
    assert PhysAddr.parse("1.2.0.0") == 0x1200
    assert str(INVALID_PHYS_ADDR) == "15.15.15.15"
    with pytest.raises(ValueError, match="invalid"):
        PhysAddr.parse("1.2.0")
    with pytest.raises(ValueError, match="range"):
        PhysAddr(0x10000)


def test_key_press_release(device: Fixture) -> None:
    d, _, rec = device
    rec.drain()
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, 0x01))  # Up
    d.handle(frame(0x04, Opcode.USER_CONTROL_RELEASED))
    assert rec.drain() == [
        Event(EventKind.KEY, Key.UP, pressed=True),
        Event(EventKind.KEY, Key.UP, pressed=False),
    ]


def test_release_without_press_is_ignored(device: Fixture) -> None:
    d, _, rec = device
    rec.drain()
    d.handle(frame(0x04, Opcode.USER_CONTROL_RELEASED))
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED))  # no operand
    assert rec.drain() == []


def test_samsung_vendor_remote_buttons(device: Fixture) -> None:
    # A Samsung TV sends Return as <Vendor Remote Button Down> 0x91 (seen on a
    # 2020s Samsung 4K set, with the Go library), and sometimes no Up at all.
    d, _, rec = device
    rec.drain()
    d.handle(frame(0x04, Opcode.VENDOR_REMOTE_BUTTON_DOWN, 0x91))
    d.handle(frame(0x04, Opcode.VENDOR_REMOTE_BUTTON_UP))
    d.handle(frame(0x04, Opcode.VENDOR_REMOTE_BUTTON_DOWN, 0x91))
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, 0x03))  # Left, no Up before it
    assert rec.drain() == [
        Event(EventKind.KEY, Key.BACK, pressed=True),
        Event(EventKind.KEY, Key.BACK, pressed=False),
        Event(EventKind.KEY, Key.BACK, pressed=True),
        Event(EventKind.KEY, Key.BACK, pressed=False),
        Event(EventKind.KEY, Key.LEFT, pressed=True),
    ]


def test_key_change_without_release_releases_previous(device: Fixture) -> None:
    d, _, rec = device
    rec.drain()
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, 0x03))  # Left
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, 0x00))  # Select
    assert rec.drain() == [
        Event(EventKind.KEY, Key.LEFT, pressed=True),
        Event(EventKind.KEY, Key.LEFT, pressed=False),
        Event(EventKind.KEY, Key.SELECT, pressed=True),
    ]


def test_replies_to_queries() -> None:
    d, ft, _ = make_device(osd_name="Living room")
    ft.take()
    d.handle(frame(0x04, Opcode.GIVE_OSD_NAME))
    d.handle(frame(0x04, Opcode.GIVE_DEVICE_POWER_STATUS))
    d.handle(frame(0x04, Opcode.MENU_REQUEST, 0x02))
    sent = ft.take()
    assert len(sent) == 3
    assert sent[0] == Msg(LogicalAddr.PLAYBACK_1, LogicalAddr.TV, Opcode.SET_OSD_NAME, b"Living room")
    assert sent[1].opcode == Opcode.REPORT_POWER_STATUS
    assert sent[1].operands == b"\x00"
    assert sent[2].opcode == Opcode.MENU_STATUS
    assert sent[2].operands == b"\x00"


def test_osd_name_defaults_and_truncation() -> None:
    assert Device(FakeTransport(CONNECTED)).osd_name == "Linux"
    assert Device(FakeTransport(CONNECTED), osd_name="").osd_name == "Linux"
    long = Device(FakeTransport(CONNECTED), osd_name="A very long device name")
    assert long.osd_name == "A very long de"


class NamedTransport(FakeTransport):
    """A transport whose adapter answers Give OSD Name itself, like Adapter."""

    def __init__(self, osd_name: str, state: State = CONNECTED) -> None:
        super().__init__(state)
        self.osd_name = osd_name


@pytest.mark.parametrize(
    ("transport", "opt", "want", "warn"),
    [
        pytest.param(FakeTransport(CONNECTED), None, "Linux", False, id="default"),
        pytest.param(FakeTransport(CONNECTED), "Living room", "Living room", False, id="option only"),
        pytest.param(NamedTransport("Kitchen"), None, "Kitchen", False, id="transport only"),
        pytest.param(NamedTransport("Kitchen"), "Kitchen", "Kitchen", False, id="both equal"),
        pytest.param(
            NamedTransport("A very long device name"),
            "A very long device",
            "A very long de",
            False,
            id="equal after truncation",
        ),
        pytest.param(NamedTransport("Kitchen"), "Living room", "Kitchen", True, id="both differ"),
        pytest.param(NamedTransport(""), "Living room", "Living room", False, id="transport name empty"),
        pytest.param(NamedTransport(""), None, "Linux", False, id="neither"),
        pytest.param(NamedTransport("Kitchen"), "", "Kitchen", False, id="option empty"),
        pytest.param(
            NamedTransport("Wohnzimmer Fe\u00fc"), None, "Wohnzimmer Fe", False, id="transport name truncated"
        ),
    ],
)
def test_osd_name_resolution(
    transport: FakeTransport, opt: str | None, want: str, warn: bool, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="cec_playback"):
        d = Device(transport, osd_name=opt)
    assert d.osd_name == want
    warned = [
        r for r in caplog.records if r.levelno == logging.WARNING and "the TV sees the adapter's" in r.message
    ]
    assert bool(warned) == warn, caplog.text


def test_osd_name_ignores_non_string_transport_attribute() -> None:
    ft = FakeTransport(CONNECTED)
    ft.osd_name = 42  # type: ignore[attr-defined]
    assert Device(ft, osd_name="Living room").osd_name == "Living room"


def test_osd_name_from_transport_answers_query() -> None:
    # The Device's own Give OSD Name reply (for transports that pass the
    # query on) uses the transport's name too.
    nt = NamedTransport("Kitchen")
    d = Device(nt)
    d.handle(nt.state())
    nt.take()
    d.handle(frame(0x04, Opcode.GIVE_OSD_NAME))
    assert nt.take() == [Msg(LogicalAddr.PLAYBACK_1, LogicalAddr.TV, Opcode.SET_OSD_NAME, b"Kitchen")]


def test_set_stream_path_makes_us_active(device: Fixture) -> None:
    d, ft, rec = device
    rec.drain()
    ft.take()
    d.handle(frame(0x0F, Opcode.SET_STREAM_PATH, 0x10, 0x00))
    assert d.active
    sent = ft.take()
    assert len(sent) == 1
    assert sent[0].opcode == Opcode.ACTIVE_SOURCE
    assert sent[0].broadcast
    # Another source takes over.
    d.handle(frame(0x8F, Opcode.ACTIVE_SOURCE, 0x20, 0x00))
    assert not d.active
    assert [e.kind for e in rec.drain()] == [EventKind.ACTIVE_SOURCE, EventKind.INACTIVE_SOURCE]


def test_set_stream_path_to_another_input_is_ignored(device: Fixture) -> None:
    d, ft, rec = device
    rec.drain()
    ft.take()
    d.handle(frame(0x0F, Opcode.SET_STREAM_PATH, 0x20, 0x00))
    assert not d.active
    assert ft.take() == []
    assert rec.drain() == []


def test_routing_and_request_active_source(device: Fixture) -> None:
    d, ft, rec = device
    rec.drain()
    ft.take()
    d.handle(frame(0x0F, Opcode.REQUEST_ACTIVE_SOURCE))
    assert ft.take() == [], "inactive devices stay quiet"
    d.handle(frame(0x0F, Opcode.ROUTING_CHANGE, 0x20, 0x00, 0x10, 0x00))
    assert d.active
    d.handle(frame(0x0F, Opcode.REQUEST_ACTIVE_SOURCE))
    assert ft.take() == [Msg.new(4, 15, Opcode.ACTIVE_SOURCE, 0x10, 0x00)]
    d.handle(frame(0x0F, Opcode.ROUTING_INFORMATION, 0x30, 0x00))
    assert not d.active
    assert [e.kind for e in rec.drain()] == [EventKind.ACTIVE_SOURCE, EventKind.INACTIVE_SOURCE]


def test_standby_event(device: Fixture) -> None:
    d, _, rec = device
    rec.drain()
    d.handle(frame(0x0F, Opcode.STANDBY))
    assert rec.drain() == [Event(EventKind.STANDBY)]


def test_unknown_directed_opcode_is_aborted(device: Fixture) -> None:
    d, ft, _ = device
    ft.take()
    d.handle(frame(0x04, 0x33))  # Clear Analogue Timer: not supported
    sent = ft.take()
    assert len(sent) == 1
    assert sent[0].opcode == Opcode.FEATURE_ABORT
    assert sent[0].operands == bytes([0x33, 0x00])
    d.handle(frame(0x0F, 0x33))  # broadcast: never abort
    assert ft.take() == []
    d.handle(frame(0x08, 0x33))  # someone else's: never abort
    assert ft.take() == []
    d.handle(frame(0x04, Opcode.GET_CEC_VERSION))  # answered by the kernel
    assert ft.take() == []


def test_wake_tv_on_connect() -> None:
    ft = FakeTransport(State(INVALID_PHYS_ADDR, LogicalAddr.UNREGISTERED))
    rec = Recorder()
    d = Device(ft, wake_tv=True, on_event=rec)
    d.handle(ft.state())
    assert ft.take() == [], "sent while disconnected"
    d.handle(CONNECTED)
    sent = ft.take()
    # The audio system and TV vendor queries, then One Touch Play.
    assert [m.opcode for m in sent] == [
        Opcode.GIVE_SYSTEM_AUDIO_MODE_STATUS,
        Opcode.GIVE_DEVICE_VENDOR_ID,
        Opcode.IMAGE_VIEW_ON,
        Opcode.ACTIVE_SOURCE,
    ]
    assert sent[3] == Msg.new(4, 15, Opcode.ACTIVE_SOURCE, 0x10, 0x00)
    assert [e.kind for e in rec.drain()] == [EventKind.CONNECTED, EventKind.ACTIVE_SOURCE]
    d.handle(State())
    assert rec.drain() == [Event(EventKind.DISCONNECTED)]


def test_standby_tv(device: Fixture) -> None:
    d, ft, _ = device
    ft.take()
    d.standby_tv()
    assert ft.take() == [Msg.new(4, 0, Opcode.STANDBY)]


# -- volume -------------------------------------------------------------------

VOLUME_METHODS = [
    ("volume_up", Key.VOLUME_UP),
    ("volume_down", Key.VOLUME_DOWN),
    ("mute", Key.MUTE),
]


def key_frames(dest: int, key: Key) -> list[Msg]:
    """What one volume method should send: pressed with the key, then released."""
    return [
        Msg(LogicalAddr.PLAYBACK_1, dest, Opcode.USER_CONTROL_PRESSED, bytes([key])),
        Msg(LogicalAddr.PLAYBACK_1, dest, Opcode.USER_CONTROL_RELEASED),
    ]


@pytest.mark.parametrize(("method", "key"), VOLUME_METHODS)
def test_volume_frames_go_to_tv_without_audio_system(device: Fixture, method: str, key: Key) -> None:
    d, ft, _ = device
    ft.take()
    assert d.volume_target is VolumeTarget.AUTO
    assert not d.audio_system_present
    getattr(d, method)()
    sent = ft.take()
    assert sent == key_frames(LogicalAddr.TV, key)
    assert [m.encode() for m in sent] == [bytes([0x40, 0x44, int(key)]), bytes([0x40, 0x45])]


@pytest.mark.parametrize(("method", "key"), VOLUME_METHODS)
def test_volume_frames_go_to_audio_system_once_seen(device: Fixture, method: str, key: Key) -> None:
    d, ft, _ = device
    d.handle(frame(0x54, Opcode.SYSTEM_AUDIO_MODE_STATUS, 0x01))  # the reply to our query
    assert d.audio_system_present
    ft.take()
    getattr(d, method)()
    sent = ft.take()
    assert sent == key_frames(LogicalAddr.AUDIO_SYSTEM, key)
    assert [m.encode() for m in sent] == [bytes([0x45, 0x44, int(key)]), bytes([0x45, 0x45])]


@pytest.mark.parametrize(
    "msg",
    [
        frame(0x5F, Opcode.REPORT_PHYSICAL_ADDR, 0x11, 0x00, 0x05),
        frame(0x5F, Opcode.SET_SYSTEM_AUDIO_MODE, 0x01),
        frame(0x5F, Opcode.ACTIVE_SOURCE, 0x11, 0x00),
        frame(0x50, Opcode.REPORT_POWER_STATUS, 0x00),  # to someone else
    ],
    ids=["report-phys", "set-system-audio-mode", "active-source", "directed-elsewhere"],
)
def test_any_message_from_audio_system_marks_it_present(device: Fixture, msg: Msg) -> None:
    d, _, _ = device
    assert not d.audio_system_present
    d.handle(msg)
    assert d.audio_system_present


def test_messages_from_others_do_not_mark_audio_system(device: Fixture) -> None:
    d, _, _ = device
    d.handle(frame(0x0F, Opcode.REPORT_PHYSICAL_ADDR, 0x00, 0x00, 0x00))
    d.handle(frame(0x84, Opcode.GIVE_OSD_NAME))
    assert not d.audio_system_present


def test_system_audio_mode_status_reply_is_not_aborted(device: Fixture) -> None:
    d, ft, _ = device
    ft.take()
    d.handle(frame(0x54, Opcode.SYSTEM_AUDIO_MODE_STATUS, 0x01))
    assert ft.take() == []


def test_audio_system_queried_on_each_connect() -> None:
    ft = FakeTransport(State(INVALID_PHYS_ADDR, LogicalAddr.UNREGISTERED))
    d = Device(ft)
    d.handle(ft.state())
    assert ft.take() == [], "sent while disconnected"
    query = Msg.new(LogicalAddr.PLAYBACK_1, LogicalAddr.AUDIO_SYSTEM, Opcode.GIVE_SYSTEM_AUDIO_MODE_STATUS)
    assert query.encode() == bytes([0x45, 0x7D])
    # The TV vendor query follows (see test_vendor.py).
    vendor_query = Msg.new(LogicalAddr.PLAYBACK_1, LogicalAddr.TV, Opcode.GIVE_DEVICE_VENDOR_ID)
    d.handle(CONNECTED)
    assert ft.take() == [query, vendor_query]
    d.handle(CONNECTED)  # no change: no second query
    assert ft.take() == []
    d.handle(State())
    d.handle(CONNECTED)
    assert ft.take() == [query, vendor_query], "asked again on reconnecting"


def test_disconnect_clears_audio_system(device: Fixture) -> None:
    d, ft, _ = device
    d.handle(frame(0x5F, Opcode.SET_SYSTEM_AUDIO_MODE, 0x01))
    assert d.audio_system_present
    d.handle(State())  # unplugged
    assert not d.audio_system_present
    d.handle(CONNECTED)
    ft.take()
    d.volume_up()
    assert ft.take() == key_frames(LogicalAddr.TV, Key.VOLUME_UP)


@pytest.mark.parametrize("target", [VolumeTarget.TV, "tv"])
def test_volume_target_tv_ignores_audio_system(target: VolumeTarget | str) -> None:
    d, ft, _ = make_device(volume_target=target)
    assert d.volume_target is VolumeTarget.TV
    d.handle(frame(0x5F, Opcode.SET_SYSTEM_AUDIO_MODE, 0x01))
    assert d.audio_system_present
    ft.take()
    d.mute()
    assert ft.take() == key_frames(LogicalAddr.TV, Key.MUTE)


@pytest.mark.parametrize("target", [VolumeTarget.AUDIO_SYSTEM, "audio_system"])
def test_volume_target_audio_system_without_one_seen(target: VolumeTarget | str) -> None:
    d, ft, _ = make_device(volume_target=target)
    assert d.volume_target is VolumeTarget.AUDIO_SYSTEM
    assert not d.audio_system_present
    ft.take()
    d.volume_down()
    assert ft.take() == key_frames(LogicalAddr.AUDIO_SYSTEM, Key.VOLUME_DOWN)


def test_volume_target_rejects_unknown_values() -> None:
    with pytest.raises(ValueError, match="soundbar"):
        Device(FakeTransport(CONNECTED), volume_target="soundbar")


def test_volume_while_disconnected_behaves_like_standby_tv() -> None:
    # Like standby_tv(): sent from the unregistered address, and a transmit
    # error is logged, not raised.
    ft = FakeTransport(State())
    d = Device(ft)
    d.handle(ft.state())
    d.standby_tv()
    d.volume_up()
    assert ft.take() == [
        Msg.new(LogicalAddr.UNREGISTERED, LogicalAddr.TV, Opcode.STANDBY),
        Msg.new(LogicalAddr.UNREGISTERED, LogicalAddr.TV, Opcode.USER_CONTROL_PRESSED, Key.VOLUME_UP),
        Msg.new(LogicalAddr.UNREGISTERED, LogicalAddr.TV, Opcode.USER_CONTROL_RELEASED),
    ]

    def fail(_: Msg) -> None:
        raise OSError("not connected")

    ft.transmit = fail  # type: ignore[method-assign,assignment]
    d.volume_up()
    d.mute()


def test_volume_keys_received_are_still_key_events(device: Fixture) -> None:
    d, _, rec = device
    rec.drain()
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, Key.VOLUME_UP))
    d.handle(frame(0x04, Opcode.USER_CONTROL_RELEASED))
    assert rec.drain() == [
        Event(EventKind.KEY, Key.VOLUME_UP, pressed=True),
        Event(EventKind.KEY, Key.VOLUME_UP, pressed=False),
    ]


def test_transmit_and_handler_errors_do_not_stop_the_device(device: Fixture) -> None:
    d, ft, rec = device

    def boom(_: Event) -> None:
        raise RuntimeError("handler failed")

    def fail(_: Msg) -> None:
        raise OSError("bus error")

    d._handlers.insert(0, boom)
    ft.transmit = fail  # type: ignore[method-assign,assignment]
    rec.drain()
    d.handle(frame(0x0F, Opcode.STANDBY))
    d.handle(frame(0x04, Opcode.GIVE_OSD_NAME))
    assert rec.drain() == [Event(EventKind.STANDBY)]


def test_state_accepts_plain_ints() -> None:
    s = State(0x1000, 4)  # type: ignore[arg-type]
    assert s == CONNECTED
    assert isinstance(s.phys, PhysAddr)
    assert s.logical is LogicalAddr.PLAYBACK_1


def test_run_processes_until_stopped() -> None:
    ft = FakeTransport(CONNECTED, [frame(0x04, Opcode.USER_CONTROL_PRESSED, 0x44)])
    rec = Recorder()
    d = Device(ft, on_event=rec)
    stop = threading.Event()
    t = threading.Thread(target=d.run, args=(stop,), kwargs={"poll_interval": 0.01})
    t.start()
    ft.incoming.put(frame(0x04, Opcode.USER_CONTROL_RELEASED))
    ft.incoming.put(State())
    for _ in range(200):
        if len(rec.events) >= 4:
            break
        threading.Event().wait(0.01)
    stop.set()
    t.join(timeout=2)
    assert not t.is_alive()
    assert rec.events == [
        Event(EventKind.CONNECTED),
        Event(EventKind.KEY, Key.PLAY, pressed=True),
        Event(EventKind.KEY, Key.PLAY, pressed=False),
        Event(EventKind.DISCONNECTED),
    ]


def test_run_propagates_transport_errors() -> None:
    ft = FakeTransport(CONNECTED, [CECError("cec: device error")])
    with pytest.raises(CECError, match="device error"):
        Device(ft).run(threading.Event(), poll_interval=0.01)


def test_run_swallows_errors_after_stop() -> None:
    stop = threading.Event()

    class Closing(FakeTransport):
        def receive(self, timeout: float | None) -> Msg | State | None:
            stop.set()
            raise CECError("cec: device error")

    Device(Closing(CONNECTED)).run(stop)


def test_async_events() -> None:
    ft = FakeTransport(
        CONNECTED,
        [frame(0x04, Opcode.USER_CONTROL_PRESSED, 0x09), frame(0x04, Opcode.USER_CONTROL_RELEASED)],
    )
    d = Device(ft)

    async def collect() -> list[Event]:
        got: list[Event] = []
        async for ev in d.events():
            got.append(ev)
            if len(got) == 3:
                break
        return got

    got = asyncio.run(asyncio.wait_for(collect(), timeout=5))
    assert got == [
        Event(EventKind.CONNECTED),
        Event(EventKind.KEY, Key.ROOT_MENU, pressed=True),
        Event(EventKind.KEY, Key.ROOT_MENU, pressed=False),
    ]
    assert d._handlers == [], "the iterator unsubscribes when it ends"


def test_async_events_reraises_transport_errors() -> None:
    d = Device(FakeTransport(CONNECTED, [CECError("cec: device error")]))

    async def consume() -> None:
        async for _ in d.events():
            pass

    with pytest.raises(CECError, match="device error"):
        asyncio.run(asyncio.wait_for(consume(), timeout=5))
