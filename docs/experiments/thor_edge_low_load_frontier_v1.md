# Thor edge low-load frontier

20B admission frontier 已经覆盖了 4–21.33 output tok/s，但它的重点是过载和请求准入。这个实验单独研究更典型的边端低并发区间：固定 P1（single-slot/serial）和固定短/长请求混合，只细扫 4、6、8、10 output tok/s 的静态硬件策略。

## 实验设计

- 每个 trace 固定 4 个请求：两个 128/128 请求、一个 512/128 请求、一个 128/512 请求；总 output token 为 896。
- 采用 `coupled_stratified_v1`，同一 offered-rate 下各策略使用相同 frozen trace。
- full 使用 4、6、8、10 tok/s，3 次重复；quick 使用 4、8 tok/s，1 次重复。
- 所有策略均为 P1、batch 512、ubatch 256，隔离并发度变化，只比较硬件/频率点。

## 策略

| 策略 | 频率控制 | 目的 |
|---|---|---|
| Native dynamic P1 | 原生动态 | baseline |
| Queue-power minimum P1 | EnergyInfra 静态点 | 能效候选 |
| Low-EMC P1 | 限制 EMC | 验证低负载访存频率 trade-off |
| High-performance c3 P1 | 高性能静态点 | latency/功率上界 |

## 评价

报告同时给出 interactive strict（500/30）、interactive（1000/50）和 edge relaxed（2000/100）三个 SLO，另外记录 TTFT/TPOT 分位数、fixed-horizon 平均/峰值功率、能耗/token、吞吐和 goodput。Pareto 判定只在相同 offered-rate 内进行，避免把低负载的空闲功率优势误判成高负载的服务能力提升。

由于每个 frozen trace 只有 4 个请求，单次重复的 SLO 比例较粗；full 的 3 次重复用于降低这种离散性。该实验用于系统与能效结论，随机权重模型不支持模型质量结论。

## 运行

先准备 quick trace：

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_edge_low_load_frontier_nohup.sh quick prepare
```

确认准备成功后运行 quick：

```bash
sudo -E bash scripts/active/run_thor_edge_low_load_frontier_nohup.sh quick run
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_edge_low_load_frontier_quick_run_*.log
```

quick 通过后准备并运行 full：

```bash
bash scripts/active/run_thor_edge_low_load_frontier_nohup.sh full prepare
sudo -E bash scripts/active/run_thor_edge_low_load_frontier_nohup.sh full run
```

查看报告：

```bash
less data/protocol_v2/thor_edge_low_load_frontier_v2/full/RESULTS.md
```

若只需重建报告：

```bash
bash scripts/active/run_thor_edge_low_load_frontier_nohup.sh full report
```

full 按 trace duration 估算约需 1.3–2 小时，实际时间取决于请求完成和 cooldown。脚本支持 Stage 1B 的 frozen trace 校验；如果已存在同名目录但协议内容变化，应使用新的 run directory，而不是覆盖旧实验。

## Full 实测结果

修复配置字段后，v2 输出目录已完成 quick 8/8、full 48/48 个 trial；所有请求均精确完成，报告已生成，硬件已恢复。full 每个 offered-rate/策略聚合了 12 个请求，stream event coverage 最低为 0.992，未出现 runner error。

在 `edge_relaxed`（TTFT ≤ 2000 ms、TPOT ≤ 100 ms）下，4–10 tok/s 的 SLO attainment 为 75.0%–91.7%，没有达到 95% 的正式可行门槛。主要原因是少量 TTFT 长尾：例如 4 tok/s 下 TPOT p95 约 26–41 ms，但 TTFT p95 约 12–20 s；因此当前结果适合判断趋势，不适合作为最终的 95% SLO 结论。

相对 native dynamic P1，平均趋势如下：

- 4 tok/s：queue-power minimum 的功率约低 1.2%，能耗/token 约低 3.7%；低 EMC 的功率约低 1.7%，能耗/token 约低 3.6%。
- 6 tok/s：queue-power minimum 的功率约低 2.4%，能耗/token 约低 6.0%；c3 的能耗/token 约低 5.6%。
- 8 tok/s：几种静态点的能耗/token 约低 5.1%–6.3%，但平均功率与 native 基本持平，queue/c3 略高约 0.6%。
- 10 tok/s：能耗/token 仍低约 5.0%–6.4%，但功率不再稳定下降，queue-power minimum 约高 1.8%，c3 约高 3.2%。

这表明低并发下存在真实但中等幅度的能效收益，收益更稳定地体现在能耗/token，而不是平均功率；同时，频率点选择对 TTFT 长尾有明显影响。下一步应增加 workload block，使每个负载点至少包含 40–60 个请求，并只确认 native、queue-power minimum、低 EMC 和 c3 四个点，从而判断当前长尾是偶发测量样本，还是 Thor 上的稳定调度现象。
