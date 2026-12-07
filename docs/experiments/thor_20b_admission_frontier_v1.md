# Thor 20B admission frontier

`thor_20b_admission_control_v1` 在约 21.33 output token/s 的单点过载 trace 上已经说明：请求准入可以降低功率，但必须把 rejected demand、accepted-request SLO 和 demand-level SLO 分开报告。下一步用相同的短/长请求混合，只改变 offered rate，测量系统从低负载到饱和点的完整 frontier。

## 实验问题

- 负载从 4、8、12、16 扫描到 21.33 output token/s 时，哪一个策略开始违反 SLO？
- 降低 GPU/EMC 频率带来的功率和能耗收益，是否只在低并发或低 offered rate 下存在？
- token-budget admission 是否能在保持至少 50% acceptance 的同时，提高 demand-level goodput？
- short-request admission 的收益是否只是拒绝长请求造成的表观收益？

## 固定 workload

每个 trace 都包含 6 个请求：2 个 512/512 长请求和 4 个 64/64 短请求。请求总 output token 数固定为 1280，因此 trace duration 分别设为 320、160、106.67、80 和 60 秒，对应 4、8、12、16 和 21.33 output token/s。除了调度间隔和 seed 外，各负载点的请求组成保持一致。

## 对比策略

| 策略 | 硬件 | 准入规则 | 作用 |
|---|---|---|---|
| Native dynamic, admit all | 原生动态 | 全部接收 | 性能/功率 baseline |
| Balanced cap, admit all | 平衡 cap | 全部接收 | 频率调节 baseline |
| Balanced cap, 576-token budget | 平衡 cap | 限制在途 output token | 控制长请求叠加 |
| Balanced cap, short-request admission | 平衡 cap | 只接收 64-token 请求 | 显式的优先级/降级上界 |

## 评价指标

- `acceptance_rate = accepted / offered`；
- `attainment_accepted`：已接收请求中满足 TTFT、TPOT、完整输出约束的比例；
- `attainment_demand`：满足约束的请求数除以全部需求数，rejected 请求保留在分母；
- `goodput_tps`：满足约束的 output token / trace duration；
- fixed-horizon 平均/峰值功率，以及完成请求的能耗/token；
- 每个 offered-rate 点上的可行性与 Pareto 标记。

默认使用 `interactive_1p5s`（TTFT ≤ 1500 ms、TPOT ≤ 75 ms）和 `relaxed_2s`（TTFT ≤ 2000 ms、TPOT ≤ 100 ms）两个 SLO 档位，要求 95% SLO attainment、至少 50% acceptance，且 accepted 请求完整完成。结果会同时报告 accepted-request 和 demand-level 两种视角。

## 运行

先运行单次 quick，确认 runtime、模型、硬件和 telemetry 正常：

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_admission_frontier_nohup.sh quick run
```

查看日志：

```bash
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_20b_admission_frontier_quick_run_*.log
```

quick 通过后运行 full：

```bash
sudo -E bash scripts/active/run_thor_20b_admission_frontier_nohup.sh full run
```

full 包含 5 个 offered-rate 点、4 个策略和 3 次重复。仅按 trace duration 计算约为 145 分钟（单次重复约 48 分钟），实际还要加上模型启动、drain 和 cooldown，因此建议保持 SSH 会话之外的 nohup 日志运行。脚本支持断点续跑；若中断，重新执行同一条命令会跳过已经写入 `rows.jsonl` 的 trial。

报告生成后查看：

```bash
less data/protocol_v2/thor_20b_admission_frontier_v1/full/RESULTS.md
```

也可以在不重新测量的情况下重建报告：

```bash
bash scripts/active/run_thor_20b_admission_frontier_nohup.sh full report
```

## Full 实测结果

本次 full 已完成 60/60 个 trial（5 个 offered-rate × 4 个策略 × 3 次重复）。所有 accepted 请求均精确完成，telemetry gap count 为 0，最大观测 gap 约 0.259 s，最终硬件已恢复。

以下结果使用 `relaxed_2s`（TTFT ≤ 2000 ms、TPOT ≤ 100 ms），功率和能耗均为 3 次重复的均值：

| 策略 | 4 tok/s | 8 tok/s | 12 tok/s | 16 tok/s | 21.33 tok/s |
|---|---|---|---|---|---|
| Native admit-all | SLO 100%，41.80 W | SLO 83.3%，57.69 W | 50.0%，74.69 W | 50.0%，82.82 W | 50.0%，83.70 W |
| Balanced admit-all | SLO 100%，41.62 W | 72.2%，55.37 W | 61.1%，67.73 W | 94.4%，71.23 W | 38.9%，71.37 W |
| Balanced 576-token budget | SLO 100%，41.22 W | 77.8%，55.70 W | 55.6%，67.77 W | 93.3%，60.87 W | 73.3%，66.17 W |
| Balanced short-only | SLO 100%，26.88 W | 100%，30.43 W | 100%，33.97 W | 100%，37.85 W | 100%，42.74 W |

这里的 SLO 列是 accepted-request attainment；`short-only` 在所有负载点都拒绝 2 个长请求，因此 acceptance 固定为 66.7%，demand-level SLO 也只有 66.7%，不能解释为完整 workload 的 SLO 达标。它的平均功率比 native 低约 35.7%–54.5%，但完成请求能耗/token 高约 103%–222%，属于通过拒绝长请求换取低功率的降级上界。

更有代表性的资源结论是：`balanced_all` 在 8–21.33 tok/s 的平均功率相对 native 低约 4.0%–14.7%，能耗/token 在 8–16 tok/s 低约 4.0%–11.4%；但 16 tok/s 时 demand-level SLO 已为 94.4%，略低于 95% 门槛，21.33 tok/s 时降至 38.9%。`balanced_token_budget_576` 在 16 tok/s 将功率进一步降至 60.87 W，但 demand-level SLO 只有 77.8%，能耗/token 反而比 native 高约 13.0%。

因此当前 Thor 20B 的结论不是“降频在所有负载下都能提升能效”，而是存在清晰的负载边界：低负载时可以用较低频率获得小幅功率/能耗收益；接近容量边界时，准入控制可以改善局部 accepted-request 指标，但会以 demand-level SLO、长请求服务和能耗/token 为代价。下一步应围绕真实低并发 edge workload 做更细的负载阶梯和 Pareto 选择，而不是继续把单一高压点作为唯一结论。

## 解释边界

模型使用随机权重，输出长度固定，实验用于系统控制、准入和资源权衡，不支持模型质量结论。frontier 的目标不是寻找一个脱离 workload 的“唯一最优点”，而是给出不同 offered rate、SLO 和用户对 acceptance/功率/能耗敏感度下的可选 Pareto 设计点。
