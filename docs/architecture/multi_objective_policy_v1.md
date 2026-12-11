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

The plan-only serving adapter now provides that boundary:

```bash
python3 scripts/active/plan_thor_multiobjective_serving_v1.py \
  --summary data/protocol_v2/<stage1b-run>/summary.json \
  --output /tmp/thor-policy-plan \
  --mode hard --preference power_first --slo all
```

It groups rows by workload profile and SLO profile, applies the shared selector,
and maps the selected strategy back to the exact strategy, hardware point and
parallel/batch/ubatch tuple in the serving manifest. The JSON artifact includes
the full Pareto set, source-summary hash and frozen-trace provenance;
`RESULTS.md` is a compact review table.
Unknown strategy names and hardware references fail before a plan is emitted.

This stage is intentionally plan-only: it does not write `/sys`, start
`llama-server`, or alter an existing campaign. The future online runner should
load and revalidate this plan immediately before applying the selected
static/phase/admission strategy through the existing hardware and restore
boundaries. Stage 1B now exposes this as an optional execution gate:

```bash
sudo -E bash scripts/active/run_thor_joint_serving_stage1b_nohup.sh \
  run full --policy-plan /path/to/policy_plan.json \
  --policy-slo edge_relaxed
```

The gate is opt-in; without `--policy-plan` the historical all-strategy sweep
is unchanged. With it, a missing hard-SLO decision or any strategy/hardware/
runtime mapping drift aborts before hardware application and server startup.
The runner also rejects a plan whose source trace hashes do not match the
current frozen protocol, so a policy learned from another seed or preset cannot
silently be treated as a confirmation. No runner should reimplement SLO
filtering locally.

Before a new serving run, preference/SLO sensitivity can be inspected without
touching hardware:

```bash
python3 scripts/active/analyze_thor_policy_sensitivity_v1.py \
  --summary data/protocol_v2/<stage1b-run>/summary.json \
  --output /tmp/thor-policy-sensitivity
```

This matrix is useful for deciding whether the next measurement should be
power-first, energy-first or latency-first. It does not replace a matched
serving confirmation on the selected point.

