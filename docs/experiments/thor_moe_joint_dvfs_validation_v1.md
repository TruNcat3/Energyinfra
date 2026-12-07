# Thor MoE joint DVFS candidate validation v1

The coarse screen found that Thor native dynamic control is not on the full
energy/power frontier for this sparse workload. This protocol repeats selected
screen neighborhoods three times before any serving-level claim is made.

## Candidate set

The validation crosses four placements (`all_gpu`, and `2`, `4`, or `8` CPU
MoE layers) with eleven hardware policies:

- native dynamic and locked maximum;
- strict-SLO energy and power candidates around GPU `1359-1575 MHz`;
- balanced-SLO candidates around GPU `864-1116 MHz`;
- low-EMC extreme-power endpoints for contrast.

With two workloads and three repeats, the campaign contains 264 fixed-output
requests. Prompt seeds are paired across every strategy.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main

sudo -E bash \
  scripts/active/run_thor_moe_joint_dvfs_validation_nohup.sh \
  run
```

The run is resumable. If an ungraceful stop leaves hardware restoration
pending:

```bash
sudo -E bash scripts/active/run_thor_moe_joint_dvfs_validation_nohup.sh restore
```

Results are written under
`data/protocol_v2/thor_moe_joint_dvfs_validation_v1/validation/`. A later
fixed-horizon serving experiment must validate race-to-idle energy savings
under arrival traces rather than request-active windows alone.
