#!/bin/sh
set -eu

ENTRY="${NERCAR_ENTRY_FILE:-}"
MODE="${NERCAR_UI_MODE:-gui_vnc}"

if [ -z "$ENTRY" ] || [ ! -e "$ENTRY" ]; then
    echo "NERCAR_ENTRY_FILE is missing or does not exist: $ENTRY" >&2
    exit 2
fi

if [ "$MODE" = "headless_batch" ]; then
    if [ "$(id -u)" = "0" ] && command -v su >/dev/null 2>&1; then
        exec su -s /bin/sh simuser -c "\"$ENTRY\""
    fi
    exec "$ENTRY"
fi

if [ "$MODE" = "tui_ssh" ]; then
    SSH_PASS="${NERCAR_SSH_PASSWORD:-simuser123456}"
    echo "simuser:${SSH_PASS}" | chpasswd
    mkdir -p /run/sshd /tmp/ssh
    cat >/tmp/ssh/sshd_config <<EOF
Port 2222
ListenAddress 0.0.0.0
HostKey /etc/ssh/ssh_host_rsa_key
HostKey /etc/ssh/ssh_host_ed25519_key
PidFile /tmp/ssh/sshd.pid
PasswordAuthentication yes
PermitRootLogin no
AllowUsers simuser
UsePAM no
Subsystem sftp internal-sftp
ForceCommand /bin/sh -lc 'cd /workspace && exec "${ENTRY}"'
EOF
    exec /usr/sbin/sshd -D -e -f /tmp/ssh/sshd_config
fi

# Default: gui_vnc
VNC_PASS="${NERCAR_VNC_PASSWORD:-simuser123456}"
Xvfb :99 -screen 0 1600x900x24 -ac &
XVFB_PID=$!

cleanup() {
    kill -TERM "$XVFB_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

sleep 1
openbox &
x11vnc -display :99 -forever -shared -passwd "$VNC_PASS" -rfbport 5900 -quiet &

if [ "$(id -u)" = "0" ] && command -v su >/dev/null 2>&1; then
    su -s /bin/sh simuser -c "DISPLAY=:99 \"$ENTRY\""
else
    "$ENTRY"
fi
EXIT_CODE=$?
exit "$EXIT_CODE"
