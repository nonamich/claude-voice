#!/usr/bin/python3
# Own the CLIPBOARD with the text from stdin, serving every text target (browsers want
# text/plain;charset=utf-8) for as long as nobody else copies. Prints "ready" once owned.
# --primary: also own PRIMARY with the same text.
import sys, gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib
text = sys.stdin.buffer.read().decode()
cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
state = {"n": 0}
def on_change(c, ev):
    state["n"] += 1
    if state["n"] >= 2:          # event 1 is our own set_text; the next means someone else copied
        Gtk.main_quit()
cb.connect("owner-change", on_change)
cb.set_text(text, -1)
if "--primary" in sys.argv:
    Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).set_text(text, -1)
print("ready", flush=True)
GLib.timeout_add_seconds(3600, Gtk.main_quit)
Gtk.main()
