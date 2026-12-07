#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${ROOT}/.venv-thor/bin/python"
RUNNER="${ROOT}/scripts/active/run_thor_fixed_trace_serving_v1.py"
PREPARE="${ROOT}/scripts/active/prepare_thor_model_scale_long_trace_v1.py"
WORKER=0
if [[ "${1:-}" == "--worker" ]]; then WORKER=1; shift; fi
STAGE="${1:-}"
case "$STAGE" in
  prepare|run|report|restore) ;;
  *) echo "Usage: sudo -E bash $0 prepare|run|report|restore" >&2; exit 2 ;;
esac

cd "$ROOT"
export PYTHONUNBUFFERED=1
CONFIGS=(
  configs/experiments/thor_model_scale_1p5b_long_trace_v1.json
  configs/experiments/thor_model_scale_3b_long_trace_v1.json
  configs/experiments/thor_model_scale_7b_long_trace_v1.json
  configs/experiments/thor_model_scale_14b_long_trace_v1.json
)

if [[ $WORKER -eq 1 ]]; then
  if [[ "$STAGE" == "prepare" ]]; then
    "$PY" -u "$PREPARE"
    exit 0
  fi
  for CONFIG in "${CONFIGS[@]}"; do
    echo "Starting ${STAGE}: ${CONFIG}"
    "$PY" -u "$RUNNER" "$STAGE" --config "$CONFIG"
  done
  exit 0
fi

if [[ "$STAGE" == "prepare" ]]; then
  "$PY" -u "$PREPARE"
  exit 0
fi
if [[ $EUID -ne 0 ]]; then
  echo "Run serving stages with sudo -E; hardware control requires root." >&2
  exit 1
fi
mkdir -p "$ROOT/logs"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="$ROOT/logs/thor_model_scale_long_trace_${STAGE}_${STAMP}_$$.log"
nohup bash "$0" --worker "$STAGE" >"$LOG" 2>&1 </dev/null &
PID=$!
echo "$PID" >"$LOG.pid"
echo "Supervisor PID: $PID"
echo "Log: $LOG"
echo "Follow: tail -f $LOG"
echo "Graceful stop: sudo kill -TERM $PID"
