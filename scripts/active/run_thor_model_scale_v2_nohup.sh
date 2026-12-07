#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$ROOT/scripts/active/run_thor_model_scale_v2_nohup.sh"
PY="$ROOT/.venv-thor/bin/python"
WORKER=0
if [[ "${1:-}" == "--worker" ]]; then WORKER=1; shift; fi
STAGE="${1:-}"
case "$STAGE" in
  prepare|quick|pilot) ;;
  *) printf 'Usage: sudo -E bash %s prepare|quick|pilot\n' "$SCRIPT" >&2; exit 2 ;;
esac

cd "$ROOT"
export PYTHONUNBUFFERED=1
MODELS=(1p5b 3b 7b 14b)
MODEL_CONFIG_1p5b="configs/experiments/thor_model_scale_1p5b_pilot_v2.json"
MODEL_CONFIG_3b="configs/experiments/thor_model_scale_3b_pilot_v2.json"
MODEL_CONFIG_7b="configs/experiments/thor_model_scale_7b_pilot_v2.json"
MODEL_CONFIG_14b="configs/experiments/thor_model_scale_14b_pilot_v2.json"
RUN_ROOT="data/protocol_v2/thor_model_scale_v2b"

if [[ $WORKER -eq 1 ]]; then
  if [[ "$STAGE" == "prepare" ]]; then
    for SIZE in 1p5b 3b; do
      printf '\nPreparing random %s model; no hardware controls or inference.\n' "$SIZE"
      MODEL_FILE_SIZE="$SIZE"
      if [[ "$SIZE" == "1p5b" ]]; then MODEL_FILE_SIZE="1.5b"; fi
      "$PY" -u scripts/active/prepare_thor_random_qwen_scale_v1.py \
        --config "configs/models/qwen2.5_${MODEL_FILE_SIZE}_random_full_v1.json"
    done
    exit 0
  fi
  for SIZE in "${MODELS[@]}"; do
    MODEL_CONFIG_VAR="MODEL_CONFIG_${SIZE}"
    MODEL_CONFIG="${!MODEL_CONFIG_VAR}"
    printf '\nStarting matched %s %s campaign.\n' "$SIZE" "$STAGE"
    "$PY" -u scripts/active/run_cpu_floor_v1.py run \
      --config "$MODEL_CONFIG" --preset "$([[ "$STAGE" == "quick" ]] && printf quick || printf pilot)" \
      --run-dir "$RUN_ROOT/${SIZE}_$([[ "$STAGE" == "quick" ]] && printf quick || printf pilot)"
  done
  exit 0
fi

if [[ $EUID -ne 0 ]]; then
  printf '%s\n' 'Use sudo -E; preparation and hardware pilot are serialized.' >&2
  exit 1
fi
mkdir -p "$ROOT/logs"
LOG="$ROOT/logs/thor_model_scale_v2_${STAGE}_$(date +%Y%m%d_%H%M%S)_$$.log"
nohup bash "$SCRIPT" --worker "$STAGE" >"$LOG" 2>&1 </dev/null &
PID=$!
printf '%s\n' "$PID" >"$LOG.pid"
printf 'Supervisor PID: %s\nLog: %s\nFollow: tail -f %s\nGraceful stop: sudo kill -TERM %s\n' "$PID" "$LOG" "$LOG" "$PID"
