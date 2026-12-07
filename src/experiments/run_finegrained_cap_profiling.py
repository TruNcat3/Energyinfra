#!/home/wt/work/Energyinfra/jetson_llm_env/bin/python3
"""
Fine-grained Cap Profiling (Phase 13, P1)

Extends Phase 10 cap profiling with 10 GPU cap levels instead of 4,
providing a richer Pareto frontier for online DVFS selection.

Experiment matrix:
  GPU cap: 10 levels [408, 510, 612, 714, 816, 918, 1020, 1122, 1224, 1300]
  EMC cap: 3199 (fixed at max)
  CPU cap: 1036 (fixed)
  Workloads: 7 representative
  Repeats: 3
  = 210 cap runs + 42 baseline runs = 252 total ≈ 3h/model

Quick mode: 2 cap × 2 workload × 2 rep + baselines ≈ 30 min

Features:
  - Checkpoint/resume: survives interruptions
  - Auto-calls build_workload_rate_table after completion
  - GPU-only sweep (EMC/CPU fixed)

Usage:
    sudo python3 src/experiments/run_finegrained_cap_profiling.py --model models/gguf/Qwen2.5-7B-Instruct-Q4_K_M.gguf
    sudo python3 src/experiments/run_finegrained_cap_profiling.py --quick --model models/gguf/Qwen2.5-7B-Instruct-Q4_K_M.gguf
    sudo python3 src/experiments/run_finegrained_cap_profiling.py --resume --model models/gguf/Qwen2.5-7B-Instruct-Q4_K_M.gguf
"""

import sys
import os
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent.parent
os.chdir(project_root)
sys.path.insert(0, str(project_root))

import time
import json
import logging
import hashlib
import numpy as np
import pandas as pd
from datetime import datetime
from typing import Dict, List, Optional

from src.benchmark.llama_cpp_runner import LlamaCppRunner
from src.metrics.metrics_collector import MetricsCollector
from src.controller.cap_controller import CapController
from src.controller.jetson_sysfs import JetsonPaths
from src.controller.platform_config import load_platform_config

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ── Fine-grained experiment config ──
PLATFORM = load_platform_config()
EXPERIMENT_CONFIG = PLATFORM['settings'].get('experiments', {})
FINEGRAINED_CONFIG = EXPERIMENT_CONFIG.get('finegrained_cap', {})
FINEGRAINED_GPU_CAPS = FINEGRAINED_CONFIG.get('gpu_caps_mhz', [])
EMC_CAP = FINEGRAINED_CONFIG.get('emc_cap_mhz')
CPU_CAP = FINEGRAINED_CONFIG.get('cpu_cap_mhz')

REPRESENTATIVE_WORKLOADS = {
    'p64_o64':     {'prompt_length': 64,   'output_length': 64},
    'p128_o512':   {'prompt_length': 128,  'output_length': 512},
    'p512_o128':   {'prompt_length': 512,  'output_length': 128},
    'p512_o512':   {'prompt_length': 512,  'output_length': 512},
    'p1024_o512':  {'prompt_length': 1024, 'output_length': 512},
    'p2048_o128':  {'prompt_length': 2048, 'output_length': 128},
    'p2048_o512':  {'prompt_length': 2048, 'output_length': 512},
}

REPEATS = 3
WARMUP_RUNS = 1
COOLDOWN_S = 3
TEGRASTATS_MS = 500


def make_run_key(control_mode: str, gpu_cap: int, workload_name: str,
                 repeat: int) -> str:
    """Create a unique key for checkpoint tracking."""
    raw = f"{control_mode}_gpu{gpu_cap}_{workload_name}_r{repeat}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def load_checkpoint(model_name: str, protocol_id: str):
    """Load completed run keys from checkpoint file."""
    ckpt_dir = Path('data/cap_profiling')
    ckpt_path = ckpt_dir / f'checkpoint_finegrained_{model_name}_{protocol_id}.json'
    if ckpt_path.exists():
        with open(ckpt_path) as f:
            data = json.load(f)
        logger.info(f"Loaded checkpoint: {len(data.get('completed', []))} completed runs")
        return set(data.get('completed', [])), data.get('results', [])
    return set(), []


def save_checkpoint(model_name: str, completed: set, results: List[Dict], protocol_id: str):
    """Save checkpoint to disk."""
    ckpt_dir = Path('data/cap_profiling')
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    ckpt_path = ckpt_dir / f'checkpoint_finegrained_{model_name}_{protocol_id}.json'
    temp_path = ckpt_path.with_suffix('.tmp')
    with open(temp_path, 'w') as f:
        json.dump({
            'protocol_id': protocol_id,
            'completed': sorted(completed),
            'results': results,
            'timestamp': datetime.now().isoformat(),
        }, f, indent=2)
    temp_path.replace(ckpt_path)


def require_control(result: Dict):
    if not result.get('ok'):
        raise RuntimeError(f'Frequency control failed: {result}')


def run_single_cap(
    runner: LlamaCppRunner,
    mc: MetricsCollector,
    cc: CapController,
    gpu_cap: int,
    prompt_length: int, output_length: int,
) -> Dict:
    """Run inference under fine-grained cap mode with energy measurement."""
    require_control(cc.set_cap(gpu_cap, EMC_CAP, CPU_CAP))
    runner.warmup(WARMUP_RUNS)

    tag = f"fgcap_g{gpu_cap}_p{prompt_length}_o{output_length}"
    mc.start_collection(tag=tag)

    state_before = cc.read_actual_state()

    result = runner.run_single_inference(
        prompt_length=prompt_length,
        output_length=output_length,
        benchmark_mode=True,
    )

    time.sleep(0.3)
    mc.stop_collection()
    energy = mc.compute_energy()

    state_after = cc.read_actual_state()

    result.update({
        'control_mode': 'cap',
        'target_gpu_cap_mhz': gpu_cap,
        'target_emc_cap_mhz': EMC_CAP,
        'target_cpu_cap_mhz': CPU_CAP,
        'actual_gpu_mhz': state_after['actual_gpu_mhz'],
        'actual_emc_mhz': state_after['actual_emc_mhz'],
        'actual_cpu_mhz': state_after['actual_cpu_mhz'],
        'governor_gpu': state_after['governor_gpu'],
        'governor_cpu': state_after['governor_cpu'],
        'temperature_start_c': state_before['temperature_c'],
        'temperature_end_c': state_after['temperature_c'],
        'avg_power_w': energy.get('avg_power_w', 0),
        'max_power_w': energy.get('max_power_w', 0),
        'total_energy_j': energy.get('total_energy_j', 0),
    })
    if result['output_tokens'] > 0 and result['total_energy_j'] > 0:
        result['energy_per_token_j'] = result['total_energy_j'] / result['output_tokens']
        result['tokens_per_joule'] = result['output_tokens'] / result['total_energy_j']
    else:
        result['energy_per_token_j'] = 0
        result['tokens_per_joule'] = 0

    return result


def run_dynamic_baseline(
    runner: LlamaCppRunner,
    mc: MetricsCollector,
    cc: CapController,
    prompt_length: int, output_length: int,
) -> Dict:
    """Run inference under default dynamic governor (no cap)."""
    require_control(cc.restore_dynamic())
    runner.warmup(WARMUP_RUNS)

    state_before = cc.read_actual_state()

    tag = f"fgdyn_p{prompt_length}_o{output_length}"
    mc.start_collection(tag=tag)
    result = runner.run_single_inference(
        prompt_length=prompt_length,
        output_length=output_length,
        benchmark_mode=True,
    )
    time.sleep(0.3)
    mc.stop_collection()
    energy = mc.compute_energy()

    state_after = cc.read_actual_state()

    result.update({
        'control_mode': 'dynamic',
        'target_gpu_cap_mhz': EXPERIMENT_CONFIG['gpu_max_mhz'],
        'target_emc_cap_mhz': EXPERIMENT_CONFIG['emc_max_mhz'],
        'target_cpu_cap_mhz': EXPERIMENT_CONFIG['cpu_max_mhz'],
        'actual_gpu_mhz': state_after['actual_gpu_mhz'],
        'actual_emc_mhz': state_after['actual_emc_mhz'],
        'actual_cpu_mhz': state_after['actual_cpu_mhz'],
        'governor_gpu': state_after['governor_gpu'],
        'governor_cpu': state_after['governor_cpu'],
        'temperature_start_c': state_before['temperature_c'],
        'temperature_end_c': state_after['temperature_c'],
        'avg_power_w': energy.get('avg_power_w', 0),
        'max_power_w': energy.get('max_power_w', 0),
        'total_energy_j': energy.get('total_energy_j', 0),
    })
    if result['output_tokens'] > 0 and result['total_energy_j'] > 0:
        result['energy_per_token_j'] = result['total_energy_j'] / result['output_tokens']
        result['tokens_per_joule'] = result['output_tokens'] / result['total_energy_j']
    else:
        result['energy_per_token_j'] = 0
        result['tokens_per_joule'] = 0

    return result


def run_maxn_baseline(
    runner: LlamaCppRunner,
    mc: MetricsCollector,
    cc: CapController,
    prompt_length: int, output_length: int,
) -> Dict:
    """Run inference under MAXN: all frequencies locked at max, performance governor."""
    require_control(cc.lock_config(
        EXPERIMENT_CONFIG['gpu_max_mhz'],
        EXPERIMENT_CONFIG['emc_max_mhz'],
        EXPERIMENT_CONFIG['cpu_max_mhz'],
    ))

    time.sleep(0.3)
    runner.warmup(WARMUP_RUNS)

    state_before = cc.read_actual_state()

    tag = f"fgmaxn_p{prompt_length}_o{output_length}"
    mc.start_collection(tag=tag)
    result = runner.run_single_inference(
        prompt_length=prompt_length,
        output_length=output_length,
        benchmark_mode=True,
    )
    time.sleep(0.3)
    mc.stop_collection()
    energy = mc.compute_energy()

    state_after = cc.read_actual_state()

    result.update({
        'control_mode': 'maxn',
        'target_gpu_cap_mhz': EXPERIMENT_CONFIG['gpu_max_mhz'],
        'target_emc_cap_mhz': EXPERIMENT_CONFIG['emc_max_mhz'],
        'target_cpu_cap_mhz': EXPERIMENT_CONFIG['cpu_max_mhz'],
        'actual_gpu_mhz': state_after['actual_gpu_mhz'],
        'actual_emc_mhz': state_after['actual_emc_mhz'],
        'actual_cpu_mhz': state_after['actual_cpu_mhz'],
        'governor_gpu': state_after['governor_gpu'],
        'governor_cpu': state_after['governor_cpu'],
        'temperature_start_c': state_before['temperature_c'],
        'temperature_end_c': state_after['temperature_c'],
        'avg_power_w': energy.get('avg_power_w', 0),
        'max_power_w': energy.get('max_power_w', 0),
        'total_energy_j': energy.get('total_energy_j', 0),
    })
    if result['output_tokens'] > 0 and result['total_energy_j'] > 0:
        result['energy_per_token_j'] = result['total_energy_j'] / result['output_tokens']
        result['tokens_per_joule'] = result['output_tokens'] / result['total_energy_j']
    else:
        result['energy_per_token_j'] = 0
        result['tokens_per_joule'] = 0

    return result


def run_experiment(
    model_path: str,
    quick: bool = False,
    resume: bool = False,
    plan_only: bool = False,
    lock_csv: Optional[str] = None,
    rate_table_output_dir: str = 'data/rate_tables',
):
    """Run fine-grained cap profiling experiment."""
    output_dir = Path('data/cap_profiling')

    model_name = Path(model_path).stem
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')

    if not FINEGRAINED_GPU_CAPS or EMC_CAP is None or CPU_CAP is None:
        raise ValueError('Selected platform requires an experiments.finegrained_cap configuration')
    if FINEGRAINED_GPU_CAPS != sorted(set(FINEGRAINED_GPU_CAPS)):
        raise ValueError('Fine-grained GPU caps must be unique and ascending')

    # Select configs
    if quick:
        gpu_caps = [FINEGRAINED_GPU_CAPS[2], FINEGRAINED_GPU_CAPS[-1]]
        workloads = {
            'p128_o512': {'prompt_length': 128, 'output_length': 512},
            'p512_o128': {'prompt_length': 512, 'output_length': 128},
        }
        repeats = 2
    else:
        gpu_caps = FINEGRAINED_GPU_CAPS
        workloads = REPRESENTATIVE_WORKLOADS
        repeats = REPEATS

    # Build run queue
    run_queue = []
    for gpu_cap in gpu_caps:
        for wl_name, wl_params in workloads.items():
            for rep in range(repeats):
                run_queue.append({
                    'control_mode': 'cap',
                    'gpu_cap': gpu_cap,
                    'workload_name': wl_name,
                    'pl': wl_params['prompt_length'],
                    'ol': wl_params['output_length'],
                    'repeat': rep,
                })

    # Add baselines
    for wl_name, wl_params in workloads.items():
        for rep in range(repeats):
            run_queue.append({
                'control_mode': 'dynamic',
                'gpu_cap': EXPERIMENT_CONFIG['gpu_max_mhz'],
                'workload_name': wl_name,
                'pl': wl_params['prompt_length'],
                'ol': wl_params['output_length'],
                'repeat': rep,
            })
            run_queue.append({
                'control_mode': 'maxn',
                'gpu_cap': EXPERIMENT_CONFIG['gpu_max_mhz'],
                'workload_name': wl_name,
                'pl': wl_params['prompt_length'],
                'ol': wl_params['output_length'],
                'repeat': rep,
            })

    total = len(run_queue)
    logger.info(f"Fine-grained Cap Profiling: {total} runs ({len(gpu_caps)} GPU caps "
                f"× {len(workloads)} workloads × {repeats} repeats + baselines)")

    paths = JetsonPaths.discover()
    resolved = [paths.resolve_gpu_hz(cap) for cap in gpu_caps]
    if len(set(resolved)) != len(gpu_caps):
        raise ValueError('Multiple requested GPU caps resolve to the same hardware setpoint')
    model_file = Path(model_path).resolve()
    model_stat = model_file.stat()
    protocol = {
        'protocol_version': 1,
        'platform': PLATFORM,
        'model_path': str(model_file),
        'model_size': model_stat.st_size,
        'model_mtime_ns': model_stat.st_mtime_ns,
        'gpu_caps_mhz': gpu_caps,
        'resolved_gpu_hz': resolved,
        'emc_cap_mhz': EMC_CAP, 'cpu_cap_mhz': CPU_CAP,
        'resolved_emc_hz': paths.resolve_emc_hz(EMC_CAP),
        'resolved_cpu_khz': paths.resolve_cpu_hz(CPU_CAP),
        'workloads': workloads, 'repeats': repeats,
        'n_ctx': EXPERIMENT_CONFIG['n_ctx'],
        'interval_ms': TEGRASTATS_MS,
        'total_runs': total,
        'lock_csv': lock_csv,
    }
    protocol_id = hashlib.sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()[:16]
    logger.info('Protocol %s: %s', protocol_id, json.dumps(protocol, sort_keys=True))
    if plan_only:
        print(json.dumps(protocol, indent=2))
        return None
    if os.geteuid() != 0:
        raise PermissionError('Start this profiling command with sudo before using nohup')
    if lock_csv and not Path(lock_csv).is_file():
        raise FileNotFoundError(lock_csv)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f'finegrained_cap_protocol_{model_name}_{timestamp}.json').write_text(
        json.dumps(protocol, indent=2) + '\n'
    )

    # Load checkpoint if resuming
    completed_keys: set = set()
    results: List[Dict] = []
    if resume:
        completed_keys, results = load_checkpoint(model_name, protocol_id)
        results = [row for row in results if not row.get('error')]
        if completed_keys:
            logger.info(f"Resuming: {len(completed_keys)}/{total} runs already done")

    # Load model
    logger.info("Loading model...")
    runner = LlamaCppRunner(
        model_path=model_path,
        n_gpu_layers=-1, n_ctx=EXPERIMENT_CONFIG['n_ctx'], n_threads=4
    )
    logger.info("Model loaded")

    mc = MetricsCollector(interval_ms=TEGRASTATS_MS, output_dir='data/raw_logs')
    cc = CapController()

    run_count = len(completed_keys)

    for run_spec in run_queue:
        ctrl = run_spec['control_mode']
        gpu_cap = run_spec['gpu_cap']
        wl_name = run_spec['workload_name']
        pl = run_spec['pl']
        ol = run_spec['ol']
        rep = run_spec['repeat']

        key = make_run_key(ctrl, gpu_cap, wl_name, rep)
        if key in completed_keys:
            continue  # Skip completed runs

        run_count += 1
        logger.info(f"\n[{run_count}/{total}] {ctrl.upper()} GPU={gpu_cap}MHz "
                    f"{wl_name} rep={rep}")

        try:
            if ctrl == 'cap':
                result = run_single_cap(runner, mc, cc, gpu_cap, pl, ol)
            elif ctrl == 'dynamic':
                result = run_dynamic_baseline(runner, mc, cc, pl, ol)
            elif ctrl == 'maxn':
                result = run_maxn_baseline(runner, mc, cc, pl, ol)
            else:
                raise ValueError(f"Unknown control mode: {ctrl}")

            if (result.get('error') or result.get('output_tokens', 0) <= 0
                    or result.get('tpot_ms', 0) <= 0 or result.get('total_energy_j', 0) <= 0):
                raise RuntimeError(f'Invalid inference or measurement result: {result}')

            record = {
                'timestamp': datetime.now().isoformat(),
                'experiment': 'finegrained_cap_profiling',
                'model': model_name,
                **{k: v for k, v in result.items()},
                'workload': wl_name,
                'prompt_length': pl, 'output_length': ol,
                'target_output_tokens': ol,
                'repeat': rep, 'run_key': key, 'protocol_id': protocol_id,
            }
            results.append(record)
            completed_keys.add(key)

            logger.info(f"  TPOT={result.get('tpot_ms', 0):.1f}ms "
                        f"E/tok={result.get('energy_per_token_j', 0):.4f}J "
                        f"Pwr={result.get('avg_power_w', 0):.1f}W "
                        f"actual_gpu={result.get('actual_gpu_mhz', 0)}")

        except Exception as e:
            logger.error(f"  FAILED: {e}")
            results.append({
                'timestamp': datetime.now().isoformat(),
                'experiment': 'finegrained_cap_profiling',
                'model': model_name,
                'control_mode': ctrl,
                'target_gpu_cap_mhz': gpu_cap,
                'workload': wl_name,
                'repeat': rep,
                'error': str(e),
            })
            # Failed measurements remain eligible for --resume.

        # Save checkpoint every 5 runs
        if run_count % 5 == 0:
            save_checkpoint(model_name, completed_keys, results, protocol_id)

        time.sleep(COOLDOWN_S)

    # ── Save final results ──
    df = pd.DataFrame(results)
    out_path = output_dir / f'finegrained_cap_profiling_{model_name}_{timestamp}.csv'
    df.to_csv(out_path, index=False)
    error_count = int(df['error'].notna().sum()) if 'error' in df else 0
    logger.info('Saved: %s (%d rows, %d errors)', out_path, len(df), error_count)

    # Save final checkpoint
    save_checkpoint(model_name, completed_keys, results, protocol_id)

    # Cleanup
    try:
        cc.restore_dynamic()
    except Exception as e:
        logger.warning(f"restore_dynamic() failed: {e} (data saved)")

    if len(completed_keys) != total:
        raise RuntimeError(f'Completed only {len(completed_keys)}/{total}; use --resume to retry failures')

    # Use the original builder, with an explicit lock input to avoid old models.
    if lock_csv:
        from src.ratetable.build_workload_rate_table import build_rate_table
        built = build_rate_table(
            finegrained_csv=lock_csv, cap_csv=str(out_path),
            model_filter=model_name, output_dir=rate_table_output_dir,
        )
        logger.info('Rate table outputs: %s', built)

    return out_path


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(
        description='Fine-grained Cap Profiling (10 GPU caps)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Full profiling (~3h/model)
  sudo python3 src/experiments/run_finegrained_cap_profiling.py \\
    --model models/gguf/Qwen2.5-7B-Instruct-Q4_K_M.gguf

  # Quick test (~30min)
  sudo python3 src/experiments/run_finegrained_cap_profiling.py \\
    --quick --model models/gguf/Qwen2.5-7B-Instruct-Q4_K_M.gguf

  # Resume interrupted run
  sudo python3 src/experiments/run_finegrained_cap_profiling.py \\
    --resume --model models/gguf/Qwen2.5-7B-Instruct-Q4_K_M.gguf
        """)
    parser.add_argument('--model', type=str, required=True,
                        help='Path to GGUF model file')
    parser.add_argument('--quick', action='store_true',
                        help='Quick mode: 2 caps × 2 workloads × 2 reps')
    parser.add_argument('--resume', action='store_true',
                        help='Resume from checkpoint')
    parser.add_argument('--plan', action='store_true',
                        help='Print resolved matrix without inference or hardware writes')
    parser.add_argument('--lock-csv', help='Explicit lock CSV for the original rate-table builder')
    parser.add_argument('--rate-table-output-dir', default='data/rate_tables')
    args = parser.parse_args()

    try:
        run_experiment(
            model_path=args.model, quick=args.quick, resume=args.resume,
            plan_only=args.plan, lock_csv=args.lock_csv,
            rate_table_output_dir=args.rate_table_output_dir,
        )
    finally:
        if not args.plan and os.geteuid() == 0:
            require_control(CapController().restore_dynamic())
