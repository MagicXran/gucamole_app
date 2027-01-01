#!/bin/sh
set -eu

ENTRY="${NERCAR_ENTRY_FILE:-}"
MODE="${NERCAR_UI_MODE:-gui_vnc}"

if [ -z "$ENTRY" ] || [ ! -e "$ENTRY" ]; then
    echo "NERCAR_ENTRY_FILE is missing or does not exist: $ENTRY" >&2
    exit 2
fi

if [ "$MODE" = "headless_batch" ]; then
    exec "$ENTRY"
fi

Xvfb :99 -screen 0 1600x900x24 -ac &
XVFB_PID=$!

cleanup() {
    kill -TERM "$XVFB_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

sleep 1
openbox &
x11vnc -display :99 -forever -shared -nopw -rfbport 5900 -quiet &

"$ENTRY"
EXIT_CODE=$?
exit "$EXIT_CODE"
