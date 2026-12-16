#!/bin/sh
set -eu

PROJECT_DIR=/home/deck/Documents/Sessions/madmax
GAME_DIR="/home/deck/.local/share/Steam/steamapps/common/Mad Max"
SAVE_FILE=/home/deck/.local/share/Steam/userdata/80988893/234140/remote/GameSave01.sav
STATE_DIR=${XDG_STATE_HOME:-$HOME/.local/state}/mad-max-companion
PID_FILE="$STATE_DIR/dashboard.pid"
PORT=8787

mkdir -p "$STATE_DIR"
LAN_IP=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([^ ]*\).*/\1/p' | awk '{print $1}')
if [ -z "$LAN_IP" ]; then
    LAN_IP=$(ip -4 -o addr show scope global 2>/dev/null | awk 'NR==1 {sub("/.*", "", $4); print $4}')
fi
LAN_IP=${LAN_IP:-127.0.0.1}

cleanup() {
    rm -f "$PID_FILE"
}
stop_server() {
    if [ "${SERVER_PID:-}" ]; then
        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
    fi
    cleanup
    exit 143
}
trap cleanup EXIT
trap stop_server HUP INT TERM
printf '\033]0;MAD MAX Companion\007\033[2J\033[H'
printf '\033[1;35m'
printf '%s\n' '███╗   ███╗ █████╗ ██████╗     ███╗   ███╗ █████╗ ██╗  ██╗'
printf '%s\n' '████╗ ████║██╔══██╗██╔══██╗    ████╗ ████║██╔══██╗╚██╗██╔╝'
printf '%s\n' '██╔████╔██║███████║██║  ██║    ██╔████╔██║███████║ ╚███╔╝ '
printf '%s\n' '██║╚██╔╝██║██╔══██║██║  ██║    ██║╚██╔╝██║██╔══██║ ██╔██╗ '
printf '%s\n' '██║ ╚═╝ ██║██║  ██║██████╔╝    ██║ ╚═╝ ██║██║  ██║██╔╝ ██╗'
printf '%s\n' '╚═╝     ╚═╝╚═╝  ╚═╝╚═════╝     ╚═╝     ╚═╝╚═╝  ╚═╝╚═╝  ╚═╝'
printf '\033[0m\n'
printf '\033[1;33m  COMPANION DASHBOARD\033[0m\n\n'
printf '  Local:   http://127.0.0.1:%s\n' "$PORT"
printf '  Network: http://%s:%s\n\n' "$LAN_IP" "$PORT"
printf '\033[2m  Keep this window open while using the companion.\n'
printf '  Closing this console stops the webserver.\033[0m\n\n'
printf '%s\n' '────────────────────────────────────────────────────────────'
printf '\n'
printf '%s\n' "Starting dashboard..."
printf '%s\n\n' '────────────────────────────────────────────────────────────'

printf '%s\n' "$$" > "$PID_FILE"
/usr/bin/python3 "$PROJECT_DIR/scrap_dashboard.py" "$GAME_DIR" "$SAVE_FILE" \
    --host 0.0.0.0 --port "$PORT" &
SERVER_PID=$!
wait "$SERVER_PID"
STATUS=$?
cleanup
exit "$STATUS"
