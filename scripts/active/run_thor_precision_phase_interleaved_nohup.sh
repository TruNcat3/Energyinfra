#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG="$ROOT/configs/experiments/thor_precision_phase_interleaved_v1.json"
WORKER=0
if [[ "${1:-}" == "--worker" ]]; then
  WORKER=1
  shift
fi
PRESET="${1:-}"
STAGE="${2:-}"

if [[ "$PRESET" != "quick" && "$PRESET" != "full" ]] || [[ "$STAGE" != "run" && "$STAGE" != "report" && "$STAGE" != "restore" ]]; then
  printf 'Usage: sudo -E bash %s quick|full run|report|restore\n' "$0" >&2
  exit 2
fi
cd "$ROOT"
mkdir -p "$ROOT/logs"
if [[ "$STAGE" == "run" || "$STAGE" == "restore" ]] && [[ "$EUID" -ne 0 ]]; then
  printf '%s requires sudo -E.\n' "$STAGE" >&2
  exit 2
fi

if [[ "$WORKER" -eq 0 ]]; then
  LOG="$ROOT/logs/thor_precision_phase_interleaved_${PRESET}_${STAGE}_$(date +%Y%m%d_%H%M%S)_$$.log"
  nohup bash "$0" --worker "$PRESET" "$STAGE" >"$LOG" 2>&1 < /dev/null &
  PID=$!
  printf '%s\n' "$PID" >"$LOG.pid"
  printf 'Supervisor PID: %s\nLog: %s\nFollow: tail -f %s\nGraceful stop: sudo kill -TERM %s\n' "$PID" "$LOG" "$LOG" "$PID"
  exit 0
fi

run_precision() {
  local precision="$1"
  local model="$ROOT/models/precision_v1/Qwen2.5-7B-random-v152064-${precision}.gguf"
  local run_dir="$ROOT/data/protocol_v2/thor_precision_phase_interleaved_v1/${precision}/${PRESET}"
  [[ "$precision" == "Q4_K_M" ]] && model="$ROOT/models/precision_v1/Qwen2.5-7B-random-v152064-Q4_K_M_same_source.gguf"
  [[ -f "$model" ]] || { printf 'Missing model: %s\n' "$model" >&2; return 1; }
  local -a command
  if [[ "$STAGE" == "run" ]]; then
    local max_gap="${ENERGYINFRA_MAX_SAMPLE_GAP_S:-0.5}"
    [[ "$PRESET" == "full" && -z "${ENERGYINFRA_MAX_SAMPLE_GAP_S:-}" ]] && max_gap="5.0"
    command=(env ENERGYINFRA_MAX_SAMPLE_GAP_S="$max_gap" "$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_moe_phase_aware_serving_v3.py run --config "$CONFIG" --preset "$PRESET" --model "$model" --run-dir "$run_dir")
  else
    command=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_moe_phase_aware_serving_v3.py "$STAGE" --config "$CONFIG" --preset "$PRESET" --model "$model" --run-dir "$run_dir")
  fi
  printf 'Starting %s %s: %s\n' "$precision" "$STAGE" "$run_dir"
  "${command[@]}"
}

for precision in Q4_K_M Q5_K_M Q8_0; do
  run_precision "$precision"
done
printf 'Precision phase-interleaved %s complete.\n' "$STAGE"

