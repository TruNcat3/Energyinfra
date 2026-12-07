#!/usr/bin/env python3
"""Original EnergyInfra online policies on corrected v2 measurement/replay.

Imports original WorkloadCapSelector, ParetoSelector and ThermalSLOCapController.
Their decision rules are unchanged. This is not the old closed-loop scheduler,
old text-chunk token measurement, or a three-dimensional feedback controller.
"""
from __future__ import annotations
import argparse
from collections import defaultdict, deque
from dataclasses import asdict
import fcntl
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import random
import signal
import statistics
import time

import run_energyinfra_v2 as v2

# Only the missing-LOCK-table initialization changes for this predecessor.
# Policy rules, measured inputs and scheduling remain identical.
INIT_COMPATIBLE_ADAPTER_SHA256 = {
    '31eae53120489d0b7a27479ee5e17d797d30883f74984418b286ec4d6caa51e6',
}


def read(p):
    return json.loads(p.read_text())


def build_table(parent, cfg, settings):
    import pandas as pd
    groups=defaultdict(list)
    expected={tuple(w) for w in cfg['workloads']}
    gpu=cfg['platform']['gpu_hz']
    files=sorted((parent/'profile_full').glob('*.json'))
    for path in files:
        row=read(path)
        h=row['hardware']
        if h['mode']!='cap' or h['cpu_khz']!=settings['fixed_cpu_khz'] or h['emc_hz']!=settings['fixed_emc_hz']:
            continue
        if not row.get('valid'):
            raise RuntimeError('Invalid profile record in selected slice')
        groups[(tuple(row['workload']),h['gpu_hz'])].append(row)
    if set(groups)!={(w,g) for w in expected for g in gpu}:
        raise RuntimeError('Selected CPU/EMC slice is incomplete; no nearest-workload fallback allowed')
    result=[]
    model=Path(cfg['model']['path']).stem
    for (w,g),records in sorted(groups.items()):
        if len(records)!=cfg['profile_repeats']:
            raise RuntimeError('Missing profile repetitions')
        # Preserve the original per-configuration median column contract. Energy
        # and power values themselves come from corrected v2 measurement blocks.
        r=dict(model=model,workload=f'p{w[0]}_o{w[1]}',prompt_length=w[0],output_length=w[1],
               control_mode='cap',target_gpu_cap_mhz=g//1000000,gpu_freq_mhz=g//1000000,
               target_emc_cap_mhz=settings['fixed_emc_hz']/1000000,
               target_cpu_cap_mhz=settings['fixed_cpu_khz']/1000,
               measurement_scope='whole_request_block_not_decode_only',profile_blocks=len(records))
        for metric in ['ttft_ms','tpot_ms','avg_power_w','energy_per_token_j']:
            r[metric+'_median']=statistics.median(x[metric] for x in records)
        r['tokens_per_second_median']=statistics.median(x['output_tokens']/x['measured_duration_s'] for x in records)
        result.append(r)
    return pd.DataFrame(result),v2.digest([r for key in sorted(groups) for r in groups[key]])


class CapBridge:
    """Hardware-only adapter; does not change controller decisions."""
    def __init__(self,hw,settings,caps,journal):
        self.hw,self.settings,self.caps,self.journal=hw,settings,caps,journal
        self.current=None

    def set_cap(self,gpu_cap_mhz,emc_cap_mhz,cpu_cap_mhz,**unused):
        if gpu_cap_mhz not in self.caps:
            raise RuntimeError(f'Original policy returned unsupported GPU cap: {gpu_cap_mhz}')
        if int(emc_cap_mhz*1000000)!=self.settings['fixed_emc_hz'] or int(cpu_cap_mhz*1000)!=self.settings['fixed_cpu_khz']:
            raise RuntimeError('Policy attempted to leave the matched CPU/EMC slice')
        h=dict(mode='cap',gpu_hz=int(gpu_cap_mhz*1000000),emc_hz=self.settings['fixed_emc_hz'],cpu_khz=self.settings['fixed_cpu_khz'])
        t=time.monotonic()
        state=self.hw.apply(h)
        self.current=h
        self.journal(dict(kind='hardware_cap',t=t,end=time.monotonic(),hardware=h,configured=state))
        return dict(ok=True,configured=state)


def original_selector(table,model):
    from src.controller.workload_cap_selector import WorkloadCapSelector
    selector=WorkloadCapSelector(cap_rate_table_path=str(table),lock_rate_table_path=None,model=model)
    if selector._pareto is None or selector.cap_table.empty:
        raise RuntimeError('Original Pareto selector could not initialize')
    return selector


def selected(selector,pl,ol,strategy):
    # Check coverage before invoking original code; do not silently use nearest.
    exact=selector.cap_table[(selector.cap_table.prompt_length==pl)&(selector.cap_table.output_length==ol)]
    if exact.empty:
        raise RuntimeError(f'Missing exact workload {pl}/{ol}')
    result=selector.select(prompt_length=pl,output_length=ol,strategy=strategy)
    if not result:
        raise RuntimeError('Original selector returned no candidate')
    return result


def trial(engine,hw,cfg,s,out,table,trace,strategy,repeat):
    from src.controller.thermal_slo_controller import ControllerConfig,ThermalSLOCapController
    caps=[g//1000000 for g in cfg['platform']['gpu_hz']]
    model=Path(cfg['model']['path']).stem
    selector=original_selector(table,model)
    stem=f'{s["trace"]}_{strategy}_{repeat}'
    attempt=f'{stem}_{time.time_ns()}'
    events=(out/'events'/f'{attempt}.jsonl').open('w')
    def journal(row):
        events.write(json.dumps(row,default=lambda x:x.item() if hasattr(x,'item') else str(x))+'\n')
        events.flush()
    bridge=CapBridge(hw,s,caps,journal)
    thermal=None
    tc=ControllerConfig(**s['controller'],gpu_caps=caps,
                        emc_cap_mhz=s['fixed_emc_hz']/1000000,cpu_cap_mhz=s['fixed_cpu_khz']/1000)
    if strategy=='ThermalSLO':
        # The legacy constructor treats Path('') as the current directory and
        # tries to read it as a Parquet dataset. Its supported no-table branch
        # requires an explicitly nonexistent path instead.
        no_lock_table=out/'.no_lock_table_for_cap_only.parquet'
        if no_lock_table.exists() or no_lock_table.is_symlink():
            raise RuntimeError('Reserved no-LOCK-table path must not exist')
        thermal=ThermalSLOCapController(str(table),str(no_lock_table),model,cap_controller=bridge,config=tc)
        if thermal.cap_selector is None:
            raise RuntimeError('Original thermal selector fell back during initialization')
    def apply_choice(choice):
        cap=choice['gpu_cap_mhz']
        if bridge.current is None or bridge.current['gpu_hz']!=int(cap*1000000):
            bridge.set_cap(cap,tc.emc_cap_mhz,tc.cpu_cap_mhz)
        journal(dict(kind='original_selection',result=choice,
                     predicted_tpot_feasible=choice.get('pred_tpot_ms',float('inf'))<=tc.tpot_slo_ms,
                     note='original slo_met field is not measured feasibility'))
    power=None
    try:
        hw.apply(dict(mode='dynamic'))
        engine.run(64,64)
        if strategy=='Dynamic':
            hw.apply(dict(mode='dynamic'))
        elif strategy=='MaxClock':
            hw.apply(dict(mode='max_clock'))
        elif strategy=='BestStatic':
            # Exactly the original serving baseline: anchor p512/o512, NOT a
            # newly optimized global average across traces.
            apply_choice(selected(selector,512,512,'min_energy'))
        power=v2.Power(out,cfg)
        power.wait_after(time.monotonic())
        t0=time.monotonic()
        window_start=t0
        prev_temp=hw.paths.temperature_c()
        if prev_temp is None:
            raise RuntimeError('Thermal measurement unavailable')
        window_requests=[]
        windows=[]
        results=[]
        queue=deque()
        index=0
        initial=False
        def finish_window(end,final=False):
            nonlocal window_start,prev_temp,window_requests
            if not window_requests:
                return
            elapsed=end-window_start
            # Do not invent energy from a sub-resolution final partial window.
            if final and elapsed<max(.5,3*cfg['measurement']['interval_ms']/1000):
                journal(dict(kind='short_final_window',start=window_start,end=end,requests=len(window_requests),control_applied=False))
                return
            energy=power.energy(window_start,end,2)
            with power.lock:
                sampled=[p for t,p in power.samples if window_start<=t<=end]
            temp=hw.paths.temperature_c()
            if temp is None:
                raise RuntimeError('Thermal measurement lost')
            tpots=[r['tpot_ms'] for r in window_requests]
            inputs=dict(current_temperature_c=temp,temperature_slope_c_per_s=(temp-prev_temp)/elapsed,
                        temperature_max_c=max(prev_temp,temp),
                        tpot_p50_ms=v2.percentile(tpots,.5),tpot_p95_ms=v2.percentile(tpots,.95),
                        tpot_p99_ms=v2.percentile(tpots,.99),
                        tokens_per_second=sum(r['output_tokens'] for r in window_requests)/elapsed,
                        slo_violation_count=sum(t>tc.tpot_slo_ms for t in tpots),
                        total_requests=len(window_requests),avg_power_w=energy['avg_power_w'],max_power_w=max(sampled),
                        prompt_length=window_requests[-1]['prompt_tokens'],output_length=window_requests[-1]['output_tokens'])
            decision=None
            if thermal and not final:
                # Unmodified original update rules; TPOT-only violation feedback.
                state=thermal.update_cap(**inputs)
                decision=asdict(state)
                decision['cap_action']=state.cap_action.value
            w=dict(start=window_start,end=end,inputs=inputs,decision=decision,final=final,**energy)
            windows.append(w)
            journal(dict(kind='window',**w))
            print(json.dumps(dict(strategy=strategy,repeat=repeat,window=len(windows),requests=len(window_requests),
                                  tpot_p95_ms=inputs['tpot_p95_ms'],power_w=energy['avg_power_w'],
                                  action=decision['cap_action'] if decision else 'none')),flush=True)
            window_start=end
            prev_temp=temp
            window_requests=[]
        while index<len(trace) or queue:
            now=time.monotonic()-t0
            while index<len(trace) and trace[index]['scheduled_time']<=now:
                req=dict(trace[index],request_id=index)
                if len(queue)>=s['queue_limit']:
                    results.append(dict(request=req,dropped=True))
                    journal(dict(kind='drop',request=req))
                else:
                    queue.append(req)
                index+=1
            if not queue:
                if index<len(trace):
                    time.sleep(max(0,min(.05,trace[index]['scheduled_time']-now)))
                continue
            req=queue.popleft()
            pl,ol=req['prompt_length'],req['output_length']
            if strategy=='Pareto':
                # No added SLO arguments: the original serving strategy calls
                # unconstrained Pareto/knee selection for each workload.
                apply_choice(selected(selector,pl,ol,'pareto'))
            elif thermal and not initial:
                # Fail fast on missing initial policy instead of accepting the
                # original controller's broad exception fallback unnoticed.
                selected(selector,pl,ol,tc.initial_cap_strategy)
                init=thermal.select_initial_cap(pl,ol)
                journal(dict(kind='thermal_initial',result=init))
                initial=True
            m=engine.run(pl,ol)
            m['queue_ms']=(m['start']-t0-req['scheduled_time'])*1000
            m['client_ttft_ms']=m['ttft_ms']+m['queue_ms']
            m['tpot_slo_pass']=m['tpot_ms']<=tc.tpot_slo_ms
            m['joint_slo_pass']=m['tpot_slo_pass'] and m['client_ttft_ms']<=s['client_ttft_slo_ms']
            record=dict(request=req,dropped=False,metrics=m,hardware=bridge.current or dict(mode=strategy))
            results.append(record)
            window_requests.append(m)
            journal(dict(kind='request',**record))
            end=time.monotonic()
            if end-window_start>=tc.window_interval_s:
                finish_window(end)
        finish_window(time.monotonic(),final=True)
        while time.monotonic()<t0+s['duration_s']:
            time.sleep(max(0,min(.05,t0+s['duration_s']-time.monotonic())))
        end=time.monotonic()
        energy=power.energy(t0,end,cfg['measurement']['min_samples'])
        horizon=power.energy(t0,t0+s['duration_s'],cfg['measurement']['min_samples'])
        metrics=[r['metrics'] for r in results if not r['dropped']]
        n=len(trace)
        tp=sum(m['tpot_slo_pass'] for m in metrics)
        joint=sum(m['joint_slo_pass'] for m in metrics)
        result=dict(strategy=strategy,repeat=repeat,trace=s['trace'],trace_sha256=v2.digest(trace),
                    offered=n,completed=len(metrics),dropped=n-len(metrics),
                    tpot_slo_pass=tp,joint_slo_pass=joint,tpot_attainment=tp/n,joint_attainment=joint/n,
                    tpot_ci95=v2.wilson(tp,n),joint_ci95=v2.wilson(joint,n),
                    output_tokens=sum(m['output_tokens'] for m in metrics),
                    duration_s=end-t0,fixed_horizon=horizon,
                    queue_p95_ms=v2.percentile([m['queue_ms'] for m in metrics],.95),
                    client_ttft_p95_ms=v2.percentile([m['client_ttft_ms'] for m in metrics],.95),
                    tpot_p95_ms=v2.percentile([m['tpot_ms'] for m in metrics],.95),
                    windows=windows,requests=results,controller=asdict(tc),**energy)
        result['energy_per_token_j']=energy['total_energy_j']/result['output_tokens']
        return result
    finally:
        try:
            if power:
                power.close()
        finally:
            events.close()


def report(out,s):
    rows=v2.rows(out,'results')
    result=[]
    for strategy in s['strategies']:
        group=[r for r in rows if r['strategy']==strategy]
        if not group:
            continue
        n=sum(r['offered'] for r in group)
        energy=sum(r['total_energy_j'] for r in group)
        duration=sum(r['duration_s'] for r in group)
        tokens=sum(r['output_tokens'] for r in group)
        tp=sum(r['tpot_slo_pass'] for r in group)/n
        joint=sum(r['joint_slo_pass'] for r in group)/n
        result.append(dict(strategy=strategy,repeats=len(group),offered=n,completed=sum(r['completed'] for r in group),
                           tpot_attainment=tp,joint_attainment=joint,
                           tpot_pass=tp>=s['required_attainment'],joint_pass=joint>=s['required_attainment'],
                           total_energy_j=energy,avg_power_w=energy/duration,energy_per_token_j=energy/tokens))
    for r in result:
        for baseline in ['Dynamic','MaxClock']:
            a={x['repeat']:x for x in rows if x['strategy']==r['strategy']}
            b={x['repeat']:x for x in rows if x['strategy']==baseline}
            matched=bool(a) and a.keys()==b.keys() and all(a[k]['trace_sha256']==b[k]['trace_sha256'] and
                     a[k]['dropped']==b[k]['dropped']==0 and a[k]['output_tokens']==b[k]['output_tokens'] for k in a)
            r[f'energy_delta_vs_{baseline}_pct']=(sum(x['total_energy_j'] for x in a.values())/sum(x['total_energy_j'] for x in b.values())-1)*100 if matched else None
    v2.atomic(out/'comparison.json',result)
    lines=['# Original online policies, v2 measurement','',
           'Rules imported unchanged; fixed CPU/EMC matched to profiling slice. MaxClock is not an nvpmodel MAXN claim.',
           'TPOT is original-controller SLO; joint includes queue and is evaluation only. Negative energy delta means saving.','',
           '| Strategy | Repeats | Completed/offered | TPOT pass % | Joint pass % | W | J/token | Energy vs Dynamic % | Energy vs MaxClock % |',
           '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    def fmt(x):
        return '-' if x is None else f'{x:.3f}'
    for r in result:
        lines.append('| '+' | '.join([r['strategy'],str(r['repeats']),f"{r['completed']}/{r['offered']}",
                     fmt(100*r['tpot_attainment']),fmt(100*r['joint_attainment']),fmt(r['avg_power_w']),
                     fmt(r['energy_per_token_j']),fmt(r['energy_delta_vs_Dynamic_pct']),fmt(r['energy_delta_vs_MaxClock_pct'])])+' |')
    (out/'RESULTS.md').write_text('\n'.join(lines)+'\n')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('stage',choices=['prepare','run','report','restore'])
    ap.add_argument('--parent',type=Path,required=True)
    ap.add_argument('--run-dir',type=Path,required=True)
    ap.add_argument('--config',type=Path,default=v2.ROOT/'configs/experiments/thor_original_online_v2.json')
    args=ap.parse_args()
    parent,out=args.parent.resolve(),args.run_dir.resolve()
    if parent==out:
        raise RuntimeError('Use a separate campaign directory')
    s=read(args.config)
    protocol=read(parent/'protocol.json')
    cfg=protocol['config']
    if v2.file_hash(v2.__file__)!=protocol['implementation_sha256']:
        raise RuntimeError('Parent measurement implementation changed')
    if s['fixed_cpu_khz'] not in cfg['platform']['cpu_khz'] or s['fixed_emc_hz'] not in cfg['platform']['emc_hz']:
        raise RuntimeError('Configured CPU/EMC slice was not profiled')
    out.mkdir(parents=True,exist_ok=True)
    with (out/'campaign.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.stage=='restore':
            if os.geteuid()!=0:
                raise RuntimeError('Restore requires sudo')
            with open('/run/energyinfra-v2-hardware.lock','a') as hl:
                fcntl.flock(hl,fcntl.LOCK_EX|fcntl.LOCK_NB)
                v2.Hardware(cfg).restore(read(out/'hardware_snapshot.json'))
                v2.atomic(out/'restore_pending.json',dict(pending=False))
            return
        table,profile_digest=build_table(parent,cfg,s)
        sources=['src/controller/workload_cap_selector.py','src/controller/pareto_selector.py',
                 'src/controller/thermal_slo_controller.py','src/controller/platform_config.py',
                 'src/controller/jetson_sysfs.py','src/experiments/run_serving_benchmark.py']
        provenance=dict(settings=s,parent_protocol=protocol,profile_digest=profile_digest,
                        parent_environment=read(parent/'environment.json'),adapter_sha256=v2.file_hash(__file__),
                        original_sources={p:v2.file_hash(v2.ROOT/p) for p in sources})
        manifest=out/'protocol.json'
        if manifest.exists():
            stored=read(manifest)
            comparable=dict(stored)
            if stored.get('adapter_sha256') in INIT_COMPATIBLE_ADAPTER_SHA256:
                comparable['adapter_sha256']=provenance['adapter_sha256']
            if comparable!=provenance:
                raise RuntimeError('Experiment or source changed; use a new campaign directory')
        v2.atomic(manifest,provenance)
        for name in ['events','results']:
            (out/name).mkdir(exist_ok=True)
        table_path=out/'original_cap_slice.parquet'
        table.to_parquet(table_path,index=False)
        from src.experiments.run_serving_benchmark import RequestGenerator
        traces={i:RequestGenerator(s['trace'],s['duration_s'],s['seed']+i).generate_requests() for i in range(s['repeats'])}
        selector=original_selector(table_path,Path(cfg['model']['path']).stem)
        audit=[]
        for w in sorted({(r['prompt_length'],r['output_length']) for trace in traces.values() for r in trace}):
            # Store exact original outputs and full frontier before hardware work.
            choice=selected(selector,*w,'pareto')
            frontier=selector.get_pareto_frontier(*w,source='cap')
            audit.append(dict(workload=list(w),pareto=choice,
                              frontier=frontier.frontier_df.to_dict(orient='records')))
        v2.atomic(out/'original_policy_plan.json',dict(workloads=audit,best_static=selected(selector,512,512,'min_energy')))
        for repeat,trace in traces.items():
            v2.atomic(out/f'trace_{repeat}.json',trace)
        schedule=[]
        for repeat in range(s['repeats']):
            order=list(s['strategies'])
            random.Random(s['seed']+5000+repeat).shuffle(order)
            schedule.extend(dict(strategy=strategy,repeat=repeat) for strategy in order)
        v2.atomic(out/'schedule.json',schedule)
        if args.stage=='prepare':
            print(json.dumps(dict(table_rows=len(table),runs=len(schedule),schedule=schedule)),flush=True)
            return
        if args.stage=='report':
            report(out,s)
            return
        if os.geteuid()!=0:
            raise RuntimeError('Hardware stage requires foreground sudo')
        with open('/run/energyinfra-v2-hardware.lock','a') as hl:
            fcntl.flock(hl,fcntl.LOCK_EX|fcntl.LOCK_NB)
            hw=v2.Hardware(cfg)
            pending=out/'restore_pending.json'
            if pending.exists() and read(pending)['pending']:
                raise RuntimeError('Restore pending; use restore stage')
            if read(parent/'restore_pending.json')['pending'] or not read(parent/'calibration.json')['passed']:
                raise RuntimeError('Parent calibration/restoration gate failed')
            env=provenance['parent_environment']
            if (v2.file_hash(v2.ROOT/cfg['model']['path'])!=env['model_sha256'] or
                platform.release()!=env['kernel'] or importlib.metadata.version('llama-cpp-python')!=env['llama_cpp_python']):
                raise RuntimeError('Model/runtime differs from profiled environment')
            snapshot=hw.state()
            v2.atomic(out/'hardware_snapshot.json',snapshot)
            v2.atomic(pending,dict(pending=True))
            def stop(signum,frame):
                raise KeyboardInterrupt(f'signal {signum}')
            signal.signal(signal.SIGTERM,stop)
            signal.signal(signal.SIGINT,stop)
            try:
                engine=v2.Tokens(cfg)
                for i,job in enumerate(schedule):
                    output=out/'results'/f'{job["strategy"]}_{job["repeat"]}.json'
                    if output.exists():
                        continue
                    print(json.dumps(dict(starting=job,index=i+1,total=len(schedule))),flush=True)
                    result=trial(engine,hw,cfg,s,out,table_path,traces[job['repeat']],job['strategy'],job['repeat'])
                    v2.atomic(output,result)
                    hw.restore(snapshot)
                    report(out,s)
                    v2.atomic(out/'progress.json',dict(completed_index=i+1,total=len(schedule),last=job))
                print(f'Original online comparison complete: {out}',flush=True)
            except BaseException as exc:
                v2.atomic(out/'last_failure.json',dict(error=repr(exc)))
                raise
            finally:
                hw.restore(snapshot)
                v2.atomic(pending,dict(pending=False))


if __name__=='__main__':
    main()
