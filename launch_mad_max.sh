#!/bin/sh
set -eu

PROJECT_DIR=/home/deck/Documents/Sessions/madmax
GAME_DIR="/home/deck/.local/share/Steam/steamapps/common/Mad Max"
SAVE_FILE=/home/deck/.local/share/Steam/userdata/80988893/234140/remote/GameSave01.sav
LOG_DIR=${XDG_STATE_HOME:-$HOME/.local/state}/mad-max-companion

mkdir -p "$LOG_DIR"
if ! pgrep -f '[s]crap_dashboard.py .*/Mad Max ' >/dev/null 2>&1; then
    nohup /usr/bin/python3 "$PROJECT_DIR/scrap_dashboard.py" "$GAME_DIR" "$SAVE_FILE" \
        --host 0.0.0.0 --port 8787 >>"$LOG_DIR/dashboard.log" 2>&1 &
fi

exec "$@"
