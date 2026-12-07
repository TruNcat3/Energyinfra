#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "$EUID" -ne 0 || $# -lt 3 ]]; then
  printf 'Usage: sudo -E bash %s nsys|ncu prefill|decode --run-dir PATH [--point NAME] [--prompt-tokens N]\n' "$0" >&2
  exit 2
fi
TOOL="$1"
PHASE="$2"
shift 2
case "$TOOL" in nsys|ncu) ;; *) printf 'Unknown profiler\n' >&2; exit 2;; esac
case "$PHASE" in prefill|decode) ;; *) printf 'Unknown phase\n' >&2; exit 2;; esac
BIN="$(command -v "$TOOL" || true)"
if [[ -z "$BIN" ]]; then
  printf '%s is not on PATH. Install a JetPack/CUDA-compatible ARM64 profiler or add its bin directory to PATH. No hardware changes made.\n' "$TOOL" >&2
  exit 2
fi
mkdir -p "$ROOT/logs"
BASE="$ROOT/logs/phase_${TOOL}_${PHASE}_$(date +%Y%m%d_%H%M%S)_$$"
LOG="${BASE}.log"
if [[ "$TOOL" == nsys ]]; then
  OPTS=(profile --trace=cuda,osrt --sample=none --cpuctxsw=none
        --capture-range=cudaProfilerApi --capture-range-end=stop --cuda-graph-trace=node
        --output="$BASE")
else
  OPTS=(--profile-from-start off --clock-control none --launch-count "${PHASE_NCU_LAUNCH_COUNT:-16}"
        --section SpeedOfLight --section MemoryWorkloadAnalysis
        --section ComputeWorkloadAnalysis --section Occupancy --export "$BASE")
  if [[ -n "${PHASE_NCU_KERNEL_REGEX:-}" ]]; then
    OPTS+=(--kernel-name "regex:${PHASE_NCU_KERNEL_REGEX}")
  fi
fi
cd "$ROOT"
nohup "$BIN" "${OPTS[@]}" "$ROOT/.venv-thor/bin/python" -u scripts/active/run_phase_diagnostic_v1.py profile \
  --phase "$PHASE" --profiler-kind "$TOOL" --pid-file "${BASE}.worker.pid" "$@" >"$LOG" 2>&1 < /dev/null &
PID=$!
printf '%s\n' "$PID" > "${BASE}.profiler.pid"
printf 'Profiler PID: %s\nLog: %s\nFollow: tail -f %q\nReport prefix: %s\n' "$PID" "$LOG" "$LOG" "$BASE"
printf 'Graceful stop after worker starts: sudo kill -TERM "$(cat %q)"\n' "${BASE}.worker.pid"
printf 'Profiling is diagnostic only. Do not compare its timings or energy with sweep results.\n'
