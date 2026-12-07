# Thor edge low-load confirmation

`thor_edge_low_load_frontier_v2` 的 full 结果显示能耗/token 有约 3%–6% 的下降趋势，但每个负载点只有 12 个请求，少量 TTFT 长尾就会把 attainment 从 100% 拉到 91.7%。本实验保持相同 workload、硬件点和 P1 配置，只增加 frozen workload block，用于确认该趋势和长尾是否稳定。

## 设计

- 请求组成与上一轮一致：每个 block 包含两个 128/128、一个 512/128、一个 128/512 请求，总 output token 为 896。
- quick 使用 1 个 block，只验证 runtime 和 telemetry 链路。
- full 使用 5 个 block，每个 offered-rate 每次重复 20 个请求；2 次重复后每个负载点有 40 个请求。
- offered rate 为 4、6、8、10 tok/s；策略为 native dynamic、queue-power minimum、低 EMC 和 c3 高性能点。
- 各策略在每个负载点复用相同 frozen trace，仍报告 strict、interactive、edge-relaxed 三档 SLO。

该实验不改变 95% attainment 的正式门槛，也不把更宽松的阈值用于制造“可行点”。如果长尾在 40 个请求上仍然存在，应视为 Thor/运行时的稳定现象；如果消失，则上一轮主要是小样本敏感性。

## 运行

准备 quick：

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_edge_low_load_confirmation_nohup.sh quick prepare
```

运行 quick：

```bash
sudo -E bash scripts/active/run_thor_edge_low_load_confirmation_nohup.sh quick run
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_edge_low_load_confirmation_quick_run_*.log
```

quick 正常后准备并运行 full：

```bash
bash scripts/active/run_thor_edge_low_load_confirmation_nohup.sh full prepare
sudo -E bash scripts/active/run_thor_edge_low_load_confirmation_nohup.sh full run
```

查看结果：

```bash
less data/protocol_v2/thor_edge_low_load_confirmation_v1/full/RESULTS.md
```

full 仅按 trace duration 估算约 6–7 小时，实际还会增加模型启动、drain 和 cooldown；这是因为它保留了上一轮的长请求组成，同时把每个负载点扩展到 40 个请求。脚本使用新的 run directory，不会覆盖上一轮 frontier 数据。

## Full 实测结果

确认实验已完成 48/48 个 trial，4 个负载点每个策略均聚合 40 个请求；所有请求精确完成，stream event coverage 最低为 0.992，硬件已恢复。

`edge_relaxed` SLO（TTFT ≤ 2000 ms、TPOT ≤ 100 ms）结果如下：

| Offered rate | Native dynamic | Queue-power minimum | Low EMC | c3 |
|---:|---:|---:|---:|---:|
| 4 tok/s | 82.5% | **95.0%** | **95.0%** | **95.0%** |
| 6 tok/s | 65.0% | 85.0% | 80.0% | 85.0% |
| 8 tok/s | 60.0% | 72.5% | 67.5% | 80.0% |
| 10 tok/s | 47.5% | 67.5% | 60.0% | 70.0% |

因此长尾不是上一轮 12 请求样本造成的偶然现象：在 40 请求确认集上，4 tok/s 是当前 workload/硬件组合下接近 95% edge-relaxed SLO 的可行区间，6 tok/s 已进入明显退化区。相对 native dynamic，queue-power minimum 的平均功率下降约 1.3%–2.2%，能耗/token 下降约 2.9%–5.8%；c3 的能耗/token 下降约 2.2%–6.0%。收益存在，但属于中等幅度，不能描述为全面性能超越。

最关键的观察是 TTFT 长尾随负载上升快速放大，而 TPOT p95 基本保持在 26–41 ms。也就是说，当前瓶颈更像是请求到达、排队或 prefill 调度造成的 TTFT tail，而不是 decode 阶段本身。下一步应从“继续扫更多频点”转向 TTFT tail attribution：固定 4/6 tok/s 两个边界点，分别测量 prompt 长度、到达间隔、prefill/decode 阶段和 CPU/EMC/GPU 频率对 tail 的贡献。
