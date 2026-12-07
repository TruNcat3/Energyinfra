# Thor 20B p2 batch SLO sensitivity

## Purpose

This is an offline re-evaluation of the frozen 72-trial interleaved campaign
`thor_20b_p2_batch_interleaved_v1`. It applies TPOT thresholds of 100, 105 and
110 ms to the same request-level responses. No model inference, frequency
change or telemetry collection is performed in this step.

This separation is important: the report measures how the same power/energy
measurements move across the SLO feasibility boundary; it does not create new
performance samples.

## Reproduce

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_20b_p2_batch_slo_sensitivity_nohup.sh full report
tail -f logs/thor_20b_p2_batch_slo_sensitivity_full_report_*.log
```

The source journal is
`data/protocol_v2/thor_20b_p2_batch_interleaved_v1/full/rows.jsonl` and the
report is written to
`data/protocol_v2/thor_20b_p2_batch_slo_sensitivity_v1/full/`.

## Interpretation

The 100 ms profile is the original strict comparison. The 105 ms and 110 ms
profiles are sensitivity points, not replacement deployment requirements.
They make the Pareto trade-off explicit: a user who values peak power and
energy more than a 100 ms TPOT boundary may select a p2 point, while a strict
latency user may prefer native dynamic operation.

The report must retain demand-side attainment, goodput, average power, peak
power and completed-token energy together. A lower power number alone is not a
feasible serving result.

## Full result

The report contains the same 72-trial source campaign: 432 accepted and
completed requests, zero telemetry gaps, and no hardware changes. The main
threshold comparison is:

| Trace | Strategy | Demand SLO @100 ms | Demand SLO @105 ms | Demand SLO @110 ms | Energy/token vs native | Peak power vs native |
|---|---|---:|---:|---:|---:|---:|
| rate 8 | p2/b256/u256 | 83.3% | **100.0%** | **100.0%** | -2.97% | -13.35% |
| rate 9 | p2/b256/u256 | 81.2% | **100.0%** | **100.0%** | -3.97% | -14.29% |
| rate 10 | p2/b256/u256 | 62.5% | **100.0%** | **100.0%** | -8.05% | -13.71% |
| rate 8 | p2/b128/u64 | 87.5% | **100.0%** | **100.0%** | -2.82% | -12.74% |
| rate 9 | p2/b128/u64 | 75.0% | 97.9% | 97.9% | -3.86% | -13.68% |
| rate 10 | p2/b128/u64 | 64.6% | 97.9% | 97.9% | -8.02% | -12.81% |
| native p4/b512/u256 | all rates | 83.3% | 83.3% | 83.3% | baseline | baseline |

The p2/b256/u256 point is therefore a hard Pareto candidate under the 105 ms
and 110 ms profiles for all three tested rates, while the 100 ms profile is a
strict boundary where none of the p2 points reaches the configured 95%
demand-side attainment. This is not a new performance claim: it is a threshold
reclassification of the same observations. The deployment conclusion should
state the selected TPOT budget explicitly.
