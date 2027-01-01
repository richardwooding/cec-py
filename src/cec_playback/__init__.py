"""A small HDMI-CEC playback device for Linux, in pure Python (no libcec).

It talks to the kernel's CEC framework through ``/dev/cecN`` with ioctls, so it
works with any adapter that has a kernel driver: the Raspberry Pi's HDMI ports,
many other single-board computers, and Pulse-Eight USB adapters (pulse8-cec).

A :class:`Device` claims a playback logical address and handles what a media
player needs: remote-control keys as press and release events, One Touch Play,
TV standby, active-source tracking, connect/disconnect, volume keys
(:meth:`Device.volume_up`, :meth:`Device.volume_down`, :meth:`Device.mute`,
sent to the audio system if one is on the bus, else the TV), and answering
the TV's OSD name, power status and menu status queries. It is not a full
libcec replacement: no recording or tuner support, no audio-system support
beyond the volume keys, and no bus scanning.

::

    import threading
    from cec_playback import Adapter, Device, EventKind

    def on_event(ev):
        if ev.kind is EventKind.KEY and ev.pressed:
            print("pressed", ev.key)

    with Adapter("/dev/cec0", "Living room") as ad:
        dev = Device(ad, wake_tv=True, on_event=on_event)  # the OSD name comes from the adapter
        dev.run(threading.Event())  # blocks; set the event from another thread to stop

:func:`read_phys_addr` reads a CEC device's physical address without claiming
anything, to find which HDMI port the TV is connected to.

On other platforms :class:`Adapter` and :func:`read_phys_addr` raise
:class:`UnsupportedPlatformError`; the message types and :class:`Device` (with
your own :class:`Transport`) still work, e.g. in tests.
"""

from ._adapter import Adapter, read_phys_addr
from ._device import Device, Event, EventHandler, EventKind, State, Transport, VolumeTarget
from ._keys import Key
from ._msg import (
    INVALID_PHYS_ADDR,
    AbortReason,
    CECError,
    LogicalAddr,
    MenuState,
    MessageError,
    Msg,
    Opcode,
    PhysAddr,
    PowerStatus,
    UnsupportedPlatformError,
)

__all__ = [
    "INVALID_PHYS_ADDR",
    "AbortReason",
    "Adapter",
    "CECError",
    "Device",
    "Event",
    "EventHandler",
    "EventKind",
    "Key",
    "LogicalAddr",
    "MenuState",
    "MessageError",
    "Msg",
    "Opcode",
    "PhysAddr",
    "PowerStatus",
    "State",
    "Transport",
    "UnsupportedPlatformError",
    "VolumeTarget",
    "read_phys_addr",
]

__version__ = "0.1.3"
