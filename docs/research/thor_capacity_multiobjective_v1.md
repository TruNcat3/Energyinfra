# Thor capacity-frontier multi-objective evaluation

The capacity frontier now has two evaluation layers for every offered output
rate and SLO profile.

## Hard SLO capacity

Only complete, comparable strategies whose every repeat reaches the SLO
attainment requirement are eligible. This produces the deployable capacity
frontier and its Pareto set.

## Soft SLO tradeoff

Complete, comparable strategies remain in the comparison even when they fail
the SLO. The objective vector is:

`(SLO violation rate, average power, energy/token, TTFT p95, TPOT p95)`

All objectives are minimized. This makes overload behavior visible without
claiming it is deployable.

## Generate from an existing capacity summary

```bash
cd /home/wt/energyinfra/Energyinfra-main
.venv-thor/bin/python scripts/active/analyze_thor_capacity_multiobjective_v1.py \
  --summary data/protocol_v2/thor_slo_capacity_frontier_v1/coupled_capacity_upper3_v1/summary.json \
  --output reports/thor_capacity_coupled_capacity_upper3_v1
```

The output contains `CAPACITY_MULTIOBJECTIVE.md` and
`CAPACITY_MULTIOBJECTIVE.json`. Hypervolume is normalized independently for
each offered-rate/SLO case, so comparisons should use the same case.
