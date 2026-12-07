# Thor 20B p2 batch/microbatch local frontier

## Purpose

The previous capacity frontier showed that `parallel=2` improved the soft SLO
and energy frontier, while `parallel=4` increased decode contention in burst
workloads. This experiment fixes the server at `parallel=2` and searches the
local `batch/ubatch` neighborhood around the observed candidates.

Admission is disabled for all candidates. Every offered request must be
accepted and completed, so a lower-power result cannot be produced by shedding
demand. Native dynamic remains the baseline; the other candidates use the same
balanced hardware cap.

## Matrix

- baseline: native `p4/b512/u256`;
- balanced `p2/b128/u64`;
- balanced `p2/b256/u128`;
- balanced `p2/b256/u256`;
- balanced `p2/b512/u256`;
- offered rates: 6, 8, 9 and 10 output token/s;
- quick: all five strategies at rates 6 and 9, one repeat = 10 trials;
- full: five strategies × four rates × three repeats = 60 trials;
- hard feasibility: at least 95% acceptance, 95% demand-side SLO attainment,
  and exact completion;
- reported objectives: demand SLO, goodput, average/peak power, fixed-window
  energy and completed-token energy.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_p2_batch_frontier_nohup.sh quick run
tail -f logs/thor_20b_p2_batch_frontier_quick_run_*.log
```

After quick completes without telemetry or fixed-work errors:

```bash
sudo -E bash scripts/active/run_thor_20b_p2_batch_frontier_nohup.sh full run
tail -f logs/thor_20b_p2_batch_frontier_full_run_*.log
```

Results are written to
`data/protocol_v2/thor_20b_p2_batch_frontier_v1/{quick,full}/`.

The 20B model is referenced from the NAS staging path. The p2 protocol uses a
900-second server startup allowance so a cold NAS/page-cache load is not
mistaken for an inference failure. If a run is interrupted, rerunning the same
command resumes from `rows.jsonl` and does not repeat completed trials.

## Decision gate

The target is a local configuration that moves the 95% demand-SLO boundary to
the highest possible offered rate while reducing peak power and energy/token.
If a candidate only reduces power by failing SLO, it is an overload point and
not a deployment improvement. A quick run is an execution gate; conclusions
come only from the full repeated matrix.

## Full result

The initial NAS startup timeout was transient; after increasing the startup
allowance to 900 seconds, quick completed 10/10 and full completed all 60
trials. The full campaign accepted and exactly completed all 360 requests,
reported zero telemetry gaps, and restored the hardware.

The local search moved the hard `relaxed_2s` boundary from rate 4 in the prior
capacity experiment to rate 9 without admission rejection:

| Candidate | Offered rate | Demand SLO | TPOT p95 | Avg power vs native | Peak power vs native | Energy/token vs native |
|---|---:|---:|---:|---:|---:|---:|
| balanced p2/b256/u256 | 8 | 100% | 99.3 ms | -3.62% | -16.30% | -3.62% |
| balanced p2/b128/u64 | 9 | 100% | 95.1 ms | -2.56% | -13.27% | -2.57% |
| balanced p2/b128/u64 | 10 | 88.9% | 101.8 ms | -9.40% | -14.87% | -9.40% |

The rate-9 point is the strongest current result for a no-rejection
configuration: all three repeats passed all six requests, while native at the
same rate reached only 83.3% demand SLO with TPOT p95 about 130.6 ms. Rate 10
is the observed boundary: power and energy continue to fall, but TPOT crosses
100 ms and demand SLO drops below 95%.

The result is not monotonic in batch size. `p2/b256/u256` is best at rate 8,
while `p2/b128/u64` is best at rate 9. Larger `batch` or smaller `ubatch` can
change queueing and decode scheduling enough to move the SLO boundary, so the
next step should use an interleaved repeat order around rates 8--10 rather than
selecting one batch setting globally.
