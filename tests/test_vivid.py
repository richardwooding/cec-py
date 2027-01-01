"""Integration tests against the Linux kernel's vivid virtual CEC adapters.

vivid wires each HDMI input's CEC adapter (the TV here, physical address
0.0.0.0) to an HDMI output's adapter (the playback device under test, 1.0.0.0
while connected). ``tests/vivid_tv.py`` plays the TV with raw ioctls; the
library drives the playback side exactly as it would a Raspberry Pi's HDMI port.

Skipped unless the device nodes are given (see "Testing against vivid" in the
README and ``scripts/vivid-setup.sh``):

    CEC_TEST_TV=/dev/cec0 CEC_TEST_PLAYBACK=/dev/cec1 uv run pytest -m vivid

Hotplug tests also need the HDMI input's capture node and the "Is Connected
To" menu value that connects it to the output under test:

    CEC_TEST_VIDEO=/dev/video0 CEC_TEST_CONNECT=2

The kernel CEC core on both adapters answers some messages itself (Give
Physical Address, Get CEC Version, Give OSD Name...) and announces itself when
it claims an address, so the TV sees traffic the tests did not ask for: the
helpers wait for the frame they expect and skip the rest. The adapters keep
their state between runs, so every test claims afresh.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import queue
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pytest

from cec_playback import (
    INVALID_PHYS_ADDR,
    AbortReason,
    Adapter,
    CECError,
    Device,
    Event,
    EventKind,
    Key,
    LogicalAddr,
    MenuState,
    Msg,
    Opcode,
    PhysAddr,
    PowerStatus,
    State,
    read_phys_addr,
)
from cec_playback import _abi as abi

from .vivid_tv import TV, VIVID_CID_HDMI_IS_CONNECTED_TO_0, configure_playback, ioctl, set_hdmi_connected_to

TV_PATH = os.environ.get("CEC_TEST_TV", "")
PLAYBACK_PATH = os.environ.get("CEC_TEST_PLAYBACK", "")
VIDEO_PATH = os.environ.get("CEC_TEST_VIDEO", "")
CONNECT_VALUE = os.environ.get("CEC_TEST_CONNECT", "")
CONNECTED_TO_CONTROL = int(os.environ.get("CEC_TEST_CONTROL", "0"), 0) or VIVID_CID_HDMI_IS_CONNECTED_TO_0
DISCONNECT_VALUE = 1  # "None" is the second entry of vivid's "Is Connected To" menu

pytestmark = [
    pytest.mark.vivid,
    pytest.mark.skipif(
        not (TV_PATH and PLAYBACK_PATH),
        reason="set CEC_TEST_TV and CEC_TEST_PLAYBACK to vivid CEC nodes (see README)",
    ),
]
needs_hotplug = pytest.mark.skipif(
    not (VIDEO_PATH and CONNECT_VALUE), reason="set CEC_TEST_VIDEO and CEC_TEST_CONNECT for hotplug"
)

OSD_NAME = "vivid playback"
PLAYBACK_PHYS = PhysAddr(0x1000)
ME = LogicalAddr.PLAYBACK_1
CLAIM_TIMEOUT = 10.0
TIMEOUT = 5.0


class Events:
    """An on_event handler that queues events, and waits for the expected ones."""

    def __init__(self) -> None:
        self.q: queue.Queue[Event] = queue.Queue()

    def __call__(self, ev: Event) -> None:
        self.q.put(ev)

    def expect(self, kind: EventKind, timeout: float = TIMEOUT, **fields: object) -> Event:
        deadline = time.monotonic() + timeout
        skipped: list[Event] = []
        while True:
            remaining = deadline - time.monotonic()
            try:
                ev = self.q.get(timeout=max(0.0, remaining))
            except queue.Empty:
                raise AssertionError(f"no {kind} {fields} event within {timeout}s; got {skipped}") from None
            if ev.kind is kind and all(getattr(ev, k) == v for k, v in fields.items()):
                return ev
            skipped.append(ev)

    def none_of(self, *kinds: EventKind, within: float) -> None:
        """Assert that no event of these kinds arrives within ``within`` seconds (a negative check)."""
        deadline = time.monotonic() + within
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                ev = self.q.get(timeout=remaining)
            except queue.Empty:
                return
            assert ev.kind not in kinds, f"unexpected {ev}"


@dataclass
class Playback:
    adapter: Adapter
    device: Device
    events: Events
    stop: threading.Event
    thread: threading.Thread


def ensure_plugged() -> None:
    if VIDEO_PATH and CONNECT_VALUE:
        set_hdmi_connected_to(VIDEO_PATH, int(CONNECT_VALUE, 0), CONNECTED_TO_CONTROL)


@pytest.fixture
def tv() -> Iterator[TV]:
    ensure_plugged()  # in case an earlier, interrupted run left the pair unplugged
    t = TV(TV_PATH)
    configure_playback(PLAYBACK_PATH, OSD_NAME, ME)
    t.drain(0.05)
    try:
        yield t
    finally:
        t.close()


def start_playback(adapter_name: str = OSD_NAME, **kwargs: object) -> Playback:
    """Open the playback adapter as ``adapter_name`` and run a Device on it (``kwargs`` go to Device)."""
    events = Events()
    adapter = Adapter(PLAYBACK_PATH, adapter_name)
    device = Device(adapter, on_event=events, **kwargs)  # type: ignore[arg-type]
    stop = threading.Event()
    thread = threading.Thread(target=device.run, args=(stop,), kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return Playback(adapter, device, events, stop, thread)


def stop_playback(pb: Playback) -> None:
    pb.stop.set()
    pb.thread.join(timeout=TIMEOUT)
    pb.adapter.close()
    assert not pb.thread.is_alive(), "Device.run did not stop"


@pytest.fixture
def playback(tv: TV) -> Iterator[Playback]:
    pb = start_playback()
    try:
        pb.events.expect(EventKind.CONNECTED, CLAIM_TIMEOUT)
        yield pb
    finally:
        stop_playback(pb)


def from_me(
    opcode: int, operands: bytes | None = None, destination: int | None = None
) -> Callable[[Msg], bool]:
    """Match a frame from the playback device."""

    def pred(m: Msg) -> bool:
        return (
            m.initiator == ME
            and m.opcode == opcode
            and (operands is None or m.operands == operands)
            and (destination is None or m.destination == destination)
        )

    return pred


# -- addresses ----------------------------------------------------------------


def test_claim_reports_connected_with_playback_addresses(tv: TV, playback: Playback) -> None:
    want = State(PLAYBACK_PHYS, ME)
    assert playback.device.state == want
    assert playback.adapter.state() == want
    assert tv.log_addrs().primary == LogicalAddr.TV
    assert tv.phys_addr() == 0x0000
    # The kernel CEC core answers this one: 1.0.0.0, device type playback.
    tv.send(Opcode.GIVE_PHYSICAL_ADDR)
    tv.expect(
        from_me(Opcode.REPORT_PHYSICAL_ADDR, bytes([0x10, 0x00, 0x04]), LogicalAddr.BROADCAST),
        what="Report Physical Address",
    )


def test_new_osd_name_claims_afresh(tv: TV) -> None:
    # A different configuration replaces the one left by the fixture: the
    # kernel claims again and announces it, and answers with the new name.
    name = "renamed \u00e9\u00e9\u00e9\u00e9"  # 16 bytes of UTF-8, cut to 14 on a character boundary
    with Adapter(PLAYBACK_PATH, name) as ad:
        dev = Device(ad)
        deadline = time.monotonic() + CLAIM_TIMEOUT
        while dev.state.logical == LogicalAddr.UNREGISTERED and time.monotonic() < deadline:
            item = ad.receive(deadline - time.monotonic())
            if item is not None:
                dev.handle(item)
        la = dev.state.logical
        assert la in (LogicalAddr.PLAYBACK_1, LogicalAddr.PLAYBACK_2, LogicalAddr.PLAYBACK_3)
        assert dev.state.phys == PLAYBACK_PHYS
        tv.expect(
            lambda m: m.initiator == la and m.opcode == Opcode.REPORT_PHYSICAL_ADDR,
            what="Report Physical Address",
        )
        tv.send(Opcode.GIVE_OSD_NAME, to=la)
        tv.expect(
            lambda m: m.initiator == la and m.opcode == Opcode.SET_OSD_NAME,
            what="Set OSD Name",
        )
        assert tv.seen[-1].operands == "renamed \u00e9\u00e9\u00e9".encode()
        assert dev.osd_name == "renamed \u00e9\u00e9\u00e9"


# -- queries from the TV ------------------------------------------------------


def test_give_osd_name(tv: TV, playback: Playback) -> None:
    # The kernel answers this one itself, from the name Adapter() claimed with.
    tv.send(Opcode.GIVE_OSD_NAME)
    tv.expect(from_me(Opcode.SET_OSD_NAME, OSD_NAME.encode(), LogicalAddr.TV), what="Set OSD Name")


def expect_osd_name(tv: TV, want: str) -> None:
    """Ask the playback device for its OSD name as the TV; check the answer and that no second one follows."""
    tv.send(Opcode.GIVE_OSD_NAME)
    tv.expect(from_me(Opcode.SET_OSD_NAME, want.encode(), LogicalAddr.TV), what="Set OSD Name")
    # Answered after anything else queued for the first query.
    tv.send(Opcode.GIVE_DEVICE_POWER_STATUS)
    extra: list[Msg] = []

    def sync(m: Msg) -> bool:
        if from_me(Opcode.SET_OSD_NAME)(m):
            extra.append(m)
        return from_me(Opcode.REPORT_POWER_STATUS, destination=LogicalAddr.TV)(m)

    tv.expect(sync, what="Report Power Status (sync)")
    assert not extra, f"second Set OSD Name: {extra}"


@contextlib.contextmanager
def playback_named(adapter_name: str, claimed_as: str | None = None, **kwargs: object) -> Iterator[Playback]:
    """A connected Playback whose adapter is opened as ``adapter_name``.

    The adapter is first left configured as ``claimed_as`` (default
    ``adapter_name``) at ME, so an Adapter that keeps the identical
    configuration starts at a known address.
    """
    configure_playback(PLAYBACK_PATH, adapter_name if claimed_as is None else claimed_as, ME)
    pb = start_playback(adapter_name, **kwargs)
    try:
        pb.events.expect(EventKind.CONNECTED, CLAIM_TIMEOUT)
        yield pb
    finally:
        stop_playback(pb)


def test_osd_name_from_adapter(tv: TV) -> None:
    # The name given to Adapter is the one the TV sees, and the Device takes it from the adapter.
    name = "Adapter name"
    with playback_named(name) as pb:
        assert pb.adapter.osd_name == name
        assert pb.device.osd_name == name
        assert pb.device.state == State(PLAYBACK_PHYS, ME)
        expect_osd_name(tv, name)


def test_osd_name_mismatch_warns_and_adapter_wins(tv: TV, caplog: pytest.LogCaptureFixture) -> None:
    with (
        caplog.at_level(logging.WARNING, logger="cec_playback"),
        playback_named("Adapter name", osd_name="Device name") as pb,
    ):
        warnings = [
            r
            for r in caplog.records
            if r.levelno == logging.WARNING and "the TV sees the adapter's" in r.message
        ]
        assert warnings, caplog.text
        assert pb.device.osd_name == "Adapter name"
        expect_osd_name(tv, "Adapter name")


def test_empty_adapter_name_claims_default(tv: TV) -> None:
    # With no name the kernel would feature-abort Give OSD Name; Adapter claims "Linux" instead.
    # Left configured as "Linux" first, Adapter(path, "") keeps that configuration rather than reclaiming.
    with playback_named("", claimed_as="Linux") as pb:
        assert pb.adapter.osd_name == "Linux"
        assert pb.device.osd_name == "Linux"
        assert pb.device.state == State(PLAYBACK_PHYS, ME)
        expect_osd_name(tv, "Linux")


def test_give_device_power_status(tv: TV, playback: Playback) -> None:
    tv.send(Opcode.GIVE_DEVICE_POWER_STATUS)
    tv.expect(from_me(Opcode.REPORT_POWER_STATUS, bytes([PowerStatus.ON]), LogicalAddr.TV))


def test_menu_request(tv: TV, playback: Playback) -> None:
    tv.send(Opcode.MENU_REQUEST, 0x02)  # query
    tv.expect(from_me(Opcode.MENU_STATUS, bytes([MenuState.ACTIVATED]), LogicalAddr.TV))


def test_unsupported_opcode_is_feature_aborted(tv: TV, playback: Playback) -> None:
    sys_audio_mode_request = 0x70  # an audio-system message a playback device doesn't handle
    tv.send(sys_audio_mode_request, 0x10, 0x00)
    tv.expect(
        from_me(Opcode.FEATURE_ABORT, bytes([sys_audio_mode_request, AbortReason.UNRECOGNIZED])),
        what="Feature Abort",
    )


# -- remote keys ----------------------------------------------------------------


def test_user_control_press_and_release(tv: TV, playback: Playback) -> None:
    ev = playback.events
    tv.send(Opcode.USER_CONTROL_PRESSED, Key.SELECT)
    ev.expect(EventKind.KEY, key=Key.SELECT, pressed=True)
    tv.send(Opcode.USER_CONTROL_RELEASED)
    ev.expect(EventKind.KEY, key=Key.SELECT, pressed=False)

    # A second key without a release in between releases the first.
    tv.send(Opcode.USER_CONTROL_PRESSED, Key.UP)
    ev.expect(EventKind.KEY, key=Key.UP, pressed=True)
    tv.send(Opcode.USER_CONTROL_PRESSED, Key.DOWN)
    ev.expect(EventKind.KEY, key=Key.UP, pressed=False)
    ev.expect(EventKind.KEY, key=Key.DOWN, pressed=True)
    tv.send(Opcode.USER_CONTROL_RELEASED)
    ev.expect(EventKind.KEY, key=Key.DOWN, pressed=False)


# -- active source ----------------------------------------------------------------


def test_set_stream_path_and_active_source(tv: TV, playback: Playback) -> None:
    ev = playback.events
    tv.send(Opcode.SET_STREAM_PATH, 0x10, 0x00, to=LogicalAddr.BROADCAST)
    ev.expect(EventKind.ACTIVE_SOURCE)
    tv.expect(from_me(Opcode.ACTIVE_SOURCE, PLAYBACK_PHYS.to_operands(), LogicalAddr.BROADCAST))
    assert playback.device.active

    # <Request Active Source> is answered while we are the active source.
    tv.send(Opcode.REQUEST_ACTIVE_SOURCE, to=LogicalAddr.BROADCAST)
    tv.expect(from_me(Opcode.ACTIVE_SOURCE, PLAYBACK_PHYS.to_operands(), LogicalAddr.BROADCAST))

    # Another device (here the TV's own input, 0.0.0.0) takes over.
    tv.send(Opcode.ACTIVE_SOURCE, 0x00, 0x00, to=LogicalAddr.BROADCAST)
    ev.expect(EventKind.INACTIVE_SOURCE)
    assert not playback.device.active


def test_routing_change_and_information(tv: TV, playback: Playback) -> None:
    ev = playback.events
    tv.send(Opcode.ROUTING_CHANGE, 0x00, 0x00, 0x10, 0x00, to=LogicalAddr.BROADCAST)
    ev.expect(EventKind.ACTIVE_SOURCE)
    tv.send(Opcode.ROUTING_CHANGE, 0x10, 0x00, 0x20, 0x00, to=LogicalAddr.BROADCAST)
    ev.expect(EventKind.INACTIVE_SOURCE)
    tv.send(Opcode.ROUTING_INFORMATION, 0x10, 0x00, to=LogicalAddr.BROADCAST)
    ev.expect(EventKind.ACTIVE_SOURCE)


# -- standby and One Touch Play ---------------------------------------------------


@pytest.mark.parametrize("to", [ME, LogicalAddr.BROADCAST], ids=["direct", "broadcast"])
def test_tv_standby(tv: TV, playback: Playback, to: int) -> None:
    tv.send(Opcode.STANDBY, to=to)
    playback.events.expect(EventKind.STANDBY)


def test_one_touch_play(tv: TV, playback: Playback) -> None:
    playback.device.one_touch_play()
    playback.events.expect(EventKind.ACTIVE_SOURCE)
    tv.expect(from_me(Opcode.IMAGE_VIEW_ON, b"", LogicalAddr.TV), what="Image View On")
    tv.expect(
        from_me(Opcode.ACTIVE_SOURCE, PLAYBACK_PHYS.to_operands(), LogicalAddr.BROADCAST),
        what="Active Source",
    )


def test_standby_tv(tv: TV, playback: Playback) -> None:
    playback.device.one_touch_play()
    playback.events.expect(EventKind.ACTIVE_SOURCE)
    tv.expect(from_me(Opcode.ACTIVE_SOURCE), what="Active Source")
    playback.device.standby_tv()
    tv.expect(from_me(Opcode.STANDBY, b"", LogicalAddr.TV), what="Standby")
    # Regression: the kernel hands our own transmit back through CEC_RECEIVE as
    # a status report; it must not look like the TV sending us to standby.
    playback.events.none_of(EventKind.STANDBY, EventKind.INACTIVE_SOURCE, within=0.5)
    assert playback.device.active


def test_wake_tv_on_connect(tv: TV) -> None:
    pb = start_playback(wake_tv=True)
    try:
        pb.events.expect(EventKind.CONNECTED, CLAIM_TIMEOUT)
        pb.events.expect(EventKind.ACTIVE_SOURCE)
        tv.expect(from_me(Opcode.IMAGE_VIEW_ON, b"", LogicalAddr.TV), what="Image View On")
        tv.expect(from_me(Opcode.ACTIVE_SOURCE, PLAYBACK_PHYS.to_operands()), what="Active Source")
    finally:
        stop_playback(pb)


# -- volume -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "key"),
    [("volume_up", Key.VOLUME_UP), ("volume_down", Key.VOLUME_DOWN), ("mute", Key.MUTE)],
)
def test_volume_keys_reach_the_tv(tv: TV, playback: Playback, method: str, key: Key) -> None:
    # No audio system on the bus: the auto target is the TV.
    assert not playback.device.audio_system_present
    getattr(playback.device, method)()
    tv.expect_user_control(key, initiator=ME, destination=LogicalAddr.TV)
    assert not playback.device.audio_system_present


@pytest.fixture
def audio_system() -> Iterator[TV]:
    """The HDMI input's adapter claimed as an audio system (logical address 5) instead of the TV."""
    ensure_plugged()
    t = TV(TV_PATH, audio_system=True)
    try:
        configure_playback(PLAYBACK_PATH, OSD_NAME, ME)
        t.drain(0.05)
        yield t
    finally:
        # Back to a plain TV, so the other tests have no audio system.
        t.close()
        TV(TV_PATH).close()


def test_volume_keys_go_to_the_audio_system(audio_system: TV) -> None:
    tv = audio_system
    pb = start_playback()
    try:
        pb.events.expect(EventKind.CONNECTED, CLAIM_TIMEOUT)
        # The device asks the audio system for its status when it connects;
        # answer from 5 as a soundbar would.
        tv.expect(
            from_me(Opcode.GIVE_SYSTEM_AUDIO_MODE_STATUS, b"", LogicalAddr.AUDIO_SYSTEM),
            what="Give System Audio Mode Status",
        )
        tv.transmit(Msg.new(LogicalAddr.AUDIO_SYSTEM, ME, Opcode.SYSTEM_AUDIO_MODE_STATUS, 0x01))
        deadline = time.monotonic() + TIMEOUT
        while not pb.device.audio_system_present:
            assert time.monotonic() < deadline, "audio system not detected"
            time.sleep(0.02)
        pb.device.volume_up()
        tv.expect_user_control(Key.VOLUME_UP, initiator=ME, destination=LogicalAddr.AUDIO_SYSTEM)
        pb.device.mute()
        tv.expect_user_control(Key.MUTE, initiator=ME, destination=LogicalAddr.AUDIO_SYSTEM)
    finally:
        stop_playback(pb)


# -- read_phys_addr ---------------------------------------------------------------


def unconfigure(path: str) -> None:
    """Drop the adapter's logical addresses, so a claim by read_phys_addr would show."""
    fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    try:
        ioctl(fd, abi.CEC_ADAP_S_LOG_ADDRS, abi.empty_log_addrs())
    finally:
        os.close(fd)


def log_addr_mask(path: str) -> int:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        la = abi.empty_log_addrs()
        ioctl(fd, abi.CEC_ADAP_G_LOG_ADDRS, la)
        mask: int = abi.CEC_LOG_ADDRS.unpack(la)[1]  # struct cec_log_addrs.log_addr_mask
        return mask
    finally:
        os.close(fd)


def test_read_phys_addr_without_claiming() -> None:
    ensure_plugged()
    unconfigure(PLAYBACK_PATH)
    assert log_addr_mask(PLAYBACK_PATH) == 0
    assert read_phys_addr(TV_PATH) == PhysAddr(0x0000)
    pa = read_phys_addr(PLAYBACK_PATH)
    assert pa == PLAYBACK_PHYS
    assert str(pa) == "1.0.0.0"
    assert log_addr_mask(PLAYBACK_PATH) == 0  # nothing claimed


# -- hotplug ----------------------------------------------------------------------


@needs_hotplug
def test_hotplug_disconnects_and_reconnects(tv: TV, playback: Playback) -> None:
    ev = playback.events
    try:
        set_hdmi_connected_to(VIDEO_PATH, DISCONNECT_VALUE, CONNECTED_TO_CONTROL)
        ev.expect(EventKind.DISCONNECTED)
        assert playback.adapter.state().logical == LogicalAddr.UNREGISTERED
    finally:
        ensure_plugged()
    ev.expect(EventKind.CONNECTED, CLAIM_TIMEOUT)
    assert playback.device.state == State(PLAYBACK_PHYS, ME)
    # And the bus works again.
    tv.send(Opcode.GIVE_DEVICE_POWER_STATUS)
    tv.expect(from_me(Opcode.REPORT_POWER_STATUS, bytes([PowerStatus.ON])))


@needs_hotplug
def test_read_phys_addr_unplugged_is_invalid() -> None:
    set_hdmi_connected_to(VIDEO_PATH, DISCONNECT_VALUE, CONNECTED_TO_CONTROL)
    try:
        assert read_phys_addr(PLAYBACK_PATH) == INVALID_PHYS_ADDR
    finally:
        ensure_plugged()
    # Plugging back in takes effect asynchronously: wait for the address.
    deadline = time.monotonic() + CLAIM_TIMEOUT
    while read_phys_addr(PLAYBACK_PATH) != PLAYBACK_PHYS:
        assert time.monotonic() < deadline, "playback node did not get its address back"
        time.sleep(0.02)


@needs_hotplug
def test_open_while_unplugged_connects_on_plug(tv: TV) -> None:
    set_hdmi_connected_to(VIDEO_PATH, DISCONNECT_VALUE, CONNECTED_TO_CONTROL)
    try:
        pb = start_playback()
        try:
            pb.events.none_of(EventKind.CONNECTED, within=0.3)
            assert pb.adapter.state().phys == 0xFFFF
            ensure_plugged()
            pb.events.expect(EventKind.CONNECTED, CLAIM_TIMEOUT)
            assert pb.device.state == State(PLAYBACK_PHYS, ME)
        finally:
            stop_playback(pb)
    finally:
        ensure_plugged()


# -- shutting down ----------------------------------------------------------------


def test_close_from_another_thread_stops_run(tv: TV) -> None:
    pb = start_playback()
    pb.events.expect(EventKind.CONNECTED, CLAIM_TIMEOUT)
    # No stop event this time: closing the adapter alone has to end run().
    errors: list[BaseException] = []

    def run() -> None:
        try:
            pb.device.run(poll_interval=10.0)
        except BaseException as exc:
            errors.append(exc)

    pb.stop.set()
    pb.thread.join(TIMEOUT)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    time.sleep(0.1)  # let it block in poll(); there is nothing to synchronise on
    t0 = time.monotonic()
    pb.adapter.close()
    thread.join(TIMEOUT)
    elapsed = time.monotonic() - t0
    assert not thread.is_alive(), "run() kept going after close()"
    assert len(errors) == 1
    assert isinstance(errors[0], CECError), errors
    assert elapsed < 2.0, f"run() took {elapsed:.2f}s to notice close()"


def test_close_after_stop_is_quiet(tv: TV, playback: Playback) -> None:
    playback.stop.set()
    playback.adapter.close()
    playback.thread.join(TIMEOUT)
    assert not playback.thread.is_alive()


# -- asyncio ----------------------------------------------------------------------


def test_async_events_end_to_end(tv: TV) -> None:
    async def main() -> list[Event]:
        got: list[Event] = []
        with Adapter(PLAYBACK_PATH, OSD_NAME) as ad:
            dev = Device(ad)
            async with contextlib.aclosing(dev.events()) as events:

                async def next_event() -> Event:
                    return await asyncio.wait_for(anext(events), CLAIM_TIMEOUT)

                ev = await next_event()
                assert ev.kind is EventKind.CONNECTED
                got.append(ev)
                tv.send(Opcode.USER_CONTROL_PRESSED, Key.PLAY)
                got.append(await next_event())
                tv.send(Opcode.USER_CONTROL_RELEASED)
                got.append(await next_event())
                tv.send(Opcode.STANDBY)
                got.append(await next_event())
            # aclosing() stopped the worker: the adapter is free again.
            assert dev.state == State(PLAYBACK_PHYS, ME)
        return got

    got = asyncio.run(asyncio.wait_for(main(), 30))
    assert got == [
        Event(EventKind.CONNECTED),
        Event(EventKind.KEY, Key.PLAY, pressed=True),
        Event(EventKind.KEY, Key.PLAY, pressed=False),
        Event(EventKind.STANDBY),
    ]
