"""Minimal XTest helper (ctypes -> libX11/libXtst). Unlike `xdotool`/`xinput`, it never
touches the X keymap, so GNOME Shell does not re-grab all keybindings (which freezes it)."""
import ctypes
import time

_x11 = ctypes.CDLL("libX11.so.6")
_xtst = ctypes.CDLL("libXtst.so.6")
_x11.XOpenDisplay.restype = ctypes.c_void_p
_x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
_x11.XStringToKeysym.restype = ctypes.c_ulong
_x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
_x11.XKeysymToKeycode.restype = ctypes.c_ubyte
_x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
_x11.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
_x11.XFlush.argtypes = [ctypes.c_void_p]
_x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
_xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]

# Ctrl, Shift, Alt, Super, AltGr, Caps/Num are ignored on purpose
MOD_KEYSYMS = ("Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
               "Super_L", "Super_R", "ISO_Level3_Shift", "Meta_L", "Meta_R")


class Display:
    def __enter__(self):
        self.d = _x11.XOpenDisplay(None)
        if not self.d:
            raise RuntimeError("cannot open X display")
        return self

    def __exit__(self, *a):
        _x11.XCloseDisplay(self.d)

    def keycode(self, name):
        kc = _x11.XKeysymToKeycode(self.d, _x11.XStringToKeysym(name.encode()))
        if not kc:
            raise KeyError(name)
        return kc

    def held_modifiers(self):
        """True if any modifier key is currently down (physical or synthetic)."""
        buf = ctypes.create_string_buffer(32)
        _x11.XQueryKeymap(self.d, buf)
        bits = buf.raw
        for name in MOD_KEYSYMS:
            kc = _x11.XKeysymToKeycode(self.d, _x11.XStringToKeysym(name.encode()))
            if kc and bits[kc // 8] & (1 << (kc % 8)):
                return True
        return False

    def combo(self, *names, gap=0.02):
        """Press the keys in order, release in reverse: combo('Control_L', 'v')."""
        codes = [self.keycode(n) for n in names]
        for c in codes:
            _xtst.XTestFakeKeyEvent(self.d, c, 1, 0)
            _x11.XFlush(self.d)
            time.sleep(gap)
        for c in reversed(codes):
            _xtst.XTestFakeKeyEvent(self.d, c, 0, 0)
            _x11.XFlush(self.d)
            time.sleep(gap)
