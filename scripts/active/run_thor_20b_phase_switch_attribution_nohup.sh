#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
PRESET="${1:-}"
STAGE="${2:-run}"
CONFIG="$ROOT/configs/experiments/thor_20b_phase_switch_attribution_v1.json"
RUN_DIR="$ROOT/data/protocol_v2/thor_20b_phase_switch_attribution_v1/$PRESET"

if [[ "$PRESET" != "quick" && "$PRESET" != "full" ]] || [[ "$STAGE" != "run" && "$STAGE" != "report" && "$STAGE" != "restore" ]]; then
  printf 'Usage: bash %s quick|full run|report|restore\n' "$0" >&2
  exit 2
fi
cd "$ROOT"
mkdir -p "$ROOT/logs"
if [[ "$STAGE" == "run" || "$STAGE" == "restore" ]] && [[ "$EUID" -ne 0 ]]; then
  printf '%s requires sudo -E.\n' "$STAGE" >&2
  exit 2
fi

if [[ "$STAGE" == "run" ]]; then
  COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_phase_switch_gate_v1.py run --config "$CONFIG" --preset "$PRESET" --run-dir "$RUN_DIR")
else
  COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_phase_switch_gate_v1.py "$STAGE" --config "$CONFIG" --preset "$PRESET" --run-dir "$RUN_DIR")
fi

STAMP="$(date +%Y%m%d_%H%M%S)_$$"
LOG="$ROOT/logs/thor_20b_phase_switch_attribution_${PRESET}_${STAGE}_${STAMP}.log"
nohup "${COMMAND[@]}" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" >"${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\n' "$PID" "$LOG" "$LOG"
[[ "$STAGE" == "run" || "$STAGE" == "restore" ]] && printf 'Graceful stop: sudo kill -TERM %s\n' "$PID"
