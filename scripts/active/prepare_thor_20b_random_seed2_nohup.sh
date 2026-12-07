#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG="$ROOT/configs/models/qwen2.5_20b_random_seed2_v1.json"
mkdir -p "$ROOT/logs"
STAMP="$(date +%Y%m%d_%H%M%S)_$$"
LOG="$ROOT/logs/thor_20b_random_seed2_prepare_${STAMP}.log"
COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/prepare_thor_random_qwen_scale_v1.py --config "$CONFIG" --threads 4)
setsid nohup "${COMMAND[@]}" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" >"${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\n' "$PID" "$LOG" "$LOG"
printf 'Graceful stop: kill -TERM %s\n' "$PID"
