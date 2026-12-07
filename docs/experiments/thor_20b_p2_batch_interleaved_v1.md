# Thor 20B p2 batch interleaved confirmation

## Purpose

The p2 local frontier found two candidate points: `p2/b256/u256` at rate 8
and `p2/b128/u64` at rate 9. This protocol repeats native and both candidates
on matched traces with a rotating strategy order to reduce temperature, cache,
and strategy-block execution drift.

Admission is disabled. All offered requests must be accepted and completed.

## Protocol

- strategies: native `p4/b512/u256`, balanced `p2/b256/u256`, balanced
  `p2/b128/u64`;
- traces: rates 8, 9 and 10 output token/s;
- quick: 9 trials, one repeat;
- full: 3 strategies × 3 traces × 8 repeats = 72 trials;
- each repeat rotates strategy order, and each trace runs all strategies before
  the next trace;
- hard gate: 95% acceptance, 95% demand-side `relaxed_2s` SLO and exact
  completion.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_p2_batch_interleaved_nohup.sh quick run
tail -f logs/thor_20b_p2_batch_interleaved_quick_run_*.log
```

After quick passes:

```bash
sudo -E bash scripts/active/run_thor_20b_p2_batch_interleaved_nohup.sh full run
tail -f logs/thor_20b_p2_batch_interleaved_full_run_*.log
```

Results are written to
`data/protocol_v2/thor_20b_p2_batch_interleaved_v1/{quick,full}/`.

The key decision is whether the rate-9 `p2/b128/u64` point remains a complete
hard-SLO point after interleaving. If it does, it becomes the strongest current
no-rejection candidate; rate 10 is retained as the first overload boundary.

## Full result

The full interleaved campaign completed all 72 trials and all 432 accepted
requests. Telemetry gap count was zero and hardware restoration passed. The
strategy order rotated as specified.

The energy direction is repeatable, but the previous strategy-blocked hard-SLO
claim does not survive interleaving on this matched trace family:

| Trace | Strategy | Demand SLO at 100 ms | TPOT p95 | Avg power vs native | Peak vs native | Energy/token vs native |
|---|---|---:|---:|---:|---:|---:|
| rate 8 | p2/b256/u256 | 83.3% | 100.7 ms | -2.97% | -13.35% | -2.97% |
| rate 8 | p2/b128/u64 | 87.5% | 100.9 ms | -2.82% | -12.74% | -2.82% |
| rate 9 | p2/b256/u256 | 81.2% | 101.6 ms | -3.96% | -14.29% | -3.97% |
| rate 9 | p2/b128/u64 | 75.0% | 101.5 ms | -3.86% | -13.68% | -3.86% |
| rate 10 | p2/b256/u256 | 62.5% | 102.4 ms | -8.05% | -13.71% | -8.05% |

No point meets the predeclared 95% demand-side `relaxed_2s` gate at 100 ms in
this interleaved confirmation. The result is not a failure of the hardware
optimization itself: the p2 points consistently lower energy and peak power,
but they sit within roughly 0.7--2.4 ms of the 100 ms TPOT boundary. At a
105 ms TPOT sensitivity, `p2/b256/u256` passes all 48 requests at rates 8 and
9; this is evidence that SLO sensitivity, not just frequency selection, is a
material part of the Pareto result.

The discrepancy with the earlier strategy-blocked frontier is therefore
reported as external validity information. It may reflect execution order,
thermal state, prompt-seed/trace variation, or their interaction. The rate-9
point is no longer claimed as a confirmed hard-SLO deployment point; the
robust claim is a roughly 3--4% energy reduction and 13--14% peak-power
reduction under the tested p2 configurations, with SLO attainment dependent on
the selected TPOT threshold. The frozen measurements are re-evaluated at
100/105/110 ms in [the SLO sensitivity report](thor_20b_p2_batch_slo_sensitivity_v1.md)
without rerunning inference.
