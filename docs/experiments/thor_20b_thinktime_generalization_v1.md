# Thor 20B think-time generalization v1

## Purpose

The 8-repeat confirmation established a small but repeatable mixed-trace effect at the 40-second serial interval. This protocol tests whether the effect is tied to that interval or survives different edge-serving occupancy levels.

It keeps the model, runtime, hardware strategies, request shapes, output length, and SLOs fixed. Only the request schedule changes:

| Trace | Scheduled spacing | Interpretation |
|---|---:|---|
| `mixed_think20_serial` | 20 s | pressure case; serial runner records dispatch backlog rather than concurrent execution |
| `mixed_think40_serial` | 40 s | current confirmation-like baseline |
| `mixed_think80_serial` | 80 s | low-occupancy / more idle time |

The 20-second case is intentionally not described as concurrency. Thor frequency is global and the v3 runner serializes requests, so this experiment measures scheduler pressure and idle-time sensitivity. A true concurrent low-concurrency study remains a separate admission-control protocol.

## Reproduce

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_phase_switch_thinktime_nohup.sh quick run
tail -f logs/thor_20b_phase_switch_thinktime_quick_run_*.log
```

After the quick preflight succeeds:

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_thinktime_nohup.sh full run
tail -f logs/thor_20b_phase_switch_thinktime_full_run_*.log
```

The full preset contains 4 strategies × 3 traces × 3 repeats = 36 trials. Results are written to `data/protocol_v2/thor_20b_phase_switch_thinktime_v1/full/`.

## Interpretation gates

1. Reject any trace/repeat with `comparable_fixed_horizon=false` or incomplete fixed-horizon output; it is not evidence for energy improvement.
2. Compare each strategy with native dynamic within the same trace, not across different think-time traces.
3. Report fixed-horizon total energy, average power, peak power, p95 TTFT/TPOT, dispatch lag, and SLO attainment together.
4. Treat an energy claim as generalized only when the sign is consistent across repeats and at least two think-time traces; otherwise report it as interval-dependent.

Quality scope remains random-weight systems measurement; this protocol makes no model-quality claim.

## Full result

The full run completed 36/36 trials. All rows have `comparable_fixed_horizon=true`, all three traces contain 12 rows, and `restore_pending=false`.

Relative to native dynamic within the same trace:

| Trace | Strategy | Energy | Peak power | TTFT p95 | TPOT p95 | SLO result |
|---|---|---:|---:|---:|---:|---|
| think20 | high → GPU1116/EMC3200 | +0.64% | **-12.30%** | 20.68 s | 96.8 ms | no feasible point |
| think20 | high → GPU1116/EMC2750 | +3.47% | -10.27% | 26.57 s | 104.9 ms | no feasible point |
| think40 | high → GPU1116/EMC3200 | +1.66% | **-12.89%** | 3167 ms | 96.4 ms | feasible at 100/110 ms |
| think40 | high → GPU1116/EMC2750 | +3.54% | **-18.03%** | 3023 ms | 104.0 ms | feasible only at 110 ms |
| think80 | high → GPU1116/EMC3200 | +1.63% | **-13.04%** | 3191 ms | 96.4 ms | feasible at 100/110 ms |
| think80 | high → GPU1116/EMC2750 | +2.59% | **-17.67%** | 2755 ms | 104.9 ms | feasible only at 110 ms |

The static GPU1116/EMC3200 point reduced fixed-horizon energy by 0.95%, 0.95% and 2.02% at 20/40/80 seconds respectively, but failed the required 95% SLO attainment because its TTFT tail was too high. This is a useful reminder that energy alone cannot define a deployable point.

The 20-second trace is a pressure boundary, not a concurrency result: its scheduled interval is shorter than the serialized 20B request service time, so dispatch backlog inflates end-to-end TTFT to seconds or tens of seconds. It should be reported as an overload/queueing diagnostic.

The generalization result therefore tightens the claim. Peak-power reduction survives across 40- and 80-second occupancy levels, but the earlier roughly -0.86% energy result is not reproduced in this three-repeat run; phase-aware energy is +1.6% at both intervals. The robust current claim is a power/thermal Pareto point, while energy benefit remains interval-, seed- and measurement-state-sensitive and needs another controlled repeat or a paired-seed experiment before being generalized.
