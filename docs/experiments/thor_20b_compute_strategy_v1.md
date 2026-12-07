# Thor 20B 计算策略联合探索

20B 的 TTFT sensitivity 已表明，64/64 和 512/512 在 1.5 秒 TTFT、75 ms TPOT 下存在可行点。本实验只覆盖这两个 workload，探索运行时计算参数与硬件策略的联合影响：

- GPU/EMC/CPU floor；
- `n_batch`、`n_ubatch`；
- parallel slots 和闭环并发；
- balanced/memory-aware cap；
- 低功率、race-to-idle 和 native dynamic。

## Stage 1A 资源筛选

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_20b_strategy_screen_nohup.sh prepare quick
bash scripts/active/run_thor_20b_strategy_screen_nohup.sh screen quick
```

通过 quick gate 后运行完整资源筛选：

```bash
bash scripts/active/run_thor_20b_strategy_screen_nohup.sh screen full
```

Stage 1A 不报告能耗，只筛选真实 runtime 的 parallel/batch/microbatch 资源效率。

## Stage 1B serving

```bash
sudo -E bash scripts/active/run_thor_20b_strategy_screen_nohup.sh serve quick
sudo -E bash scripts/active/run_thor_20b_strategy_screen_nohup.sh serve full
```

正式 serving 只在资源筛选完成后运行，SLO 为 interactive 1.5 s / 75 ms 和 relaxed 2 s / 100 ms。2048/128 不在本轮重复，因为它已在 20B pilot 中确认大多 infeasible。

quick serving 保持默认的 0.5 s telemetry sample-gap 门控。由于 20B full 的长时高负载会偶发造成 `tegrastats` 数秒级调度空洞，full launcher 默认将可接受的最大观测间隔设为 5 s；每条结果仍记录 `telemetry_observed_max_gap_s` 和 `telemetry_gap_count`，报告分析时必须检查这些质量字段，不能把有明显采样空洞的结果与 quick 的严格结果直接等价比较。可通过环境变量覆盖：

```bash
ENERGYINFRA_MAX_SAMPLE_GAP_S=2.0 sudo -E bash scripts/active/run_thor_20b_strategy_screen_nohup.sh serve full
```

功率或能耗/token 更低但 joint SLO 达标率低于 95% 的策略不计为有效收益。
