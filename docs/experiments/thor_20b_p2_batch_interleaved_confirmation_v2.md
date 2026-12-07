# Thor 20B p2 batch interleaved confirmation v2

This is the larger-sample confirmation following the 72-trial interleaved
campaign and its offline SLO sensitivity report.

## Design

- strategies: native `p4/b512/u256`, balanced `p2/b256/u256`, balanced
  `p2/b128/u64`;
- traces: rate 8, 9 and 10 output token/s;
- full: 3 strategies × 3 traces × 12 repeats = 108 trials;
- each strategy/trace pair contributes 72 request outcomes;
- repeat-interleaved execution with rotating strategy order;
- no admission rejection; all offered requests remain in the demand-side
  denominator;
- report SLO thresholds: 100, 105 and 110 ms TPOT, all with 2 s TTFT;
- random-weight Qwen2.5-20B Q4_K_M system experiment; no quality claim.

The purpose is statistical confirmation near the 100 ms boundary, not a new
search over hardware frequencies. The existing native and p2 hardware points
are kept fixed so the result remains comparable with v1.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_p2_batch_interleaved_confirmation_v2_nohup.sh quick run
tail -f logs/thor_20b_p2_batch_interleaved_confirmation_v2_quick_run_*.log

sudo -E bash scripts/active/run_thor_20b_p2_batch_interleaved_confirmation_v2_nohup.sh full run
tail -f logs/thor_20b_p2_batch_interleaved_confirmation_v2_full_run_*.log
```

After completion, generate the report without root:

```bash
bash scripts/active/run_thor_20b_p2_batch_interleaved_confirmation_v2_nohup.sh full report
```

The run directory is
`data/protocol_v2/thor_20b_p2_batch_interleaved_confirmation_v2/full/`.

## Full result

The campaign completed all 108 trials and 648 accepted/completed requests.
Telemetry gap count was zero and hardware restoration passed.

| Trace | Strategy | Demand SLO @100 ms | Demand SLO @105 ms | Energy/token vs native | Peak power vs native |
|---|---|---:|---:|---:|---:|
| rate 8 | p2/b256/u256 | 75.0% | **100.0%** | -2.75% | -14.15% |
| rate 9 | p2/b256/u256 | 75.0% | **100.0%** | -4.13% | -13.40% |
| rate 10 | p2/b256/u256 | 62.5% | **100.0%** | -7.90% | -14.22% |
| rate 8 | p2/b128/u64 | 88.9% | **100.0%** | -2.41% | -13.76% |
| rate 9 | p2/b128/u64 | 80.6% | **100.0%** | -4.11% | -13.30% |
| rate 10 | p2/b128/u64 | 62.5% | **100.0%** | -8.11% | -14.09% |
| native p4/b512/u256 | all rates | 83.3% | 83.3% | baseline | baseline |

The larger sample confirms the boundary rather than eliminating it: the p2
points consistently reduce energy and peak power, but the 100 ms demand-side
attainment remains below 95%. At 105 ms, both p2 configurations pass all 72
requests for each tested rate and are hard-feasible under the configured gate.
This is evidence for a 105 ms SLO-qualified Pareto region, not evidence that a
100 ms deployment requirement can be relaxed without an explicit product
decision.
