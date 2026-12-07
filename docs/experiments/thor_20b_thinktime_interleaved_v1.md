# Thor 20B interleaved think-time confirmation

## Why this protocol exists

The strategy-blocked 8-repeat confirmation completed cleanly and reported energy reductions of about 1.8% at 40 seconds and 2.4% at 80 seconds. However, the preceding three-repeat run reported the opposite sign. The two runs were valid but the runner measured all repeats of one strategy before moving to the next, so temperature, background load and clock-state drift could be correlated with strategy position.

This protocol adds a `repeat_interleaved` trial order to the v3 runner. For each repeat and trace, all strategies are run in sequence; the strategy order rotates with the repeat. This does not make the experiment concurrent. It reduces temporal-position confounding while preserving the same global-frequency and serial-serving semantics.

## Design

- Same random seed, model, runtime, traces, workloads and SLOs as think-time confirmation v2.
- Traces: `mixed_think40_serial` and `mixed_think80_serial`.
- Strategies: native dynamic, static GPU1116/EMC3200, high-prefill → GPU1116/EMC3200, high-prefill → GPU1116/EMC2750.
- Full: 4 strategies × 2 traces × 8 repeats = 64 trials.
- Order: repeat-interleaved with rotating strategy order.
- The runner retains the normal per-strategy warmup and hardware restoration gates.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_phase_switch_thinktime_interleaved_nohup.sh quick run
tail -f logs/thor_20b_phase_switch_thinktime_interleaved_quick_run_*.log
```

After quick passes:

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_thinktime_interleaved_nohup.sh full run
tail -f logs/thor_20b_phase_switch_thinktime_interleaved_full_run_*.log
```

Results will be written to `data/protocol_v2/thor_20b_phase_switch_thinktime_interleaved_v1/full/`.

## Decision rule

Use per-repeat paired deltas against native dynamic. If the phase-aware energy sign remains negative in both traces after interleaving, the energy claim is stronger. If it returns near zero or positive while peak-power reduction remains, retain only the power/thermal Pareto claim and treat energy as unresolved.

## Full result

The interleaved full run completed 64/64 trials. Every row has `comparable_fixed_horizon=true`, every request completed exactly, and hardware restoration completed with `restore_pending=false`.

| Trace | Phase energy delta | 95% paired t interval | Peak-power delta | TTFT p95 | TPOT p95 | SLO |
|---|---:|---:|---:|---:|---:|---|
| `mixed_think40_serial` | **-2.50%** | `[-3.41%, -1.59%]` | **-16.52%** | 3058 ms | 99.1 ms | pass |
| `mixed_think80_serial` | **-2.10%** | `[-2.52%, -1.69%]` | **-15.16%** | 3076 ms | 99.1 ms | pass |

The low-EMC phase point further reduced peak power by about 20.4%--20.7% and energy by about 1.9%--2.4%, but TPOT was about 106--107 ms, so it is feasible only under the `3.5s/110ms` SLO. Static GPU1116/EMC3200 had similar or slightly lower energy, but its TTFT tail failed the 95% attainment gate on the 80-second trace; phase-aware prefill recovered the latency margin.

This result resolves the immediate protocol question: within the same 20B random-weight model, seed, runtime and serial mixed workload family, the phase-aware energy reduction survives strategy interleaving and is not explained only by strategy-blocked execution order. It remains a systems result, not a claim about model quality, other random seeds, other model sizes, or concurrent serving.
