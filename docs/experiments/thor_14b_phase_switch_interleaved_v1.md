# Thor 14B phase-switch interleaved external confirmation

## Purpose

The existing 14B phase-switch experiment used only two repeats and a
strategy-blocked order. It is useful as a directional result, but it is not
strong enough to compare model-scale effects against the two-seed 20B result.
This protocol keeps the 20B interleaved protocol unchanged and replaces only
the model with the existing random-weight Qwen2.5-14B Q4_K_M checkpoint.

The experiment is still a systems measurement: the random weights fix tensor
shapes and runtime work, but no quality, perplexity, routing or battery-life
claim is made.

## Protocol

- 4 strategies: native dynamic, static GPU1116/EMC3200, phase-aware
  high-prefill → GPU1116/EMC3200, and phase-aware high-prefill → GPU1116/EMC2750;
- 2 frozen serial mixed traces with 40 s and 80 s think time;
- `repeat_interleaved` order with rotating strategy order;
- 8 repeats per strategy and trace, 64 full trials;
- hard SLOs `TTFT <= 3.5 s` with `TPOT <= 100 ms` and relaxed `TPOT <= 110 ms`;
- same Thor runtime, batch/ubatch, hardware points and telemetry gates as the
  20B confirmation.

## Run

The model is already present locally and has SHA256
`a1fac97c88774f6f4bc03a158f04f830798cc3a22212b7b3b24eda277bbf8331`.

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_14b_phase_switch_interleaved_nohup.sh quick run
tail -f logs/thor_14b_phase_switch_interleaved_quick_run_*.log
```

After quick passes:

```bash
sudo -E bash scripts/active/run_thor_14b_phase_switch_interleaved_nohup.sh full run
tail -f logs/thor_14b_phase_switch_interleaved_full_run_*.log
```

Results will be written to
`data/protocol_v2/thor_14b_phase_switch_interleaved_v1/full/`.

## Completed result

The full run completed all 64 trials. All rows passed the fixed-work
comparability gate, used the expected `repeat_interleaved` order, and hardware
restoration completed. The model and runtime hashes were:

```text
model_sha256  = a1fac97c88774f6f4bc03a158f04f830798cc3a22212b7b3b24eda277bbf8331
binary_sha256 = 618b01be2c2578aa1e51db84fc53cd2b041c059586e24130e48d1c8e1da66349
```

The full report is [`full/RESULTS.md`](../../data/protocol_v2/thor_14b_phase_switch_interleaved_v1/full/RESULTS.md).
The percentages below are paired against native dynamic at the same trace and
repeat. Intervals are 95% paired t intervals over eight repeats.

| Trace | Strategy | Fixed-work energy | Peak power | TTFT p95 | TPOT p95 | SLO |
|---|---|---:|---:|---:|---:|---|
| think40 | high prefill → GPU1116/EMC3200 | **+0.49%** `[+0.01,+0.98]` | **-15.13%** `[-15.93,-14.33]` | 2468.9 ms | 79.21 ms | pass 100/110 |
| think80 | high prefill → GPU1116/EMC3200 | **-0.76%** `[-1.62,+0.09]` | **-15.08%** `[-15.73,-14.43]` | 2567.1 ms | 79.11 ms | pass 100/110 |
| think40 | high prefill → GPU1116/EMC2750 | **+0.03%** `[-1.22,+1.27]` | **-20.77%** `[-21.40,-20.13]` | 2468.7 ms | 84.95 ms | pass 100/110 |
| think80 | high prefill → GPU1116/EMC2750 | **-0.60%** `[-1.22,+0.01]` | **-20.27%** `[-20.76,-19.78]` | 2628.3 ms | 85.09 ms | pass 100/110 |

All four strategies were SLO-feasible at both 100 ms and 110 ms TPOT for this
14B protocol. Static GPU1116/EMC3200 was the energy winner for think40
(`-0.20%`) and phase-aware GPU1116/EMC3200 was the energy winner for think80
(`-0.76%`). The phase-aware policy therefore does not provide a uniform 14B
energy advantage, while its peak-power reduction is stable across both traces.
This differs from the two-seed 20B result, where the phase-aware point kept a
negative energy delta on both traces.

## Decision gate

The primary comparison is paired against native dynamic at the same trace and
repeat. The cross-model result now supports a narrower claim: phase-aware and
lower-EMC operating points consistently reduce peak power by roughly 15%--21%
while preserving this SLO, but energy is workload/model dependent. The paper
should present energy as a conditional Pareto benefit, not as a universal
cross-model improvement.
