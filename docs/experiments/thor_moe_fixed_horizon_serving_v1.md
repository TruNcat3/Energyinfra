# Thor MoE fixed-horizon serving v1

Static repeated validation showed lower request-active energy for locked maximum
and several all-GPU cap points. This experiment removes the variable-duration
measurement artifact by integrating energy over identical frozen arrival-trace
horizons.

## Traces

- `periodic_short`: six `128/128` requests over 40 seconds.
- `periodic_long`: six `1024/128` requests over 60 seconds.
- `paired_mixed`: three pairs of short and long requests over 60 seconds.

Every strategy receives identical schedules, prompt seeds, and output-token
counts. Requests may execute concurrently in the paired trace. A trial is
comparable only when all requests finish inside the fixed horizon.

The quick preset evaluates four all-GPU policies once. The full preset adds
lower-power and CPU-offload endpoints and repeats every trace three times.

## Commands

```bash
cd /home/wt/energyinfra/Energyinfra-main

sudo -E bash \
  scripts/active/run_thor_moe_fixed_horizon_serving_nohup.sh \
  quick run
```

After accepting the quick integrity report:

```bash
sudo -E bash \
  scripts/active/run_thor_moe_fixed_horizon_serving_nohup.sh \
  full run
```

Runs are resumable. Use the matching `restore` stage after an ungraceful stop.
Primary outputs are written below
`data/protocol_v2/thor_moe_fixed_horizon_serving_v1/<preset>/`.
