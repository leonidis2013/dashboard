#!/bin/bash
# Runs inside Cage as the kiosk user: waits for the dashboard service, applies
# rotation, then starts Chromium on the launcher. Cage restarts when Chromium exits.
set -u
URL="http://127.0.0.1:8080/"

for _ in $(seq 1 180); do
  curl -fs -o /dev/null "${URL}api/kiosk" && break
  sleep 1
done

SETTINGS="$(curl -fs "${URL}api/kiosk" || echo '{}')"
ROTATION="$(echo "$SETTINGS" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("rotation",0))' 2>/dev/null || echo 0)"
OUTPUT="$(echo "$SETTINGS" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("output",""))' 2>/dev/null || true)"
if [ -z "$OUTPUT" ] && command -v wlr-randr >/dev/null; then
  OUTPUT="$(wlr-randr 2>/dev/null | awk 'NR==1{print $1}')"
fi
if [ "${ROTATION:-0}" != "0" ] && [ -n "$OUTPUT" ] && command -v wlr-randr >/dev/null; then
  # Touch input follows the output transform under wlroots, so taps stay aligned.
  wlr-randr --output "$OUTPUT" --transform "$ROTATION" || true
fi

# Start Chromium's own binary, not the /usr/bin/chromium wrapper. The wrapper adds every
# file in /etc/chromium.d, and Raspberry Pi OS puts desktop defaults there that hurt a
# kiosk: --force-renderer-accessibility (keeps a second copy of every page in sync and
# makes busy pages slow), --enable-remote-extensions and an empty --load-extension.
# Everything the panel needs is listed below instead, so it doesn't change with OS updates.
BROWSER=""
for b in /usr/lib/chromium/chromium /usr/lib/chromium-browser/chromium-browser; do
  [ -x "$b" ] && BROWSER="$b" && break
done
[ -n "$BROWSER" ] || BROWSER="$(command -v chromium || command -v chromium-browser)"
PROFILE="$HOME/.config/dashboard-chromium"
# Clear the "Chromium didn't shut down correctly" state after power loss.
sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"[^"]*"/"exit_type":"Normal"/' \
  "$PROFILE/Default/Preferences" 2>/dev/null || true

# /dev/shm on the Pi is large enough for Chromium's shared memory; fall back to /tmp if not.
SHM_FLAG=""
[ "$(findmnt -bnr -o avail -T /dev/shm 2>/dev/null || echo 0)" -lt 268435456 ] && SHM_FLAG="--disable-dev-shm-usage"
# What the wrapper would have set that still matters.
export CHROME_WRAPPER=/usr/bin/chromium CHROME_DESKTOP=chromium.desktop

exec "$BROWSER" \
  --kiosk "$URL" \
  --ozone-platform=wayland \
  --use-angle=gles \
  --enable-gpu-rasterization \
  --disable-extensions \
  --user-data-dir="$PROFILE" \
  --remote-debugging-port=9222 \
  --remote-debugging-address=127.0.0.1 \
  --noerrdialogs --no-first-run --no-default-browser-check --disable-infobars \
  --disable-session-crashed-bubble --disable-translate \
  --disable-pinch --overscroll-history-navigation=0 \
  --disable-features=Translate,TouchpadOverscrollHistoryNavigation,OverscrollHistoryNavigation,OptimizationGuideModelDownloading,OptimizationHintsFetching,OptimizationTargetPrediction,OptimizationGuideOnDeviceModel,MediaRouter \
  --disable-background-networking --disable-component-update --disable-pings \
  --disable-breakpad --disable-sync \
  --password-store=basic \
  --autoplay-policy=no-user-gesture-required \
  --check-for-update-interval=31536000 \
  --simulate-outdated-no-au='Tue, 31 Dec 2099 23:59:59 GMT' \
  $SHM_FLAG
