#!/usr/bin/env python3
"""Prospective validation of frozen phase-diagnostic candidates.

Separate this hardware-control extension from original EnergyInfra policies.
No candidate is re-selected using validation results. Profilers never contribute
benchmark samples and do not run concurrently with a hardware experiment.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import copy
import fcntl
import importlib.metadata
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time
import uuid

import run_energyinfra_v2 as v2
import run_phase_diagnostic_v1 as phase


DEFAULT_CONFIG = v2.ROOT/'configs/experiments/thor_phase_validation_v1.json'
ROLES = ('dynamic', 'max_clock', 'energy_candidate', 'power_candidate', 'cpu_dynamic_control')


def emit(**values):
    print(json.dumps(values), flush=True)


def interrupted(signum, frame):
    raise KeyboardInterrupt(f'signal {signum}')


def jobs(settings, diagnostic, preset, seed):
    available = phase.points(diagnostic)
    workloads = settings['workloads']
    repeats = settings['repeats']
    if preset == 'quick':
        workloads = [w for w in workloads if w['tokens'] == settings['quick']['workload']]
        repeats = settings['quick']['repeats']
    result = []
    for repeat in range(repeats):
        order = list(workloads)
        random.Random(seed + 9200 + repeat).shuffle(order)
        for workload in order:
            # A randomized five-period Latin rotation: each role occupies each
            # ordinal position once per five repeats for each workload.
            rotation = list(ROLES)
            label = (seed, repeat//len(ROLES), workload['tokens'])
            random.Random(int(v2.digest(label)[:16], 16)).shuffle(rotation)
            shift = repeat % len(ROLES)
            rotation = rotation[shift:] + rotation[:shift]
            names = dict(dynamic='dynamic', max_clock='max_clock',
                         energy_candidate=workload['energy_candidate'],
                         power_candidate=workload['power_candidate'],
                         cpu_dynamic_control=settings['cpu_dynamic_control'])
            count = (settings['quick']['requests_per_block'] if preset == 'quick'
                     else workload['requests_per_block'])
            for role in rotation:
                name = names[role]
                result.append(dict(workload=workload['tokens'], role=role, point=name,
                                   hardware=available[name], repeat=repeat, requests_per_block=count))
    return result


def clock_quality(clocks, configured, point, tolerance):
    reasons = []
    if clocks['emc_above_cap_samples']:
        reasons.append('EMC clock exceeded the configured cap tolerance')
    if point['mode'] in ('isolated', 'max_clock'):
        expected = configured['gpu']['max']/1000000
        actual = clocks['gpu_mhz_median']
        if actual is None or abs(actual/expected-1)*100 > tolerance:
            reasons.append('Observed GPU median is not consistent with the requested lock')
        if point['mode'] == 'max_clock' or point.get('cpu_mode') == 'lock':
            requested = {state['max']/1000 for state in configured['cpus'].values()}
            observed = list(clocks['cpu_mhz_median_by_core'].values())
            if len(requested) != 1 or not observed:
                reasons.append('CPU lock observations are incomplete')
            elif any(abs(value/next(iter(requested))-1)*100 > tolerance for value in observed):
                reasons.append('Observed CPU medians are not consistent with the requested lock')
    return reasons


def measure(engine, power, hw, cfg, diagnostic, settings, task, configured):
    pl, ol = task['workload']
    for _ in range(cfg['measurement']['warmup_requests']):
        engine.run(pl, ol)
    power.wait_after(time.monotonic())
    start = time.monotonic()
    requests = [engine.run(pl, ol) for _ in range(task['requests_per_block'])]
    end = time.monotonic()
    energy = power.energy(start, end, cfg['measurement']['min_samples'])
    observed_point = dict(task['hardware'])
    observed_point.setdefault('emc_hz', configured['emc_hz'])
    clocks = power.clock_summary(start, end, observed_point, diagnostic)
    if clocks['emc_samples'] < cfg['measurement']['min_samples']:
        raise RuntimeError('Insufficient actual EMC observations; no debugfs fallback')
    temperature = clocks['temperature_max_c']
    if temperature is not None and temperature >= cfg['measurement']['abort_temperature_c']:
        raise RuntimeError('Thermal guard reached; inspect raw telemetry before resuming')
    reasons = clock_quality(clocks, configured, task['hardware'], settings['lock_tolerance_pct'])
    if reasons:
        raise RuntimeError('; '.join(reasons))
    for request in requests:
        first, last = request['token_times'][0], request['token_times'][-1]
        request['phases'] = dict(
            prefill=phase.phase_metrics(power, request['start'], first, observed_point, diagnostic),
            decode=phase.phase_metrics(power, first, last, observed_point, diagnostic))
    tokens = sum(q['output_tokens'] for q in requests)
    return dict(task=task, valid=True, configured=configured, requests=requests,
                start=start, end=end, measured_duration_s=end-start, output_tokens=tokens,
                energy_per_token_j=energy['total_energy_j']/tokens, clocks=clocks,
                raw_telemetry=str(Path(power.file.name).resolve()), state_after=hw.state(), **energy)


def aggregate(rows):
    requests = [q for row in rows for q in row['requests']]
    energy = sum(row['total_energy_j'] for row in rows)
    duration = sum(row['measured_duration_s'] for row in rows)
    return dict(blocks=len(rows), requests=len(requests), total_energy_j=energy,
                duration_s=duration, avg_power_w=energy/duration,
                energy_per_token_j=energy/sum(row['output_tokens'] for row in rows),
                ttft_ms=statistics.median(q['ttft_ms'] for q in requests),
                tpot_ms=statistics.median(q['tpot_ms'] for q in requests),
                ttft_p95_ms=v2.percentile([q['ttft_ms'] for q in requests], .95),
                tpot_p95_ms=v2.percentile([q['tpot_ms'] for q in requests], .95))


def paired_interval(a, b, metric, alpha, repetitions, seed):
    if len(a) != len(b) or not a:
        raise ValueError('Paired blocks are missing')

    def value(rows):
        energy = sum(r['total_energy_j'] for r in rows)
        denominator = sum(r['output_tokens'] if metric == 'energy_per_token_j'
                          else r['measured_duration_s'] for r in rows)
        return energy/denominator

    estimate = 100*(value(a)/value(b)-1)
    if len(a) < 2:
        return dict(delta_pct=estimate, ci_low_pct=None, ci_high_pct=None,
                    confidence=1-alpha, method='insufficient_repeated_blocks')
    rng = random.Random(seed)
    distribution = []
    for _ in range(repetitions):
        indices = [rng.randrange(len(a)) for _ in a]
        aa, bb = [a[i] for i in indices], [b[i] for i in indices]
        distribution.append(100*(value(aa)/value(bb)-1))
    return dict(delta_pct=estimate, ci_low_pct=v2.percentile(distribution, alpha/2),
                ci_high_pct=v2.percentile(distribution, 1-alpha/2), confidence=1-alpha,
                method='paired_repeat_block_percentile_bootstrap')


def report(out, settings, preset, tasks, seed):
    groups = defaultdict(dict)
    for row in v2.rows(out, 'blocks'):
        task = row['task']
        key = (tuple(task['workload']), task['role'])
        if task['repeat'] in groups[key]:
            raise RuntimeError('Duplicate repeat in validation output')
        groups[key][task['repeat']] = row
    expected = settings['quick']['repeats'] if preset == 'quick' else settings['repeats']
    summary, slo_rows, comparisons = [], [], []
    for (workload, role), by_repeat in sorted(groups.items()):
        rows = [by_repeat[r] for r in sorted(by_repeat)]
        point = rows[0]['task']['point']
        item = dict(workload='/'.join(map(str, workload)), role=role, point=point,
                    complete=set(by_repeat)==set(range(expected)), **aggregate(rows))
        summary.append(item)
        requests = [q for row in rows for q in row['requests']]
        for name, ttft in settings['ttft_scenarios_ms'].items():
            for tpot in settings['tpot_slos_ms']:
                k = sum(q['tpot_ms'] <= tpot and (ttft is None or q['ttft_ms'] <= ttft) for q in requests)
                ci = v2.wilson(k, len(requests))
                slo_rows.append(dict(workload=item['workload'], role=role, point=point,
                                     scenario=name, ttft_limit_ms=ttft, tpot_limit_ms=tpot,
                                     complete=item['complete'], requests=len(requests), passed=k,
                                     observed_attainment=k/len(requests), wilson_low=ci[0], wilson_high=ci[1],
                                     observed_slo_pass=item['complete'] and k/len(requests)>=settings['required_observed_attainment'],
                                     limitation='Wilson assumes independent requests; within-block correlation and serving queues are not covered'))
        if role in ('dynamic', 'max_clock'):
            continue
        for baseline in ('dynamic', 'max_clock'):
            base = groups.get((workload, baseline), {})
            common = sorted(set(by_repeat) & set(base))
            if not common:
                continue
            a, b = [by_repeat[r] for r in common], [base[r] for r in common]
            for left, right in zip(a, b):
                if (left['output_tokens'] != right['output_tokens'] or
                    len(left['requests']) != len(right['requests']) or
                    [q['prompt_sha256'] for q in left['requests']] != [q['prompt_sha256'] for q in right['requests']]):
                    raise RuntimeError('Paired blocks do not contain identical requested work')
            primary = role == 'energy_candidate' and baseline == 'max_clock'
            alpha = settings['statistics']['family_alpha']
            if primary:
                alpha /= settings['statistics']['primary_family_size']
            record = dict(workload=item['workload'], role=role, point=point, baseline=baseline,
                          paired_blocks=len(common), complete=set(common)==set(range(expected)),
                          primary_energy_comparison=primary,
                          primary_family_size=settings['statistics']['primary_family_size'] if primary else None,
                          uncertainty_scope='new validation blocks only; no serving or text-quality claim')
            for metric in ('energy_per_token_j', 'avg_power_w'):
                metric_alpha = alpha if metric == 'energy_per_token_j' else settings['statistics']['family_alpha']
                identity = (seed, workload, role, baseline, metric)
                interval = paired_interval(a, b, metric, metric_alpha,
                                           settings['statistics']['bootstrap_replicates'],
                                           int(v2.digest(identity)[:16], 16))
                for k, value in interval.items():
                    record[f'{metric}_{k}'] = value
            high = record['energy_per_token_j_ci_high_pct']
            low = record['energy_per_token_j_ci_low_pct']
            record['energy_evidence'] = ('incomplete' if not record['complete'] or high is None else
                'lower_energy_interval_below_zero' if high < 0 else
                'higher_energy_interval_above_zero' if low > 0 else 'inconclusive_interval_crosses_zero')
            comparisons.append(record)
    v2.atomic(out/'summary.json', summary)
    v2.atomic(out/'paired_comparisons.json', comparisons)
    phase.write_csv(out/'summary.csv', summary)
    phase.write_csv(out/'paired_comparisons.csv', comparisons)
    phase.write_csv(out/'slo_attainment.csv', slo_rows)
    completed = sum(len(g) for g in groups.values())
    lines = ['# Frozen-candidate independent validation', '',
             f'Completed blocks: {completed}/{len(tasks)}. Preset: {preset}.',
             'Validation data do not reselect candidates. GPU/CPU locks are a named hardware-control extension,',
             'not an unchanged original EnergyInfra controller, and not phase-switch serving.',
             'Fixed requests and token lengths per block; warmup and idle gaps excluded from measured energy.',
             'VIN is input-rail power, not calibrated battery power. No queue/network delay is included.', '',
             '| Workload | Role | Point | Blocks | TTFT ms | TPOT ms | W | J/token |',
             '|---|---|---|---:|---:|---:|---:|---:|']
    for r in summary:
        lines.append(f"| {r['workload']} | {r['role']} | {r['point']} | {r['blocks']}/{expected} | " +
                     ' | '.join(f'{r[k]:.3f}' for k in ('ttft_ms', 'tpot_ms', 'avg_power_w', 'energy_per_token_j'))+' |')
    lines.extend(['', '## Paired comparisons', '',
                  'Negative deltas mean lower power/energy. Intervals resample whole paired repeat blocks.',
                  'Primary energy comparisons against MaxClock use Bonferroni-adjusted intervals across three workloads.',
                  'Secondary comparisons and power intervals are nominal 95%, without multiple-comparison correction.',
                  'A lower-energy interval alone is NOT a joint-SLO success or a production guarantee.', '',
                  '| Workload | Role | Baseline | Pairs | Power delta % | Energy delta % | Energy interval % | Evidence |',
                  '|---|---|---|---:|---:|---:|---|---|'])
    for r in comparisons:
        lo, hi = r['energy_per_token_j_ci_low_pct'], r['energy_per_token_j_ci_high_pct']
        interval = '--' if lo is None else f'[{lo:.3f}, {hi:.3f}] ({100*r["energy_per_token_j_confidence"]:.2f}%)'
        lines.append(f"| {r['workload']} | {r['role']} | {r['baseline']} | {r['paired_blocks']} | "
                     f"{r['avg_power_w_delta_pct']:.3f} | {r['energy_per_token_j_delta_pct']:.3f} | {interval} | {r['energy_evidence']} |")
    lines.extend(['', 'See slo_attainment.csv for every TPOT 50/75/100 ms and TTFT 1/2 s scenario,',
                  'plus TPOT-only. TTFT constraints are not silently relaxed for long prompts.',
                  'Observed attainment >=95% is distinct from a statistical guarantee; request-level Wilson',
                  'intervals assume independence and may be optimistic with within-block correlation.',
                  'Profile captures are separate and never used in these metrics.'])
    (out/'RESULTS.md').write_text('\n'.join(lines)+'\n')
    emit(report=str(out/'RESULTS.md'), completed=completed, total=len(tasks))


def stop_profile(proc, pid_file):
    # Stop the actual Python worker first, allowing its finally block to restore
    # sysfs boundaries. Do not kill the whole profiler tree before restoration.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if proc.poll() is None:
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text().strip()), signal.SIGTERM)
            except ProcessLookupError:
                pass
        else:
            proc.terminate()
        proc.wait()


def profile_pair(out, settings, diagnostic_path, profiler, seed):
    binary = shutil.which(profiler)
    if not binary:
        raise RuntimeError(f'{profiler} is not on PATH; install a matching JetPack/CUDA ARM64 profiler or add its bin directory')
    spec = settings['profile_pair']
    target = out/'cpu_pair'
    target.mkdir(exist_ok=True)
    schedule = []
    labels = list(spec['points'])
    random.Random(seed + 9371).shuffle(labels)
    for repeat in range(spec['repeats']):
        order = labels if repeat % 2 == 0 else list(reversed(labels))
        for selected_phase in spec['phases']:
            for label in order:
                schedule.append(dict(repeat=repeat, phase=selected_phase, label=label,
                                     point=spec['points'][label], profiler=profiler))
    v2.atomic(target/f'{profiler}_jobs.json', schedule)
    tool_version = subprocess.run([binary, '--version'], capture_output=True, text=True, timeout=30)
    profiler_env = dict(binary=str(Path(binary).resolve()), binary_sha256=v2.file_hash(Path(binary).resolve()),
                        version_stdout=tool_version.stdout, version_stderr=tool_version.stderr,
                        version_returncode=tool_version.returncode)
    env_path = target/f'{profiler}_environment.json'
    if env_path.exists() and json.loads(env_path.read_text()) != profiler_env:
        raise RuntimeError('Profiler changed; use a new run directory')
    v2.atomic(env_path, profiler_env)
    for index, job in enumerate(schedule):
        marker = target/(v2.digest(job)+'.json')
        if marker.exists():
            continue
        prefix = target/f"{profiler}_{job['phase']}_{job['label']}_{job['repeat']}_{uuid.uuid4().hex[:10]}"
        pid_file = Path(str(prefix)+'.worker.pid')
        log_path = Path(str(prefix)+'.log')
        if profiler == 'nsys':
            opts = ['profile', '--trace=cuda,osrt', '--sample=none', '--cpuctxsw=none',
                    '--capture-range=cudaProfilerApi', '--capture-range-end=stop',
                    '--cuda-graph-trace=node', '--output='+str(prefix)]
            artifact = Path(str(prefix)+'.nsys-rep')
        else:
            opts = ['--profile-from-start', 'off', '--clock-control', 'none',
                    '--launch-count', str(spec['ncu_launch_count']),
                    '--section', 'SpeedOfLight', '--section', 'MemoryWorkloadAnalysis',
                    '--section', 'ComputeWorkloadAnalysis', '--section', 'Occupancy',
                    '--export', str(prefix)]
            artifact = Path(str(prefix)+'.ncu-rep')
        command = [binary, *opts, sys.executable, '-u', str(Path(phase.__file__).resolve()), 'profile',
                   '--config', str(diagnostic_path), '--run-dir', str(target/'hardware_run'),
                   '--phase', job['phase'], '--profiler-kind', profiler, '--point', job['point'],
                   '--prompt-tokens', str(spec['prompt_tokens']), '--pid-file', str(pid_file)]
        emit(event='profile_start', index=index+1, total=len(schedule), job=job, log=str(log_path))
        with log_path.open('w') as log:
            proc = subprocess.Popen(command, cwd=v2.ROOT, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                rc = proc.wait()
            except BaseException:
                stop_profile(proc, pid_file)
                raise
        if rc != 0 or not artifact.exists():
            raise RuntimeError(f'Profiler failed or report missing (exit {rc}); inspect {log_path}')
        v2.atomic(marker, dict(job=job, command=command, report=str(artifact), log=str(log_path),
                              scope='profiler_diagnostic_not_benchmark'))
        v2.atomic(out/'profile_progress.json', dict(completed=index+1, total=len(schedule)))
        emit(event='profile_complete', completed=index+1, total=len(schedule), report=str(artifact))
    emit(profile_pair_complete=True, captures=len(schedule), directory=str(target))


def validate_hardware(hw, cfg, diagnostic, tasks):
    l4t = Path('/etc/nv_tegra_release').read_text()
    expected = diagnostic['platform_version']
    major, revision = re.search(r'\bR(\d+)\b', l4t), re.search(r'REVISION:\s*([\d.]+)', l4t)
    if (not major or not revision or major.group(1) != expected['l4t_major'] or
        revision.group(1) != expected['l4t_revision']):
        raise RuntimeError('L4T profile mismatch')
    gpus, cpus = hw.paths.gpu_available_hz(), hw.paths.cpu_available_hz()
    for task in tasks:
        point = task['hardware']
        if point['mode'] in ('dynamic', 'max_clock'):
            continue
        if point['gpu_hz'] not in gpus or point['cpu_khz'] not in cpus or point['emc_hz'] not in cfg['platform']['emc_hz']:
            raise RuntimeError(f'Unsupported point: {point}')
    mode = None
    if shutil.which('nvpmodel'):
        q = subprocess.run(['nvpmodel', '-q'], capture_output=True, text=True, timeout=15)
        if q.returncode:
            raise RuntimeError('Cannot record the active nvpmodel mode')
        mode = q.stdout.strip()
    return dict(l4t=l4t, nvpmodel_query=mode, platform=hw.paths.describe(),
                platform_config_sha256=v2.file_hash(hw.paths.platform_config['config_path']),
                model_sha256=v2.file_hash(cfg['model']['path']),
                llama_cpp_python=importlib.metadata.version('llama-cpp-python'))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('stage', choices=['plan', 'validate', 'report', 'profile-pair', 'restore'])
    ap.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--preset', choices=['quick', 'full'], default='full')
    ap.add_argument('--profiler', choices=['nsys', 'ncu'], default='nsys')
    args = ap.parse_args()
    settings = json.loads(args.config.read_text())
    if settings['schema'] != 'energyinfra-phase-validation-v1':
        raise RuntimeError('Unsupported validation schema')
    diagnostic_path = phase.root_path(settings['diagnostic_config'])
    diagnostic = json.loads(diagnostic_path.read_text())
    cfg = copy.deepcopy(json.loads(phase.root_path(diagnostic['base_config']).read_text()))
    cfg['model']['path'] = str(phase.root_path(diagnostic['model_path']))
    cfg['measurement'].update(diagnostic['measurement'])
    cfg['measurement'].update(settings['measurement'])
    if args.preset == 'quick':
        cfg['measurement']['warmup_requests'] = 1
    tasks = jobs(settings, diagnostic, args.preset, cfg['seed'])
    if args.stage == 'plan':
        emit(blocks=len(tasks), preset=args.preset, requests=sum(t['requests_per_block'] for t in tasks),
             model=cfg['model']['path'], candidates=settings['workloads'], changes_hardware=False)
        return
    out = args.run_dir.resolve()
    source = phase.root_path(settings['selection_source'])
    if out == v2.ROOT or out == source or out == phase.root_path(diagnostic['model_path']).parent:
        raise RuntimeError('Use a new independent validation directory')
    out.mkdir(parents=True, exist_ok=True)
    with (out/'campaign.lock').open('a') as campaign:
        fcntl.flock(campaign, fcntl.LOCK_EX | fcntl.LOCK_NB)
        emit(worker_pid=os.getpid(), stage=args.stage, run_dir=str(out))
        manifest = out/'protocol.json'
        if args.stage == 'restore':
            cfg = json.loads(manifest.read_text())['base_config']
        else:
            sources = [Path(__file__).resolve(), Path(v2.__file__).resolve(), Path(phase.__file__).resolve(),
                       v2.ROOT/'src/controller/jetson_sysfs.py', v2.ROOT/'src/controller/platform_config.py']
            identity = dict(schema=settings['schema'], settings=settings, diagnostic=diagnostic,
                            base_config=cfg, preset=args.preset,
                            sources={str(p.relative_to(v2.ROOT)): v2.file_hash(p) for p in sources},
                            selection_artifacts={name: v2.file_hash(source/name)
                                                 for name in ('protocol.json', 'environment.json', 'summary.json')})
            if manifest.exists() and json.loads(manifest.read_text()) != identity:
                raise RuntimeError('Sources/model settings/candidates changed; use a new run directory')
            v2.atomic(manifest, identity)
        if args.stage == 'report':
            report(out, settings, args.preset, tasks, cfg['seed'])
            return
        if os.geteuid() != 0:
            raise RuntimeError('Hardware stages require foreground sudo; use the nohup launcher')
        signal.signal(signal.SIGTERM, interrupted)
        signal.signal(signal.SIGINT, interrupted)
        if args.stage == 'profile-pair':
            try:
                profile_pair(out, settings, diagnostic_path, args.profiler, cfg['seed'])
            except BaseException as exc:
                v2.atomic(out/'last_failure.json', dict(stage=args.stage, error=repr(exc)))
                raise
            return
        with open('/run/energyinfra-v2-hardware.lock', 'a') as hardware_lock:
            fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            hw = phase.IsolatedHardware(cfg)
            pending, snapshot_path = out/'restore_pending.json', out/'hardware_snapshot.json'
            if args.stage == 'restore':
                hw.restore(json.loads(snapshot_path.read_text()))
                v2.atomic(pending, dict(pending=False))
                emit(hardware_restored=True)
                return
            if pending.exists() and json.loads(pending.read_text())['pending']:
                raise RuntimeError('Previous hardware restoration is pending; run restore before resuming')
            environment = validate_hardware(hw, cfg, diagnostic, tasks)
            selected_environment = json.loads((source/'environment.json').read_text())
            if environment['model_sha256'] != selected_environment['model_sha256']:
                raise RuntimeError('Validation model differs from the frozen selection model')
            env_path = out/'environment.json'
            if env_path.exists() and json.loads(env_path.read_text()) != environment:
                raise RuntimeError('Model/runtime/nvpmodel/platform changed; use a new run directory')
            v2.atomic(env_path, environment)
            v2.atomic(out/'jobs.json', tasks)
            (out/'blocks').mkdir(exist_ok=True)
            snapshot = hw.state()
            v2.atomic(snapshot_path, snapshot)
            v2.atomic(pending, dict(pending=True))
            engine = power = None
            completed = 0
            try:
                hw.apply(dict(mode='dynamic'))
                engine = v2.Tokens(cfg)
                power = phase.Telemetry(out, cfg)
                for task in tasks:
                    target = out/'blocks'/(v2.digest(task)+'.json')
                    if target.exists():
                        completed += 1
                        continue
                    temperature = hw.paths.temperature_c()
                    if temperature is not None and temperature >= cfg['measurement']['abort_temperature_c']:
                        raise RuntimeError('Thermal guard before next block')
                    emit(event='block_start', completed=completed, total=len(tasks), task=task)
                    configured = hw.apply(task['hardware'])
                    time.sleep(cfg['measurement']['settle_s'])
                    result = measure(engine, power, hw, cfg, diagnostic, settings, task, configured)
                    v2.atomic(target, result)
                    completed += 1
                    status = dict(completed=completed, total=len(tasks), task=task)
                    v2.atomic(out/'progress.json', status)
                    emit(event='block_complete', j_per_token=result['energy_per_token_j'], **status)
                emit(measurements_complete=True, completed=completed, total=len(tasks))
            except BaseException as exc:
                v2.atomic(out/'last_failure.json', dict(stage=args.stage, error=repr(exc), time=time.time()))
                raise
            finally:
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                signal.signal(signal.SIGINT, signal.SIG_IGN)
                try:
                    if power:
                        power.close()
                finally:
                    try:
                        if engine:
                            engine.model.close()
                    finally:
                        hw.restore(snapshot)
                        v2.atomic(pending, dict(pending=False))
                        emit(hardware_restored=True)
            # Bootstrap analysis does not keep experimental frequency settings.
            signal.signal(signal.SIGTERM, interrupted)
            signal.signal(signal.SIGINT, interrupted)
            report(out, settings, args.preset, tasks, cfg['seed'])
            emit(validation_complete=True)


if __name__ == '__main__':
    main()
