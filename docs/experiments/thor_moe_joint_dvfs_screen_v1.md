# Thor joint MoE placement and DVFS screen v1

This experiment tests whether Thor native dynamic frequency control leaves an
SLO-constrained power or energy opportunity for a sparse MoE workload. It
jointly controls expert placement and GPU, EMC, and CPU caps.

## Experimental stages

`quick` validates the control and measurement path with three placements and
five hardware policies. It contains 30 fixed-output requests.

`screen` performs broad candidate discovery over:

- placements: all GPU and the first `2`, `4`, or `8` MoE layers on CPU;
- GPU caps: `621`, `864`, `1116`, `1359`, and `1575 MHz`;
- EMC caps: `665.6`, `2750`, `3200`, and `4266 MHz`;
- CPU caps: `972`, `1458`, and `2601 MHz`;
- native dynamic and locked maximum baselines;
- workloads: `128/128` and `1024/128` input/output tokens.

The duplicate maximum-cap dynamic point is omitted. The screen uses one
repeat per point by design. Its purpose is to identify SLO-feasible Pareto
neighborhoods; selected points require a later repeated validation campaign.

## Commands

```bash
cd /home/wt/energyinfra/Energyinfra-main

sudo -E bash \
  scripts/active/run_thor_moe_joint_dvfs_screen_nohup.sh \
  quick run
```

After inspecting the quick report:

```bash
sudo -E bash \
  scripts/active/run_thor_moe_joint_dvfs_screen_nohup.sh \
  screen run
```

Both stages are resumable. If an ungraceful termination leaves restoration
pending, run the matching restore stage:

```bash
sudo -E bash scripts/active/run_thor_moe_joint_dvfs_screen_nohup.sh screen restore
```

Primary outputs are `RESULTS.md`, `aggregate.csv`, `pareto.json`, and
`recommendations.json` under
`data/protocol_v2/thor_moe_joint_dvfs_screen_v1/<preset>/`.
