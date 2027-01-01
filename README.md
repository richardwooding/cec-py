# cec_playback

[![CI](https://github.com/richardwooding/cec-py/actions/workflows/ci.yml/badge.svg)](https://github.com/richardwooding/cec-py/actions/workflows/ci.yml)
[![vivid](https://github.com/richardwooding/cec-py/actions/workflows/vivid.yml/badge.svg)](https://github.com/richardwooding/cec-py/actions/workflows/vivid.yml)
[![PyPI](https://img.shields.io/pypi/v/cec-playback.svg)](https://pypi.org/project/cec-playback/)
[![Python versions](https://img.shields.io/pypi/pyversions/cec-playback.svg)](https://pypi.org/project/cec-playback/)

A small HDMI-CEC playback device for Linux, in pure Python: no libcec, no
compiled extensions and no runtime dependencies. It drives the kernel's CEC
framework (`/dev/cecN`) with ioctls, so it works with any adapter that has a
kernel driver: the Raspberry Pi's HDMI ports, other single-board computers,
and Pulse-Eight USB adapters (`pulse8-cec`).

A Python port of the Go library
[github.com/richardwooding/cec](https://github.com/richardwooding/cec), with
the same scope and behaviour.

```sh
pip install cec-playback
```

## What it does

A `Device` claims a playback logical address and handles what a media
player needs:

- **Remote keys:** the TV forwards its remote's buttons; you get a press and
  a release event for each, as a `Key` (`Key.SELECT`, `Key.UP`,
  `Key.ROOT_MENU`, `Key.BACK`, `Key.PLAY`…). Codes the enum does not name
  still arrive, as `Key(0xee)`. Samsung TVs send some buttons, Return among
  them, as vendor remote buttons; those arrive as keys too, as do a few
  other brands' quirks (see [TV brands](#tv-brands)).
- **One Touch Play:** wake the TV and switch it to your input, on demand
  (`one_touch_play()`) or automatically when the TV is connected
  (`wake_tv=True`).
- **Standby:** put the TV to sleep (`standby_tv()`), and get
  `EventKind.STANDBY` when the TV goes to standby.
- **Active source:** `EventKind.ACTIVE_SOURCE` / `EventKind.INACTIVE_SOURCE`
  when the TV switches to or away from your input; `device.active` reports
  the current state.
- **Volume:** `volume_up()`, `volume_down()` and `mute()` send the volume
  keys to the audio system if there is one, otherwise to the TV (see
  [Volume](#volume)).
- **Connection:** `EventKind.CONNECTED` / `EventKind.DISCONNECTED` as the
  HDMI link comes and goes (the TV is turned off and on, the cable is
  replugged).
- Answers the TV's queries: OSD name (the name the TV shows for your
  device), power status and menu status, and feature-aborts the rest.

It isn't a full libcec replacement: no recording devices, tuners or bus
scanning, and no audio-system support beyond sending the volume keys (no
System Audio Mode control, no volume level, no ARC).

## Example

`Device.run()` blocks, so run it on a thread of its own. Events go to the
`on_event` callback, on that thread:

```python
import queue
import threading

from cec_playback import Adapter, Device, EventKind

events = queue.Queue()
stop = threading.Event()

with Adapter("/dev/cec0", "Living room") as ad:
    dev = Device(ad, wake_tv=True, on_event=events.put)
    threading.Thread(target=dev.run, args=(stop,), daemon=True).start()

    while True:
        ev = events.get()
        if ev.kind is EventKind.KEY and ev.pressed:
            print("pressed", ev.key)
        elif ev.kind is EventKind.STANDBY:
            print("the TV went to standby")
```

The name passed to `Adapter` (at most 14 bytes, default `Linux`) is the name
the TV shows: the kernel answers the TV's `<Give OSD Name>` with it, and the
`Device` takes it from the adapter's `osd_name`, so you give it once.
`Device(osd_name=...)` is for your own `Transport`s; if you set it to
something else with an `Adapter`, the adapter's name still wins and a
warning is logged.

With asyncio, `Device.events()` runs the device on a worker thread and
yields its events; leaving the loop stops the worker:

```python
async def main() -> None:
    with Adapter("/dev/cec0", "Living room") as ad:
        dev = Device(ad)
        async for ev in dev.events():
            if ev.kind is EventKind.KEY and ev.pressed:
                print("pressed", ev.key)
```

(Use `contextlib.aclosing(dev.events())` if you `break` out of the loop and
want the worker stopped immediately rather than when the generator is
garbage-collected.)

### Which HDMI port?

A board can have more than one HDMI port, each with its own CEC device (a
Raspberry Pi 4 has `/dev/cec0` and `/dev/cec1`). `read_phys_addr(path)`
reads a device's physical address without claiming anything or sending on
the bus; it is `INVALID_PHYS_ADDR` (f.f.f.f) when no TV is connected to that
port:

```python
import glob
from cec_playback import INVALID_PHYS_ADDR, read_phys_addr

for path in sorted(glob.glob("/dev/cec*")):
    try:
        pa = read_phys_addr(path)
    except OSError:
        continue
    if pa != INVALID_PHYS_ADDR:
        print("the TV is on", path, "at", pa)
```

It raises `OSError` if the device can't be opened, `CECError` if the kernel
refuses the request, and `UnsupportedPlatformError` off Linux.

[`examples/remote.py`](examples/remote.py) prints the keys you press:

```sh
scp -r . pi.local:cec-py && ssh pi.local 'cd cec-py && uv run examples/remote.py --wake'
```

## Volume

`volume_up()`, `volume_down()` and `mute()` each send a remote-control key
press and release (`<User Control Pressed>` then `<User Control Released>`),
the same frames a remote sends. `mute()` sends the Mute key, which toggles.

Where they go is set by `Device(volume_target=...)`:

- `"auto"` (the default): to the audio system (logical address 5) if the
  device has seen one on the bus, otherwise to the TV (0). The CEC spec has
  volume keys go to the audio system when there is one; a TV with a soundbar
  on ARC usually passes them on itself. The device counts an audio system as
  present once it receives any message from address 5. It asks for one when
  it connects (`<Give System Audio Mode Status>` to address 5), and forgets
  it when the HDMI link goes down. `device.audio_system_present` says
  whether one has been seen.
- `"tv"`: always to the TV.
- `"audio_system"`: always to the audio system.

(`VolumeTarget.AUTO`, `VolumeTarget.TV` and `VolumeTarget.AUDIO_SYSTEM` are
the same values as an enum.) Like `standby_tv()`, the methods don't raise if
the transmit fails; the failure is logged at DEBUG.

This follows the CEC spec but hasn't been tried against a real TV or
soundbar yet, and TVs and soundbars differ in what they accept: some ignore
volume keys from a playback device, or only act on them in some modes. If
`"auto"` picks the wrong device for your setup, set the target explicitly.

## TV brands

Some TVs send remote keys, or expect a handshake, in their own
vendor-specific way. The `Device` asks the TV for its vendor ID each time
it connects (`device.tv_vendor_id` reports it, as `VENDOR_LG`,
`VENDOR_SAMSUNG` and so on, or `None` until the TV has said) and handles
these, following [libcec](https://github.com/Pulse-Eight/libcec)'s vendor
handlers, as the Go library does:

| TV | What the `Device` does | Automatic? |
| --- | --- | --- |
| Samsung (Anynet+) | Reads `<Vendor Remote Button Down/Up>` as key presses and releases: Return arrives as `Key.BACK`. | Yes |
| Toshiba | Reads the Top Menu and DVD Menu buttons, which arrive as vendor commands, as `Key.TOP_MENU` and `Key.DVD_MENU` (aliases of `Key.MEDIA_TOP_MENU` and `Key.MEDIA_CONTEXT_MENU`). | Yes |
| Philips | The TV repeats a held key's press without a release, and some keys (Info) keep repeating after one press. For navigation, number, colour and Exit keys a repeat becomes a release and a new press; repeats of other keys are dropped. | Yes, when the TV reports Philips |
| LG (SimpLink) | Answers the SimpLink handshake: init, connect and power-status requests. When the TV asks to power the device on, it becomes the active source. | When the TV reports LG; the TV may only start SimpLink with `match_tv_vendor` |
| Panasonic | Answers the TV's request, and its power-up broadcast, with the capabilities that enable more buttons on its remote. | When the TV reports Panasonic; may need `match_tv_vendor` |

`Device(match_tv_vendor=True)` (off by default) makes the device claim the
TV's vendor ID for an LG, Panasonic, Toshiba or Philips TV, as libcec does:
some of these only start their handshakes with a device of their own brand.
The adapter drops and re-claims its logical address to do so
(`Adapter.set_vendor_id`), which the `Device` doesn't report as a
disconnect; vivid can hand out the next playback address (8 instead of 4)
on that claim. A custom `Transport` needs a `set_vendor_id(vendor_id)`
method for the option to work; without one the device logs a warning.

Other TVs are unaffected: without the TV reporting that vendor, these
vendor commands are ignored as before.

Only Samsung has been tried with a real TV, and that was with the Go
library. The others follow libcec's handlers, and this Python port has been
tested only against vivid, so reports are welcome. Compared with libcec
this is simpler: an LG power-on claims the active source at once instead of
after 3 s, the device always reports its power as on (libcec sometimes says
standby or "turning on" to an LG), and libcec's timers and power-state
tracking for these brands are left out.

## API

| Name | What it is |
| --- | --- |
| `Adapter(path="/dev/cec0", osd_name="Linux")` | The Linux transport. `osd_name` is the name the TV shows (an empty name claims `Linux`); `Adapter.osd_name` is the name claimed, after truncation. Context manager; `close()` (safe from another thread: it wakes a blocked `receive()`), `fileno()`. Keeps the logical address an identical earlier configuration claimed. Raises `UnsupportedPlatformError` off Linux. |
| `Adapter.set_vendor_id(vendor_id)` | Re-claim the logical address with that vendor ID (for `match_tv_vendor`); does nothing if it is unchanged, retries EBUSY for up to 1 s. Raises `CECError`, or `UnsupportedPlatformError` off Linux. |
| `read_phys_addr(path)` | A CEC device's `PhysAddr`, read without claiming or sending anything; `INVALID_PHYS_ADDR` when no TV is connected to that port (see [Which HDMI port?](#which-hdmi-port)). Raises `UnsupportedPlatformError` off Linux. |
| `Device(transport, *, osd_name=None, wake_tv, on_event, logger, volume_target="auto", match_tv_vendor=False)` | The playback-device state machine. Takes its OSD name from the transport's `osd_name` attribute if it has one, else `osd_name`, else `Linux`. `volume_target` is a `VolumeTarget` or its value: `"auto"`, `"tv"` or `"audio_system"`. `match_tv_vendor`: see [TV brands](#tv-brands). |
| `Device.run(stop=None, *, poll_interval=0.25)` | Blocking loop until the `threading.Event` is set. |
| `Device.events()` | Async iterator of events (runs `run()` on a worker thread). |
| `Device.one_touch_play()`, `Device.standby_tv()` | Wake and switch the TV to this input; put the TV to standby. |
| `Device.volume_up()`, `Device.volume_down()`, `Device.mute()` | Press and release a volume key, sent to the volume target (see [Volume](#volume)). |
| `Device.active`, `Device.state`, `Device.osd_name` | Active-source flag, last address state, effective OSD name. |
| `Device.audio_system_present`, `Device.volume_target` | Whether an audio system has been seen on the bus since connecting; the `volume_target` option. |
| `Device.tv_vendor_id`, `Device.match_tv_vendor` | The TV's vendor ID (`int`) once it has reported it, else `None`; the `match_tv_vendor` option. |
| `VENDOR_SAMSUNG`, `VENDOR_TOSHIBA`, `VENDOR_PHILIPS`, `VENDOR_LG`, `VENDOR_PANASONIC` | The vendor IDs (IEEE OUIs) `tv_vendor_id` is compared with. |
| `Device.handle(msg_or_state)` | Feed one received `Msg` or `State` (what `run()` does; useful in tests). |
| `Event(kind, key=None, pressed=False)` | Frozen dataclass; `EventKind` is a `str` enum (`"key"`, `"standby"`…). |
| `Transport` | `typing.Protocol`: `receive(timeout) -> Msg \| State \| None`, `transmit(msg)`, `state()`, `close()`. Optionally an `osd_name: str` attribute: the name the adapter answers `<Give OSD Name>` with, and a `set_vendor_id(vendor_id)` method for `match_tv_vendor`. |
| `Msg`, `Opcode`, `LogicalAddr`, `PhysAddr`, `Key` | Frames and the enums used in them. |

Logging goes to the `cec_playback` logger (adapter state at INFO, dropped
events at WARNING, transmit failures at DEBUG), or to the `logger` you pass.

## Requirements

- Python 3.10 or later.
- Linux with the CEC framework (`CONFIG_CEC_CORE`, present in Raspberry Pi
  OS and most distribution kernels) and a CEC device node, usually
  `/dev/cec0`. On a Raspberry Pi 4 or 5 that's the HDMI port nearest the
  power socket.
- Read/write access to the device: on Raspberry Pi OS, membership of the
  `video` group.
- Nothing else may hold the adapter in exclusive mode: stop `cec-client`,
  Kodi or other CEC software first.
- An architecture with the generic Linux ioctl encoding: x86, x86-64, 32-bit
  ARM and arm64 (every Raspberry Pi). MIPS, PowerPC, SPARC and Alpha encode
  ioctl numbers differently and are not supported.

On other platforms `Adapter` raises `UnsupportedPlatformError`. The package
still imports, and the message types and `Device` still work, so you can test
your code with your own `Transport`.

## Development

```sh
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy --platform linux && uv run mypy --platform darwin
```

## Testing against vivid

The kernel's `vivid` test driver emulates HDMI inputs and outputs with
working CEC adapters, wired together like a TV and a player on one HDMI
cable. `tests/test_vivid.py` uses that: a small TV emulator
(`tests/vivid_tv.py`, raw ioctls) claims the TV address on vivid's HDMI
input, and the library runs the playback device on the output, exactly as
it would on a Raspberry Pi. The tests cover the claim and addresses, the
TV's queries (OSD name, power status, menu status, physical address),
remote keys, Set Stream Path / Routing Change / Active Source, standby in
both directions, One Touch Play, Feature Abort, the TV-brand quirks (with
the TV claiming a vendor ID, and `match_tv_vendor` re-claiming the playback
address), hotplug, `close()` from another thread, and the asyncio
`events()` path.

They are marked `vivid` and skipped unless these are set:

| Variable | What it is |
| --- | --- |
| `CEC_TEST_TV` | The CEC node of vivid's HDMI input (the TV), e.g. `/dev/cec0`. |
| `CEC_TEST_PLAYBACK` | The CEC node of vivid's HDMI output (the device under test), e.g. `/dev/cec1`. |
| `CEC_TEST_VIDEO` | Optional, for the hotplug tests: the HDMI input's capture node, e.g. `/dev/video0`. |
| `CEC_TEST_CONNECT` | With `CEC_TEST_VIDEO`: the value of its "Is Connected To" menu control that connects the input to the output (`1` is "None"). |
| `CEC_TEST_CONTROL` | Optional: that control's id, if not `0x00f0f071` (vivid's first HDMI input). |

On a Linux host (vivid comes with `linux-modules-extra` on Ubuntu; you
also need `v4l-utils`):

```sh
eval "$(sudo CHMOD=1 scripts/vivid-setup.sh)"   # load vivid, connect the pair, print the variables
uv run pytest -m vivid -v
```

From macOS, or to keep the tests in a container, load vivid in the
container host (for example the podman machine VM) and run
`scripts/test-vivid.sh`, which runs the tests in podman (or docker, with
`CONTAINER_ENGINE=docker`) with the device nodes passed through:

```sh
CEC_TEST_TV=/dev/cec0 CEC_TEST_PLAYBACK=/dev/cec1 \
CEC_TEST_VIDEO=/dev/video0 CEC_TEST_CONNECT=2 scripts/test-vivid.sh -v
```

The hotplug tests unplug and replug the pair and leave it connected. CI
runs the same tests on `ubuntu-latest` (the `vivid` job).

## Status

v0.x: the API may still change. The protocol logic is ported from, and
tested like, the Go library (Samsung TV message captures in the unit tests);
the ioctl structs and numbers are checked against `<linux/cec.h>` in the unit
tests, and the whole stack runs against the kernel CEC framework through
vivid's virtual adapters (above). This Python port has **not yet been run
against real CEC hardware**. Reports from TVs and adapters are welcome.

## Licence

MIT
