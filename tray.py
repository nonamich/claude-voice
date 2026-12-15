#!/usr/bin/python3
"""Tray indicator + editable dictation window for the voice bridge. Usage: tray.py <daemon_pid>

The window shows the live transcript and is a normal text field: click into it and paste a
link (or type) while dictating; later speech continues after your edit. On stop its whole
content is handed back (final.txt) and inserted into the window dictation started in.
Tray icons are static per state (animating them makes GNOME Shell reload them constantly).
"""
import os
import subprocess
import sys
import gi
gi.require_version("AyatanaAppIndicator3", "0.1")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import AyatanaAppIndicator3 as AI, Gdk, GLib, Gtk

D = os.path.expanduser("~/.local/share/claude-voice")
STATE = os.path.join(D, "state")
LIVE = os.path.join(D, "live.txt")
FINAL = os.path.join(D, "final.txt")
PID = int(sys.argv[1])
PY = os.path.join(D, "venv/bin/python")
BRIDGE = os.path.join(D, "bridge.py")

# ------------------------------------------------------------------ tray icon
ind = AI.Indicator.new("claude-voice", "cv-idle", AI.IndicatorCategory.APPLICATION_STATUS)
ind.set_icon_theme_path(os.path.join(D, "icons"))
ind.set_status(AI.IndicatorStatus.ACTIVE)

menu = Gtk.Menu()
toggle = Gtk.MenuItem(label="Start dictation")
toggle.connect("activate", lambda *_: subprocess.Popen([PY, BRIDGE, "toggle"]))
menu.append(toggle)
menu.append(Gtk.SeparatorMenuItem())
quit_item = Gtk.MenuItem(label="Quit dictation")
quit_item.connect("activate", lambda *_: subprocess.Popen([PY, BRIDGE, "stop"]))
menu.append(quit_item)
menu.show_all()
ind.set_menu(menu)
ind.set_secondary_activate_target(toggle)   # middle-click toggles as well

CANCEL = ("Cancel (don't insert)", True)
LABELS = {"recording": ("Stop dictation (insert text)", True), "transcribing": CANCEL,
          "composing": CANCEL, "pasting": CANCEL, "starting": ("Starting…", False)}
ICONS = {"recording": "cv-rec1", "transcribing": "cv-busy0", "composing": "cv-busy0",
         "pasting": "cv-busy0", "starting": "cv-start"}

# --------------------------------------------------------- dictation window
mon = Gdk.Display.get_default().get_primary_monitor().get_geometry()
WIDTH = max(420, mon.width // 3)                      # about one third of the screen

win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
win.set_decorated(False)
win.set_keep_above(True)
win.set_skip_taskbar_hint(True)
win.set_skip_pager_hint(True)
win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
win.set_focus_on_map(False)                           # never steal focus when it appears
win.set_accept_focus(True)                            # but take it when you click inside
win.set_default_size(WIDTH, 1)
win.set_size_request(WIDTH, -1)
if win.get_screen().get_rgba_visual():
    win.set_visual(win.get_screen().get_rgba_visual())

box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
sw = Gtk.ScrolledWindow()
sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
sw.set_propagate_natural_height(True)
sw.set_min_content_height(70)
sw.set_max_content_height(int(mon.height * 0.4))
tv = Gtk.TextView()
tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
buf = tv.get_buffer()
sw.add(tv)
hint = Gtk.Label(label="Ctrl+Super+V — вставить в поле  ·  можно вставлять ссылки прямо сюда")
hint.set_xalign(0)
box.pack_start(sw, True, True, 0)
box.pack_start(hint, False, False, 0)
win.add(box)

css = Gtk.CssProvider()
css.load_from_data(b"""
window { background-color: rgba(24,24,28,0.94); border-radius: 14px; }
scrolledwindow, textview, textview text { background-color: transparent; color: #f2f2f2; }
textview { font-size: 20px; padding: 12px 18px 4px 18px; caret-color: #ffffff; }
label { color: #9a9aa2; font-size: 13px; padding: 2px 18px 10px 18px; }
""")
Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css,
                                         Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

# live span = the part of the buffer dictation keeps rewriting; it sits between two marks
ls = buf.create_mark("ls", buf.get_end_iter(), True)      # left gravity: stays before new text
le = buf.create_mark("le", buf.get_end_iter(), False)     # right gravity: moves after new text
S = {"consumed": "", "last": "", "prog": False, "answered": False, "state": None}


def read(path):
    try:
        return open(path).read().strip()
    except OSError:
        return ""


def apply_live(t):
    """Show the transcript t; text you already 'committed' by editing is not repeated."""
    if t == S["last"]:
        return
    S["last"] = t
    c = S["consumed"]
    if not t.startswith(c):                                # claude revised older words
        n = len(os.path.commonprefix([t, c]))
        S["consumed"] = c = c[:n]
    live = t[len(c):]
    S["prog"] = True
    try:
        a, b = buf.get_iter_at_mark(ls), buf.get_iter_at_mark(le)
        buf.delete(a, b)
        buf.insert(buf.get_iter_at_mark(ls), live)
    finally:
        S["prog"] = False


def on_user_edit_after(_buf, it, *_):
    """You typed/pasted/deleted: freeze what was dictated so far and continue after the edit."""
    if S["prog"]:
        return
    S["consumed"] = S["last"]
    buf.move_mark(ls, it)
    buf.move_mark(le, it)


buf.connect_after("insert-text", on_user_edit_after)
buf.connect_after("delete-range", lambda b, a, e: on_user_edit_after(b, a))


def reset_window():
    S.update(consumed="", last="", answered=False)
    S["prog"] = True
    buf.set_text("")
    S["prog"] = False
    buf.move_mark(ls, buf.get_end_iter())
    buf.move_mark(le, buf.get_end_iter())


def place():
    w, h = win.get_size()
    win.move(mon.x + (mon.width - w) // 2, mon.y + mon.height - h - 160)
    return False


def show_window():
    if not win.get_visible():
        win.show_all()
    GLib.idle_add(place)


def refresh():
    try:
        os.kill(PID, 0)
    except OSError:
        Gtk.main_quit()
        return False
    st = read(STATE) or "idle"
    label_text, enabled = LABELS.get(st, ("Start dictation", True))
    if toggle.get_label() != label_text:
        toggle.set_label(label_text)
    toggle.set_sensitive(enabled)
    icon = ICONS.get(st, "cv-idle")
    if S["state"] != st:
        ind.set_icon_full(icon, st)                       # only on state change
    if st == "recording" and S["state"] != "recording":
        reset_window()
        show_window()
    if st in ("recording", "transcribing"):
        apply_live(read(LIVE))
        if st == "recording":
            show_window() if not win.get_visible() else None
        elif win.get_visible():
            win.hide()                                    # stopped: vanish at once, keep collecting the tail
    elif st == "composing":
        apply_live(read(LIVE))                            # the daemon's final transcript
        if not S["answered"]:
            S["answered"] = True
            start, end = buf.get_bounds()
            tmp = FINAL + ".tmp"
            with open(tmp, "w") as f:
                f.write(buf.get_text(start, end, False).strip())
            os.replace(tmp, FINAL)                        # hand the text back to the daemon
    else:                                                 # idle / pasting / starting
        if win.get_visible():
            win.hide()
    S["state"] = st
    return True


GLib.timeout_add(120, refresh)
GLib.timeout_add(300, place)
Gtk.main()
