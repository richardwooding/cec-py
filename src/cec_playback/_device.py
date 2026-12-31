"""The playback-device side of the CEC protocol, independent of the OS."""

from __future__ import annotations

import asyncio
import enum
import logging
import threading
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from typing import Protocol

from ._abi import DEFAULT_OSD_NAME, truncate_osd_name
from ._keys import Key
from ._msg import (
    INVALID_PHYS_ADDR,
    AbortReason,
    LogicalAddr,
    MenuState,
    Msg,
    Opcode,
    PhysAddr,
    PowerStatus,
)

_log = logging.getLogger("cec_playback")


@dataclass(frozen=True)
class State:
    """The adapter's address state."""

    phys: PhysAddr = INVALID_PHYS_ADDR
    logical: int = LogicalAddr.UNREGISTERED  # UNREGISTERED while not claimed

    def __post_init__(self) -> None:
        # Accept plain ints, e.g. State(0x1000, 4).
        if not isinstance(self.phys, PhysAddr):
            object.__setattr__(self, "phys", PhysAddr(self.phys))
        if not isinstance(self.logical, LogicalAddr):
            object.__setattr__(self, "logical", LogicalAddr(self.logical))


class Transport(Protocol):
    """A configured CEC adapter. :class:`~cec_playback.Adapter` is the Linux one.

    A transport whose adapter answers <Give OSD Name> itself, as the kernel
    does for an :class:`~cec_playback.Adapter`, should also have an
    ``osd_name`` attribute (a ``str``) with the name it answers with.
    :class:`Device` then uses that name, so it is given in one place. It is
    optional, and not part of this Protocol, so existing transports still
    type-check.
    """

    def receive(self, timeout: float | None) -> Msg | State | None:
        """Wait up to ``timeout`` seconds (forever if None) for a message or a state change.

        Returns the message, the new :class:`State`, or None if the timeout passed.
        """
        ...

    def transmit(self, msg: Msg) -> None:
        """Send a message."""
        ...

    def state(self) -> State:
        """The current addresses."""
        ...

    def close(self) -> None: ...


class EventKind(str, enum.Enum):
    """What a :class:`Event` reports."""

    KEY = "key"
    """A remote key went down or up: ``key`` and ``pressed`` are set."""
    ACTIVE_SOURCE = "active-source"
    """This device became the active source."""
    INACTIVE_SOURCE = "inactive-source"
    """Another device became the active source."""
    STANDBY = "standby"
    """The TV (or a broadcast) asked devices to go to standby."""
    CONNECTED = "connected"
    """A sink with a valid physical address is present and a logical address is claimed."""
    DISCONNECTED = "disconnected"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class Event:
    """Produced by a :class:`Device`.

    For ``EventKind.KEY``, ``key`` is the button and ``pressed`` is True when it
    goes down and False when it comes up; every press is followed by a release.
    For other kinds ``key`` is None.
    """

    kind: EventKind
    key: Key | None = None
    pressed: bool = False


EventHandler = Callable[[Event], None]


class VolumeTarget(str, enum.Enum):
    """Where :meth:`Device.volume_up`, :meth:`Device.volume_down` and :meth:`Device.mute` send their keys."""

    AUTO = "auto"
    """The audio system (logical address 5) once one has been seen on the bus, otherwise the TV."""
    TV = "tv"
    """Always the TV (logical address 0)."""
    AUDIO_SYSTEM = "audio_system"
    """Always the audio system (logical address 5)."""

    def __str__(self) -> str:
        return self.value


class Device:
    """Runs the playback-device side of the CEC protocol over a :class:`Transport`.

    Events go to ``on_event`` (and to any :meth:`events` iterators). Handlers are
    called on the thread that produced the event: the :meth:`run` thread for
    received messages, or the caller's thread for :meth:`one_touch_play`. They
    should return quickly; an exception from a handler is logged and the event
    is dropped for that handler, like the Go library's full channel.

    ``osd_name`` is the name the TV shows for the device: at most 14 bytes
    (UTF-8), longer names are cut. Leave it out with an
    :class:`~cec_playback.Adapter`: the kernel answers the TV with the name
    the adapter claimed, and the device takes that name from the transport's
    ``osd_name`` attribute. If both are set and differ, the transport's name
    wins, since it is the one the TV sees, and a warning is logged. With a
    transport that has no name of its own, the device answers
    <Give OSD Name> with ``osd_name``. Default ``"Linux"``. ``wake_tv`` powers the TV on and switches it
    to this input whenever a sink is connected (One Touch Play).

    ``volume_target`` picks where the volume keys go (a :class:`VolumeTarget`
    or its string value): ``"auto"`` (the default) sends them to the audio
    system once one has been seen on the bus, and to the TV until then;
    ``"tv"`` and ``"audio_system"`` always send them there.
    """

    def __init__(
        self,
        transport: Transport,
        *,
        osd_name: str | None = None,
        wake_tv: bool = False,
        on_event: EventHandler | None = None,
        logger: logging.Logger | None = None,
        volume_target: VolumeTarget | str = VolumeTarget.AUTO,
    ) -> None:
        self._t = transport
        self._wake_tv = wake_tv
        self._volume_target = VolumeTarget(volume_target)
        self._log = logger or _log
        self._osd_name = _resolve_osd_name(transport, osd_name, self._log)
        self._handlers: list[EventHandler] = [on_event] if on_event is not None else []

        self._lock = threading.Lock()
        self._state = State()
        self._active = False
        self._last_key: Key | None = None
        self._key_held = False
        self._connected = False
        self._audio_system = False

    # -- public API -------------------------------------------------------

    @property
    def osd_name(self) -> str:
        """The name the TV shows for this device, after truncation."""
        return self._osd_name.decode(errors="ignore")

    @property
    def active(self) -> bool:
        """Whether this device is the active source."""
        with self._lock:
            return self._active

    @property
    def state(self) -> State:
        """The last address state seen."""
        with self._lock:
            return self._state

    @property
    def volume_target(self) -> VolumeTarget:
        """Where the volume keys go: the ``volume_target`` option."""
        return self._volume_target

    @property
    def audio_system_present(self) -> bool:
        """Whether an audio system (logical address 5) has been seen since the device connected.

        Set by any message received from logical address 5, including the
        reply to the <Give System Audio Mode Status> the device sends it on
        connecting; cleared when the device disconnects.
        """
        with self._lock:
            return self._audio_system

    def run(self, stop: threading.Event | None = None, *, poll_interval: float = 0.25) -> None:
        """Process messages until ``stop`` is set (forever if None).

        Blocking: call it from a thread of its own. ``stop`` is checked at least
        every ``poll_interval`` seconds. If the transport raises after ``stop``
        has been set the error is swallowed; otherwise it propagates.
        """
        self.handle(self._t.state())
        while stop is None or not stop.is_set():
            try:
                item = self._t.receive(poll_interval)
            except Exception:
                if stop is not None and stop.is_set():
                    return
                raise
            if item is not None:
                self.handle(item)

    async def events(self, *, maxsize: int = 0) -> AsyncGenerator[Event, None]:
        """Run the device in a worker thread and yield its events.

        ``async for event in device.events(): ...`` — leaving the loop (break,
        exception or cancellation) stops the worker. An error from the
        transport is re-raised here. Use either this or :meth:`run`, not both.
        """
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Event | BaseException] = asyncio.Queue(maxsize)
        stop = threading.Event()

        def deliver(item: Event | BaseException) -> None:
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                self._log.warning("cec: event dropped: %s", item)

        def forward(ev: Event) -> None:
            loop.call_soon_threadsafe(deliver, ev)

        def worker() -> None:
            try:
                self.run(stop)
            except BaseException as exc:  # handed to the consumer
                if not loop.is_closed():
                    loop.call_soon_threadsafe(deliver, exc)

        with self._lock:
            self._handlers.append(forward)
        thread = threading.Thread(target=worker, name="cec-playback", daemon=True)
        thread.start()
        try:
            while True:
                item = await queue.get()
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            stop.set()
            with self._lock:
                self._handlers.remove(forward)
            await asyncio.to_thread(thread.join)

    def one_touch_play(self) -> None:
        """Wake the TV and make this device the active source (the TV switches to its input)."""
        with self._lock:
            s = self._state
            self._active = True
        self._send(Msg.new(s.logical, LogicalAddr.TV, Opcode.IMAGE_VIEW_ON))
        self._send(Msg(s.logical, LogicalAddr.BROADCAST, Opcode.ACTIVE_SOURCE, s.phys.to_operands()))
        self._emit(Event(EventKind.ACTIVE_SOURCE))

    def standby_tv(self) -> None:
        """Ask the TV to go to standby."""
        with self._lock:
            s = self._state
        self._send(Msg.new(s.logical, LogicalAddr.TV, Opcode.STANDBY))

    def volume_up(self) -> None:
        """Press and release Volume Up, sent to the volume target (see ``volume_target``)."""
        self._volume_key(Key.VOLUME_UP)

    def volume_down(self) -> None:
        """Press and release Volume Down, sent to the volume target (see ``volume_target``)."""
        self._volume_key(Key.VOLUME_DOWN)

    def mute(self) -> None:
        """Press and release Mute (a toggle, as on a remote), sent to the volume target."""
        self._volume_key(Key.MUTE)

    def handle(self, item: Msg | State) -> None:
        """Process one received message or adapter state change.

        :meth:`run` calls this; it is public so tests (and custom loops) can
        feed the device directly.
        """
        if isinstance(item, State):
            self._on_state(item)
        else:
            self._on_msg(item)

    # -- internals --------------------------------------------------------

    def _emit(self, ev: Event) -> None:
        with self._lock:
            handlers = list(self._handlers)
        for h in handlers:
            try:
                h(ev)
            except Exception:
                self._log.warning("cec: event dropped: %s", ev.kind, exc_info=True)

    def _send(self, msg: Msg) -> None:
        try:
            self._t.transmit(msg)
        except Exception as exc:
            self._log.debug("cec: transmit failed: %s: %s", msg, exc)

    def _volume_key(self, key: Key) -> None:
        with self._lock:
            s = self._state
            audio = self._audio_system
        target = self._volume_target
        if target is VolumeTarget.AUDIO_SYSTEM or (target is VolumeTarget.AUTO and audio):
            dest = LogicalAddr.AUDIO_SYSTEM
        else:
            dest = LogicalAddr.TV
        self._send(Msg.new(s.logical, dest, Opcode.USER_CONTROL_PRESSED, key))
        self._send(Msg.new(s.logical, dest, Opcode.USER_CONTROL_RELEASED))

    def _set_active(self, active: bool) -> None:
        with self._lock:
            changed = self._active != active
            self._active = active
        if changed:
            self._emit(Event(EventKind.ACTIVE_SOURCE if active else EventKind.INACTIVE_SOURCE))

    def _on_state(self, s: State) -> None:
        with self._lock:
            self._state = s
            was_connected = self._connected
            self._connected = s.phys != INVALID_PHYS_ADDR and s.logical != LogicalAddr.UNREGISTERED
            now_connected = self._connected
            if s.phys == INVALID_PHYS_ADDR:
                self._audio_system = False  # unplugged: whatever was on the bus may be gone
        self._log.info("cec: adapter state phys=%s logical=%d", s.phys, s.logical)
        if now_connected and not was_connected:
            # Ask the audio system, if there is one, to say so: its reply (or
            # anything else it sends) marks it present. Transmit results are
            # asynchronous and filtered out, so the ack is not used.
            self._send(Msg.new(s.logical, LogicalAddr.AUDIO_SYSTEM, Opcode.GIVE_SYSTEM_AUDIO_MODE_STATUS))
            self._emit(Event(EventKind.CONNECTED))
            if self._wake_tv:
                self.one_touch_play()
        elif was_connected and not now_connected:
            self._emit(Event(EventKind.DISCONNECTED))

    def _on_msg(self, m: Msg) -> None:
        if m.initiator == LogicalAddr.AUDIO_SYSTEM:
            with self._lock:
                self._audio_system = True
        if m.opcode is None:
            return
        with self._lock:
            s = self._state
        me = s.logical
        op = m.opcode

        if op == Opcode.USER_CONTROL_PRESSED:
            if not m.operands:
                return
            key = Key(m.operands[0])
            with self._lock:
                prev, prev_held = self._last_key, self._key_held
                self._last_key, self._key_held = key, True
            if prev_held and prev is not None and prev != key:
                # A different key without a release in between: release the old one.
                self._emit(Event(EventKind.KEY, prev, pressed=False))
            self._emit(Event(EventKind.KEY, key, pressed=True))

        elif op == Opcode.USER_CONTROL_RELEASED:
            with self._lock:
                last, held = self._last_key, self._key_held
                self._key_held = False
            if held and last is not None:
                self._emit(Event(EventKind.KEY, last, pressed=False))

        elif op == Opcode.GIVE_OSD_NAME:
            self._send(Msg(me, m.initiator, Opcode.SET_OSD_NAME, self._osd_name))

        elif op == Opcode.GIVE_DEVICE_POWER_STATUS:
            self._send(Msg.new(me, m.initiator, Opcode.REPORT_POWER_STATUS, PowerStatus.ON))

        elif op == Opcode.MENU_REQUEST:
            # Many TVs only forward remote keys while the menu is "activated".
            self._send(Msg.new(me, m.initiator, Opcode.MENU_STATUS, MenuState.ACTIVATED))

        elif op == Opcode.REQUEST_ACTIVE_SOURCE:
            if self.active:
                self._send(Msg(me, LogicalAddr.BROADCAST, Opcode.ACTIVE_SOURCE, s.phys.to_operands()))

        elif op == Opcode.SET_STREAM_PATH:
            if PhysAddr.from_operands(m.operands) == s.phys:
                self._set_active(True)
                self._send(Msg(me, LogicalAddr.BROADCAST, Opcode.ACTIVE_SOURCE, s.phys.to_operands()))

        elif op == Opcode.ROUTING_CHANGE:
            # Operands: original address, new address.
            if len(m.operands) >= 4:
                self._set_active(PhysAddr.from_operands(m.operands[2:]) == s.phys)

        elif op == Opcode.ROUTING_INFORMATION:
            p = PhysAddr.from_operands(m.operands)
            if p is not None:
                self._set_active(p == s.phys)

        elif op == Opcode.ACTIVE_SOURCE:
            p = PhysAddr.from_operands(m.operands)
            if p is not None and p != s.phys:
                self._set_active(False)

        elif op == Opcode.STANDBY:
            self._set_active(False)
            self._emit(Event(EventKind.STANDBY))

        elif op in _IGNORED:
            pass  # Informational, or answered by the kernel CEC core.

        elif not m.broadcast and m.destination == me:
            self._send(Msg.new(me, m.initiator, Opcode.FEATURE_ABORT, op, AbortReason.UNRECOGNIZED))


def _resolve_osd_name(transport: object, opt: str | None, log: logging.Logger) -> bytes:
    """The transport's OSD name if it has one (that is what the TV sees), else ``opt``, else the default."""
    want = truncate_osd_name(opt or "")
    own_attr = getattr(transport, "osd_name", None)
    own = truncate_osd_name(own_attr) if isinstance(own_attr, str) else b""
    if own and want and own != want:
        log.warning(
            "cec: Device osd_name %r differs from the adapter's OSD name %r; the TV sees the adapter's",
            want.decode(),
            own.decode(),
        )
    return own or want or DEFAULT_OSD_NAME.encode()


_IGNORED = frozenset(
    {
        Opcode.FEATURE_ABORT,
        Opcode.ABORT,
        Opcode.REPORT_POWER_STATUS,
        Opcode.REPORT_PHYSICAL_ADDR,
        Opcode.DEVICE_VENDOR_ID,
        Opcode.CEC_VERSION,
        Opcode.SET_OSD_NAME,
        Opcode.MENU_STATUS,
        Opcode.INACTIVE_SOURCE,
        Opcode.IMAGE_VIEW_ON,
        Opcode.TEXT_VIEW_ON,
        Opcode.REPORT_FEATURES,
        Opcode.VENDOR_COMMAND,
        Opcode.VENDOR_COMMAND_WITH_ID,
        Opcode.VENDOR_REMOTE_BUTTON_DOWN,
        Opcode.VENDOR_REMOTE_BUTTON_UP,
        Opcode.GIVE_PHYSICAL_ADDR,
        Opcode.GIVE_DEVICE_VENDOR_ID,
        Opcode.GET_CEC_VERSION,
        Opcode.GIVE_FEATURES,
        Opcode.SYSTEM_AUDIO_MODE_STATUS,  # the reply to our <Give System Audio Mode Status>
    }
)
