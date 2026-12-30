"""Port of keys_test.go."""

from __future__ import annotations

import pytest

from cec_playback import Device, Event, EventKind, Key, Opcode

from .conftest import FakeTransport, Recorder, frame


@pytest.mark.parametrize(
    ("key", "want"),
    [
        (Key.SELECT, "Select"),
        (Key.ROOT_MENU, "RootMenu"),
        (Key.BACK, "Back"),
        (Key.NUMBER_7, "7"),
        (Key.MODE_3D, "3DMode"),
        (Key.SELECT_BROADCAST, "SelectBroadcastType"),
        (Key(0xEE), "Key(0xee)"),
    ],
)
def test_key_str(key: Key, want: str) -> None:
    assert str(key) == want
    assert f"{key}" == want
    assert f"{key:>12}" == want.rjust(12)


def test_every_key_has_a_spec_name() -> None:
    for key in Key:
        assert not str(key).startswith("Key("), key


def test_unknown_key_codes() -> None:
    k = Key(0xEE)
    assert k == 0xEE
    assert isinstance(k, Key)
    with pytest.raises(ValueError, match="not a valid"):
        Key(0x100)


def test_unknown_keys_still_arrive(device: tuple[Device, FakeTransport, Recorder]) -> None:
    d, _, rec = device
    d.handle(frame(0x04, Opcode.USER_CONTROL_PRESSED, 0xEE))
    d.handle(frame(0x04, Opcode.USER_CONTROL_RELEASED))
    got = rec.drain()
    assert got[1:] == [
        Event(EventKind.KEY, Key(0xEE), pressed=True),
        Event(EventKind.KEY, Key(0xEE), pressed=False),
    ]
    assert got[0].kind == EventKind.CONNECTED
