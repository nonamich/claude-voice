# claude-voice

System-wide voice dictation for Ubuntu (GNOME on **X11 or Wayland**) that reuses **Claude Code's built-in
`/voice` dictation** (your claude.ai subscription, cloud speech-to-text, no API key).
Press a hotkey anywhere, speak, press it again: the text is pasted into whatever input had focus,
and also stays in the clipboard.

There is no official API for Claude Code's transcript, so a daemon drives a *hidden* `claude` TUI
in a pseudo-terminal, holds Space for it (voice "hold" mode), and scrapes the transcript from the
prompt box.

## Features

- **Ctrl+Super+V** toggles dictation; also a tray icon (click menu: Start / Stop / Cancel / Quit).
- Tray icon states: idle, recording (animated), transcribing/pasting, starting.
- A live-transcript window (1/3 of the screen width, bottom centre) appears while recording.
  It is editable: click in, fix words, **paste links mid-dictation**; the edited text is what gets inserted.
- Final text is pasted once and remains in the clipboard (works with clipboard managers).
  X11: Ctrl+V (Ctrl+Shift+V in terminals) into the window that was focused when dictation started.
  Wayland: Shift+Insert into the window focused **now** (Wayland gives no way to refocus another window).
- Second press while transcribing/pasting cancels. Singleton daemon (flock). Autostarts on login.
- Works while another app (Google Meet, ...) uses the microphone (PulseAudio/PipeWire share capture).

## Requirements

- Ubuntu 24.04+ / GNOME 46+, X11 or Wayland session. Wayland needs XWayland (GNOME default) and
  access to `/dev/uinput` (see [Wayland](#wayland)).
- Claude Code (`claude`) on `PATH` (usually `~/.local/bin/claude`), logged in with a **claude.ai
  subscription** (voice does not work with API-key billing).
- Microphone and network.
- apt: `python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 xclip xdotool wmctrl x11-utils pulseaudio-utils libnotify-bin`
- Python (venv): `pexpect`, `pyte` (see `requirements.txt`). Wayland key handling is stdlib-only.
- The tray/overlay/clipboard helpers run on the **system** `/usr/bin/python3` (needs PyGObject);
  the daemon runs in the venv.

## Install

```bash
git clone <your-private-repo> ~/.local/share/claude-voice   # any path; re-run install.sh after moving
cd ~/.local/share/claude-voice && ./install.sh
```

`install.sh` installs apt packages, creates the venv, writes the hidden claude's settings,
creates the autostart entry and the GNOME hotkey; on Wayland also the `/dev/uinput` access rule
(see [Wayland](#wayland)). Then **once, by hand**:

```bash
cd ~/.local/share/claude-voice/work
claude          # /login (claude.ai), accept "trust this folder", then /exit
~/.local/share/claude-voice/start.sh &
```

If a user-level MCP server makes the hidden claude show a "New MCP server found" dialog, accept it
once in that same interactive run (or disable the server in `work/.claude/settings.local.json`
with `"disabledMcpjsonServers": ["name"]`). The daemon logs blocking dialogs to `bridge.log`.

## Wayland

GNOME on Wayland does not let an app fake keys into other apps, read the keyboard or see/activate
windows. What claude-voice does instead:

| Task | X11 | Wayland |
|------|-----|---------|
| Paste key | XTest Ctrl+V / Ctrl+Shift+V | Kernel virtual keyboard (`/dev/uinput`), Shift+Insert (GUI apps and terminals, any layout) |
| Clipboard | `clipset.py` | `clipset.py` on XWayland (`GDK_BACKEND=x11`), CLIPBOARD **and** PRIMARY; GNOME syncs both to Wayland apps |
| "Modifiers released?" check | `XQueryKeymap` | `/dev/input/event*` state, only if readable; otherwise skipped |
| Refocus the start window | `wmctrl` | Not possible: pastes into the focused window |
| Overlay position / no focus steal | GTK on X11 | Same, on XWayland (`GDK_BACKEND=x11`) |
| Hotkey, tray icon, screen-lock check | GNOME shortcut, AppIndicator, D-Bus | Unchanged |

The session type is taken from `WAYLAND_DISPLAY`; nothing to configure.

### Setup

1. **Virtual keyboard (required).** `install.sh` does this when run in a Wayland session; by hand:

   ```bash
   echo uinput | sudo tee /etc/modules-load.d/claude-voice-uinput.conf
   sudo modprobe uinput
   echo 'KERNEL=="uinput", GROUP="input", MODE="0660", TAG+="uaccess"' |
       sudo tee /etc/udev/rules.d/70-claude-voice-uinput.rules
   sudo udevadm control --reload-rules && sudo udevadm trigger --name-match=uinput
   ```

   `uaccess` gives `/dev/uinput` to whoever is logged in at the seat, with no group change.
   Check: `getfacl /dev/uinput` lists `user:$USER:rw-`.
2. **Modifier check (optional).** Without it, a paste while Ctrl/Super are still held becomes e.g.
   Super+Shift+Insert. It only matters if you hold the hotkey for 1-2 s after the second press.
   Enable it with `sudo usermod -aG input $USER` and log out/in. **Trade-off:** every process of
   yours can then read all keystrokes (keylogger-grade access), so skip it unless you need it.
3. Log out and in (or `bridge.py stop` and `start.sh &`) so the daemon starts in the Wayland session.

### Limits on Wayland

- Text goes into the window focused at paste time. If you switch windows while dictating, it lands
  there. After clicking into the overlay, hiding it should return focus to the previous window
  (GNOME's normal behaviour; not yet verified with the full daemon).
- Shift+Insert pastes PRIMARY in some terminals (xterm, VTE-based ones); both selections hold the
  text, so it is the same. An app that binds Shift+Insert to something else will not paste: press Ctrl+V
  (the text stays in the clipboard).
- No `/dev/uinput` access: the notification "Paste failed - text copied" appears and `bridge.log`
  has `paste error: PermissionError`; press Ctrl+V yourself and fix step 1.

## Files

| File | Role |
|------|------|
| `bridge.py` | Client (`toggle`, `stop`) and daemon (`daemon`). State machine, hidden claude via pexpect+pyte, paste worker |
| `tray.py` | Tray indicator (AyatanaAppIndicator3) and the editable overlay window; runs on system python |
| `xkeys.py` | X11: XTest key events via ctypes (no `xdotool key`/`type`, see NOTES) and modifier query |
| `evkeys.py` | Wayland: Shift+Insert via a `/dev/uinput` virtual keyboard and modifier query from `/dev/input` (ioctl) |
| `clipset.py` | Clipboard owner helper (GTK, always on X/XWayland): serves all text targets until someone else copies; `--primary` also owns PRIMARY |
| `start.sh` | Autostart launcher (adds `~/.local/bin` to PATH) |
| `icons/*.svg` | Tray icons per state |
| `install.sh` | One-shot installer |
| `NOTES.md` | Design decisions, pitfalls, debugging recipes (read before changing things) |

Runtime files (git-ignored): `state`, `pid`, `live.txt`, `final.txt`, `bridge.sock`, `daemon.lock`,
`bridge.log`, `tray.log`, `work/` (hidden claude's cwd and trust state).

## Daily use / ops

```bash
~/.local/share/claude-voice/venv/bin/python ~/.local/share/claude-voice/bridge.py toggle   # = hotkey
~/.local/share/claude-voice/venv/bin/python ~/.local/share/claude-voice/bridge.py stop     # quit daemon
~/.local/share/claude-voice/start.sh &                                                     # start
tail -f ~/.local/share/claude-voice/bridge.log
```

Always `stop` before testing code changes (a stale daemon keeps running old code).
When started from a shell that has desktop-app variables, unset `ANTHROPIC_BASE_URL`
(the daemon strips `CLAUDE*` and `ANTHROPIC_API_KEY` itself).

## Troubleshooting

- **Menu/tray works but no text appears**: the hidden claude is probably logged out. Check
  `claude auth status`; the hidden TUI shows "API Usage Billing" and no "hold space to speak" hint.
  Re-run `claude auth login --claudeai` (refresh token expires after a few days of inactivity).
  The daemon notifies "Dictation needs login" and logs the screen to `bridge.log`.
- **Empty transcripts**: logged as `empty transcript; screen:`; after two in a row the hidden claude is recycled.
- **Clipboard manager extension not starting**: check `gsettings get org.gnome.shell disable-user-extensions`.
- **Wayland: text is copied but not pasted**: see [Limits on Wayland](#limits-on-wayland).
- Dump the hidden claude's screen to the log: send `dump` to the socket (see NOTES).
