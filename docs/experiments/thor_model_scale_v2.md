# Thor random model-scale frequency sensitivity v2

This campaign tests whether model scale changes the visible DVFS/EMC/CPU
energy tradeoff. It uses four same-family dense Qwen2.5 shapes with identical
152064-token metadata and Q4_K_M quantization:

- 1.5B random weights;
- 3B random weights;
- existing 7B random weights;
- existing 14B random weights.

The random weights are deterministic synthetic weights for systems measurement;
the campaign makes no model-quality claim. All four pilots use the same
workloads, SLOs, frequency grid, CPU-floor candidates and runner. They are
executed serially so hardware campaigns never overlap.

## Prepare the two new models

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_model_scale_v2_nohup.sh prepare
```

Preparation uses only local tokenizer metadata and the installed llama.cpp
quantizer. It does not download real weights or write hardware controls.

## Quick comparison

```bash
sudo -E bash scripts/active/run_thor_model_scale_v2_nohup.sh quick
```

## Matched pilot

```bash
sudo -E bash scripts/active/run_thor_model_scale_v2_nohup.sh pilot
```

Outputs are written under:

```text
data/protocol_v2/thor_model_scale_v2/1p5b_pilot/
data/protocol_v2/thor_model_scale_v2/3b_pilot/
data/protocol_v2/thor_model_scale_v2/7b_pilot/
data/protocol_v2/thor_model_scale_v2/14b_pilot/
```

Compare each model only against its own Dynamic and MaxClock baselines. The
main analysis should report absolute power, energy/token, TPOT, TTFT, SLO
attainment, hard-SLO Pareto and soft-SLO hypervolume. A smaller model may show
more frequency sensitivity without being a better serving design.
