# claude-voice

System-wide voice dictation for Ubuntu (GNOME on **X11**) that reuses **Claude Code's built-in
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
- Final text is pasted once (Ctrl+V, or Ctrl+Shift+V in terminals) into the window that was
  focused when dictation started, and remains in the clipboard (works with clipboard managers).
- Second press while transcribing/pasting cancels. Singleton daemon (flock). Autostarts on login.
- Works while another app (Google Meet, ...) uses the microphone (PulseAudio/PipeWire share capture).

## Requirements

- Ubuntu 24.04 / GNOME 46, **X11 session** (uses XTest and X clipboard; not Wayland).
- Claude Code (`claude`) on `PATH` (usually `~/.local/bin/claude`), logged in with a **claude.ai
  subscription** (voice does not work with API-key billing).
- Microphone and network.
- apt: `python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 xclip xdotool wmctrl x11-utils pulseaudio-utils libnotify-bin`
- Python (venv): `pexpect`, `pyte` (see `requirements.txt`).
- The tray/overlay/clipboard helpers run on the **system** `/usr/bin/python3` (needs PyGObject);
  the daemon runs in the venv.

## Install

```bash
git clone <your-private-repo> ~/.local/share/claude-voice   # any path; re-run install.sh after moving
cd ~/.local/share/claude-voice && ./install.sh
```

`install.sh` installs apt packages, creates the venv, writes the hidden claude's settings,
creates the autostart entry and the GNOME hotkey. Then **once, by hand**:

```bash
cd ~/.local/share/claude-voice/work
claude          # /login (claude.ai), accept "trust this folder", then /exit
~/.local/share/claude-voice/start.sh &
```

If a user-level MCP server makes the hidden claude show a "New MCP server found" dialog, accept it
once in that same interactive run (or disable the server in `work/.claude/settings.local.json`
with `"disabledMcpjsonServers": ["name"]`). The daemon logs blocking dialogs to `bridge.log`.

## Files

| File | Role |
|------|------|
| `bridge.py` | Client (`toggle`, `stop`) and daemon (`daemon`). State machine, hidden claude via pexpect+pyte, paste worker |
| `tray.py` | Tray indicator (AyatanaAppIndicator3) and the editable overlay window; runs on system python |
| `xkeys.py` | XTest key events via ctypes (no `xdotool key`/`type`, see NOTES) and modifier query |
| `clipset.py` | Clipboard owner helper (GTK): serves all text targets until someone else copies |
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
- Dump the hidden claude's screen to the log: send `dump` to the socket (see NOTES).
