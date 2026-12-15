# Design notes and lessons learned

Written so a future session (human or Claude) does not repeat the mistakes below.

## How dictation is driven

- `/voice` must be **hold mode** (`voice.mode: "hold"`, `autoSubmit: false`). Tap mode auto-submits
  prompts of 3+ words, which sends the text to the model instead of keeping it in the box.
- Hold detection: send one Space, wait ~0.6 s, then send a Space every ~33 ms (key-repeat emulation)
  from the main loop for as long as recording lasts. Too-long gaps end the recording.
- Transcript = text in the prompt box: from the last line starting with `❯` down to the next `─` rule.
  Placeholder `Try "..."` is ignored. Cursor blocks `█ ▇` are stripped.
- After the second press the daemon waits until the text is stable for 0.6 s (max 12 s; 5 s if nothing),
  then hands it to the overlay (`composing`), which writes its edited buffer to `final.txt`
  (fallback after 2.5 s: daemon's own transcript), then pastes. The hidden input is cleared with Ctrl+U/Ctrl+C.
- Hidden claude runs in `work/` with a clean env: `CLAUDE*` vars and `ANTHROPIC_API_KEY` removed
  (otherwise it would behave as a child of the desktop app / use API billing). `--settings` CLI flag
  re-triggers the trust dialog, so settings live in `work/.claude/settings.local.json`.
- Claude Code must be logged in with claude.ai. Logins expire; see README troubleshooting.

## State machine (bridge.py `Daemon`)

`idle -> recording -> finishing -> composing -> pasting -> idle`. Everything non-blocking in `tick()`;
the paste runs in a worker thread with a job token (bumping it = cancel). Second hotkey press:
recording -> finish; finishing/composing/pasting -> cancel. Presses while the daemon is `starting`
are ignored. The state file (`state`) is what the tray reads (polls every 120 ms).
The overlay hides as soon as state becomes `transcribing` (it keeps collecting the transcript tail in the background).

## Pitfalls (each one cost hours)

1. **Never use `xdotool type`, `xdotool key`, or `xinput query-state` for output on GNOME/X11.**
   They remap/refresh the keymap, mutter then re-grabs all keybindings ("Overwriting existing binding"
   journal flood) and the whole shell freezes for seconds or locks. Use XTest through ctypes (`xkeys.py`)
   which never touches the keymap, and paste **once** from the clipboard instead of typing.
2. **Super held while pasting** (hotkey still down): Super+V / Super+L side effects (even screen lock).
   `_safe_to_type()` waits (up to 8 s) until all modifiers are released and the screen is unlocked;
   otherwise the text stays in the clipboard and a notification says so.
3. **Clipboard ownership.** `xclip -loops N` exits after N requests; browsers ask for TARGETS and data
   several times, so the paste came out empty or hung. `clipset.py` (GTK) owns the clipboard indefinitely
   and offers `text/plain;charset=utf-8`, UTF8_STRING, STRING, etc. The previous clipboard is deliberately
   not restored (the text should stay available). The GNOME *Clipboard History* extension made repeated
   clipboard writes flaky: write once, wait until the new owner is visible, then paste.
4. **Refocus** the window that was active when dictation started (`wmctrl -i -a`), because the overlay or
   the tray may have taken focus. Terminals (WM_CLASS check via `xprop`) need Ctrl+Shift+V.
5. **Overlay**: GTK TOPLEVEL with UTILITY hint, `focus_on_map=False`, `accept_focus=True` so it can be
   clicked for editing without stealing focus on appear. Width = max(420, monitor_width/3).
   `app_paintable` made it transparent; do not set it. AppIndicator icons: static icon per state
   (animating via timer caused churn); only call `set_icon_full` on state change.
6. **Mic guard removed on purpose**: capture is shared by PulseAudio/PipeWire, so a running Google Meet
   must not block dictation. (Side effect: native Claude dictation in another window can run at the same time.)
7. **Stale daemons**: always `bridge.py stop` before testing. Do not `pkill -f <pattern>` with a pattern
   that matches your own shell command (exit 144); scan `/proc` or use the `[x]` trick.
8. **Hidden claude goes stale** (logged out / lost voice connection): empty transcripts are logged with the
   screen; after two empties in a row (or 6 h of age) it is recycled (takes ~8 s, blocks the loop).
9. `disable-user-extensions=true` in GNOME silently disables *all* user extensions (clipboard manager,
   dock...). Re-enable with `gsettings set org.gnome.shell disable-user-extensions false`.
10. Latency budget (~2 s after stop): ~1-1.5 s is server-side finalisation of speech; the rest is the
    0.6 s stability wait and paste settle sleeps (0.12 s before, 0.15 s after Ctrl+V).

## Wayland (GNOME)

Same state machine; only the output side differs (`WAYLAND` in `bridge.py`, set from `WAYLAND_DISPLAY`).
- Mutter has no `virtual-keyboard` protocol (so `wtype` fails) and XTest only reaches XWayland windows
  (`xdotool` reports success and does nothing for native ones). Keys go through a kernel virtual keyboard:
  `evkeys.py`, raw ioctl on `/dev/uinput` (PyPI `evdev` has no wheels for new Pythons and needs a compiler).
  The device is created once per daemon and needs ~0.5 s before the compositor delivers its events.
- Shift+Insert, not Ctrl+V: keycodes are layout-independent, and terminals accept it too, so no WM_CLASS check
  (impossible anyway). VTE/xterm paste PRIMARY on it, hence `clipset.py --primary`.
- A native Wayland GTK client cannot set the clipboard without keyboard focus; `clipset.py` and `tray.py` run with
  `GDK_BACKEND=x11` and Mutter bridges X selections (CLIPBOARD and PRIMARY) to Wayland apps. XWayland also makes the
  overlay's `move`, keep-above and `focus_on_map=False` work.
- No window ids: `_active_window()` is None, no refocus. Modifier state comes from `/dev/input/event*` (EVIOCGKEY),
  which needs the `input` group; without it the check is skipped (the hotkey is long released by paste time).
- Verified on GNOME 50 / Ubuntu 26.04: XWayland clipboard seen by `wl-paste` (both selections), uinput Shift+Insert
  pastes Cyrillic into a native Wayland GTK entry, overlay placed bottom-centre on the primary monitor.

## Debugging recipes

```bash
# what does the hidden claude show right now?
~/.local/share/claude-voice/venv/bin/python - <<'PY'
import socket; s=socket.socket(socket.AF_UNIX); s.connect('/home/'+__import__('os').environ['USER']+'/.local/share/claude-voice/bridge.sock'); s.sendall(b'dump'); print(s.recv(10))
PY
tail -50 ~/.local/share/claude-voice/bridge.log
# test without pasting anywhere:
touch ~/.local/share/claude-voice/dryrun    # remove the file to paste for real
```

## Related: on-screen keyboard (separate small tool, not in this repo)

The original request was an on-screen keyboard only on a hotkey (GNOME's own appears on every focus).
Solution: `xvkbd` toggled by a script bound to Super+K that sets `_NET_WM_WINDOW_TYPE_DOCK`
via `xprop` so it never steals focus. Onboard segfaulted on this HiDPI setup.
