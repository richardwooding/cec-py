"""Print the keys pressed on the TV's remote control.

    uv run examples/remote.py --wake

The user running it needs read/write access to the CEC device (on Raspberry Pi
OS, membership of the "video" group).
"""

from __future__ import annotations

import argparse
import logging
import queue
import sys
import threading

from cec_playback import Adapter, CECError, Device, Event, EventKind


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dev", default="/dev/cec0", help="CEC device (default: %(default)s)")
    parser.add_argument("--name", default="Py remote", help="name shown on the TV (max 14 characters)")
    parser.add_argument("--wake", action="store_true", help="turn the TV on and switch it to this input")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    try:
        adapter = Adapter(args.dev, args.name)
    except (OSError, CECError) as exc:
        print(exc, file=sys.stderr)
        return 1

    events: queue.Queue[Event | None] = queue.Queue()
    stop = threading.Event()
    failure: list[BaseException] = []

    def run() -> None:
        try:
            device.run(stop)
        except Exception as exc:
            failure.append(exc)
        finally:
            events.put(None)  # wake the main loop

    with adapter:
        device = Device(adapter, osd_name=args.name, wake_tv=args.wake, on_event=events.put)
        worker = threading.Thread(target=run, name="cec", daemon=True)
        worker.start()
        print("Press keys on the TV remote (Ctrl-C to stop).")
        try:
            while (ev := events.get()) is not None:
                if ev.kind is EventKind.KEY:
                    print("down" if ev.pressed else "up  ", ev.key)
                else:
                    print(ev.kind)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            worker.join()
    if failure:
        print(failure[0], file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
