#!/bin/sh
# Install Glide for the current user: udev rule (needs sudo once), app in ~/.local, menu entry.
set -e
here="$(cd "$(dirname "$0")" && pwd)"
app="${here}/Glide"                       # the PyInstaller folder next to this script
[ -x "$app/Glide" ] || { echo "Glide/ folder not found next to install.sh"; exit 1; }

sudo cp "$here/70-glide.rules" /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger
sudo modprobe uinput 2>/dev/null || true

dest="${HOME}/.local/share/glide"
rm -rf "$dest" && mkdir -p "$dest" && cp -r "$app/." "$dest/"
mkdir -p "${HOME}/.local/bin" "${HOME}/.local/share/applications"
ln -sf "$dest/Glide" "${HOME}/.local/bin/glide"
cat > "${HOME}/.local/share/applications/glide.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Glide
Comment=Mouse settings: DPI, buttons, lighting, macros
Exec=${dest}/Glide
Categories=Settings;HardwareSettings;
DESK
echo "Installed. Replug the receiver once, then start Glide from the app menu or run: glide"
