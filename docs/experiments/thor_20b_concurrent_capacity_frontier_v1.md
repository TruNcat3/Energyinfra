# Thor 20B concurrent capacity/admission frontier

## Purpose

The preceding singleton-phase experiment showed that Thor's global frequency
control can be made safe under overlap, but high-load power reductions can be
confounded by rejected demand. This follow-up keeps demand-side SLO in the
objective and jointly varies server capacity, microbatch size, token admission,
and singleton phase control.

This is still a systems experiment with deterministic random weights. It makes
no model-quality claim.

## Dimensions

- `p4/b512/u256` versus `p2/b256/u256` changes server slot capacity and batch;
- `p2/b256/u128` tests a smaller microbatch without changing admission policy;
- a 576-token in-flight budget tests explicit capacity control;
- singleton phase uses the same 576-token budget and switches high prefill to a
  global decode cap only when no request is active;
- traces cover a low-rate mixed workload, a higher-rate mixed workload, and two
  short bursts overlapping long requests;
- reports include acceptance, demand-level SLO, accepted-request SLO, goodput,
  average/peak power, fixed-window energy and completed-token energy.

The full preset is 6 strategies × 3 traces × 3 repeats = 54 trials. Quick is
intended only as an execution and telemetry gate, but still covers every
strategy on two representative traces (12 trials).

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_concurrent_capacity_frontier_nohup.sh quick run
tail -f logs/thor_concurrent_capacity_frontier_quick_run_*.log
```

After quick completes without telemetry or fixed-work errors:

```bash
sudo -E bash scripts/active/run_thor_concurrent_capacity_frontier_nohup.sh full run
tail -f logs/thor_concurrent_capacity_frontier_full_run_*.log
```

The output is written to
`data/protocol_v2/thor_20b_concurrent_capacity_frontier_v1/{quick,full}/`.

## Decision rule

A candidate is deployment-feasible only when accepted requests complete,
acceptance is at least 50%, and demand-level attainment reaches 95% for the
selected SLO. A power decrease with lower demand SLO, higher rejection, or
higher completed-token energy is retained as an overload trade-off point, not
counted as a pure energy-efficiency win.

The expected output is a workload-specific Pareto frontier, not one global
configuration. If all points fail at `relaxed_2s`, the next action is to widen
capacity/admission or use a less demanding workload—not to claim that the
frequency controller has no value.

## Full result

The full campaign completed all 54 trials and produced 18 aggregated rows.
Every accepted request completed exactly, all telemetry gap counts are zero,
and the hardware restore gate passed. The report was regenerated with the
native `p4/b512/u256` strategy as the baseline and demand-side attainment as the
hard feasibility scope.

### Hard-SLO result

Only `rate_004` has points meeting the configured 95% demand-side
`relaxed_2s` requirement. Two balanced-cap points form the hard Pareto set:

| Strategy | Demand SLO | Goodput | Avg power vs native | Peak vs native | Energy/token vs native |
|---|---:|---:|---:|---:|---:|
| p2/b256/u128, admit all | 100% | 4.00 tok/s | -1.36% | -11.19% | -1.35% |
| p2/b256/u256, 576-token budget | 100% | 4.00 tok/s | -1.35% | -10.39% | -1.36% |

The singleton phase point has the strongest rate-4 reductions in this grid
(-1.90% average power/energy and -13.83% peak), but one of 18 requests misses
the relaxed SLO. Its 94.4% demand attainment is below the predeclared 95% gate,
so it remains a soft-frontier candidate rather than a hard-feasible result.

### Capacity mechanism at higher load

No point reaches the 95% hard gate at `rate_008` or `burst_010`, but the joint
capacity dimensions materially improve the soft frontier:

| Trace | Candidate | Demand SLO vs native | Goodput vs native | Avg power | Peak power | Energy/token |
|---|---|---:|---:|---:|---:|---:|
| rate_008 | balanced p2/b256/u128 | 88.9% vs 83.3% | 7.73 vs 7.60 | -3.17% | -14.85% | -3.17% |
| burst_010 | balanced p2/b256/u256 | 44.4% vs 33.3% | 8.89 vs 8.53 | -8.66% | -12.70% | -8.64% |
| burst_010 | balanced p2/b256/u128 | 38.9% vs 33.3% | 8.71 vs 8.53 | -8.00% | -13.44% | -8.02% |

The burst result is particularly informative: `p2/b256/u256` dominates native
on demand SLO, goodput, average power, peak power and completed-token energy,
although the workload itself is still beyond the 95% service envelope. In
contrast, `p4/b512/u256` increases simultaneous decode pressure: burst TPOT p95
is about 158 ms and demand SLO falls to 5.6%. More nominal parallel slots are
therefore not automatically better for latency-constrained edge serving.

The 576-token admission policies reject half the burst demand. Balanced
admission lowers average power by 33.6% but increases energy per completed token
by 32.8%; singleton phase similarly lowers power while producing zero relaxed
SLO goodput and increasing energy/token by 33.7%. These are overload shedding
points, not energy-efficiency wins.

### Interpretation

The new dimension is useful: server parallelism and microbatching can improve
SLO and goodput at the same time as power and energy, whereas admission alone
mostly trades service rate for lower board power. The next local search should
refine the `p2` region (`batch` 128/256/512 and `ubatch` 64/128/256) near rates
6--10, while keeping balanced hardware and native controls. Singleton phase
should be retained only as a low-rate/soft-boundary branch until its one-request
SLO miss is understood.
