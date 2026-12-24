#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
PRESET="${1:-}"
STAGE="${2:-}"
CONFIG="$ROOT/configs/experiments/thor_capacity_trace_reconciliation_v2.json"
RUN_DIR="$ROOT/data/protocol_v2/thor_capacity_trace_reconciliation_v2/$PRESET"

if [[ "$PRESET" != "quick" && "$PRESET" != "full" ]] || [[ "$STAGE" != "run" && "$STAGE" != "report" && "$STAGE" != "restore" ]]; then
  printf 'Usage: sudo -E bash %s quick|full run|report|restore\n' "$0" >&2
  exit 2
fi
cd "$ROOT"
if [[ "$STAGE" == "run" || "$STAGE" == "restore" ]]; then
  if [[ "$EUID" -ne 0 ]]; then
    printf '%s requires sudo -E.\n' "$STAGE" >&2
    exit 2
  fi
  PROFILER_PROCESSES=$(ps -eo pid=,user=,args= | awk '$3 ~ /(^|\/)(ncu|nsight-compute|nv-nsight-cu-cli|TreeLauncher)/ {print}')
  if [[ -n "$PROFILER_PROCESSES" ]]; then
    printf 'GPU profiler processes are active. Stop them before a power campaign:\n%s\n' "$PROFILER_PROCESSES" >&2
    exit 3
  fi
fi
mkdir -p "$ROOT/logs"
if [[ "$STAGE" == "run" ]]; then
  MAX_GAP="${ENERGYINFRA_MAX_SAMPLE_GAP_S:-0.5}"
  COMMAND=(env ENERGYINFRA_MAX_SAMPLE_GAP_S="$MAX_GAP" "$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_concurrent_phase_admission_v1.py run --config "$CONFIG" --preset "$PRESET" --run-dir "$RUN_DIR")
else
  COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_concurrent_phase_admission_v1.py "$STAGE" --config "$CONFIG" --preset "$PRESET" --run-dir "$RUN_DIR")
fi
STAMP="$(date +%Y%m%d_%H%M%S)_$$"
LOG="$ROOT/logs/thor_capacity_trace_reconciliation_${PRESET}_${STAGE}_${STAMP}.log"
nohup "${COMMAND[@]}" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" >"${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\n' "$PID" "$LOG" "$LOG"
printf 'Graceful stop: sudo kill -TERM %s\n' "$PID"
