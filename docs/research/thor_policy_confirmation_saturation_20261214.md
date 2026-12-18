# Thor 20B 饱和负载策略确认

更新时间：2026-12-14

## 实验定位

本实验用于确认 Thor 20B Q4_K_M 随机权重模型在高 offered load 下的策略边界。它沿用 EnergyInfra 的固定 trace、固定工作量、重复 serving、硬件恢复和 SLO 统计流程，重点观察调频、并行度、批处理和联合策略在容量受限区域的权衡。

实验配置见 [`thor_policy_confirmation_saturation_v1.json`](../../configs/experiments/thor_policy_confirmation_saturation_v1.json)。原始结果位于：

- [`summary.json`](../../data/protocol_v2/thor_policy_confirmation_saturation_v1/quick/summary.json)
- [`RESULTS.md`](../../data/protocol_v2/thor_policy_confirmation_saturation_v1/quick/RESULTS.md)
- [`sensitivity.json`](../../data/protocol_v2/thor_policy_confirmation_saturation_v1/sensitivity_v3/sensitivity.json)

## 实验协议

| 项目 | 设置 |
|---|---|
| 模型 | Qwen2.5-20B dense，Q4_K_M，随机权重 |
| 平台 | Jetson AGX Thor |
| trace | 3 个冻结 trace，目标 32 output tokens/s |
| 请求 | 每条 trace 10 个请求，共 2432 个输出 token |
| 工作量 | 128/128、512/128、128/512、1024/512 混合请求 |
| 策略 | 13 种，包括 native、DVFS、并行、连续批处理和联合策略 |
| 重复 | 每种策略 3 次，共 36 个完整任务 |
| SLO | 500/30、1000/50、2000/100 ms，要求 95% 请求达标 |

所有策略均完成固定工作量，固定 trace 和 telemetry 完整性检查通过，硬件恢复成功。结果具有良好的测量完整性，但这组负载已经处于明显的容量压力区间。

## 主要结果

`fixed_horizon_avg_power_w` 是固定 76 秒窗口内的平均功率。`energy_per_completed_token_j` 是完成输出 token 的 drain 能耗。两者需要结合 TTFT、TPOT 和 SLO 一起解释。

| 策略 | 平均功率 W | J/token | TTFT p95 ms | TPOT p95 ms | 2000/100 达标率 | 固定窗口能耗变化 |
|---|---:|---:|---:|---:|---:|---:|
| native dynamic | 75.72 | 6.72 | 119798 | 75.3 | 6.7% | 基准 |
| max clock | 86.25 | 6.10 | 83031 | 60.4 | 10.0% | +13.9% |
| EnergyInfra DVFS | 80.66 | 6.01 | 90253 | 63.2 | 10.0% | +6.5% |
| memory aware | **64.37** | 6.67 | 150634 | 89.9 | 6.7% | **-15.0%** |
| runtime parallel2 | 75.86 | 4.27 | 42389 | 97.1 | 20.0% | +0.2% |
| continuous batching balanced | 73.06 | 3.83 | 18467 | 154.9 | 6.7% | -3.5% |
| joint latency | 82.11 | 3.69 | 27982 | 79.9 | **23.3%** | +8.4% |
| joint balanced | 78.83 | **3.57** | 10363 | 130.7 | 20.0% | +4.1% |
| joint throughput | 76.08 | 3.73 | **2534** | 199.6 | 20.0% | +0.5% |

完整 13 策略表见原始 `RESULTS.md`。

## 结论

### 当前没有满足硬 SLO 的可部署点

500/30 和 1000/50 两组 SLO 的所有策略达标率均为 0%。在 2000/100 的放宽口径下，最高达标率为 23.3%，仍远低于 95% 要求。因此本实验没有形成满足硬 SLO 的 Pareto 点。

这说明 32 output tokens/s 对当前 20B 模型和运行时已经构成过载边界。请求虽然最终完成，但排队时间主导了 TTFT，完成固定工作量不能等同于服务质量达标。

### 调频主要影响功率，运行时策略主要影响排队和单位 token 能耗

`memory_aware` 将固定窗口平均功率降低约 15%，但服务时间变长，J/token 只下降约 0.7%。它适合热约束或瞬时功率约束场景，不能单独作为续航优化结论。

`joint_balanced` 的 J/token 相对 native 降低约 46.9%，但固定窗口能耗增加约 4.1%，并且 TPOT p95 超过 100 ms。该结果主要体现了更短 drain 时间带来的单位 token 能耗下降，不能称为满足 SLO 的全面改进。

`joint_throughput` 将 TTFT p95 降到约 2.53 秒，是本组最接近放宽 TTFT 约束的策略，但 TPOT p95 约 199.6 ms，仍不满足 2000/100。

`joint_latency` 在放宽 SLO 下达标率最高，为 23.3%，同时功率和固定窗口能耗高于 native。它代表延迟偏好的软 Pareto 分支。

### 饱和区间应使用软 Pareto 表达策略权衡

在没有硬可行点时，功率优先、能效优先和延迟优先会选择不同候选。软 Pareto 可以用于研究策略方向，但所有候选仍需明确标注 SLO 违反程度。低功率且拒绝请求或严重延迟的点不能作为部署收益。

## 对整体研究的影响

本实验把 Thor 的结论进一步收窄并增强了可解释性：

1. 低并发、长 prompt 和长 decode 场景可以产生小幅能效收益以及更稳定的削峰收益。
2. 高负载下，容量、排队、并行度和 batch 组织的影响超过单独调频。
3. 功率最优、每 token 能耗最优和延迟最优不在同一个硬件点上。
4. SLO 应作为多目标的一部分参与 Pareto 选择，不能只在实验结束后做简单过滤。
5. Thor 的真实容量边界需要通过 offered-rate 扫描测量，不能从单个 32 tps 压力点外推。

## 下一步实验

对应的容量扫描配置已准备为 [`thor_slo_capacity_frontier_saturation_v2.json`](../../configs/experiments/thor_slo_capacity_frontier_saturation_v2.json)，它复用原有 capacity-frontier 流程和最新饱和 workload。v1 pilot 曾因派生配置遗漏 `trace_generation` 而使用了随机 60 秒 trace，已保留作故障记录并从当前容量结论中排除。执行顺序如下：

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_slo_capacity_frontier_saturation_v2_nohup.sh prepare pilot
sudo -E bash scripts/active/run_thor_slo_capacity_frontier_saturation_v2_nohup.sh run pilot
bash scripts/active/run_thor_slo_capacity_frontier_saturation_v2_nohup.sh report pilot
```

pilot 结束后，根据 `CAPACITY.md` 再执行 `refine` 和 `confirm`。准备阶段已经在本地验证，生成 6 个速率 trace 和 14 个候选策略。

下一轮保持模型、运行时、请求结构和统计口径不变，仅扫描 offered rate：

```text
4、8、12、16、20、24、28、32 output tokens/s
```

每个速率保留 3 次重复，并同时报告：

- 需求侧 SLO 达标率
- accepted/rejected request 数量
- goodput
- TTFT 和 TPOT p95
- 平均功率和峰值功率
- 固定窗口能耗
- 每完成 token 能耗

建议优先使用 1000/50 和 2000/100 两组 SLO，先确定可行容量边界，再在边界附近细化 p2、batch、ubatch、并行度和 phase-aware 策略。32 tps 继续作为饱和压力点保留，用于分析 overload 行为，不作为部署候选。

10 tps 的三次重复 confirm 已完成。`joint_static_c3` P2 的 `2000/100 ms` 需求侧达标率为 90%，其余候选也没有达到 95%，因此 10 tps 仍不能作为 hard-SLO 部署点。为定位低负载起点，v3 扩展扫描 4、6、8、10、12 tps，配置见 [`thor_slo_capacity_frontier_saturation_v3.json`](../../configs/experiments/thor_slo_capacity_frontier_saturation_v3.json)。

## 证据边界

本实验使用随机权重模型，结论针对系统资源和运行时机制。它不能推出模型质量、专家路由、真实业务准确率或真实电池续航。当前 sensitivity analyzer 的默认配置曾与本实验的 13 策略配置不一致，已通过显式加载确认配置生成 `sensitivity_v3/sensitivity.json`。后续应将配置路径作为分析器的正式参数，避免不同实验之间误用默认策略集合。
