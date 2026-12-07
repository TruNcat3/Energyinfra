#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
PRESET="${1:-}"
STAGE="${2:-}"
EXPERIMENT="$ROOT/configs/experiments/thor_ttft_tail_attribution_v1.json"
RUN_DIR="$ROOT/data/protocol_v2/thor_ttft_tail_attribution_v2/$PRESET"

if [[ "$PRESET" != "quick" && "$PRESET" != "full" ]] || [[ "$STAGE" != "prepare" && "$STAGE" != "run" && "$STAGE" != "report" && "$STAGE" != "analyze" ]]; then
  printf 'Usage: bash %s quick|full prepare|run|report|analyze\n' "$0" >&2
  exit 2
fi
cd "$ROOT"
mkdir -p "$ROOT/logs"
if [[ "$STAGE" == "run" && "$EUID" -ne 0 ]]; then
  printf 'Run with sudo -E so hardware state can be controlled and restored.\n' >&2
  exit 2
fi
if [[ "$STAGE" != "run" && "$EUID" -eq 0 ]]; then
  printf '%s must run without sudo.\n' "$STAGE" >&2
  exit 2
fi

if [[ "$STAGE" == "run" ]]; then
  MAX_GAP="${ENERGYINFRA_MAX_SAMPLE_GAP_S:-0.5}"
  [[ "$PRESET" == "full" && -z "${ENERGYINFRA_MAX_SAMPLE_GAP_S:-}" ]] && MAX_GAP="5.0"
  COMMAND=(env ENERGYINFRA_MAX_SAMPLE_GAP_S="$MAX_GAP" "$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_joint_serving_stage1b_v1.py run --config "$EXPERIMENT" --preset "$PRESET" --run-dir "$RUN_DIR")
elif [[ "$STAGE" == "analyze" ]]; then
  COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/analyze_thor_ttft_tail_attribution_v1.py --config "$EXPERIMENT" --preset "$PRESET" --run-dir "$RUN_DIR")
else
  COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_joint_serving_stage1b_v1.py "$STAGE" --config "$EXPERIMENT" --preset "$PRESET" --run-dir "$RUN_DIR")
fi

STAMP="$(date +%Y%m%d_%H%M%S)_$$"
LOG="$ROOT/logs/thor_ttft_tail_attribution_${PRESET}_${STAGE}_${STAMP}.log"
nohup "${COMMAND[@]}" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" >"${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\n' "$PID" "$LOG" "$LOG"
[[ "$STAGE" == "run" ]] && printf 'Graceful stop: sudo kill -TERM %s\n' "$PID"
