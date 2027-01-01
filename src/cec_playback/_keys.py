"""Remote-control keys: the UI command codes carried by <User Control Pressed>."""

from __future__ import annotations

import enum


class Key(enum.IntEnum):
    """A remote-control button (HDMI-CEC 1.4b table 27; CEC 2.0 adds a few).

    Codes this enum does not name are still accepted: ``Key(0xEE)`` returns a
    pseudo-member whose ``str()`` is ``"Key(0xee)"``, so unknown buttons are
    delivered rather than dropped.

    ``str(key)`` is the key's name from the CEC specification (``"RootMenu"``,
    ``"7"``, ``"Back"``), matching the Go library's ``Key.String``.

    ``TOP_MENU`` and ``DVD_MENU`` are aliases of ``MEDIA_TOP_MENU`` and
    ``MEDIA_CONTEXT_MENU`` (libcec's names, used for Toshiba's vendor keys);
    iterating the enum skips them.
    """

    SELECT = 0x00
    UP = 0x01
    DOWN = 0x02
    LEFT = 0x03
    RIGHT = 0x04
    RIGHT_UP = 0x05
    RIGHT_DOWN = 0x06
    LEFT_UP = 0x07
    LEFT_DOWN = 0x08
    ROOT_MENU = 0x09
    SETUP_MENU = 0x0A
    CONTENTS_MENU = 0x0B
    FAVORITE_MENU = 0x0C
    EXIT = 0x0D
    MEDIA_TOP_MENU = 0x10
    MEDIA_CONTEXT_MENU = 0x11
    NUMBER_ENTRY_MODE = 0x1D
    NUMBER_11 = 0x1E
    NUMBER_12 = 0x1F
    NUMBER_0 = 0x20
    NUMBER_1 = 0x21
    NUMBER_2 = 0x22
    NUMBER_3 = 0x23
    NUMBER_4 = 0x24
    NUMBER_5 = 0x25
    NUMBER_6 = 0x26
    NUMBER_7 = 0x27
    NUMBER_8 = 0x28
    NUMBER_9 = 0x29
    DOT = 0x2A
    ENTER = 0x2B
    CLEAR = 0x2C
    NEXT_FAVORITE = 0x2F
    CHANNEL_UP = 0x30
    CHANNEL_DOWN = 0x31
    PREVIOUS_CHANNEL = 0x32
    SOUND_SELECT = 0x33
    INPUT_SELECT = 0x34
    DISPLAY_INFO = 0x35
    HELP = 0x36
    PAGE_UP = 0x37
    PAGE_DOWN = 0x38
    POWER = 0x40
    VOLUME_UP = 0x41
    VOLUME_DOWN = 0x42
    MUTE = 0x43
    PLAY = 0x44
    STOP = 0x45
    PAUSE = 0x46
    RECORD = 0x47
    REWIND = 0x48
    FAST_FORWARD = 0x49
    EJECT = 0x4A
    FORWARD = 0x4B  # next
    BACKWARD = 0x4C  # previous
    STOP_RECORD = 0x4D
    PAUSE_RECORD = 0x4E
    ANGLE = 0x50
    SUB_PICTURE = 0x51
    VIDEO_ON_DEMAND = 0x52
    EPG = 0x53
    TIMER_PROGRAMMING = 0x54
    INITIAL_CONFIG = 0x55
    SELECT_BROADCAST = 0x56
    SELECT_SOUND_PRES = 0x57
    AUDIO_DESCRIPTION = 0x58
    INTERNET = 0x59
    MODE_3D = 0x5A
    PLAY_FUNCTION = 0x60
    PAUSE_PLAY = 0x61
    RECORD_FUNCTION = 0x62
    PAUSE_RECORD_FUNC = 0x63
    STOP_FUNCTION = 0x64
    MUTE_FUNCTION = 0x65
    RESTORE_VOLUME = 0x66
    TUNE = 0x67
    SELECT_MEDIA = 0x68
    SELECT_AV_INPUT = 0x69
    SELECT_AUDIO_INPUT = 0x6A
    POWER_TOGGLE = 0x6B
    POWER_OFF = 0x6C
    POWER_ON = 0x6D
    BLUE = 0x71  # F1
    RED = 0x72  # F2
    GREEN = 0x73  # F3
    YELLOW = 0x74  # F4
    F5 = 0x75
    DATA = 0x76
    BACK = 0x91  # CEC 2.0 "Return"

    # libcec's names for 0x10 and 0x11, as aliases: a Toshiba TV sends these
    # two buttons as vendor commands (see "TV brands" in the README). They
    # arrive as MEDIA_TOP_MENU and MEDIA_CONTEXT_MENU (Key.TOP_MENU is
    # Key.MEDIA_TOP_MENU), named "MediaTopMenu" and "MediaContextMenu".
    TOP_MENU = 0x10
    DVD_MENU = 0x11

    @classmethod
    def _missing_(cls, value: object) -> Key | None:
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFF:
            member = int.__new__(cls, value)
            member._name_ = f"UNKNOWN_0x{value:02X}"
            member._value_ = value
            return member
        return None

    def __str__(self) -> str:
        return _SPEC_NAMES.get(self._value_, f"Key(0x{self._value_:02x})")

    def __format__(self, format_spec: str) -> str:
        return format(str(self), format_spec)


_SPEC_NAMES: dict[int, str] = {
    0x00: "Select",
    0x01: "Up",
    0x02: "Down",
    0x03: "Left",
    0x04: "Right",
    0x05: "RightUp",
    0x06: "RightDown",
    0x07: "LeftUp",
    0x08: "LeftDown",
    0x09: "RootMenu",
    0x0A: "SetupMenu",
    0x0B: "ContentsMenu",
    0x0C: "FavoriteMenu",
    0x0D: "Exit",
    0x10: "MediaTopMenu",
    0x11: "MediaContextMenu",
    0x1D: "NumberEntryMode",
    0x1E: "Number11",
    0x1F: "Number12",
    0x20: "0",
    0x21: "1",
    0x22: "2",
    0x23: "3",
    0x24: "4",
    0x25: "5",
    0x26: "6",
    0x27: "7",
    0x28: "8",
    0x29: "9",
    0x2A: "Dot",
    0x2B: "Enter",
    0x2C: "Clear",
    0x2F: "NextFavorite",
    0x30: "ChannelUp",
    0x31: "ChannelDown",
    0x32: "PreviousChannel",
    0x33: "SoundSelect",
    0x34: "InputSelect",
    0x35: "DisplayInfo",
    0x36: "Help",
    0x37: "PageUp",
    0x38: "PageDown",
    0x40: "Power",
    0x41: "VolumeUp",
    0x42: "VolumeDown",
    0x43: "Mute",
    0x44: "Play",
    0x45: "Stop",
    0x46: "Pause",
    0x47: "Record",
    0x48: "Rewind",
    0x49: "FastForward",
    0x4A: "Eject",
    0x4B: "Forward",
    0x4C: "Backward",
    0x4D: "StopRecord",
    0x4E: "PauseRecord",
    0x50: "Angle",
    0x51: "SubPicture",
    0x52: "VideoOnDemand",
    0x53: "EPG",
    0x54: "TimerProgramming",
    0x55: "InitialConfig",
    0x56: "SelectBroadcastType",
    0x57: "SelectSoundPresentation",
    0x58: "AudioDescription",
    0x59: "Internet",
    0x5A: "3DMode",
    0x60: "PlayFunction",
    0x61: "PausePlayFunction",
    0x62: "RecordFunction",
    0x63: "PauseRecordFunction",
    0x64: "StopFunction",
    0x65: "MuteFunction",
    0x66: "RestoreVolumeFunction",
    0x67: "TuneFunction",
    0x68: "SelectMediaFunction",
    0x69: "SelectAVInputFunction",
    0x6A: "SelectAudioInputFunction",
    0x6B: "PowerToggleFunction",
    0x6C: "PowerOffFunction",
    0x6D: "PowerOnFunction",
    0x71: "Blue",
    0x72: "Red",
    0x73: "Green",
    0x74: "Yellow",
    0x75: "F5",
    0x76: "Data",
    0x91: "Back",
}
