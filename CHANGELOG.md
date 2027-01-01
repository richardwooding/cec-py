# Changelog

All notable changes to this package. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the package
follows [Semantic Versioning](https://semver.org/) (0.x: minor versions may
break the API).

## [Unreleased]

## [0.1.3]

### Added

- TV brands, a port of the Go library's v0.1.5 and v0.1.6 (see "TV brands"
  in the README):
  - Samsung: `<Vendor Remote Button Down/Up>`, which a Samsung (Anynet+)
    sends for some buttons, Return among them, now arrive as key presses
    and releases, as libcec reads them, instead of being ignored.
  - The `Device` sends `<Give Device Vendor ID>` to the TV on each connect,
    right after the audio-system query, and `Device.tv_vendor_id` reports
    the answer (`None` until then, and again after a disconnect). New
    constants `VENDOR_SAMSUNG`, `VENDOR_TOSHIBA`, `VENDOR_PHILIPS`,
    `VENDOR_LG` and `VENDOR_PANASONIC`.
  - Toshiba: the Top Menu and DVD Menu buttons, sent as `<Vendor Command
    With ID>`, arrive as `Key.TOP_MENU` and `Key.DVD_MENU`: new aliases of
    `Key.MEDIA_TOP_MENU` and `Key.MEDIA_CONTEXT_MENU` (libcec's names);
    `str()` still gives `"MediaTopMenu"` and `"MediaContextMenu"`.
  - Philips: while a key is held the TV repeats its press without a
    release. For navigation, number, colour and Exit keys a repeat is now a
    release and a new press; repeats of other keys are dropped. Only when
    the TV reports Philips.
  - LG: the device answers the SimpLink handshake (init, connect, power
    status) and becomes the active source when the TV powers it on. Only
    when the TV reports LG.
  - Panasonic: the device answers the TV's request, and its power-up
    broadcast, with the capabilities that enable more remote buttons. Only
    when the TV reports Panasonic.
  - `Device(match_tv_vendor=True)` (off by default) claims the TV's vendor
    ID for an LG, Panasonic, Toshiba or Philips TV, which some need before
    they start their handshakes, through the new `Adapter.set_vendor_id`.
    The re-claim is not reported as a disconnect or a new connect.
  - These follow libcec's vendor handlers. Samsung is the only brand tried
    on a real TV, with the Go library; this port is tested against vivid
    only.

- `read_phys_addr(path)`: a CEC device's physical address, read without
  opening it as an `Adapter`. It opens the device read-only, issues
  `CEC_ADAP_G_PHYS_ADDR` and closes it; nothing is claimed, nothing is sent
  and the mode is not changed. It returns `INVALID_PHYS_ADDR` (f.f.f.f) when
  no TV is connected to that HDMI port, so on a board with several ports (a
  Raspberry Pi 4 has `/dev/cec0` and `/dev/cec1`) it tells which one the TV
  is on. Raises `OSError` if the device can't be opened, `CECError` if the
  ioctl fails and `UnsupportedPlatformError` off Linux. A port of the Go
  library's `cec.ReadPhysAddr` (v0.1.4), which was checked on a Raspberry Pi
  4 with a TV on the second port; this port was tested against vivid only.

## [0.1.2]

### Added

- Volume keys: `Device.volume_up()`, `Device.volume_down()` and
  `Device.mute()` send `<User Control Pressed>` with the key, then
  `<User Control Released>`. They go to the audio system (logical address 5)
  if one has been seen on the bus, otherwise to the TV.
- `Device(volume_target=...)` and the `VolumeTarget` enum: `"auto"` (the
  default, as above), `"tv"` or `"audio_system"`.
- `Device.audio_system_present`: whether a message from logical address 5
  has been received since the device connected. On each connect the device
  sends `<Give System Audio Mode Status>` to address 5 so an audio system
  makes itself known; the flag clears when the HDMI link goes down.
- `Opcode.SET_SYSTEM_AUDIO_MODE`, `Opcode.GIVE_SYSTEM_AUDIO_MODE_STATUS` and
  `Opcode.SYSTEM_AUDIO_MODE_STATUS`.

### Changed

- `<System Audio Mode Status>` sent to the device (the reply to its query)
  is no longer feature-aborted.

Not yet tried against a real TV or soundbar; see "Volume" in the README.

## [0.1.1]

### Changed

- `Device` takes its OSD name from the adapter, so it is given in one place.

## [0.1.0]

First release.

[Unreleased]: https://github.com/richardwooding/cec-py/compare/v0.1.3...HEAD
[0.1.3]: https://github.com/richardwooding/cec-py/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/richardwooding/cec-py/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/richardwooding/cec-py/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/richardwooding/cec-py/releases/tag/v0.1.0
