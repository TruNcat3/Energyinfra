#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG="$ROOT/configs/experiments/thor_20b_p2_batch_slo_sensitivity_v1.json"
PRESET="${1:-}"
STAGE="${2:-}"
RUN_DIR="$ROOT/data/protocol_v2/thor_20b_p2_batch_slo_sensitivity_v1/$PRESET"
SOURCE_DIR="$ROOT/data/protocol_v2/thor_20b_p2_batch_interleaved_v1/$PRESET"

if [[ "$PRESET" != "quick" && "$PRESET" != "full" ]] || [[ "$STAGE" != "report" ]]; then
  printf 'Usage: bash %s quick|full report\n' "$0" >&2
  exit 2
fi
cd "$ROOT"
mkdir -p "$ROOT/logs"
COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_concurrent_phase_admission_v1.py report
  --config "$CONFIG" --preset "$PRESET" --run-dir "$RUN_DIR" --source-run-dir "$SOURCE_DIR")

STAMP="$(date +%Y%m%d_%H%M%S)_$$"
LOG="$ROOT/logs/thor_20b_p2_batch_slo_sensitivity_${PRESET}_${STAGE}_${STAMP}.log"
nohup "${COMMAND[@]}" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" >"${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\n' "$PID" "$LOG" "$LOG"
