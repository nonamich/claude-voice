#!/bin/sh
# Launcher used by autostart: make sure `claude` is on PATH, then run the daemon.
export PATH="$HOME/.local/bin:$PATH"
exec "$HOME/.local/share/claude-voice/venv/bin/python" "$HOME/.local/share/claude-voice/bridge.py" daemon
