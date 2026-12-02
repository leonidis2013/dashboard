#!/bin/bash
# dashboard installer — turns a fresh Raspberry Pi OS Lite (64-bit) into the touch panel.
# Run on the Pi:  sudo /opt/dashboard/install.sh
# Safe to run again; it updates everything in place.
set -euo pipefail

DIR=/opt/dashboard
KIOSK_USER=panel
SRC="$(cd "$(dirname "$0")" && pwd)"

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

say "Installing packages"
apt-get update
CHROMIUM=chromium
apt-cache show chromium >/dev/null 2>&1 || CHROMIUM=chromium-browser
apt-get install -y git curl python3 cage "$CHROMIUM" wlr-randr
apt-get install -y wlopm || echo "wlopm not available: screen-off will use a black overlay instead"

if ! command -v docker >/dev/null; then
  say "Installing Docker"
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

say "Creating kiosk user '$KIOSK_USER'"
if ! id "$KIOSK_USER" >/dev/null 2>&1; then
  useradd -m -s /bin/bash "$KIOSK_USER"
  passwd -l "$KIOSK_USER" >/dev/null   # no password login; the screen auto-starts
fi
usermod -aG video,input,render,audio "$KIOSK_USER"

if [ "$SRC" != "$DIR" ]; then
  say "Copying files to $DIR"
  mkdir -p "$DIR"
  cp -a "$SRC"/. "$DIR"/
fi

say "Installing services"
install -m 0755 "$DIR/host/dashboard-hostd.py" /usr/local/bin/dashboard-hostd
install -m 0755 "$DIR/kiosk/start-kiosk.sh" /usr/local/bin/dashboard-start-kiosk
install -m 0644 "$DIR/systemd/dashboard-hostd.service" /etc/systemd/system/
install -m 0644 "$DIR/systemd/dashboard-kiosk.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable dashboard-hostd.service
systemctl restart dashboard-hostd.service

say "Building and starting the dashboard container"
(cd "$DIR" && docker compose up -d --build)

say "Boot tweaks (quiet console, no blinking cursor)"
CMDLINE=/boot/firmware/cmdline.txt
[ -f "$CMDLINE" ] || CMDLINE=/boot/cmdline.txt
for opt in consoleblank=0 logo.nologo vt.global_cursor_default=0; do
  grep -qw "$opt" "$CMDLINE" || sed -i "1 s/\$/ $opt/" "$CMDLINE"
done

systemctl set-default graphical.target
systemctl enable dashboard-kiosk.service
systemctl restart dashboard-kiosk.service

IP="$(hostname -I | awk '{print $1}')"
say "Done"
echo "Admin portal:  http://$IP:8080/admin   (set your password on first visit)"
echo "Reboot once to apply the boot tweaks."
