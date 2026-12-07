#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${ROOT}/.venv-thor/bin/python"
CONFIG="${ROOT}/configs/experiments/thor_model_scale_20b_slo_sensitivity_v1.json"
WORKER=0
if [[ "${1:-}" == "--worker" ]]; then WORKER=1; shift; fi
STAGE="${1:-}"
case "$STAGE" in
  quick|pilot) ;;
  *) echo "Usage: sudo -E bash $0 quick|pilot" >&2; exit 2 ;;
esac

cd "$ROOT"
export PYTHONUNBUFFERED=1
RUN_DIR="data/protocol_v2/thor_model_scale_v3/20b_slo_sensitivity_${STAGE}"
if [[ $WORKER -eq 1 ]]; then
  exec "$PY" -u scripts/active/run_cpu_floor_v1.py run \
    --config "$CONFIG" --preset "$STAGE" --run-dir "$RUN_DIR"
fi
if [[ $EUID -ne 0 ]]; then
  echo "Hardware control requires root. Run with sudo -E." >&2
  exit 1
fi
mkdir -p "$ROOT/logs"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="$ROOT/logs/thor_20b_slo_sensitivity_${STAGE}_${STAMP}_$$.log"
nohup bash "$0" --worker "$STAGE" >"$LOG" 2>&1 </dev/null &
PID=$!
echo "$PID" >"$LOG.pid"
echo "Supervisor PID: $PID"
echo "Log: $LOG"
echo "Follow: tail -f $LOG"
echo "Graceful stop: sudo kill -TERM $PID"
