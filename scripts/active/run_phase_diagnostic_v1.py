#!/usr/bin/env python3
"""Isolated phase/frequency attribution, not an original-policy result.

Use unchanged v2 token generation and VIN integration. Correct EMC observation
locally using tegrastats; never reinterpret debugfs clk_rate as a reliable clock.
GPU/CPU locks are experimental isolation controls, not a new serving policy.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import copy
import csv
import ctypes
import ctypes.util
import fcntl
import importlib.metadata
import json
import math
import os
from pathlib import Path
import random
import re
import signal
import statistics
import time
import uuid

import run_energyinfra_v2 as v2


DEFAULT_CONFIG = v2.ROOT / 'configs/experiments/thor_phase_diagnostic_v1.json'


def emit(**values):
    print(json.dumps(values), flush=True)


def root_path(value):
    return (v2.ROOT / value).resolve()


def points(settings):
    result = {'dynamic': dict(mode='dynamic'), 'max_clock': dict(mode='max_clock')}

    def add(g, e, c, mode='isolated', cpu_mode='lock', suffix='lock'):
        name = f'g{g//1000000}_e{e//1000000}_c{c//1000}_{suffix}'
        result[name] = dict(mode=mode, gpu_hz=g, emc_hz=e, cpu_khz=c, cpu_mode=cpu_mode)

    grid = settings['grid']
    for g in grid['gpu_hz']:
        for e in grid['emc_hz']:
            add(g, e, grid['cpu_khz'])
    cpu = settings['cpu_probe']
    for c in cpu['cpu_khz']:
        add(cpu['gpu_hz'], cpu['emc_hz'], c)
    add(cpu['gpu_hz'], cpu['emc_hz'], cpu['dynamic_cpu_cap_khz'],
        cpu_mode='dynamic_cap', suffix='gpu_lock_cpu_dynamic')
    if cpu.get('include_cap_reference'):
        add(cpu['gpu_hz'], cpu['emc_hz'], cpu['dynamic_cpu_cap_khz'],
            mode='cap', cpu_mode='dynamic_cap', suffix='cap')
    return result


def make_jobs(settings, preset, seed):
    hardware = points(settings)
    spec = settings['quick'] if preset == 'quick' else settings
    names = spec.get('point_names', list(hardware))
    result = []
    # Randomize within each repeat, keeping every point represented in each round.
    for repeat in range(spec['repeats']):
        batch = [dict(point=n, hardware=hardware[n], workload=w, repeat=repeat)
                 for w in spec['workloads'] for n in names]
        random.Random(seed + 8100 + repeat).shuffle(batch)
        result.extend(batch)
    return result


class IsolatedHardware(v2.Hardware):
    def apply(self, point):
        if point['mode'] in ('dynamic', 'max_clock', 'cap'):
            return super().apply(point)
        g, c, e = point['gpu_hz'], point['cpu_khz'], point['emc_hz']
        self.domain(self.gpu, g, g, self.p['gpu_lock_governor'])
        cpu_locked = point['cpu_mode'] == 'lock'
        for path in self.cpus:
            self.domain(path, c if cpu_locked else min(self.paths.cpu_available_hz()), c,
                        self.p['cpu_lock_governor' if cpu_locked else 'cpu_dynamic_governor'], True)
        self.emc.write_text(str(e))
        if int(self.emc.read_text()) != e:
            raise RuntimeError('EMC cap readback mismatch')
        return self.state()


def parse_clocks(raw):
    emc = re.search(r'\bEMC_FREQ\s+(?:(\d+(?:\.\d+)?)%)?@(\d+(?:\.\d+)?)', raw)
    gpu = re.search(r'\bGR3D_FREQ\s+(?:\d+(?:\.\d+)?%)?@(\[[^\]]+\]|\d+(?:\.\d+)?)', raw)
    cpu = re.search(r'\bCPU\s+\[([^\]]*)\]', raw)
    gpu_values = [float(v) for v in re.findall(r'\d+(?:\.\d+)?', gpu.group(1))] if gpu else []
    cores = []
    if cpu:
        for index, entry in enumerate(cpu.group(1).split(',')):
            match = re.fullmatch(r'\s*(\d+(?:\.\d+)?)%@(\d+(?:\.\d+)?)\s*', entry)
            cores.append(dict(cpu=index, online=bool(match), raw=entry.strip(),
                              utilization_pct=float(match.group(1)) if match else None,
                              mhz=float(match.group(2)) if match else None))
    temperatures = {name: float(value) for name, value in
                    re.findall(r'\b(cpu|gpu|tj|soc\d*)@(-?\d+(?:\.\d+)?)C', raw)}
    return dict(source='tegrastats', emc_mhz=float(emc.group(2)) if emc else None,
                emc_reported_utilization_pct=float(emc.group(1)) if emc and emc.group(1) else None,
                gpu_mhz=gpu_values, cpu_cores=cores, temperatures_c=temperatures)


class Telemetry(v2.Power):
    def __init__(self, directory, cfg):
        self.clocks = []
        super().__init__(directory, cfg)

    def read(self):
        try:
            for line in self.proc.stdout:
                now = time.monotonic()
                match = re.search(r'(?<!\S)' + re.escape(self.rail) + r'\s+(\d+)mW/', line)
                value = int(match.group(1)) / 1000 if match else None
                clocks = parse_clocks(line)
                self.file.write(json.dumps(dict(t=now, power_w=value, clocks=clocks, raw=line.rstrip())) + '\n')
                self.file.flush()
                with self.lock:
                    self.clocks.append(dict(t=now, **clocks))
                    if value is not None:
                        self.samples.append((now, value))
        except Exception as exc:
            self.error = repr(exc)

    def clock_summary(self, start, end, point, settings):
        with self.lock:
            samples = [s for s in self.clocks if start <= s['t'] <= end]
        emc = [s['emc_mhz'] for s in samples if s['emc_mhz'] is not None]
        gpu = [f for s in samples for f in s['gpu_mhz']]
        cpu = defaultdict(list)
        for s in samples:
            for core in s['cpu_cores']:
                if core['mhz'] is not None:
                    cpu[core['cpu']].append(core['mhz'])
        temps = [t for s in samples for t in s['temperatures_c'].values()]
        cap = point.get('emc_hz')
        return dict(source='tegrastats_host_receipt', samples=len(samples), emc_samples=len(emc),
                    emc_mhz_histogram=dict(Counter(emc)),
                    emc_mhz_median=statistics.median(emc) if emc else None,
                    gpu_mhz_median=statistics.median(gpu) if gpu else None,
                    gpu_mhz_min=min(gpu) if gpu else None,
                    gpu_mhz_max=max(gpu) if gpu else None,
                    cpu_mhz_median_by_core={str(k): statistics.median(v) for k, v in cpu.items()},
                    temperature_max_c=max(temps) if temps else None,
                    emc_above_cap_samples=sum(f > cap / 1000000 + settings['telemetry']['emc_tolerance_mhz']
                                              for f in emc) if cap else None)


def phase_metrics(power, start, end, point, settings):
    clocks = power.clock_summary(start, end, point, settings)
    count = settings['measurement']['min_phase_samples']
    minimum_duration = count * settings['measurement']['interval_ms'] / 1000
    data = dict(start=start, end=end, duration_s=end-start, clocks=clocks, energy=None)
    if end - start < minimum_duration:
        data['energy_status'] = 'undersampled_short_phase'
        return data
    try:
        data['energy'] = power.energy(start, end, count)
        data['energy_status'] = 'coarse_bracketed_estimate_not_kernel_energy'
    except RuntimeError as exc:
        data['energy_status'] = f'unavailable: {exc}'
    return data


def measure(engine, power, hw, cfg, settings, task):
    pl, ol = task['workload']
    for _ in range(cfg['measurement']['warmup_requests']):
        engine.run(pl, ol)
    power.wait_after(time.monotonic())
    requests = []
    start = time.monotonic()
    while not requests or time.monotonic() - start < cfg['measurement']['min_block_s']:
        requests.append(engine.run(pl, ol))
    end = time.monotonic()
    energy = power.energy(start, end, cfg['measurement']['min_samples'])
    clocks = power.clock_summary(start, end, task['hardware'], settings)
    if clocks['emc_samples'] < cfg['measurement']['min_samples']:
        raise RuntimeError('Missing tegrastats EMC frequency samples; no debugfs fallback is allowed')
    if clocks['temperature_max_c'] is not None and clocks['temperature_max_c'] >= cfg['measurement']['abort_temperature_c']:
        raise RuntimeError('Thermal stop; keep raw telemetry and resume only after addressing temperature')
    for q in requests:
        first, last = q['token_times'][0], q['token_times'][-1]
        q['phases'] = dict(prefill=phase_metrics(power, q['start'], first, task['hardware'], settings),
                           decode=phase_metrics(power, first, last, task['hardware'], settings))
    tokens = sum(q['output_tokens'] for q in requests)
    return dict(task=task, valid=True, requests=requests, start=start, end=end,
                measured_duration_s=end-start, output_tokens=tokens,
                energy_per_token_j=energy['total_energy_j']/tokens,
                clocks=clocks, raw_telemetry=str(Path(power.file.name).resolve()),
                state_after=hw.state(), **energy)


def write_csv(path, rows):
    if not rows:
        return
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, keys)
        writer.writeheader()
        writer.writerows(rows)


def report(out, settings, preset):
    grouped = defaultdict(list)
    for row in v2.rows(out, 'blocks'):
        grouped[(tuple(row['task']['workload']), row['task']['point'])].append(row)
    expected = settings['quick']['repeats'] if preset == 'quick' else settings['repeats']
    summary, slos = [], []
    for (workload, point), rows in sorted(grouped.items()):
        req = [q for r in rows for q in r['requests']]
        total = sum(r['total_energy_j'] for r in rows)
        duration = sum(r['measured_duration_s'] for r in rows)
        item = dict(workload='/'.join(map(str, workload)), point=point, blocks=len(rows),
                    complete=len(rows)==expected, requests=len(req),
                    ttft_ms=statistics.median(q['ttft_ms'] for q in req),
                    ttft_p95_ms=v2.percentile([q['ttft_ms'] for q in req], .95),
                    tpot_ms=statistics.median(q['tpot_ms'] for q in req),
                    tpot_p95_ms=v2.percentile([q['tpot_ms'] for q in req], .95),
                    avg_power_w=total/duration,
                    energy_per_token_j=total/sum(r['output_tokens'] for r in rows))
        for phase in ('prefill', 'decode'):
            windows = [q['phases'][phase] for q in req]
            measured = [w for w in windows if w['energy'] is not None]
            item[f'{phase}_energy_windows'] = len(measured)
            item[f'{phase}_total_windows'] = len(windows)
            # Do not silently average only the longer, better-sampled requests.
            item[f'{phase}_avg_power_w'] = (sum(w['energy']['total_energy_j'] for w in measured) /
                sum(w['duration_s'] for w in measured)) if len(measured)==len(windows) else None
            item[f'{phase}_energy_per_request_j'] = (sum(w['energy']['total_energy_j'] for w in measured) /
                len(req)) if len(measured)==len(windows) else None
        summary.append(item)
        for tpot in settings['tpot_slos_ms']:
            for ttft in settings['ttft_slos_ms']:
                k = sum(q['tpot_ms'] <= tpot and q['ttft_ms'] <= ttft for q in req)
                ci = v2.wilson(k, len(req))
                slos.append(dict(workload=item['workload'], point=point, complete=item['complete'],
                                 tpot_limit_ms=tpot, ttft_limit_ms=ttft, passed=k, requests=len(req),
                                 observed_attainment=k/len(req), ci95_low=ci[0], ci95_high=ci[1],
                                 scope='diagnostic_samples_not_independent_SLO_validation'))
    for item in summary:
        for baseline in ('dynamic', 'max_clock'):
            base = next((r for r in summary if r['workload']==item['workload'] and
                         r['point']==baseline and r['complete']), None)
            for metric in ('avg_power_w', 'energy_per_token_j', 'ttft_ms', 'tpot_ms'):
                item[f'{metric}_delta_vs_{baseline}_pct'] = (100*(item[metric]/base[metric]-1)
                                                            if base and item['complete'] else None)
    v2.atomic(out/'summary.json', summary)
    write_csv(out/'summary.csv', summary)
    write_csv(out/'slo_sensitivity.csv', slos)
    lines = ['# Phase/frequency diagnostic', '',
             'Not original-policy evaluation, phase-switch serving, or independently validated optimal points.',
             'Prefill means prompt evaluation plus first-token sampling. Decode excludes that first token.',
             'Whole-request energy includes both phases. Phase energy is a coarse VIN estimate;',
             'undersampled phases have no energy result. No queue/network latency is included.', '',
             '| Workload | Point | Blocks | TTFT ms | TPOT ms | W | J/output token | Prefill W | Decode W |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    def number(value):
        return '--' if value is None else f'{value:.3f}'
    for r in summary:
        lines.append(f"| {r['workload']} | {r['point']} | {r['blocks']}/{expected} | " +
                     ' | '.join(number(r[k]) for k in ('ttft_ms', 'tpot_ms', 'avg_power_w',
                                 'energy_per_token_j', 'prefill_avg_power_w', 'decode_avg_power_w')) + ' |')
    lines.extend(['', 'Use summary.csv for deltas against both baselines and slo_sensitivity.csv for all limits.',
                  'Actual clocks, all CPU cores, temperature and cap excursions are retained in blocks and raw telemetry.',
                  'EMC is capped, not locked. Thermal/power limits can override GPU/CPU frequency requests.'])
    (out/'RESULTS.md').write_text('\n'.join(lines)+'\n')


class CudaCapture:
    def __init__(self):
        candidates = [ctypes.util.find_library('cudart'), 'libcudart.so.13', 'libcudart.so',
                      '/usr/local/cuda/lib64/libcudart.so',
                      '/usr/local/cuda/targets/aarch64-linux/lib/libcudart.so']
        self.lib = None
        for name in candidates:
            if name:
                try:
                    self.lib = ctypes.CDLL(name)
                    break
                except OSError:
                    pass
        if self.lib is None:
            raise RuntimeError('Cannot load CUDA runtime for profiler capture markers')
        for name in ('cudaDeviceSynchronize', 'cudaProfilerStart', 'cudaProfilerStop'):
            fn = getattr(self.lib, name)
            fn.argtypes = []
            fn.restype = ctypes.c_int
        self.active = False

    def call(self, name):
        code = getattr(self.lib, name)()
        if code:
            raise RuntimeError(f'{name} failed with CUDA error {code}')

    def start(self):
        self.call('cudaDeviceSynchronize')
        self.call('cudaProfilerStart')
        self.active = True

    def stop(self):
        if self.active:
            try:
                self.call('cudaDeviceSynchronize')
            finally:
                self.call('cudaProfilerStop')
                self.active = False


def capture(engine, settings, phase, pl):
    steps = settings['profiler']['decode_steps']
    if pl < 1 or pl + steps + 1 > engine.ctx:
        raise ValueError('Profiler prompt/context overflow')
    engine.run(pl, settings['profiler']['warmup_output_tokens'])
    control = CudaCapture()
    prompt = (engine.base * math.ceil(pl/len(engine.base)))[:pl]
    engine.model.reset()
    generator = engine.model.generate(prompt, temp=0.0, top_p=1.0, repeat_penalty=1.0, reset=True)
    tokens = []
    try:
        if phase == 'prefill':
            control.start()
        tokens.append(int(next(generator)))
        if phase == 'decode':
            control.start()
            for _ in range(steps):
                tokens.append(int(next(generator)))
    finally:
        try:
            control.stop()
        finally:
            generator.close()
    return dict(phase=phase, prompt_tokens=pl, output_tokens=len(tokens), token_ids=tokens,
                prompt_sha256=v2.digest(prompt), capture_control='cudaProfilerStart/Stop',
                scope='profiler_diagnostic_only_no_performance_or_energy_claim')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('stage', choices=['plan', 'sweep', 'report', 'profile', 'restore'])
    ap.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--preset', choices=['quick', 'full'], default='full')
    ap.add_argument('--point', default='g1485_e4266_c1458_lock')
    ap.add_argument('--phase', choices=['prefill', 'decode'], default='decode')
    ap.add_argument('--prompt-tokens', type=int, default=512)
    ap.add_argument('--profiler-kind', choices=['nsys', 'ncu'])
    ap.add_argument('--pid-file', type=Path)
    args = ap.parse_args()
    settings = json.loads(args.config.read_text())
    if settings['schema'] != 'energyinfra-phase-diagnostic-v1':
        raise RuntimeError('Unsupported diagnostic schema')
    if settings['telemetry']['clock_source'] != 'tegrastats':
        raise RuntimeError('This adapter requires tegrastats clock observations')
    cfg = copy.deepcopy(json.loads(root_path(settings['base_config']).read_text()))
    cfg['model']['path'] = str(root_path(settings['model_path']))
    cfg['measurement'].update(settings['measurement'])
    tasks = make_jobs(settings, args.preset, cfg['seed'])
    if args.stage == 'plan':
        emit(preset=args.preset, blocks=len(tasks), points=points(settings),
             model=cfg['model']['path'], hardware_changes=False)
        return
    out = args.run_dir.resolve()
    if out == root_path(settings['model_path']).parent or out == v2.ROOT:
        raise RuntimeError('Use a separate diagnostic run directory')
    out.mkdir(parents=True, exist_ok=True)
    with (out/'campaign.lock').open('a') as campaign:
        fcntl.flock(campaign, fcntl.LOCK_EX | fcntl.LOCK_NB)
        emit(worker_pid=os.getpid(), stage=args.stage, run_dir=str(out))
        if args.pid_file:
            args.pid_file.write_text(str(os.getpid())+'\n')
        manifest = out/'protocol.json'
        identity = dict(schema=settings['schema'], settings=settings, base_config=cfg, preset=args.preset,
                        sources={str(p.relative_to(v2.ROOT)): v2.file_hash(p) for p in
                                 [Path(__file__).resolve(), Path(v2.__file__).resolve(),
                                  v2.ROOT/'src/controller/jetson_sysfs.py',
                                  v2.ROOT/'src/controller/platform_config.py']})
        if args.stage != 'restore':
            if manifest.exists() and json.loads(manifest.read_text()) != identity:
                raise RuntimeError('Configuration/source/preset changed; use a new run directory')
            v2.atomic(manifest, identity)
        elif manifest.exists():
            cfg = json.loads(manifest.read_text())['base_config']
        if args.stage == 'report':
            report(out, settings, args.preset)
            return
        if os.geteuid() != 0:
            raise RuntimeError('Use foreground sudo for hardware stages; do not put a password prompt in nohup')
        with open('/run/energyinfra-v2-hardware.lock', 'a') as hardware_lock:
            fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            hw = IsolatedHardware(cfg)
            pending, snapshot_path = out/'restore_pending.json', out/'hardware_snapshot.json'
            if args.stage == 'restore':
                hw.restore(json.loads(snapshot_path.read_text()))
                v2.atomic(pending, dict(pending=False))
                emit(restored=True)
                return
            if pending.exists() and json.loads(pending.read_text())['pending']:
                raise RuntimeError('Previous restore pending; run the restore stage before resuming')
            l4t = Path('/etc/nv_tegra_release').read_text()
            version = settings['platform_version']
            major, revision = re.search(r'\bR(\d+)\b', l4t), re.search(r'REVISION:\s*([\d.]+)', l4t)
            if not major or not revision or major.group(1) != version['l4t_major'] or revision.group(1) != version['l4t_revision']:
                raise RuntimeError('L4T profile mismatch; create a version-specific configuration')
            for point in points(settings).values():
                if point['mode'] in ('dynamic', 'max_clock'):
                    continue
                if (point['gpu_hz'] not in hw.paths.gpu_available_hz() or
                    point['cpu_khz'] not in hw.paths.cpu_available_hz() or
                    point['emc_hz'] not in cfg['platform']['emc_hz']):
                    raise RuntimeError(f'Unsupported diagnostic point: {point}')
            if args.stage == 'profile' and (not args.profiler_kind or args.point not in points(settings)):
                raise RuntimeError('Use the profiler launcher and a point from the diagnostic configuration')
            environment = dict(model_sha256=v2.file_hash(cfg['model']['path']), l4t=l4t,
                               llama_cpp_python=importlib.metadata.version('llama-cpp-python'),
                               platform=hw.paths.describe(),
                               platform_config_sha256=v2.file_hash(hw.paths.platform_config['config_path']),
                               emc_observation='tegrastats; debugfs clk_rate is not used')
            env_path = out/'environment.json'
            if env_path.exists() and json.loads(env_path.read_text()) != environment:
                raise RuntimeError('Model/runtime/platform changed; use a new run directory')
            v2.atomic(env_path, environment)
            (out/'blocks').mkdir(exist_ok=True)
            snapshot = hw.state()
            v2.atomic(snapshot_path, snapshot)
            v2.atomic(pending, dict(pending=True))
            def stop(signum, frame):
                raise KeyboardInterrupt(f'signal {signum}')
            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            engine = power = None
            try:
                hw.apply(dict(mode='dynamic'))
                engine = v2.Tokens(cfg)
                if args.stage == 'profile':
                    point = points(settings)[args.point]
                    state = hw.apply(point)
                    time.sleep(cfg['measurement']['settle_s'])
                    result = capture(engine, settings, args.phase, args.prompt_tokens)
                    target = out/'captures'
                    target.mkdir(exist_ok=True)
                    v2.atomic(target/f'{args.profiler_kind}_{args.phase}_{uuid.uuid4().hex}.json',
                              dict(point=args.point, configured=state, profiler=args.profiler_kind, **result))
                    emit(capture_complete=True, **result)
                else:
                    v2.atomic(out/'jobs.json', tasks)
                    power = Telemetry(out, cfg)
                    completed = 0
                    for task in tasks:
                        target = out/'blocks'/(v2.digest(task)+'.json')
                        if target.exists():
                            completed += 1
                            continue
                        temperature = hw.paths.temperature_c()
                        if temperature is not None and temperature >= cfg['measurement']['abort_temperature_c']:
                            raise RuntimeError('Thermal stop before next point')
                        emit(event='block_start', completed=completed, total=len(tasks), task=task)
                        configured = hw.apply(task['hardware'])
                        time.sleep(cfg['measurement']['settle_s'])
                        result = measure(engine, power, hw, cfg, settings, task)
                        v2.atomic(target, dict(configured=configured, **result))
                        completed += 1
                        status = dict(completed=completed, total=len(tasks), task=task)
                        v2.atomic(out/'progress.json', status)
                        emit(event='block_complete', j_per_token=result['energy_per_token_j'], **status)
                    report(out, settings, args.preset)
                    emit(sweep_complete=True, completed=completed, total=len(tasks), report=str(out/'RESULTS.md'))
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


if __name__ == '__main__':
    main()
