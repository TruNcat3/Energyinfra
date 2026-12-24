#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
STAGE="${1:-}"
PHASE="${2:-pilot}"
CONFIG="configs/experiments/thor_slo_capacity_frontier_saturation_v3.json"

if [[ "$STAGE" != "prepare" && "$STAGE" != "run" && "$STAGE" != "report" ]]; then
  printf 'Usage: bash %s prepare|run|report pilot|refine|confirm|strict_confirm\n' "$0" >&2
  exit 2
fi
if [[ "$PHASE" != "pilot" && "$PHASE" != "refine" && "$PHASE" != "confirm" && "$PHASE" != "strict_confirm" ]]; then
  printf 'Phase must be pilot, refine, confirm, or strict_confirm.\n' >&2
  exit 2
fi
if [[ "$STAGE" == "run" && "$EUID" -ne 0 ]]; then
  printf 'Run with sudo -E so hardware state can be controlled and restored.\n' >&2
  exit 2
fi
if [[ "$STAGE" != "run" && "$EUID" -eq 0 ]]; then
  printf '%s must run without sudo.\n' "$STAGE" >&2
  exit 2
fi

cd "$ROOT"
if [[ "$STAGE" == "run" ]]; then
  # GPU profilers can pause/reschedule CUDA work and interrupt tegrastats.
  # Refuse to start a campaign while a profiler is active anywhere on Thor.
  PROFILER_PROCESSES=$(ps -eo pid=,user=,args= | awk '$3 ~ /(^|\/)(ncu|nsight-compute|nv-nsight-cu-cli|TreeLauncher)/ {print}')
  if [[ -n "$PROFILER_PROCESSES" ]]; then
    printf 'GPU profiler processes are active. Stop them before a power campaign:\n%s\n' "$PROFILER_PROCESSES" >&2
    exit 3
  fi
  # Check the actual frozen path before spawning a hardware campaign.
  "$ROOT/.venv-thor/bin/python" - "$CONFIG" "$PHASE" <<'PY'
import json
import sys
from pathlib import Path
from scripts.active.thor_model_storage_v1 import check_staged_model

config = json.loads(Path(sys.argv[1]).read_text())
protocol = Path(config["output_dir"]) / sys.argv[2] / "serving" / "protocol.json"
if not protocol.is_file():
    sys.exit(f"Missing {protocol}. Run prepare {sys.argv[2]} without sudo first.")
try:
    check_staged_model(Path(json.loads(protocol.read_text())["model"]["path"]))
except RuntimeError as exc:
    sys.exit(str(exc))
PY
fi
mkdir -p "$ROOT/logs"
LOG="$ROOT/logs/thor_slo_capacity_frontier_saturation_v3_${STAGE}_${PHASE}_$(date +%Y%m%d_%H%M%S)_$$.log"
nohup "$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_slo_capacity_frontier_v1.py \
  "$STAGE" --phase "$PHASE" --config "$CONFIG" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" > "${LOG%.log}.pid"
KILL="kill -TERM $PID"
if [[ "$EUID" -eq 0 ]]; then KILL="sudo kill -TERM $PID"; fi
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\nGraceful stop: %s\n' \
  "$PID" "$LOG" "$LOG" "$KILL"
