#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-$ROOT/.venv-thor/bin/python}"
MODEL="${ENERGYINFRA_MODEL:-$ROOT/models/gguf/EnergyInfra-random-Qwen2.5-7B-Q4_K_M.gguf}"
LOG_DIR="${ENERGYINFRA_LOG_DIR:-$ROOT/logs}"
mkdir -p "$LOG_DIR" "$(dirname "$MODEL")"

if [[ -f "$MODEL" ]]; then
    echo "model already exists: $MODEL"
    exit 0
fi

STAMP="$(date '+%Y%m%d_%H%M%S')"
LOG="$LOG_DIR/create_random_qwen2_7b_${STAMP}.log"
PID_FILE="$LOG_DIR/create_random_qwen2_7b.pid"

nohup setsid env PYTHONUNBUFFERED=1 "$PYTHON" scripts/create_random_gguf.py \
    --preset qwen2-7b \
    --output "$MODEL" \
    "$@" >"$LOG" 2>&1 < /dev/null &

PID=$!
printf '%s\n' "$PID" > "$PID_FILE"
printf 'started model generation\npid=%s\nmodel=%s\nlog=%s\n' \
    "$PID" "$MODEL" "$LOG"
printf 'monitor: tail -f %s\n' "$LOG"
