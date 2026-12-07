#!/usr/bin/env python3
"""Sequential original-policy long/bursty campaigns, with unchanged SLOs."""
import argparse
from collections import Counter
import fcntl
import json
from pathlib import Path
import signal
import subprocess
import sys

import run_energyinfra_v2 as v2


def summarize_controls(directory, settings):
    rows=v2.rows(directory,'results')
    expected={(strategy,repeat) for strategy in settings['strategies'] for repeat in range(settings['repeats'])}
    if {(r['strategy'],r['repeat']) for r in rows} != expected:
        raise RuntimeError('Incomplete strategy/repeat matrix; not moving to the next trace')
    details=[]
    for r in sorted(rows,key=lambda r:(r['strategy'],r['repeat'])):
        metrics=[x['metrics'] for x in r['requests'] if not x['dropped']]
        decisions=[w['decision'] for w in r['windows'] if w['decision'] is not None]
        actions=Counter(d['cap_action'] for d in decisions)
        inputs=[w['inputs'] for w in r['windows'] if w['decision'] is not None]
        controller=r['controller']
        counts=Counter()
        for m in metrics:
            if not m['tpot_slo_pass']:
                counts['tpot_over']+=1
            if m['ttft_ms']>settings['client_ttft_slo_ms']:
                counts['engine_ttft_over']+=1
            if m['client_ttft_ms']>settings['client_ttft_slo_ms']:
                counts['client_ttft_over']+=1
            if m['ttft_ms']<=settings['client_ttft_slo_ms']<m['client_ttft_ms']:
                counts['waiting_induced_ttft_over']+=1
        # Trigger conditions may overlap; the original controller determines
        # priority/cooldown/hysteresis. These are observations, not new rules.
        conditions=Counter()
        for w in inputs:
            violation=w['slo_violation_count']/w['total_requests'] if w['total_requests'] else 0
            if violation>controller['slo_violation_rate_threshold'] or w['tpot_p95_ms']>controller['slo_tpot_p95_ratio']*controller['tpot_slo_ms']:
                conditions['slo_raise_condition']+=1
            if w['current_temperature_c']>=controller['thermal_critical_c']:
                conditions['critical_temperature']+=1
            if w['current_temperature_c']>=controller['thermal_warning_c']:
                conditions['warning_temperature']+=1
            if w['avg_power_w']>controller['power_budget_w']:
                conditions['above_power_budget']+=1
        details.append(dict(strategy=r['strategy'],repeat=r['repeat'],offered=r['offered'],completed=r['completed'],
                            dropped=r['dropped'],tpot_attainment=r['tpot_attainment'],joint_attainment=r['joint_attainment'],
                            failure_counts=dict(counts),actions=dict(actions),conditions=dict(conditions),
                            feedback_cap_changes=sum(d['current_cap_mhz']!=d['prev_cap_mhz'] for d in decisions),
                            caps_mhz=sorted({d['current_cap_mhz'] for d in decisions}),
                            total_energy_j=r['total_energy_j'],duration_s=r['duration_s']))
    v2.atomic(directory/'controller_diagnostics.json',details)
    lines=['# Per-repeat online controller diagnostics','',
           'Conditions may overlap; actions come from the unchanged original controller.',
           'Waiting-induced failures include queueing and pre-inference control overhead.','',
           '| Strategy | Repeat | Completed/offered | TPOT pass % | Joint pass % | TPOT failures | Waiting-induced TTFT failures | Feedback cap changes | Actions |',
           '|---|---:|---:|---:|---:|---:|---:|---:|---|']
    for r in details:
        lines.append('| '+' | '.join([r['strategy'],str(r['repeat']),f"{r['completed']}/{r['offered']}",
                     f"{100*r['tpot_attainment']:.3f}",f"{100*r['joint_attainment']:.3f}",
                     str(r['failure_counts'].get('tpot_over',0)),str(r['failure_counts'].get('waiting_induced_ttft_over',0)),
                     str(r['feedback_cap_changes']),json.dumps(r['actions'],sort_keys=True)])+' |')
    (directory/'CONTROLLER_DIAGNOSTICS.md').write_text('\n'.join(lines)+'\n')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--parent',type=Path,required=True)
    ap.add_argument('--output-root',type=Path,required=True)
    ap.add_argument('--config',type=Path,default=v2.ROOT/'configs/experiments/thor_original_online_v2.json')
    args=ap.parse_args()
    parent=args.parent.resolve()
    root=args.output_root.resolve()
    if root==parent:
        raise RuntimeError('Use an independent output root')
    settings=json.loads(args.config.read_text())
    root.mkdir(parents=True,exist_ok=True)
    with (root/'extended.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        child=None
        def stop(signum,frame):
            if child is not None and child.poll() is None:
                child.terminate()
                child.wait()
            raise KeyboardInterrupt(f'signal {signum}')
        signal.signal(signal.SIGTERM,stop)
        signal.signal(signal.SIGINT,stop)
        for trace in ['long_generation','bursty_mixed']:
            config=dict(settings,trace=trace)
            config_path=root/(trace+'_config.json')
            if config_path.exists() and json.loads(config_path.read_text())!=config:
                raise RuntimeError('Extended settings changed; choose a new output root')
            v2.atomic(config_path,config)
            directory=root/trace
            v2.atomic(root/'progress.json',dict(stage='running',trace=trace,run_dir=str(directory)))
            print(json.dumps(dict(starting_trace=trace,run_dir=str(directory),
                                  duration_s=config['duration_s'],repeats=config['repeats'],
                                  strategies=config['strategies'],controller=config['controller'])),flush=True)
            child=subprocess.Popen([sys.executable,'-u',str(v2.ROOT/'scripts/active/run_energyinfra_original_online_v2.py'),
                                    'run','--parent',str(parent),'--run-dir',str(directory),'--config',str(config_path)],cwd=v2.ROOT)
            code=child.wait()
            if code:
                v2.atomic(root/'progress.json',dict(stage='failed',trace=trace,exit_code=code))
                raise RuntimeError(f'{trace} failed with exit code {code}; later traces not started')
            summarize_controls(directory,config)
            print(f'Trace complete: {trace}; results and controller diagnostics: {directory}',flush=True)
        v2.atomic(root/'progress.json',dict(stage='complete',traces=['long_generation','bursty_mixed']))
        print(f'Extended original online campaigns complete: {root}',flush=True)


if __name__=='__main__':
    main()
