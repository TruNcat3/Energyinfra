# Workload-conditioned multi-objective policy v1

## Purpose

EnergyInfra now separates measurement from policy selection. A serving runner
records completed candidate summaries; the selector applies the same hard/soft
SLO semantics used by offline reports and exposes the complete Pareto set before
choosing a point for a user preference.

The implementation is [multi_objective.py](../../src/energyinfra/control/multi_objective.py).
It has no hardware, pandas or serving dependency and can therefore be used by
offline analysis, a static controller, or an online admission layer.

## Two evaluation views

The hard view is the deployment gate. A candidate must have complete comparable
fixed work, reach the required SLO attainment, satisfy optional TTFT/TPOT caps,
and provide finite power, energy and latency metrics.

The soft view is the research comparison. Complete candidates remain visible and
SLO violation rate is minimized jointly with average power, energy/token, TTFT
and TPOT. A soft Pareto point is not an SLO-compliant deployment point.

## Preference is not feasibility

`power_first`, `energy_first`, and `latency_first` are explicit user preferences
over the Pareto set. They cannot promote a hard-SLO failure into a deployable
point. The policy manifest is
`configs/experiments/thor_multiobjective_policy_v1.json`.

Example:

```python
from src.energyinfra.control.multi_objective import Preference, SLOConstraint, select_candidates

result = select_candidates(
    rows,
    mode="hard",
    slo=SLOConstraint(required_attainment=0.95, ttft_p95_ms=3500, tpot_p95_ms=100),
    preference=Preference({"energy_per_token_j": 0.6, "avg_power_w": 0.4}),
)
```

## Next integration boundary

The next serving integration should pass a workload bucket's frozen summary to
this selector and record `mode`, objective names, Pareto members, selected
preference, and the selected strategy in the run manifest. It should then apply
the selected static/phase/admission strategy through the existing hardware and
restore boundaries. No runner should reimplement SLO filtering locally.

