#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG="$ROOT/configs/experiments/thor_20b_admission_frontier_v1.json"
PRESET="${1:-}"
STAGE="${2:-}"
RUN_DIR="$ROOT/data/protocol_v2/thor_20b_admission_frontier_v1/$PRESET"

if [[ "$PRESET" != "quick" && "$PRESET" != "full" ]] || [[ "$STAGE" != "run" && "$STAGE" != "report" && "$STAGE" != "restore" ]]; then
  printf 'Usage: sudo -E bash %s quick|full run|report|restore\n' "$0" >&2
  exit 2
fi
cd "$ROOT"
mkdir -p "$ROOT/logs"
if [[ "$STAGE" == "run" && "$EUID" -ne 0 ]]; then
  printf 'The hardware run requires sudo -E.\n' >&2
  exit 2
fi
if [[ "$STAGE" != "run" && "$EUID" -eq 0 ]]; then
  printf '%s should run without sudo.\n' "$STAGE" >&2
  exit 2
fi

if [[ "$STAGE" == "run" ]]; then
  MAX_GAP="${ENERGYINFRA_MAX_SAMPLE_GAP_S:-0.5}"
  [[ "$PRESET" == "full" && -z "${ENERGYINFRA_MAX_SAMPLE_GAP_S:-}" ]] && MAX_GAP="5.0"
  COMMAND=(env ENERGYINFRA_MAX_SAMPLE_GAP_S="$MAX_GAP" "$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_20b_admission_control_v1.py run \
    --config "$CONFIG" --preset "$PRESET" --run-dir "$RUN_DIR")
else
  COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_20b_admission_control_v1.py "$STAGE" \
    --config "$CONFIG" --preset "$PRESET" --run-dir "$RUN_DIR")
fi

STAMP="$(date +%Y%m%d_%H%M%S)_$$"
LOG="$ROOT/logs/thor_20b_admission_frontier_${PRESET}_${STAGE}_${STAMP}.log"
nohup "${COMMAND[@]}" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" >"${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\n' "$PID" "$LOG" "$LOG"
[[ "$STAGE" == "run" ]] && printf 'Graceful stop: sudo kill -TERM %s\n' "$PID"
