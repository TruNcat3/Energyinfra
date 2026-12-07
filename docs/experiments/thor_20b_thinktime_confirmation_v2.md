# Thor 20B think-time confirmation v2

## Motivation

The first think-time generalization run completed 36/36 trials. It reproduced a roughly 13% peak-power reduction at 40/80 seconds, but not the earlier energy reduction: phase-aware energy was about 1.6% higher than native dynamic. This protocol tests that discrepancy under the same seed and request shapes with the 8-repeat standard used by the main confirmation.

The 20-second overload trace is intentionally excluded because it is already known to violate the serial service-time assumption and all tested SLOs. This is a confirmation protocol, not a concurrency experiment.

## Design

- Model: random-weight Qwen2.5-20B Q4_K_M, same NAS-backed path.
- Traces: `mixed_think40_serial` and `mixed_think80_serial`.
- Strategies: native dynamic, static GPU1116/EMC3200, high-prefill → GPU1116/EMC3200, high-prefill → GPU1116/EMC2750.
- Repeats: quick 1, full 8; full contains 4 strategies × 2 traces × 8 repeats = 64 trials.
- Seed: 20261115, matching the preceding think-time run so request token sequences are paired by repeat.
- SLOs: `TTFT <= 3.5 s` with TPOT limits of 100 ms and 110 ms.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_phase_switch_thinktime_confirmation_v2_nohup.sh quick run
tail -f logs/thor_20b_phase_switch_thinktime_confirmation_v2_quick_run_*.log
```

After quick passes:

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_thinktime_confirmation_v2_nohup.sh full run
tail -f logs/thor_20b_phase_switch_thinktime_confirmation_v2_full_run_*.log
```

Results will be written to `data/protocol_v2/thor_20b_phase_switch_thinktime_confirmation_v2/full/`.

## Decision gates

1. All rows must be complete and `comparable_fixed_horizon=true`.
2. Report paired per-repeat energy deltas against native dynamic for each trace.
3. If the phase-aware energy delta remains positive in both traces with a stable confidence interval, remove the generalized energy-saving claim and retain only the power/thermal Pareto claim.
4. If the sign varies or the interval crosses zero, classify energy as unresolved and design a same-point switch control or a second random seed before claiming a mechanism.
