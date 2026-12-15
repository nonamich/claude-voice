"""Wayland counterpart of xkeys.py: synthetic keys through a kernel virtual keyboard
(/dev/uinput) and modifier state from /dev/input, via ioctl. GNOME has no Wayland
virtual-keyboard protocol and XTest only reaches XWayland windows."""
import fcntl
import glob
import os
import struct
import time

EV_SYN, EV_KEY, SYN_REPORT = 0, 1, 0
KEY_LEFTSHIFT, KEY_INSERT = 42, 110
MODIFIERS = (29, 97, 42, 54, 56, 100, 125, 126)   # Ctrl, Shift, Alt, Super (left/right)
KEY_BYTES = 0x300 // 8                            # (KEY_MAX + 1) bits
BUS_VIRTUAL = 0x06

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_SETUP = 0x405C5503                         # struct uinput_setup is 92 bytes
UI_DEV_CREATE = 0x5501
EVIOCGKEY = (2 << 30) | (KEY_BYTES << 16) | (ord("E") << 8) | 0x18

_uinput = None


def held_modifiers():
    """True if a modifier is down on any keyboard; None if no /dev/input device is readable."""
    readable = False
    for path in glob.glob("/dev/input/event*"):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            state = bytearray(KEY_BYTES)
            fcntl.ioctl(fd, EVIOCGKEY, state)
        except OSError:
            continue
        finally:
            os.close(fd)
        readable = True
        if any(state[k // 8] >> (k % 8) & 1 for k in MODIFIERS):
            return True
    return None if not readable else False


def _keyboard():
    global _uinput
    if _uinput is None:
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
        for code in range(1, 256):                # a full key range, so libinput sees a keyboard
            fcntl.ioctl(fd, UI_SET_KEYBIT, code)
        fcntl.ioctl(fd, UI_DEV_SETUP, struct.pack("HHHH80sI", BUS_VIRTUAL, 0, 0, 1,
                                                  b"claude-voice", 0))
        fcntl.ioctl(fd, UI_DEV_CREATE)
        time.sleep(0.5)                           # the compositor must add the device first
        _uinput = fd
    return _uinput


def _emit(fd, type_, code, value):
    os.write(fd, struct.pack("llHHi", 0, 0, type_, code, value))


def paste(gap=0.02):
    """Shift+Insert: pastes in GUI apps and terminals alike, on any keyboard layout."""
    fd = _keyboard()
    for code, value in ((KEY_LEFTSHIFT, 1), (KEY_INSERT, 1), (KEY_INSERT, 0), (KEY_LEFTSHIFT, 0)):
        _emit(fd, EV_KEY, code, value)
        _emit(fd, EV_SYN, SYN_REPORT, 0)
        time.sleep(gap)
