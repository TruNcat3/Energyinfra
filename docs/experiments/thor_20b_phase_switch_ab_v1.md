# Thor 20B phase-switch A/B

phase diagnostic 已确认：高 GPU/EMC 更有利于长 prompt prefill 和 TTFT，但低 EMC decode 可以降低 decode phase power。这个实验把两者组合成 paired A/B，验证切换收益是否能覆盖切换开销，并保持完整请求与 SLO 约束。

## 策略

| 策略 | Prefill | Decode | 目的 |
|---|---|---|---|
| Native dynamic | native dynamic | native dynamic | baseline |
| Static balanced | GPU 1359 / EMC 3200 / CPU 1458 | 同上 | 静态能效 baseline |
| Static high | GPU 1575 / EMC 4266 / CPU 1458 | 同上 | 高性能上界 |
| High → balanced | GPU 1575 / EMC 4266 / CPU 1458 | GPU 1359 / EMC 3200 / CPU 1458 | phase-aware 平衡候选 |
| High → low EMC | GPU 1575 / EMC 4266 / CPU 1458 | GPU 1116 / EMC 2750 / CPU 1458 | decode 访存/功率候选 |

切换发生在第一个输出 token 到达后。每个 workload 的 trace 包含 3 个不重叠请求，full 使用 3 次重复；`phase_switch_latency_ms`、切换错误和完整请求 TTFT/TPOT 都会记录。

## Workload 与 SLO

- `long_512_o64`：prompt 512、output 64；
- `long_1024_o64`：prompt 1024、output 64；
- 每个请求间隔 30 秒，避免并发排队混入 phase A/B；
- SLO：TTFT 1500/2000 ms，TPOT 75/100 ms。

## 运行

先运行 quick：

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_phase_switch_ab_nohup.sh quick run
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_20b_phase_switch_ab_quick_run_*.log
```

quick 通过后运行 full：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_ab_nohup.sh full run
```

重建报告：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_ab_nohup.sh full report
```

查看结果：

```bash
less /home/wt/energyinfra/Energyinfra-main/data/protocol_v2/thor_20b_phase_switch_ab_v1/full/RESULTS.md
```

报告阶段不改硬件；由于 run 通常使用 sudo，直接用 sudo 重建报告可以读取 root-owned 的结果目录。也可以直接调用：

```bash
sudo -E .venv-thor/bin/python \
  scripts/active/run_thor_moe_phase_aware_serving_v3.py report \
  --config configs/experiments/thor_20b_phase_switch_ab_v1.json \
  --preset full \
  --model models/staged/qwen25_20b_q4/Qwen2.5-20B-random-v152064-Q4_K_M.gguf \
  --run-dir data/protocol_v2/thor_20b_phase_switch_ab_v1/full
```

## 判定规则

只有 phase switch 成功、所有请求完整完成、fixed horizon 可比且满足 SLO 的策略，才进入 phase-aware Pareto 集。若 high→low EMC 降低功率但增加 TPOT、切换开销或能耗/token，则结论应是“phase separation 存在，但该切换点不可行”，不能只报告功率下降。

下一步的切换开销归因与 256-token 长 decode 验证见 [thor_20b_phase_switch_next_v1.md](thor_20b_phase_switch_next_v1.md)。
