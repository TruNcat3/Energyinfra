# Thor 20B concurrent singleton-phase admission

## Motivation

Thor frequency control is global, so phase-aware switching cannot be applied
independently to every request in a concurrent batch. This experiment tests a
safe policy boundary instead of pretending that global hardware is per-request:

- when no request is in flight and a long request arrives, admit a high-resource
  prefill and switch to the decode cap after the first token;
- while any request is in flight, keep the global decode cap and use explicit
  token-budget admission;
- if a phase prefill is already reserved, reject the new request explicitly.

The comparison is against native dynamic and balanced static admission. Rejected
requests remain in the demand denominator.

## Protocol

- offered rates: 4, 8 and 12 output token/s;
- each trace contains long `512/512` and short `64/64` requests;
- native admit-all, balanced admit-all, balanced 576-token budget, and
  singleton-phase 576-token budget;
- quick: 12 trials; full: 4 strategies × 3 rates × 3 repeats = 36 trials;
- `interactive_1p5s` and `relaxed_2s` SLOs;
- report acceptance, accepted-request SLO, demand-level SLO, goodput,
  average/peak power and completed-token energy.

The phase-aware policy is deliberately conservative: it may reject a request
at a singleton prefill boundary rather than racing a global frequency change
against an already active request.

## Full result

The full protocol completed all 36 trials (four strategies × three offered
rates × three repeats). Every accepted request completed exactly, telemetry had
zero gap events, and the hardware restore gate passed. The detailed artifacts
are in
`data/protocol_v2/thor_20b_concurrent_phase_admission_v1/full/`.

The singleton phase policy was feasible only at the lowest offered rate under
the configured 95% demand-level SLO attainment requirement:

| Offered rate | Strategy | Accept | Relaxed-2s demand SLO | Avg power vs native | Peak power vs native | Energy/token vs native |
|---:|---|---:|---:|---:|---:|---:|
| 4 | native dynamic | 100% | 100.0% | baseline | baseline | baseline |
| 4 | singleton phase | 100% | 100.0% | -1.1% | -12.3% | -1.1% |
| 8 | native dynamic | 100% | 83.3% | baseline | baseline | baseline |
| 8 | singleton phase | 100% | 61.1% | -4.9% | -17.9% | -4.9% |
| 12 | native dynamic | 100% | 44.4% | baseline | baseline | baseline |
| 12 | singleton phase | 83.3% | 38.9% | -31.4% | -17.7% | **+14.3%** |

The apparent 31.4% average-power reduction at rate 12 is therefore not a
general serving gain: three of the 18 offered requests were rejected, demand
SLO fell below native, and accepted-request energy per completed token rose by
14.3%. This is a useful overload/admission frontier point, not evidence that
more aggressive rejection improves energy efficiency.

The meaningful low-load result is narrower: at rate 4, singleton phase-aware
control completed all requests, met the relaxed SLO, reduced energy per token
by about 1.1%, and reduced peak power by about 12.3%. At rates 8 and 12, no
strategy in this protocol met the 95% demand-level relaxed SLO; the experiment
therefore exposes the capacity boundary rather than demonstrating universal
concurrent serving superiority.

The result validates the implementation boundary: a global Thor frequency
controller can safely combine explicit admission with a singleton prefill
phase, but it cannot independently phase-switch overlapping requests. The next
concurrent experiment should vary capacity/admission budgets and batch
composition, and report demand-level SLO as a first-class Pareto objective.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_concurrent_phase_admission_nohup.sh quick run
tail -f logs/thor_concurrent_phase_admission_quick_run_*.log
```

After quick passes:

```bash
sudo -E bash scripts/active/run_thor_concurrent_phase_admission_nohup.sh full run
tail -f logs/thor_concurrent_phase_admission_full_run_*.log
```

Results are written to
`data/protocol_v2/thor_20b_concurrent_phase_admission_v1/{quick,full}/`.

## Decision gate

The policy is useful only if it improves the acceptance–SLO–power Pareto set
without hiding demand rejection. A lower-power point with worse demand-level
SLO or sharply higher completed-token energy is a degradation policy, not a
general serving improvement.
