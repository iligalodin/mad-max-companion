#!/bin/sh
set -eu

PROJECT_DIR=/home/deck/Documents/Sessions/madmax
PID_FILE=${XDG_STATE_HOME:-$HOME/.local/state}/mad-max-companion/dashboard.pid

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    :
else
    rm -f "$PID_FILE"
    /usr/bin/konsole --separate --title "MAD MAX Companion" --workdir "$PROJECT_DIR" \
        -e "$PROJECT_DIR/companion_console.sh" >/dev/null 2>&1 &
fi

exec "$@"
