# Thor multi-objective evaluation v2

The project now reports two complementary Pareto views instead of silently
discarding every SLO-infeasible strategy.

## Hard-SLO view

This is the deployment view. A design must have complete comparable fixed work
and every repeat must reach the declared SLO attainment threshold. Only then
are power, energy/token, TTFT and TPOT used to form a Pareto frontier.

## Soft-SLO view

This is the research comparison view. Every complete comparable design remains
eligible, and the following objectives are minimized together:

- SLO violation rate, defined as `1 - observed_attainment`;
- average power;
- energy per output token;
- TTFT p95;
- TPOT p95.

Soft-SLO Pareto membership does not mean that a design is deployable. It shows
the tradeoff between energy efficiency and service degradation, which is
important when an offered load is above the feasible capacity frontier.

## Generate reports

```bash
cd /home/wt/energyinfra/Energyinfra-main
.venv-thor/bin/python scripts/active/analyze_thor_multiobjective_v2.py \
  --summary data/protocol_v2/thor_queue_guard_pressure_v1/summary.json \
  --output reports/thor_queue_guard_pressure_v1
```

The output includes `MULTIOBJECTIVE_V2.md` and
`MULTIOBJECTIVE_V2.json`, with normalized hypervolume and per-design
hypervolume contribution for both views.
