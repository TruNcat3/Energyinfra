# Thor phase/control path separation

## Purpose

This protocol separates three quantities that were previously easy to conflate:

1. hardware-only `apply` latency;
2. the first decode gap, which includes token-stream timing and the phase
   transition after the first token;
3. steady decode ITL after the first transition interval.

The control benchmark does not start a model. Its results are joined with the
existing fixed-work serving gate output, so control latency is not mistaken for
serving latency and serving latency is not attributed entirely to sysfs writes.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_phase_control_path_nohup.sh quick run
tail -f logs/thor_phase_control_path_quick_run_*.log

sudo -E bash scripts/active/run_thor_phase_control_path_nohup.sh full run
tail -f logs/thor_phase_control_path_full_run_*.log
```

The default full preset measures 30 repeats for four transitions. After the
run, report generation is hardware-free:

```bash
bash scripts/active/run_thor_phase_control_path_nohup.sh full report
```

The report is written to
`data/protocol_v2/thor_phase_control_path_v1/full/` and uses the existing
`data/protocol_v2/thor_phase_switch_gate_v2/` serving source by default.

## Interpretation

The control p95 is a lower-level implementation cost. A phase point is useful
only if its serving first-decode gap, steady ITL, energy and SLO remain
acceptable. The experiment therefore does not define a new standalone “best”
switch latency; it supplies the missing attribution needed by the serving
Pareto analysis.

## Full result

The control-only portion completed 120 transitions: 30 samples for each of
four transitions, with hardware restored successfully. Control apply p95 was
approximately 10.0--10.8 ms. The historical serving source reports the
following first-decode gaps:

| Transition | Control apply p95 | Serving switch p95 | First decode gap p95 | Steady ITL p95 |
|---|---:|---:|---:|---:|
| same point | 10.42 ms | 5.71 ms | 36.57 ms | 27.12 ms |
| GPU1116/EMC4266 | 10.78 ms | 20.64 ms | 56.04 ms | 32.44 ms |
| GPU1485/EMC3200 | 10.50 ms | 26.68 ms | 57.34 ms | 31.22 ms |
| GPU1485/EMC2750 | 10.00 ms | 30.34 ms | 64.84 ms | 35.00 ms |

The serving join now uses the patched v2 gate at
`data/protocol_v2/thor_phase_switch_gate_v2/`, which records
`steady_itl_p95_ms` explicitly. The earlier v1 source remains available as a
historical comparison, but is not used for the current exact steady-ITL table.
