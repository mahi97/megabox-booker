#!/bin/sh
# Optional helper: run the supervisor in a detached tmux session named "megabooker".
#   extras/tmux.sh            start (or say it is already running)
#   tmux attach -t megabooker watch it;  megabooker disarm  stop it
cd "$(dirname "$0")/.." || exit 1
tmux has-session -t megabooker 2>/dev/null && { echo "already running: tmux attach -t megabooker"; exit 0; }
tmux new-session -d -s megabooker ".venv/bin/megabooker --config config.toml arm"
echo "started: tmux attach -t megabooker"
