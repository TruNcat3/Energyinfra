#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${ROOT}/.venv-thor/bin/python"
CONFIG="${ROOT}/configs/models/qwen2.5_20b_random_full_v1.json"
OUTPUT="/mnt/v80-nas2/EnergyInfra/models/scale_v3/Qwen2.5-20B-random-v152064-Q4_K_M.gguf"
LOG_DIR="${ROOT}/logs"
mkdir -p "$LOG_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="$LOG_DIR/thor_20b_random_prepare_${STAMP}_$$.log"

if [[ ! -x "$PY" ]]; then
  echo "Missing Thor Python environment: $PY" >&2
  exit 1
fi
if [[ ! -f "$CONFIG" ]]; then
  echo "Missing model config: $CONFIG" >&2
  exit 1
fi

nohup "$PY" -u scripts/active/prepare_thor_random_qwen_scale_v1.py \
  --config "$CONFIG" \
  --output "$OUTPUT" >"$LOG" 2>&1 </dev/null &
PID=$!
echo "$PID" >"$LOG.pid"
echo "PID: $PID"
echo "Log: $LOG"
echo "Follow: tail -f $LOG"
echo "Graceful stop: kill -TERM $PID"
