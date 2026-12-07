#!/usr/bin/env python3
"""Phase 12 cap-selector E2E validation using explicitly identified rate tables.

The original seven strategies, five workloads, three repeats and two baselines
are retained. An optional, separately labelled Pareto+SLO group calls the same
original selector with its existing constraint argument. Selection algorithms
and their fallback policies are not changed here.
"""

import sys
import os
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent.parent
os.chdir(project_root)
sys.path.insert(0, str(project_root))

import argparse
import json
import logging
import math
import signal
import time
from datetime import datetime

import pandas as pd
import yaml

from src.benchmark.llama_cpp_runner import LlamaCppRunner
from src.metrics.metrics_collector import MetricsCollector
from src.controller.cap_controller import CapController
from src.controller.workload_cap_selector import WorkloadCapSelector
from src.controller.platform_config import load_platform_config

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

REPRESENTATIVE_WORKLOADS = {
    'p64_o64': {'prompt_length': 64, 'output_length': 64},
    'p128_o512': {'prompt_length': 128, 'output_length': 512},
    'p512_o128': {'prompt_length': 512, 'output_length': 128},
    'p1024_o512': {'prompt_length': 1024, 'output_length': 512},
    'p2048_o512': {'prompt_length': 2048, 'output_length': 512},
}
REPEATS = 3
WARMUP_RUNS = 1
COOLDOWN_S = 3
TEGRASTATS_MS = 500


def json_default(value):
    if hasattr(value, 'item'):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f'Cannot serialize {type(value).__name__}')


def write_json(path, value):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, indent=2, default=json_default) + '\n')
    tmp.replace(path)


def positive(value):
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (ValueError, TypeError):
        return False


def meets(value, bound):
    return positive(value) and float(value) <= float(bound)


def require_control(info, label):
    if not isinstance(info, dict) or not info.get('ok'):
        raise RuntimeError(f'{label} failed: {info}')
    return info


def measure(runner, mc, cc, tag):
    raise NotImplementedError('Use run_measurement with an explicit workload')


def run_measurement(runner, mc, cc, workload, tag):
    runner.warmup(WARMUP_RUNS)
    before = cc.read_actual_state()
    try:
        mc.start_collection(tag=tag)
        result = runner.run_single_inference(**workload, benchmark_mode=True)
        # Preserve the original collection protocol, including the tail interval.
        time.sleep(0.3)
    finally:
        mc.stop_collection()
    energy = mc.compute_energy()
    after = cc.read_actual_state()
    for key in ('actual_gpu_mhz', 'actual_emc_mhz', 'actual_cpu_mhz',
                'governor_gpu', 'governor_cpu'):
        result[key] = after.get(key)
    result.update({
        'temperature_start_c': before.get('temperature_c'),
        'temperature_end_c': after.get('temperature_c'),
        'avg_power_w': energy.get('avg_power_w', 0),
        'max_power_w': energy.get('max_power_w', 0),
        'total_energy_j': energy.get('total_energy_j', 0),
    })
    for key in ('output_tokens', 'tpot_ms', 'total_energy_j', 'avg_power_w'):
        if not positive(result.get(key)):
            raise RuntimeError(f'Invalid measurement {key}={result.get(key)}; result={result}')
    result['energy_per_token_j'] = result['total_energy_j'] / result['output_tokens']
    result['tokens_per_joule'] = result['output_tokens'] / result['total_energy_j']
    # A successful call need not produce the requested number of output tokens.
    result['output_length_met'] = result['output_tokens'] == workload['output_length']
    return result


def build_plan(selector, workloads, repeats, evaluation_slo, pareto_slo, settings, cap_profile):
    caps = selector.cap_table
    required = ['control_mode', 'prompt_length', 'output_length', 'target_gpu_cap_mhz',
                'target_emc_cap_mhz', 'target_cpu_cap_mhz', 'tpot_ms_median',
                'energy_per_token_j_median', 'avg_power_w_median']
    missing = set(required) - set(caps.columns)
    if caps.empty or missing:
        raise ValueError(f'Empty/incompatible model CAP table; missing columns: {sorted(missing)}')
    cap_rows = caps[caps['control_mode'] == 'cap']
    if cap_rows.empty:
        raise ValueError('CAP table contains no cap-mode rows for this model')
    if cap_profile:
        profile = settings.get(cap_profile)
        if not isinstance(profile, dict):
            raise ValueError(f'Missing platform experiment profile: {cap_profile}')
        expected = set(profile['gpu_caps_mhz'])
        for col, key in [('target_emc_cap_mhz', 'emc_cap_mhz'),
                         ('target_cpu_cap_mhz', 'cpu_cap_mhz')]:
            if set(cap_rows[col]) != {profile[key]}:
                raise ValueError(f'Table {col} does not match platform {cap_profile}.{key}')
        for name, wl in workloads.items():
            rows = cap_rows[(cap_rows.prompt_length == wl['prompt_length']) &
                            (cap_rows.output_length == wl['output_length'])]
            if set(rows.target_gpu_cap_mhz) != expected:
                raise ValueError(f'{name}: table GPU caps differ from {cap_profile}')

    strategies = {
        'pareto': {'strategy': 'pareto'},
        'slo_50ms': {'strategy': 'slo_constrained', 'tpot_slo_ms': 50.0},
        'slo_45ms': {'strategy': 'slo_constrained', 'tpot_slo_ms': 45.0},
        'min_energy': {'strategy': 'min_energy'},
        'alpha_03': {'strategy': 'alpha_weighted', 'alpha': 0.3},
        'alpha_07': {'strategy': 'alpha_weighted', 'alpha': 0.7},
        'pwr_45w': {'strategy': 'power_budget', 'power_budget_w': 45.0},
    }
    if pareto_slo is not None:
        strategies[f'pareto_slo_{pareto_slo:g}ms'] = {
            'strategy': 'pareto', 'tpot_slo_ms': pareto_slo,
        }
    plan = []
    for name, wl in workloads.items():
        rows = cap_rows[(cap_rows.prompt_length == wl['prompt_length']) &
                        (cap_rows.output_length == wl['output_length'])]
        if rows.empty:
            raise ValueError(f'No exact CAP workload match: {name}; refusing nearest-workload substitution')
        for strategy, kwargs in strategies.items():
            cfg = selector.select(**wl, **kwargs)
            entry = {'run_type': 'strategy', 'strategy': strategy, 'workload': name,
                     **wl, 'selector_arguments': kwargs, 'selected': cfg is not None,
                     'evaluation_tpot_slo_ms': evaluation_slo,
                     'selection_tpot_slo_ms': kwargs.get('tpot_slo_ms'),
                     'selection_power_budget_w': kwargs.get('power_budget_w')}
            if cfg is None:
                entry['reason'] = 'original_selector_returned_no_candidate'
                plan.append(entry)
                continue
            if cfg.get('control_mode') != 'cap':
                raise ValueError(f'{name}/{strategy}: refusing to execute lock fallback as CAP: {cfg}')
            match = rows[rows.target_gpu_cap_mhz == cfg['gpu_cap_mhz']]
            if len(match) != 1:
                raise ValueError(f'{name}/{strategy}: GPU cap does not identify one CPU/EMC configuration')
            row = match.iloc[0]
            predicted_tpot = float(row.tpot_ms_median)
            predicted_power = float(row.avg_power_w_median)
            if not all(positive(row[col]) for col in
                       ['tpot_ms_median', 'avg_power_w_median', 'energy_per_token_j_median']):
                raise ValueError(f'{name}/{strategy}: invalid predicted metrics')
            feasible = True
            if kwargs.get('tpot_slo_ms') is not None:
                feasible = feasible and meets(predicted_tpot, kwargs['tpot_slo_ms'])
            if kwargs.get('power_budget_w') is not None:
                feasible = feasible and meets(predicted_power, kwargs['power_budget_w'])
            entry.update({
                'gpu_cap_mhz': int(row.target_gpu_cap_mhz),
                'target_gpu_cap_mhz': int(row.target_gpu_cap_mhz),
                'target_emc_cap_mhz': int(row.target_emc_cap_mhz),
                'target_cpu_cap_mhz': int(row.target_cpu_cap_mhz),
                'pred_tpot_ms': predicted_tpot,
                'pred_avg_power_w': predicted_power,
                'pred_energy_per_token_j': float(row.energy_per_token_j_median),
                'pred_evaluation_slo_met': meets(predicted_tpot, evaluation_slo),
                'pred_selection_constraints_met': bool(feasible),
                'selection_fallback': not feasible,
                'selector_reported_slo_met': cfg.get('slo_met'),
                'selector_result': cfg,
            })
            plan.append(entry)

    for baseline in ['dynamic', 'maxn']:
        for name, wl in workloads.items():
            plan.append({'run_type': 'baseline', 'strategy': baseline, 'workload': name,
                         **wl, 'selected': True, 'evaluation_tpot_slo_ms': evaluation_slo,
                         'gpu_cap_mhz': settings['gpu_max_mhz'],
                         'target_gpu_cap_mhz': settings['gpu_max_mhz'],
                         'target_emc_cap_mhz': settings['emc_max_mhz'],
                         'target_cpu_cap_mhz': settings['cpu_max_mhz']})
    return {'strategies': strategies, 'repeats': repeats,
            'total_runs': sum(p['selected'] for p in plan) * repeats,
            'unselected_combinations': sum(not p['selected'] for p in plan),
            'entries': plan}


def save_results(path, records):
    tmp = path.with_suffix('.csv.tmp')
    pd.DataFrame(records).to_csv(tmp, index=False)
    tmp.replace(path)


def save_summary(path, records):
    data = pd.DataFrame(records)
    if data.empty:
        return
    rows = []
    for (strategy, workload), group in data.groupby(['strategy', 'workload'], sort=False):
        valid = group[group.status == 'ok']
        row = {'strategy': strategy, 'workload': workload, 'attempts': len(group),
               'valid_measurements': len(valid), 'errors': len(group) - len(valid)}
        if not valid.empty:
            row.update({
                'evaluation_tpot_slo_ms': float(valid.evaluation_tpot_slo_ms.iloc[0]),
                'slo_met_count': int(valid.observed_evaluation_slo_met.sum()),
                'slo_met_pct_of_valid': float(valid.observed_evaluation_slo_met.mean() * 100),
                'requested_length_met_count': int(valid.output_length_met.sum()),
                'energy_per_token_j_total_ratio': float(valid.total_energy_j.sum() / valid.output_tokens.sum()),
            })
            for key in ['tpot_ms', 'ttft_ms', 'avg_power_w', 'energy_per_token_j']:
                row[f'{key}_median'] = float(valid[key].median())
        rows.append(row)
    pd.DataFrame(rows).to_csv(path, index=False)


def run_benchmark(model_path, quick=False, cap_rate_table=None, lock_rate_table=None,
                  output_dir='data/cap_selector_benchmark', evaluation_tpot_slo_ms=50.0,
                  pareto_tpot_slo_ms=None, cap_profile=None, plan_only=False,
                  required_platform=None, experiment_config=None):
    platform = load_platform_config()
    settings = platform['settings'].get('experiments', {})
    if required_platform and platform['name'] != required_platform:
        raise ValueError(f'Expected platform {required_platform}, found {platform["name"]}')
    for key in ['gpu_max_mhz', 'emc_max_mhz', 'cpu_max_mhz', 'n_ctx']:
        if not positive(settings.get(key)):
            raise ValueError(f'Missing/invalid platform experiment setting: {key}')
    if not positive(evaluation_tpot_slo_ms) or (pareto_tpot_slo_ms is not None and not positive(pareto_tpot_slo_ms)):
        raise ValueError('SLO thresholds must be positive and finite')
    if not cap_rate_table:
        raise ValueError('Specify --cap-rate-table or an experiment config; no implicit latest-table selection')
    for value in [model_path, cap_rate_table, lock_rate_table]:
        if value and not Path(value).is_file():
            raise FileNotFoundError(value)
    model_name = Path(model_path).stem
    selector = WorkloadCapSelector(cap_rate_table_path=cap_rate_table,
                                   lock_rate_table_path=lock_rate_table, model=model_name)
    workloads = dict(list(REPRESENTATIVE_WORKLOADS.items())[:3]) if quick else REPRESENTATIVE_WORKLOADS
    repeats = 2 if quick else REPEATS
    plan = build_plan(selector, workloads, repeats, evaluation_tpot_slo_ms,
                      pareto_tpot_slo_ms, settings, cap_profile)
    metadata = {
        'protocol': 'phase12_original_matrix_with_optional_explicit_pareto_slo',
        'platform': platform, 'experiment_config': experiment_config,
        'model_path': str(Path(model_path).resolve()),
        'model_size': Path(model_path).stat().st_size,
        'cap_rate_table': str(Path(cap_rate_table).resolve()),
        'lock_rate_table': str(Path(lock_rate_table).resolve()) if lock_rate_table else None,
        'cap_profile': cap_profile, 'n_ctx': settings['n_ctx'],
        'interval_ms': TEGRASTATS_MS, 'warmup_runs': WARMUP_RUNS,
        'cooldown_s': COOLDOWN_S, 'collection_tail_s': 0.3,
        'slo_definition': 'per-request mean TPOT; not token-latency p95; no TTFT constraint',
        'energy_scope': 'original request collection window including tail, not continuous serving power',
        'frequency_semantics': 'CAP limits are upper bounds, not exact clocks; state readings are endpoint snapshots',
        'fallback_policy': 'original fallback is measured and explicitly labelled infeasible when applicable',
        'plan': plan,
    }
    if plan_only:
        print(json.dumps(metadata, indent=2, default=json_default))
        return None
    if os.geteuid() != 0:
        raise PermissionError('Hardware experiment requires foreground sudo authentication')
    run_id = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    directory = Path(output_dir) / run_id
    directory.mkdir(parents=True, exist_ok=False)
    out_path = directory / f'cap_selector_benchmark_{run_id}.csv'
    write_json(directory / 'plan.json', metadata)
    logger.info('E2E: %s runs; %s unselected combinations; output=%s',
                plan['total_runs'], plan['unselected_combinations'], directory)
    for item in plan['entries']:
        logger.info('Plan %s/%s: selected=%s GPU=%s CPU=%s EMC=%s predicted_feasible=%s',
                    item['workload'], item['strategy'], item['selected'], item.get('gpu_cap_mhz'),
                    item.get('target_cpu_cap_mhz'), item.get('target_emc_cap_mhz'),
                    item.get('pred_selection_constraints_met'))

    cc = CapController()
    results = []
    restored = None
    status = 'interrupted_or_failed'
    old_handlers = {}
    def stop_requested(signum, frame):
        raise KeyboardInterrupt(f'Signal {signum}: stopping and restoring hardware')
    for sig in (signal.SIGTERM, signal.SIGINT):
        old_handlers[sig] = signal.signal(sig, stop_requested)
    try:
        runner = LlamaCppRunner(model_path=model_path, n_gpu_layers=-1,
                                n_ctx=settings['n_ctx'], n_threads=4)
        mc = MetricsCollector(interval_ms=TEGRASTATS_MS, output_dir='data/raw_logs')
        for item in plan['entries']:
            if not item['selected']:
                continue
            for rep in range(repeats):
                record = {k: v for k, v in item.items()
                          if k not in ['selector_arguments', 'selector_result']}
                record.update({'timestamp': datetime.now().isoformat(), 'repeat': rep,
                               'model': model_name, 'run_id': run_id, 'status': 'error'})
                try:
                    logger.info('[%s/%s] %s/%s rep=%s', len(results) + 1,
                                plan['total_runs'], item['strategy'], item['workload'], rep)
                    if item['strategy'] == 'dynamic':
                        control = require_control(cc.restore_dynamic(), 'DYNAMIC restore')
                    elif item['strategy'] == 'maxn':
                        control = require_control(cc.lock_config(settings['gpu_max_mhz'],
                            settings['emc_max_mhz'], settings['cpu_max_mhz']), 'MAXN lock')
                        time.sleep(0.3)
                    else:
                        control = require_control(cc.set_cap(item['target_gpu_cap_mhz'],
                            item['target_emc_cap_mhz'], item['target_cpu_cap_mhz']), 'CAP apply')
                    record['control_result_json'] = json.dumps(control, default=json_default)
                    result = run_measurement(runner, mc, cc,
                        {'prompt_length': item['prompt_length'], 'output_length': item['output_length']},
                        f'{run_id}_{item["strategy"]}_{item["workload"]}_r{rep}_{time.time_ns()}')
                    record.update(result)
                    record['observed_evaluation_slo_met'] = meets(result['tpot_ms'], evaluation_tpot_slo_ms)
                    threshold = item.get('selection_tpot_slo_ms')
                    budget = item.get('selection_power_budget_w')
                    record['observed_selection_constraints_met'] = (
                        (threshold is None or meets(result['tpot_ms'], threshold)) and
                        (budget is None or meets(result['avg_power_w'], budget)))
                    record['status'] = 'ok'
                    logger.info('TPOT=%.2f ms E/token=%.4f J P=%.2f W SLO=%s',
                        result['tpot_ms'], result['energy_per_token_j'], result['avg_power_w'],
                        record['observed_evaluation_slo_met'])
                except Exception as exc:
                    record['error'] = str(exc)
                    logger.exception('Measurement failed')
                finally:
                    results.append(record)
                    save_results(out_path, results)
                time.sleep(COOLDOWN_S)
        status = 'complete' if all(r['status'] == 'ok' for r in results) else 'completed_with_errors'
    finally:
        try:
            restored = require_control(cc.restore_dynamic(), 'Final DYNAMIC restore')
        except Exception as exc:
            restored = {'ok': False, 'error': str(exc)}
            logger.exception('Hardware restore failed; manual recovery required')
        finally:
            for sig, old in old_handlers.items():
                signal.signal(sig, old)
            if results:
                save_results(out_path, results)
                save_summary(directory / 'slo_summary.csv', results)
            write_json(directory / 'status.json', {
                'status': status, 'expected_runs': plan['total_runs'], 'recorded_runs': len(results),
                'valid_measurements': sum(r['status'] == 'ok' for r in results),
                'restore_result': restored, 'output_csv': str(out_path),
            })
    if status != 'complete' or not restored.get('ok') or len(results) != plan['total_runs']:
        raise RuntimeError(f'Experiment incomplete or restoration failed; inspect {directory}/status.json')
    logger.info('COMPLETE: %s runs; restored dynamic; results=%s', len(results), out_path)
    return out_path


def main():
    parser = argparse.ArgumentParser(description='Original cap-selector E2E with auditable hardware and SLO settings')
    parser.add_argument('--experiment-config', help='YAML campaign config; CLI options override its fields')
    parser.add_argument('--quick', action='store_true', help='Original quick subset: three workloads, two repeats')
    parser.add_argument('--plan', action='store_true', help='Print selection plan without inference, writes, or root')
    parser.add_argument('--model')
    parser.add_argument('--cap-rate-table')
    parser.add_argument('--lock-rate-table')
    parser.add_argument('--output-dir')
    parser.add_argument('--cap-profile', help='Named subsection in platform experiments, e.g. finegrained_cap')
    parser.add_argument('--evaluation-tpot-slo-ms', type=float)
    parser.add_argument('--pareto-tpot-slo-ms', type=float, help='Add separately labelled constrained Pareto group')
    args = parser.parse_args()
    config = {}
    if args.experiment_config:
        config = yaml.safe_load(Path(args.experiment_config).read_text()) or {}
        allowed = {'model', 'cap_rate_table', 'lock_rate_table', 'output_dir', 'cap_profile',
                   'evaluation_tpot_slo_ms', 'pareto_tpot_slo_ms', 'required_platform'}
        if not isinstance(config, dict) or set(config) - allowed:
            raise ValueError('Experiment config must be a mapping containing only supported CLI settings')
    def option(name, default=None):
        value = getattr(args, name, None)
        return value if value is not None else config.get(name, default)
    run_benchmark(
        model_path=option('model', 'models/gguf/Qwen2.5-7B-Instruct-Q4_K_M.gguf'),
        quick=args.quick, cap_rate_table=option('cap_rate_table'),
        lock_rate_table=option('lock_rate_table'),
        output_dir=option('output_dir', 'data/cap_selector_benchmark'),
        evaluation_tpot_slo_ms=option('evaluation_tpot_slo_ms', 50.0),
        pareto_tpot_slo_ms=option('pareto_tpot_slo_ms'), cap_profile=option('cap_profile'),
        required_platform=config.get('required_platform'), plan_only=args.plan,
        experiment_config=str(Path(args.experiment_config).resolve()) if args.experiment_config else None,
    )


if __name__ == '__main__':
    main()
