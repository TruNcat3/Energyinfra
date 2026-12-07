#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "$EUID" -ne 0 || $# -eq 0 ]]; then
  printf 'Usage: sudo -E bash %s validate|profile-pair --run-dir PATH [--preset quick|full] [--profiler nsys|ncu]\n' "$0" >&2
  exit 2
fi
STAGE="$1"
shift
case "$STAGE" in validate|profile-pair) ;; *) printf 'Expected validate or profile-pair\n' >&2; exit 2;; esac
mkdir -p "$ROOT/logs"
LOG="$ROOT/logs/phase_${STAGE}_$(date +%Y%m%d_%H%M%S)_$$.log"
cd "$ROOT"
nohup "$ROOT/.venv-thor/bin/python" -u scripts/active/run_phase_validation_v1.py "$STAGE" "$@" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" > "${LOG%.log}.pid"
printf 'PID: %s\nLog: %s\nFollow: tail -f %q\nGraceful stop: sudo kill -TERM %s\n' "$PID" "$LOG" "$LOG" "$PID"
if [[ "$STAGE" == profile-pair ]]; then
  printf 'Profiles run sequentially. This supervisor forwards TERM to the Python capture worker.\n'
fi
