"""The Linux CEC transport: /dev/cecN driven with ioctls."""

from __future__ import annotations

import contextlib
import errno
import os
import select
import sys
import threading
import time
from types import TracebackType

from . import _abi
from ._device import State
from ._msg import INVALID_PHYS_ADDR, CECError, LogicalAddr, Msg, PhysAddr, UnsupportedPlatformError

if sys.platform == "linux":
    import fcntl

    def _ioctl(fd: int, request: int, buf: bytearray) -> None:
        fcntl.ioctl(fd, request, buf, True)

else:

    def _ioctl(fd: int, request: int, buf: bytearray) -> None:
        raise UnsupportedPlatformError("cec: only supported on Linux")


_SUPPORTED: bool = sys.platform == "linux"  # a variable, so type checkers keep checking the Linux path

_POLL_ERR = select.POLLERR | select.POLLHUP | select.POLLNVAL


def read_phys_addr(path: str) -> PhysAddr:
    """Read a CEC device's physical address without opening it as an :class:`Adapter`.

    Nothing is claimed, nothing is sent on the bus and the mode is not
    changed: the device is opened read-only, asked for its physical address
    and closed. The result is :data:`INVALID_PHYS_ADDR` (f.f.f.f) when no TV
    is connected to that HDMI port, so on a board with several ports (a
    Raspberry Pi 4 has ``/dev/cec0`` and ``/dev/cec1``) it tells which one
    the TV is on.

    Raises :class:`UnsupportedPlatformError` on platforms other than Linux,
    :class:`OSError` if the device cannot be opened (``FileNotFoundError``,
    ``PermissionError``...), and :class:`CECError` if the ioctl fails.
    """
    if not _SUPPORTED:
        raise UnsupportedPlatformError("cec: only supported on Linux")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        buf = bytearray(_abi.CEC_PHYS_ADDR.size)
        try:
            _ioctl(fd, _abi.CEC_ADAP_G_PHYS_ADDR, buf)
        except OSError as exc:
            raise CECError(f"cec: read physical address: {exc}") from exc
        return PhysAddr(_abi.CEC_PHYS_ADDR.unpack(buf)[0])
    finally:
        os.close(fd)


class Adapter:
    """A Linux CEC adapter configured as a playback device; implements :class:`Transport`.

    Opening it sets initiator+follower mode and asks the kernel to claim a
    playback logical address with ``osd_name``: the name the TV shows for this
    device, at most 14 bytes of UTF-8 (longer names are cut on a character
    boundary), ``"Linux"`` if empty. The kernel answers the TV's
    <Give OSD Name> with it, and a :class:`Device` on this adapter takes it
    from :attr:`osd_name`, so give the name here only. The claim completes in the
    background and arrives as a state change from :meth:`receive`. If the
    adapter is already configured exactly that way (by an earlier run, say),
    the configuration and its claimed address are kept.

    Raises :class:`UnsupportedPlatformError` on platforms other than Linux, and
    :class:`OSError` if the device cannot be opened (missing, no permission,
    held exclusively by other CEC software).

    Use it as a context manager, or call :meth:`close`.
    """

    def __init__(self, path: str = "/dev/cec0", osd_name: str = "Linux") -> None:
        if not _SUPPORTED:
            raise UnsupportedPlatformError("cec: only supported on Linux")
        self._tx_lock = threading.Lock()
        self._claim_lock = threading.Lock()
        self._osd_name = ""
        self._vendor_id = _abi.CEC_VENDOR_ID_NONE
        self._close_lock = threading.Lock()
        self._fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        # A pipe that close() writes to, so that a receive() blocked in poll()
        # on another thread wakes up: closing the CEC fd alone does not wake it.
        self._wake_r, self._wake_w = -1, -1
        try:
            mode = bytearray(_abi.CEC_MODE.pack(_abi.CEC_MODE_INITIATOR | _abi.CEC_MODE_FOLLOWER))
            self._ioctl_or_raise(_abi.CEC_S_MODE, mode, "set mode")
            self._claim(osd_name, _abi.CEC_VENDOR_ID_NONE)
            self._wake_r, self._wake_w = os.pipe()  # non-inheritable (O_CLOEXEC) by default
            os.set_blocking(self._wake_w, False)
            self._poll = select.poll()
            self._poll.register(self._fd, select.POLLIN | select.POLLPRI)
            self._poll.register(self._wake_r, select.POLLIN)
        except BaseException:
            self._close_fds()
            raise

    def _ioctl_or_raise(self, request: int, buf: bytearray, what: str) -> None:
        try:
            _ioctl(self._fd, request, buf)
        except OSError as exc:
            raise CECError(f"cec: {what}: {exc}") from exc

    def _claim(self, osd_name: str, vendor_id: int, *, keep_same: bool = True) -> None:
        # With no name the kernel feature-aborts <Give OSD Name>.
        name = _abi.truncate_osd_name(osd_name) or _abi.DEFAULT_OSD_NAME.encode()
        want = _abi.playback_log_addrs(name, vendor_id)
        cur = _abi.empty_log_addrs()
        self._ioctl_or_raise(_abi.CEC_ADAP_G_LOG_ADDRS, cur, "get log addrs")
        self._osd_name = name.decode()
        if keep_same and _abi.same_log_addrs_config(cur, want):
            # Already set up this way (by an earlier run of this program, say):
            # keep the claimed address rather than dropping it and claiming again.
            self._vendor_id = vendor_id
            return
        if _abi.parse_log_addrs(cur).num_log_addrs > 0:
            self._ioctl_or_raise(_abi.CEC_ADAP_S_LOG_ADDRS, _abi.empty_log_addrs(), "clear log addrs")
        # Non-blocking fd: the kernel claims the address in the background and
        # reports it with a state-change event.
        self._ioctl_or_raise(_abi.CEC_ADAP_S_LOG_ADDRS, want, "set log addrs")
        self._vendor_id = vendor_id

    def set_vendor_id(self, vendor_id: int) -> None:
        """Re-claim the adapter's logical address with ``vendor_id``.

        The kernel then broadcasts it with <Device Vendor ID> and answers
        <Give Device Vendor ID> with it (see the ``VENDOR_*`` constants). The
        address is dropped while the kernel claims it again, in the
        background; state changes from :meth:`receive` report the result.
        Setting the vendor ID the adapter already has does nothing. A
        :class:`Device` calls this for ``match_tv_vendor``.

        The kernel refuses a new configuration with EBUSY while it is still
        claiming the last one (just after the cable is plugged in, say); that
        is retried for up to a second. Raises :class:`CECError` if the claim
        fails, and :class:`UnsupportedPlatformError` off Linux.
        """
        if not _SUPPORTED:
            raise UnsupportedPlatformError("cec: only supported on Linux")
        with self._claim_lock:
            if vendor_id == self._vendor_id:
                return
            deadline = time.monotonic() + 1.0
            while True:
                try:
                    self._claim(self._osd_name, vendor_id, keep_same=False)
                    return
                except CECError as exc:
                    busy = isinstance(exc.__cause__, OSError) and exc.__cause__.errno == errno.EBUSY
                    if not busy or time.monotonic() > deadline:
                        raise
                time.sleep(0.02)

    @property
    def osd_name(self) -> str:
        """The OSD name claimed, after truncation and defaulting.

        The kernel answers the TV's <Give OSD Name> with it.
        """
        return self._osd_name

    def fileno(self) -> int:
        return self._fd

    def state(self) -> State:
        """Read the current physical and logical address."""
        phys = INVALID_PHYS_ADDR
        logical: int = LogicalAddr.UNREGISTERED
        buf = bytearray(_abi.CEC_PHYS_ADDR.size)
        try:
            _ioctl(self._fd, _abi.CEC_ADAP_G_PHYS_ADDR, buf)
            phys = PhysAddr(_abi.CEC_PHYS_ADDR.unpack(buf)[0])
        except OSError:
            pass
        la = _abi.empty_log_addrs()
        try:
            _ioctl(self._fd, _abi.CEC_ADAP_G_LOG_ADDRS, la)
            primary = _abi.parse_log_addrs(la).primary
            if primary is not None:
                logical = primary
        except OSError:
            pass
        return State(phys, logical)

    def receive(self, timeout: float | None) -> Msg | State | None:
        """Wait up to ``timeout`` seconds for a message or a state change; None on timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if deadline is None:
                wait_ms: int | None = None
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                wait_ms = max(1, int(remaining * 1000))
            if self._fd < 0:
                raise CECError("cec: adapter closed")
            ready = dict(self._poll.poll(wait_ms))  # EINTR is retried by Python (PEP 475)
            if not ready:
                return None
            if self._wake_r in ready or self._fd < 0:
                raise CECError("cec: adapter closed")
            revents = ready.get(self._fd, 0)
            if revents & select.POLLPRI:
                ev = _abi.empty_event()
                try:
                    _ioctl(self._fd, _abi.CEC_DQEVENT, ev)
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                        raise CECError(f"cec: dequeue event: {exc}") from exc
                else:
                    phys = _abi.parse_state_change(ev)
                    if phys is not None:
                        st = self.state()
                        return State(PhysAddr(phys), st.logical)
            if revents & select.POLLIN:
                buf = _abi.empty_msg()
                try:
                    _ioctl(self._fd, _abi.CEC_RECEIVE, buf)
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        continue
                    raise CECError(f"cec: receive: {exc}") from exc
                msg = _abi.parse_received(buf)
                if msg is not None:
                    return msg
                continue
            if revents & _POLL_ERR:
                raise CECError("cec: device error")

    def transmit(self, msg: Msg) -> None:
        """Send a message. Does not wait for the bus acknowledgment."""
        buf = _abi.transmit_msg(msg)
        with self._tx_lock:
            _ioctl(self._fd, _abi.CEC_TRANSMIT, buf)

    def close(self) -> None:
        """Release the adapter. Safe to call twice, and from another thread.

        A :meth:`receive` waiting on another thread wakes up and raises
        :class:`CECError`; ``Device.run`` then returns if its stop event is set.
        The claimed logical address stays configured in the kernel, as with
        other CEC tools, so the next ``Adapter`` with the same name keeps it.
        """
        with self._close_lock:
            if self._fd < 0:
                return
            with contextlib.suppress(OSError):
                os.write(self._wake_w, b"\0")
            self._close_fds()

    def _close_fds(self) -> None:
        fds = (self._fd, self._wake_r, self._wake_w)
        self._fd = self._wake_r = self._wake_w = -1
        for fd in fds:
            if fd >= 0:
                os.close(fd)

    def __enter__(self) -> Adapter:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
