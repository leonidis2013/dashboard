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

BROWSER="$(command -v chromium || command -v chromium-browser)"
PROFILE="$HOME/.config/dashboard-chromium"
# Clear the "Chromium didn't shut down correctly" state after power loss.
sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"[^"]*"/"exit_type":"Normal"/' \
  "$PROFILE/Default/Preferences" 2>/dev/null || true

exec "$BROWSER" \
  --kiosk "$URL" \
  --ozone-platform=wayland \
  --user-data-dir="$PROFILE" \
  --remote-debugging-port=9222 \
  --remote-debugging-address=127.0.0.1 \
  --noerrdialogs --no-first-run --disable-infobars \
  --disable-session-crashed-bubble --disable-translate \
  --disable-pinch --overscroll-history-navigation=0 \
  --disable-features=Translate,TouchpadOverscrollHistoryNavigation,OverscrollHistoryNavigation \
  --password-store=basic \
  --autoplay-policy=no-user-gesture-required \
  --check-for-update-interval=31536000 \
  --simulate-outdated-no-au='Tue, 31 Dec 2099 23:59:59 GMT'
