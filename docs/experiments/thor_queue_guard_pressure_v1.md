# Thor queue-guard pressure validation v1

The previous queue-guard run used a low-concurrency trace and did not create
enough backlog to exercise the high-pressure branch. This campaign uses a
deterministic 64x64 workload with four arrival phases:

- low load;
- a short burst;
- sustained near-capacity arrivals;
- recovery after the burst.

Three repeats vary burst width and sustained arrival interval. The same
`queue_power_min`, MaxClock and dynamic baselines are retained. The experiment
uses the same frozen-trace runner and requires complete fixed work plus 95%
observed attainment under the declared 2-second TTFT and 100 ms TPOT SLO.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_queue_guard_pressure_nohup.sh prepare
sudo -E bash scripts/active/run_thor_queue_guard_pressure_nohup.sh run
```

Follow the log with:

```bash
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_queue_guard_pressure_run_*.log
```

Results are written to
`data/protocol_v2/thor_queue_guard_pressure_v1/`. The report must be read
together with switch count, queue-wait p95 and per-repeat SLO attainment; a
lower-energy row with SLO failure is not a valid constrained improvement.

## Multi-objective evaluation

After a run, calculate constrained Pareto and hypervolume metrics:

```bash
.venv-thor/bin/python scripts/active/analyze_thor_multiobjective_v1.py \
  --summary data/protocol_v2/thor_queue_guard_pressure_v1/summary.json
```

The evaluator filters incomplete or SLO-infeasible rows before calculating
Pareto membership, normalized distance to the ideal point and hypervolume
contribution. It never treats an overloaded row as an energy win.
