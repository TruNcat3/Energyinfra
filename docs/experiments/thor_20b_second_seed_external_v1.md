# Thor 20B second random seed external validity v1

## Purpose

The interleaved primary 20B experiment confirmed a phase-aware energy and peak-power benefit for one random-weight seed. This protocol keeps the workload, request-generation seed, runtime, hardware points, SLOs and rotating interleaved order unchanged, while replacing only the model weights with a second deterministic random seed.

The second model is generated and quantized directly on `/mnt/v80-nas2`, so the local system disk is not used for the large F16 intermediate. The model has the same Qwen2 dense architecture and Q4_K_M quantization as the primary 20B model.

## Prepare the NAS model

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/prepare_thor_20b_random_seed2_nohup.sh
tail -f logs/thor_20b_random_seed2_prepare_*.log
```

Preparation must finish with a JSON record showing the NAS model path and `quantization: Q4_K_M`. The output manifest is stored next to the model on NAS.

The seed-2 model is now ready at `/mnt/v80-nas2/EnergyInfra/models/scale_v4/Qwen2.5-20B-random-seed2-v152064-Q4_K_M.gguf`; its recorded SHA256 is `af79f974b632520441932fddddc13649ecd6fd1df2efed7c73f6306fb7b63346`.

## Run the external validity experiment

After preparation completes:

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_seed2_nohup.sh quick run
tail -f logs/thor_20b_phase_switch_seed2_quick_run_*.log
```

After quick passes:

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_seed2_nohup.sh full run
tail -f logs/thor_20b_phase_switch_seed2_full_run_*.log
```

The full preset contains 4 strategies × 2 traces × 8 repeats = 64 trials. Results are written to `data/protocol_v2/thor_20b_phase_switch_seed2_interleaved_v1/full/`.

## Completed result

The full run completed all 64 trials. Every row passed the fixed-work integrity
gate, the two traces remained comparable, and hardware restoration completed.
The run used `repeat_interleaved` ordering, the same Thor runtime as the
primary experiment, and the following model and binary hashes:

```text
model_sha256  = af79f974b632520441932fddddc13649ecd6fd1df2efed7c73f6306fb7b63346
binary_sha256 = 618b01be2c2578aa1e51db84fc53cd2b041c059586e24130e48d1c8e1da66349
```

The complete machine-readable rows and generated summary are in
[`full/RESULTS.md`](../../data/protocol_v2/thor_20b_phase_switch_seed2_interleaved_v1/full/RESULTS.md).
The percentages below are candidate minus `static_native_dynamic`, paired by
the same trace and repeat. The intervals are 95% paired t intervals over the
8 repeats; they are not confidence intervals over model quality or over a
population of Thor devices.

| Trace | Strategy | Fixed-work energy | Peak power | TTFT p95 | TPOT p95 | SLO result |
|---|---|---:|---:|---:|---:|---|
| think40 | high prefill → GPU1116/EMC3200 | **-1.76%** `[-2.80,-0.71]` | **-16.00%** `[-18.08,-13.92]` | 3021.6 ms | 99.34 ms | pass at 100/110 ms |
| think80 | high prefill → GPU1116/EMC3200 | **-2.01%** `[-2.58,-1.44]` | **-14.97%** `[-16.73,-13.22]` | 3094.0 ms | 99.53 ms | pass at 100/110 ms |
| think40 | high prefill → GPU1116/EMC2750 | **-1.31%** `[-2.48,-0.14]` | **-21.83%** `[-23.64,-20.01]` | 2978.6 ms | 106.81 ms | pass only at 110 ms |
| think80 | high prefill → GPU1116/EMC2750 | **-1.71%** `[-2.30,-1.13]` | **-20.01%** `[-21.82,-18.19]` | 3042.0 ms | 107.10 ms | pass only at 110 ms |

The key cross-seed observation is that the phase-aware GPU1116/EMC3200 point
keeps the same sign on both traces. The primary seed measured approximately
`-2.50%/-2.10%` energy and `-16.5%/-15.2%` peak power for think40/think80;
seed 2 measured `-1.76%/-2.01%` energy and `-16.0%/-15.0%` peak power. The
seed changes the magnitude, but not the deployment decision under the
`TTFT <= 3.5 s, TPOT <= 100 ms` exploratory SLO. The EMC2750 point remains a
separate thermal/peak-power choice: it saves more peak power, but its TPOT is
above 100 ms and only satisfies the relaxed 110 ms bound.

This is now evidence for a cross-random-seed systems effect within the same
20B dense Qwen2.5 architecture and runtime. It is still not evidence for
cross-model generality, model quality, or real battery-life improvement.

## Interpretation

- The completed result supports a cross-seed systems claim for this 20B dense,
  Q4_K_M, random-weight, serial low-concurrency protocol.
- If only peak power remains improved, report the method as a thermal/peak-power Pareto controller rather than a general energy optimizer.
- The result does not remove the need for cross-model and true-concurrency
  validation; the same frequency point must not be hard-coded as a universal
  optimum.

This remains a random-weight systems experiment: no accuracy, helpfulness, routing-quality or real battery-life claim is made.
