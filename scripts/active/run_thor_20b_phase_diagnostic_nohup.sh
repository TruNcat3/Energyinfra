#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
PRESET="${1:-}"
STAGE="${2:-}"
CONFIG="$ROOT/configs/experiments/thor_20b_phase_diagnostic_v1.json"
RUN_DIR="$ROOT/data/protocol_v2/thor_20b_phase_diagnostic_v1/$PRESET"

if [[ "$PRESET" != "quick" && "$PRESET" != "full" ]] || [[ "$STAGE" != "plan" && "$STAGE" != "sweep" && "$STAGE" != "report" && "$STAGE" != "restore" ]]; then
  printf 'Usage: bash %s quick|full plan|sweep|report|restore\n' "$0" >&2
  exit 2
fi
cd "$ROOT"
mkdir -p "$ROOT/logs"
if [[ "$STAGE" == "sweep" || "$STAGE" == "restore" ]] && [[ "$EUID" -ne 0 ]]; then
  printf '%s requires sudo -E.\n' "$STAGE" >&2
  exit 2
fi
if [[ "$STAGE" == "plan" ]] && [[ "$EUID" -eq 0 ]]; then
  printf '%s must run without sudo.\n' "$STAGE" >&2
  exit 2
fi

COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_phase_diagnostic_v1.py "$STAGE" --config "$CONFIG" --run-dir "$RUN_DIR" --preset "$PRESET")
STAMP="$(date +%Y%m%d_%H%M%S)_$$"
LOG="$ROOT/logs/thor_20b_phase_diagnostic_${PRESET}_${STAGE}_${STAMP}.log"
nohup "${COMMAND[@]}" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" >"${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\n' "$PID" "$LOG" "$LOG"
[[ "$STAGE" == "sweep" || "$STAGE" == "restore" ]] && printf 'Graceful stop: sudo kill -TERM %s\n' "$PID"
