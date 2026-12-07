# Thor 7B Q4/Q5/Q8 phase-aware interleaved comparison

## Purpose

The repository already contains a same-source Q4_K_M/Q5_K_M/Q8_0 static
CPU-floor Pareto study. This experiment keeps that model source, runtime,
hardware points, traces and SLOs fixed while adding the same phase-aware
prefill/decode policy used in the 14B and 20B confirmations.

The only intended independent variable is weight representation:

- Q4_K_M: same-source Q4 model;
- Q5_K_M: same F16 source, higher weight precision;
- Q8_0: same F16 source, high-precision weight reference.

All three are random-weight models. The experiment makes no quality or
accuracy claim.

## Protocol

- native dynamic, static GPU1116/EMC3200, phase-aware GPU1116/EMC3200, and
  phase-aware GPU1116/EMC2750;
- mixed serial traces with 40 s and 80 s think time;
- repeat-interleaved order with rotating strategy order;
- quick: 8 trials per precision;
- full: 4 strategies × 2 traces × 5 repeats = 40 trials per precision,
  120 trials total;
- `TTFT <= 3.5 s` with `TPOT <= 100 ms` and relaxed `TPOT <= 110 ms`.

The existing static precision results remain separate. They are not silently
merged with this phase-aware protocol because they use different workloads and
validation structure.

## Run

The three same-source models are already present under `models/precision_v1/`.
Run the quick gate first:

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_precision_phase_interleaved_nohup.sh quick run
```

After all three quick runs complete:

```bash
sudo -E bash scripts/active/run_thor_precision_phase_interleaved_nohup.sh full run
```

Reports are written under
`data/protocol_v2/thor_precision_phase_interleaved_v1/{Q4_K_M,Q5_K_M,Q8_0}/full/`.

After full completes, build the non-root cross-precision summary:

```bash
.venv-thor/bin/python scripts/active/analyze_thor_precision_phase_interleaved_v1.py
```

The derived report is written to
`reports/thor_precision_phase_interleaved_v1/CROSS_PRECISION_SUMMARY.md`.

## Completed result

Quick and full completed for all three formats. Each precision produced 40/40
full trials, all fixed-work rows were comparable and complete, and every run
restored hardware. The combined report is
[`CROSS_PRECISION_SUMMARY.md`](../../reports/thor_precision_phase_interleaved_v1/CROSS_PRECISION_SUMMARY.md).

Native dynamic already shows a material representation effect:

| Precision | think40 energy | think80 energy | think40 TPOT | think80 TPOT |
|---|---:|---:|---:|---:|
| Q4_K_M | 5683.11 J | 9498.26 J | 40.78 ms | 40.68 ms |
| Q5_K_M | 5971.10 J | 9743.75 J | 43.55 ms | 43.56 ms |
| Q8_0 | 6198.32 J | 9944.77 J | 49.46 ms | 49.69 ms |

Q4 native uses approximately 8.3% less fixed-window energy than Q8 on
think40 and 4.5% less on think80. Within each precision, the best hardware
strategy adds a smaller roughly 1%--2% relative energy reduction.

The phase-aware GPU1116/EMC3200 paired effects are:

| Precision | think40 energy [95% CI] | think80 energy [95% CI] | think40 peak | think80 peak |
|---|---:|---:|---:|---:|
| Q4_K_M | -0.56% `[-2.20,+1.08]` | **-1.54%** `[-2.37,-0.71]` | -15.50% | -15.22% |
| Q5_K_M | **-1.17%** `[-2.23,-0.11]` | **-1.20%** `[-2.26,-0.14]` | -15.54% | -14.76% |
| Q8_0 | -1.21% `[-2.48,+0.05]` | **-1.76%** `[-2.71,-0.82]` | -7.98% | -8.53% |

All strategies met the 100 ms TPOT SLO. Static GPU1116/EMC3200 is the most
consistent think40 energy point, while phase-aware policies become more
competitive on think80 after switch overhead is amortized. Q8 phase-aware
peak reduction is smaller than Q8 static peak reduction because high-frequency
prefill contributes to the fixed-horizon peak.

## Decision gate

For each precision, compare strategies against native dynamic at the same
trace/repeat. The primary question is whether phase-aware control changes the
energy/peak-power Pareto frontier after accounting for the precision-induced
latency and memory-traffic changes. A lower power result is not an energy win
if the corresponding decode time raises J/token or violates the SLO. The
completed result does not show that lower precision creates larger relative
DVFS headroom. Instead, quantization provides the larger absolute gain and
hardware control provides a smaller, workload-dependent second-stage gain.
