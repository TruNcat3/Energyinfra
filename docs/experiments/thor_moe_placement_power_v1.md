# Thor MoE placement and power frontier v1

This protocol isolates MoE expert placement from DVFS. Every placement runs
under the same native-dynamic Thor hardware policy and the same fixed-output
requests. The random-weight model preserves Qwen3MoE tensor shapes and runtime
paths but makes no model-quality claim.

## Search space

- CPU-MoE layers: `0, 2, 4, 6, 8, 10, 14, 20`
- Workloads: `128/128` and `1024/128` input/output tokens
- Full repetitions: 3
- Power source: tegrastats `VIN`
- Metrics: TTFT, TPOT, average and peak input power, request energy,
  incremental energy above the placement-specific idle baseline, and energy
  per output token
- SLO TPOT limits: `20, 30, 50, 100 ms`
- Feasibility uses p95 TTFT and p95 TPOT independently for each workload

The Pareto calculation retains a point when no other SLO-feasible placement is
simultaneously no worse in request energy, average power, peak power, p95 TTFT,
and p95 TPOT.

## Commands

Run the three-point smoke experiment:

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_moe_placement_power_nohup.sh quick run
```

After the quick report is accepted, run the complete placement grid:

```bash
sudo -E bash scripts/active/run_thor_moe_placement_power_nohup.sh full run
```

Runs are resumable from `rows.jsonl`. A graceful stop restores the pre-run
hardware state. If a process was killed without cleanup, restore explicitly:

```bash
sudo -E bash scripts/active/run_thor_moe_placement_power_nohup.sh full restore
```

Regenerate a report without rerunning inference:

```bash
bash scripts/active/run_thor_moe_placement_power_nohup.sh full report
```

The primary report is written to
`data/protocol_v2/thor_moe_placement_power_v1/<preset>/RESULTS.md`.
