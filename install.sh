#!/bin/sh
# Installs claude-voice from wherever the repo is cloned; moving it later needs a re-run.
set -e
D="$(cd "$(dirname "$0")" && pwd)"
cd "$D"

echo "== system packages (needs sudo)"
sudo apt install -y python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 \
    xclip xdotool wmctrl x11-utils pulseaudio-utils libnotify-bin

if [ "$XDG_SESSION_TYPE" = wayland ]; then
    echo "== Wayland: virtual keyboard access for the logged-in user (/dev/uinput)"
    echo uinput | sudo tee /etc/modules-load.d/claude-voice-uinput.conf >/dev/null
    sudo modprobe uinput
    echo 'KERNEL=="uinput", GROUP="input", MODE="0660", TAG+="uaccess"' |
        sudo tee /etc/udev/rules.d/70-claude-voice-uinput.rules >/dev/null
    sudo udevadm control --reload-rules
    sudo udevadm trigger --name-match=uinput
fi

echo "== python venv"
python3 -m venv venv
./venv/bin/pip install -q -r requirements.txt

echo "== hidden claude working dir + voice settings"
mkdir -p work/.claude
cat > work/.claude/settings.local.json <<'JSON'
{
  "voice": {"enabled": true, "mode": "hold", "autoSubmit": false}
}
JSON

echo "== autostart"
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/claude-voice.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Claude voice dictation
Comment=Voice dictation bridge (tray icon, Ctrl+Super+V)
Exec=$D/start.sh
Terminal=false
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Delay=10
DESK

echo "== hotkey Ctrl+Super+V (GNOME custom shortcut)"
SCHEMA=org.gnome.settings-daemon.plugins.media-keys
BASE=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings
SLOT=claude-voice
gsettings set $SCHEMA.custom-keybinding:$BASE/$SLOT/ name 'Claude voice dictation'
gsettings set $SCHEMA.custom-keybinding:$BASE/$SLOT/ command "$D/venv/bin/python $D/bridge.py toggle"
gsettings set $SCHEMA.custom-keybinding:$BASE/$SLOT/ binding '<Primary><Super>v'
CUR=$(gsettings get $SCHEMA custom-keybindings)
case "$CUR" in
  *"$SLOT"*) ;;
  "@as []") gsettings set $SCHEMA custom-keybindings "['$BASE/$SLOT/']" ;;
  *) gsettings set $SCHEMA custom-keybindings "$(echo "$CUR" | sed "s|]\$|, '$BASE/$SLOT/']|")" ;;
esac

cat <<MSG

Done. Two manual one-time steps remain (see README):
  1. cd $D/work && claude   -> /login (claude.ai subscription), accept the folder-trust dialog, /exit
  2. Start now:  $D/start.sh &   (or log out and in)
MSG
