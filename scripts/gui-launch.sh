#!/usr/bin/env bash
# Desktop/menu launcher for the GUI. Starts it through the systemd user service (keeps
# the MemoryMax guard and nightly restart), or raises the window if it is already running.
set -u
TITLE="Weather Station Monitor"
if systemctl --user is-active --quiet weather_gui; then
    wmctrl -a "$TITLE" 2>/dev/null || true
    exit 0
fi
if ! systemctl --user start weather_gui; then
    notify-send -i dialog-error "Weather Station" \
        "weather_gui failed to start. See: journalctl --user -u weather_gui" 2>/dev/null
    exit 1
fi
