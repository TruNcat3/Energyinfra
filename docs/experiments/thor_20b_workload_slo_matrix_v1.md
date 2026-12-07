# Thor 20B workload composition × SLO matrix

## Purpose

The existing p2 confirmation used one mixed trace family. This experiment
holds the model, runtime, hardware candidates and interleaved strategy order
fixed while varying workload composition:

- short low-load requests: `64/64` at rate 4;
- mixed low pressure: rate 6 with long and short requests;
- mixed boundary pressure: rate 8;
- long decode: four `512/512` requests;
- bursty mixed arrival: two long requests and four short requests in bursts.

Each point reports TPOT budgets of 75, 100, 105 and 110 ms, with TTFT bounds
of 1.5 s for the interactive profile and 2 s for the relaxed/boundary
profiles. The experiment is still a random-weight systems experiment and does
not measure model quality.

## Protocol

- native `p4/b512/u256` baseline;
- balanced `p2/b256/u256` and `p2/b128/u64` candidates;
- repeat-interleaved execution with rotating strategy order;
- quick: 3 strategies × 3 traces × 1 repeat;
- full: 3 strategies × 5 traces × 3 repeats = 45 trials;
- no admission rejection; offered requests remain in the demand denominator.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_workload_slo_matrix_nohup.sh quick run
tail -f logs/thor_20b_workload_slo_matrix_quick_run_*.log

sudo -E bash scripts/active/run_thor_20b_workload_slo_matrix_nohup.sh full run
tail -f logs/thor_20b_workload_slo_matrix_full_run_*.log
```

The output directory is
`data/protocol_v2/thor_20b_workload_slo_matrix_v1/{quick,full}/`.

## Full result

The full matrix completed all 45 trials, with 252 accepted/completed requests,
zero telemetry gaps and hardware restoration successful. No request was
rejected, so the power reductions below are not admission-induced load
shedding.

| Workload | Strategy | Energy/token vs native | Peak power vs native | Demand SLO @100 ms | Demand SLO @105 ms |
|---|---|---:|---:|---:|---:|
| short rate4 | p2/b256/u256 | -2.36% | -12.09% | 100% | 100% |
| short rate4 | p2/b128/u64 | -2.86% | -13.22% | 100% | 100% |
| mixed rate6 | p2/b256/u256 | -2.47% | -14.89% | 77.8% | 100% |
| mixed rate6 | p2/b128/u64 | -1.00% | -13.99% | 83.3% | 100% |
| mixed rate8 | p2/b256/u256 | -3.15% | -13.20% | 83.3% | 100% |
| mixed rate8 | p2/b128/u64 | -4.18% | -13.37% | 83.3% | 100% |
| long decode rate8 | p2/b256/u256 | -0.14% | -14.55% | 100% | 100% |
| long decode rate8 | p2/b128/u64 | -0.01% | -15.07% | 100% | 100% |
| burst mixed | p2/b256/u256 | -6.41% | -14.49% | 27.8% | 50.0% |
| burst mixed | p2/b128/u64 | -5.48% | -14.59% | 11.1% | 33.3% |

The matrix confirms three distinct regimes:

1. short and long-serial workloads retain useful power/energy reductions and
   satisfy the 100 ms profile;
2. mixed rate6/rate8 workloads become fully SLO-feasible at 105 ms while
   retaining roughly 1%--4% energy reductions;
3. burst mixed workloads show the largest energy reduction but are not service
   feasible even at 105 ms. They are overload diagnostics, not deployment
   candidates.

The 75 ms interactive profile has no useful feasible point for this 20B setup;
that is an absolute latency boundary of the current model/runtime and should
not be interpreted as evidence that the p2 controller failed to search.
