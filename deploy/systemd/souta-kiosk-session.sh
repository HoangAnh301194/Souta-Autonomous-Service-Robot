#!/usr/bin/env bash
set -euo pipefail

# Dedicated X11 kiosk session for Souta Product Mode (M4.4).
# Keeps the X11 background pure black with no Ubuntu Desktop, dock, taskbar,
# or notifications. souta-robot.service remains the single owner of the kiosk.

xset s off -dpms s noblank >/dev/null 2>&1 || true
if command -v xsetroot >/dev/null 2>&1; then
    xsetroot -solid "#000000" >/dev/null 2>&1 || true
fi

# Publish display env to user systemd so souta-robot.service can attach PyQt5.
if command -v dbus-update-activation-environment >/dev/null 2>&1; then
    dbus-update-activation-environment --systemd DISPLAY XAUTHORITY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS >/dev/null 2>&1 || true
fi

# Hold the X11 session open cleanly until GDM/systemd ends it.
# Do NOT spawn a second kiosk instance here — souta-robot.service owns it.
cleanup() {
    exit 0
}
trap cleanup SIGTERM SIGINT SIGHUP

while true; do
    sleep 60 &
    wait $! || true
done
