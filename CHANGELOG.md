# Changelog

All notable changes to this package. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the package
follows [Semantic Versioning](https://semver.org/) (0.x: minor versions may
break the API).

## [Unreleased]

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

[Unreleased]: https://github.com/richardwooding/cec-py/compare/v0.1.2...HEAD
[0.1.2]: https://github.com/richardwooding/cec-py/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/richardwooding/cec-py/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/richardwooding/cec-py/releases/tag/v0.1.0
