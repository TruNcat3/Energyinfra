#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${ROOT}/.venv-thor/bin/python"
RUNNER="${ROOT}/scripts/active/run_thor_fixed_trace_serving_v1.py"
CONFIG="${ROOT}/configs/experiments/thor_queue_guard_serving_v1.json"
LOG_DIR="${ROOT}/logs"
STAGE="${1:-run}"

if [[ ! -x "${PYTHON}" ]]; then
  echo "Missing Python environment: ${PYTHON}" >&2
  exit 1
fi
if [[ "${EUID}" -ne 0 && "${STAGE}" != "report" ]]; then
  echo "Hardware control requires root: sudo -E bash $0 ${STAGE}" >&2
  exit 1
fi

case "${STAGE}" in
  run|report|restore) ;;
  *) echo "Usage: $0 {run|report|restore}" >&2; exit 2 ;;
esac

mkdir -p "${LOG_DIR}"
stamp="$(date +%Y%m%d_%H%M%S)"
log="${LOG_DIR}/thor_queue_guard_serving_${STAGE}_${stamp}_$$.log"
pid_file="${LOG_DIR}/thor_queue_guard_serving_${STAGE}_${stamp}_$$.pid"
nohup "${PYTHON}" "${RUNNER}" --config "${CONFIG}" "${STAGE}" >"${log}" 2>&1 &
pid=$!
printf '%s\n' "${pid}" >"${pid_file}"
echo "PID: ${pid}"
echo "PID file: ${pid_file}"
echo "Log: ${log}"
echo "Follow: tail -f ${log}"
echo "Graceful stop: sudo kill -TERM ${pid}"
