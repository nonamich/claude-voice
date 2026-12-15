#!/bin/sh
# Launcher used by autostart: make sure `claude` is on PATH, then run the daemon.
export PATH="$HOME/.local/bin:$PATH"
D="$(cd "$(dirname "$0")" && pwd)"
exec "$D/venv/bin/python" "$D/bridge.py" daemon
