#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
STAGE="${1:-run}"
MODEL="${2:-$ROOT/models/moe_random_v1/Qwen3MoE-13B-A1.8B-random-v151936-Q4_K_M.gguf}"
RUN_DIR="${3:-$ROOT/data/protocol_v2/thor_moe_joint_dvfs_validation_v1/validation}"

if [[ "$STAGE" != "run" && "$STAGE" != "report" && "$STAGE" != "restore" ]]; then
  printf 'Stage must be run, report, or restore, got: %s\n' "$STAGE" >&2
  exit 2
fi
if [[ "$STAGE" == "run" && ! -f "$MODEL" ]]; then
  printf 'Model does not exist: %s\n' "$MODEL" >&2
  exit 2
fi
if [[ "$STAGE" != "report" && "$EUID" -ne 0 ]]; then
  printf 'This stage requires root hardware access. Run with sudo -E.\n' >&2
  exit 2
fi

mkdir -p "$ROOT/logs"
LOG="$ROOT/logs/thor_moe_joint_dvfs_validation_${STAGE}_$(date +%Y%m%d_%H%M%S)_$$.log"
cd "$ROOT"
COMMAND=("$ROOT/.venv-thor/bin/python" -u scripts/active/run_thor_moe_joint_dvfs_validation_v1.py
  "$STAGE" --model "$MODEL" --run-dir "$RUN_DIR")
nohup "${COMMAND[@]}" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" > "${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\nGraceful stop: sudo kill -TERM %s\n' \
  "$PID" "$LOG" "$LOG" "$PID"
