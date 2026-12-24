# Thor 20B SLO 容量前沿与联合策略确认

更新时间：2026-12-24

## 实验定位

本实验确认 Thor 上 Qwen2.5-20B Q4_K_M 随机权重模型在低负载到容量压力区间的联合策略表现。它沿用 EnergyInfra 的 frozen arrival trace、固定 prompt/output 工作量、VIN 功率采集、重复 serving、固定工作完整性检查和硬件恢复流程。

正式 confirm 包含 3 个 offered output rate、8 个策略和 3 次重复，共 72 个 trial。每个 trial 含 10 个请求，所有 720 个请求都精确完成目标输出长度。模型加载发生在计量窗口之前，能源指标覆盖固定到达窗口和单独的 drain 区间。

原始入口如下。

- [confirm CAPACITY.md](../../data/protocol_v2/thor_slo_capacity_frontier_saturation_v3/confirm/CAPACITY.md)
- [confirm RESULTS.md](../../data/protocol_v2/thor_slo_capacity_frontier_saturation_v3/confirm/serving/RESULTS.md)
- [confirm summary.json](../../data/protocol_v2/thor_slo_capacity_frontier_saturation_v3/confirm/serving/summary.json)
- [实验配置](../../configs/experiments/thor_slo_capacity_frontier_saturation_v3.json)

## 协议与完整性

| 项目 | 设置 |
|---|---|
| 平台 | Jetson AGX Thor |
| 模型 | Qwen2.5-20B dense，Q4_K_M，随机权重 |
| 运行时 | 固定哈希的隔离 llama.cpp 构建 |
| offered rate | 3、10、11 output token/s |
| 策略数 | 8 |
| 重复数 | 每个 rate/strategy 3 次 |
| trial 数 | 72 |
| 请求数 | 720 |
| SLO | 500/30、1000/50、2000/100 ms |
| 需求侧门槛 | 95% 请求达标 |
| 正式 telemetry 文件 | 72 |
| 正式 telemetry 最大间隔 | 0.265 s |
| fixed-work gate | 72/72 通过 |
| 硬件恢复 | 通过 |
| 最高温度 | 80.5°C，保护线 85°C |

确认阶段早期曾受到共享主机上的 Nsight Compute 进程干扰。对应的两个 telemetry 文件未被任何结果引用，也没有进入汇总。剩余任务在 profiler 结束后完成。运行脚本现在会在硬件控制前拒绝活动中的 GPU profiler。

## 容量前沿

| SLO | 3 token/s | 10 token/s | 11 token/s | 确认容量 |
|---|---|---|---|---:|
| 500/30 ms | 无 | 无 | 无 | 无 |
| 1000/50 ms | 无 | 无 | 无 | 无 |
| 2000/100 ms | `c3 + P2` 可行 | 无 | 无 | 3 token/s |

严格交互 SLO 在本次和前序 4/6/8/10/11/12 token/s 测点均没有硬可行策略。当前 20B 模型在 Thor 上的 TTFT 已经处于秒级，`2000/100 ms` 更适合作为本边端容量实验的放宽 SLO。它仍然要求 95% 请求达标，因此没有把低达标率策略标成部署点。

## 3 token/s 的硬可行点

唯一满足 `2000/100 ms` 且达到 95% 需求侧 SLO 的策略是 `joint_static_c3_g1575_e4266_f972000_p2`。

| 策略 | 平均功率 | J/token | TTFT p95 | TPOT p95 | 需求侧达标率 |
|---|---:|---:|---:|---:|---:|
| Native dynamic | 37.37 W | 12.4595 | 2822.9 ms | 78.87 ms | 86.7% |
| EnergyInfra DVFS | 36.10 W | 12.0344 | 2055.8 ms | 66.92 ms | 86.7% |
| Joint c1 P4 | 36.45 W | 12.1505 | 2013.4 ms | 65.70 ms | 93.3% |
| **Joint c3 P2** | **36.36 W** | **12.1195** | **1910.7 ms** | **62.75 ms** | **100%** |

相对 native dynamic，硬可行点的平均功率下降约 2.71%，每 token 能耗下降约 2.73%，TTFT p95 下降约 32.32%，TPOT p95 下降约 20.44%。这是一项受 workload 和 SLO 限定的小幅能效收益，同时伴随明显的延迟改善。

## 10 和 11 token/s 的软 Pareto

10 token/s 没有达到硬 SLO 的策略。`joint_static_c1 ... P2` 的平均功率和每 token 能耗相对 native dynamic 分别下降约 8.43% 和 10.00%，但 TTFT p95 仍为 4484 ms，需求侧达标率为 86.7%。

11 token/s 的 `joint_static_c1 ... P2` 相对 native dynamic 的平均功率和每 token 能耗分别下降约 9.05% 和 12.78%，但 TTFT p95 为 5018 ms，需求侧达标率为 80.0%。`joint_static_c3 ... P2` 的平均功率和每 token 能耗分别下降约 8.60% 和 12.40%，需求侧达标率为 90.0%，仍未达到 95% 门槛。

这些点说明容量压力区间存在功率和每 token 能耗的软 Pareto 改善。排队延迟和请求级 SLO 同时恶化，因而不能写成满足 SLO 的部署收益。

## 三个负载的联合比较

以下数值来自 confirm 汇总。功率和 J/token 的变化均相对同一 offered rate 下的 native dynamic。

| Rate | 代表策略 | 功率变化 | J/token 变化 | TTFT p95 | TPOT p95 | 2000/100 达标率 | 结论 |
|---:|---|---:|---:|---:|---:|---:|---|
| 3 | Joint c3 P2 | -2.71% | -2.73% | 1910.7 ms | 62.75 ms | 100% | 硬可行 Pareto |
| 10 | Joint c1 P2 | -8.43% | -10.00% | 4484.3 ms | 72.26 ms | 86.7% | 软 Pareto |
| 11 | Joint c1 P2 | -9.05% | -12.78% | 5018.5 ms | 72.39 ms | 80.0% | 软 Pareto |

随着 offered rate 增加，运行时和硬件策略仍能降低功率和每 token 能耗，但排队成为主要瓶颈。低功率点不等同于容量提升，也不能替代 demand-level SLO。

## 研究结论

1. Thor 20B 的低负载可行容量在当前协议下约为 3 output token/s，适用于 `2000/100 ms` 放宽边端 SLO。
2. `joint_static_c3 + P2` 是当前确认协议下唯一达到硬 SLO 的联合策略，收益约为 2.7% 功率和 2.7% J/token。
3. 10 和 11 token/s 的能效改善是真实测得的软 Pareto 现象，但伴随 80%--86.7% 的请求级达标率，不能作为部署点。
4. 低负载时调频与并行组织可以同时改善延迟和能耗。接近容量边界后，排队延迟主导 TTFT，单独调频的边际收益受到容量约束。
5. 该结果支持按 offered rate、workload composition 和 SLO 搜索 Pareto 前沿。它不支持一个适用于所有 Thor 负载的固定频率结论。

## 后续方向

当前 v3 的 confirm 已经完成。`strict_confirm` 暂不重复执行，因为严格和标准交互 SLO 在已有多个 rate 测点上均没有硬可行策略。下一步应优先转向真实权重/runtime sanity check、真实 workload composition 和模型/精度交叉验证，并保持同一套 fixed-work、telemetry 和需求侧 SLO 门槛。
