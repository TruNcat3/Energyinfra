#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${ROOT}/.venv-thor/bin/python"
RESOURCE_CONFIG="${ROOT}/configs/experiments/thor_20b_joint_resource_power_v1.json"
SERVING_CONFIG="${ROOT}/configs/experiments/thor_20b_joint_serving_stage1b_v1.json"
RESOURCE_RUNTIME_DIR="${ROOT}/data/protocol_v2/20b_strategy_resource_screen"
RESOURCE_RUNTIME_SOURCE="${ROOT}/data/protocol_v2/thor_joint_resource_power_v1_4df29be/runtime_manifest.json"
SERVING_RUN_ROOT="${ROOT}/data/protocol_v2/20b_strategy_resource_screen/serving"
WORKER=0
if [[ "${1:-}" == "--worker" ]]; then WORKER=1; shift; fi
STAGE="${1:-}"
PRESET="${2:-quick}"
case "$STAGE:$PRESET" in
  prepare:quick|prepare:full|screen:quick|screen:full|serve:quick|serve:full) ;;
  *) echo "Usage: bash $0 prepare|screen|serve quick|full" >&2; exit 2 ;;
esac

cd "$ROOT"
export PYTHONUNBUFFERED=1

# Long 20B full traces can temporarily starve tegrastats for a few seconds.
# Keep quick runs at the protocol default; retain the observed gap and gap
# count in each result so the relaxed full-run quality is auditable.
if [[ "$STAGE" == "serve" && "$PRESET" == "full" ]]; then
  export ENERGYINFRA_MAX_SAMPLE_GAP_S="${ENERGYINFRA_MAX_SAMPLE_GAP_S:-5.0}"
fi

if [[ "$STAGE" == "prepare" ]]; then
  mkdir -p "$RESOURCE_RUNTIME_DIR"
  if [[ ! -e "$RESOURCE_RUNTIME_DIR/runtime_manifest.json" ]]; then
    ln -s "$RESOURCE_RUNTIME_SOURCE" "$RESOURCE_RUNTIME_DIR/runtime_manifest.json"
  fi
  SERVING_RUN_DIR="$SERVING_RUN_ROOT/20b_joint_serving_stage1b_${PRESET}"
  "$PY" -u scripts/active/run_thor_joint_serving_stage1b_v1.py prepare \
    --config "$SERVING_CONFIG" --preset "$PRESET" --run-dir "$SERVING_RUN_DIR"
  echo "20B resource screen and Stage 1B trace preparation complete"
  exit 0
fi

if [[ $WORKER -eq 1 ]]; then
  if [[ "$STAGE" == "prepare" ]]; then
    mkdir -p "$RESOURCE_RUNTIME_DIR"
    if [[ ! -e "$RESOURCE_RUNTIME_DIR/runtime_manifest.json" ]]; then
      ln -s "$RESOURCE_RUNTIME_SOURCE" "$RESOURCE_RUNTIME_DIR/runtime_manifest.json"
    fi
    SERVING_RUN_DIR="$SERVING_RUN_ROOT/20b_joint_serving_stage1b_${PRESET}"
    exec "$PY" -u scripts/active/run_thor_joint_serving_stage1b_v1.py prepare \
      --config "$SERVING_CONFIG" --preset "$PRESET" --run-dir "$SERVING_RUN_DIR"
  fi
  if [[ "$STAGE" == "screen" ]]; then
    RESOURCE_RUN_DIR="data/protocol_v2/20b_strategy_resource_screen/resource_screen_quick"
    if [[ "$PRESET" == "full" ]]; then
      RESOURCE_RUN_DIR="data/protocol_v2/20b_strategy_resource_screen/resource_screen"
    fi
    exec "$PY" -u scripts/active/run_thor_resource_screen_v1.py run \
      --config "$RESOURCE_CONFIG" --preset "$PRESET" \
      --run-dir "$RESOURCE_RUN_DIR"
  fi
  exec "$PY" -u scripts/active/run_thor_joint_serving_stage1b_v1.py run \
    --config "$SERVING_CONFIG" --preset "$PRESET" \
    --run-dir "$SERVING_RUN_ROOT/20b_joint_serving_stage1b_${PRESET}"
fi

if [[ "$STAGE" == "serve" && $EUID -ne 0 ]]; then
  echo "Serving stage requires sudo -E." >&2
  exit 1
fi
if [[ "$STAGE" != "serve" && $EUID -eq 0 ]]; then
  echo "Preparation and Stage 1A screen should run without sudo." >&2
  exit 1
fi
if [[ "$STAGE" == "serve" && ! -f "$RESOURCE_RUNTIME_DIR/resource_screen/summary.json" && "$PRESET" == "full" ]]; then
  echo "Run screen full before serving full." >&2
  exit 1
fi
mkdir -p "$ROOT/logs"
STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="$ROOT/logs/thor_20b_strategy_${STAGE}_${PRESET}_${STAMP}_$$.log"
nohup bash "$0" --worker "$STAGE" "$PRESET" >"$LOG" 2>&1 </dev/null &
PID=$!
echo "$PID" >"$LOG.pid"
echo "Supervisor PID: $PID"
echo "Log: $LOG"
echo "Follow: tail -f $LOG"
echo "Graceful stop: $( [[ "$STAGE" == "serve" ]] && echo 'sudo kill -TERM' || echo 'kill -TERM' ) $PID"
