from __future__ import annotations

import queue
import threading
from collections.abc import Iterable

import pytest

from cec_playback import Device, Event, LogicalAddr, Msg, PhysAddr, State


class FakeTransport:
    """A Transport that records what is sent and replays a scripted receive queue."""

    def __init__(self, state: State, incoming: Iterable[Msg | State | BaseException] = ()) -> None:
        self._state = state
        self._lock = threading.Lock()
        self.sent: list[Msg] = []
        self.incoming: queue.Queue[Msg | State | BaseException] = queue.Queue()
        for item in incoming:
            self.incoming.put(item)
        self.closed = False

    def receive(self, timeout: float | None) -> Msg | State | None:
        try:
            item = self.incoming.get(timeout=timeout)
        except queue.Empty:
            return None
        if isinstance(item, BaseException):
            raise item
        return item

    def transmit(self, msg: Msg) -> None:
        with self._lock:
            self.sent.append(msg)

    def state(self) -> State:
        return self._state

    def close(self) -> None:
        self.closed = True

    def take(self) -> list[Msg]:
        with self._lock:
            sent, self.sent = self.sent, []
        return sent


class Recorder:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def __call__(self, ev: Event) -> None:
        self.events.append(ev)

    def drain(self) -> list[Event]:
        out, self.events = self.events, []
        return out


CONNECTED = State(PhysAddr(0x1000), LogicalAddr.PLAYBACK_1)


def frame(*b: int) -> Msg:
    """Frames as captured from a Samsung TV (initiator 0, us at 4)."""
    return Msg.decode(bytes(b))


def make_device(**kwargs: object) -> tuple[Device, FakeTransport, Recorder]:
    ft = FakeTransport(CONNECTED)
    rec = Recorder()
    dev = Device(ft, on_event=rec, **kwargs)  # type: ignore[arg-type]
    dev.handle(ft.state())
    return dev, ft, rec


@pytest.fixture
def device() -> tuple[Device, FakeTransport, Recorder]:
    return make_device()
