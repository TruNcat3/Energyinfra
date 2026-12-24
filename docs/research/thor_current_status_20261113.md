# Thor 当前研究状态与多目标结果总览

更新时间：2026-12-24

本文是 Thor 平台截至 2026-12-24 的当前状态入口。较早的
[`thor_current_status_20261015.md`](thor_current_status_20261015.md) 保留为历史快照；本文只引用已经完成 full protocol、恢复硬件并生成结果摘要的实验。

## 一句话结论

Thor 上已经观察到一个可重复、但场景受限的多目标收益：对长 prompt、长 decode 的低并发 mixed 边端请求，采用“高资源 prefill → GPU 1116 MHz / EMC 3200 MHz decode”的 phase-aware 策略，在两个独立随机权重 seed 的交错复验中都降低了固定工作量能量和峰值功率。两 seed 的点估计范围约为 `-1.76%-- -2.50%` 能量、`-15.0%-- -16.5%` 峰值功率，并在探索性 `TTFT <= 3.5 s, TPOT <= 100 ms` 下通过 40/80 秒 trace。该结论仍限于同一 20B dense Qwen2.5 架构、Q4_K_M、随机权重和串行低并发 serving。

这不是一个对所有负载都成立的固定最优点。短 decode、严格 `TTFT <= 2 s`、高突发并发和不同模型规模下，收益可能消失、转移到另一个 Pareto 点，或者直接没有可行解。新增的 20B 并发 singleton-phase admission 实验还表明：在全局频率控制硬件上，显式 admission 可以安全实现单例 prefill/decode 分相，但高负载下的低功率可能来自拒绝请求，必须同时看需求侧 SLO 和每完成 token 能量。当前最可靠的研究结论是“按 workload、模型、容量和 SLO 搜索 Pareto 前沿”，而不是“Thor 应固定在某个频率”。

2026-12-14 完成的 20B 饱和策略确认进一步测量了 32 output tokens/s 下的容量边界。13 种策略、3 次重复均完成固定工作量，测量完整性和硬件恢复通过，但在 `500/30`、`1000/50` 和 `2000/100 ms` 三组 SLO 下都没有达到 95% 需求侧门槛。放宽 SLO 下最高达标率为 23.3%。`memory_aware` 将固定窗口平均功率降低约 15%，而 `joint_balanced` 将 J/token 降低约 46.9%，两者分别牺牲服务时长或延迟，说明该压力点更适合做容量和软 Pareto 诊断。完整结果见 [`thor_policy_confirmation_saturation_20261214.md`](thor_policy_confirmation_saturation_20261214.md)。

2026-12-24 完成的 v3 offered-rate capacity frontier confirm 覆盖 3、10、11 output token/s，8 个策略和 3 次重复，共 72 个 full trial。所有请求均精确完成固定输出长度，正式 telemetry 最大间隔为 0.265 秒，硬件恢复成功。`2000/100 ms` 下只有 3 token/s 的 `joint_static_c3` P2 达到 95% 需求侧 SLO，相对 native dynamic 约降低 2.71% 平均功率和 2.73% J/token。10 和 11 token/s 的联合策略约降低 8.4%--9.1% 功率和 10.0%--12.8% J/token，但达标率只有 80.0%--86.7%，属于软 Pareto。严格 `500/30` 和 `1000/50` SLO 在所有确认 rate 下均无可行点。完整结果见 [`thor_slo_capacity_frontier_saturation_v3_findings_20261224.md`](thor_slo_capacity_frontier_saturation_v3_findings_20261224.md)。

2026-12-24 新增容量 trace 对齐实验，用于解释旧的 6 请求容量实验与 v3 coupled trace 的 rate 差异。该实验固定同一模型、runtime、硬件策略和 SLO，对比旧 trace、同总 output token 的 10 请求长短 trace，以及同到达时序的 10 请求异构 trace。它是解释性实验，不能替代容量 confirm。完整方案见 [`thor_capacity_trace_reconciliation_v2.md`](thor_capacity_trace_reconciliation_v2.md)。

## 研究范围和可比性

| 项目 | 当前口径 |
|---|---|
| 平台 | Jetson AGX Thor；CPU/GPU/EMC 控制通过配置文件加载 |
| 主模型 | Qwen2.5-20B dense、Q4_K_M、随机权重；用于系统机制测量，不作质量结论 |
| 外部模型 | 仓库已有 Qwen2.5-14B dense、Q4_K_M、随机权重；用于跨模型规模验证 |
| 精度对比 | 同源 Qwen2.5-7B 随机权重 Q4_K_M/Q5_K_M/Q8_0；各 40 个 interleaved full trial |
| 运行时 | Thor 隔离构建的 llama.cpp；runtime manifest 固定版本和二进制哈希 |
| 功率 | `tegrastats` VIN 输入功率；同时保存平均功率、峰值功率和固定工作量能量 |
| 工作量 | frozen serial trace；包含 `1024/256` 长 prompt/长 decode 和 `512/1024` 交替 mixed trace |
| 统计 | 20B 主 seed 和第二 seed 各完成 8 repeats、64 个 full trial；14B interleaved external 也完成 8 repeats、64 个 full trial；不同模型和 seed 分开分析，不能合并成同分布重复 |
| 硬件边界 | Thor 的频率控制是全局的；并发实验采用全局安全的 singleton phase + admission，不宣称支持并发请求的独立 phase 控制 |

随机权重固定了模型形状、计算量和 tokenizer/runtime 路径，便于隔离硬件因素；它不能说明准确率、生成质量、专家路由质量或真实应用续航。所有结果应结合配置、trace hash、模型 hash 和 runtime manifest 解释。

## 20B confirmation：当前主证据

主来源：[`thor_20b_phase_switch_confirmation_v2/full/RESULTS.md`](../../data/protocol_v2/thor_20b_phase_switch_confirmation_v2/full/RESULTS.md)。该协议包含 4 个策略、2 类 trace、每点 8 次重复，共 64 个试验点，所有请求完整完成，硬件已恢复。此前的 4-repeat v1 结果保留在 [`thor_20b_phase_switch_confirmation_v1/full/RESULTS.md`](../../data/protocol_v2/thor_20b_phase_switch_confirmation_v1/full/RESULTS.md)，仅作为先前探索记录。

相对同一 trace 的 `Native dynamic throughout`：

| Trace | 策略 | 能量变化 | 峰值功率变化 | TTFT p95 | TPOT p95 | `3.5s/100ms` | `3.5s/110ms` |
|---|---|---:|---:|---:|---:|---|---|
| mixed `512/256 + 1024/256` | high prefill → GPU1116/EMC3200 | **-0.86%** | **-16.86%** | 3195.7 ms | 96.3 ms | pass | pass |
| target `1024/256` | high prefill → GPU1116/EMC3200 | +0.01% | **-13.26%** | 3148.9 ms | 97.1 ms | pass | pass |
| mixed `512/256 + 1024/256` | high prefill → GPU1116/EMC2750 | -0.88% | **-21.75%** | 2854.7 ms | 104.6 ms | fail | pass |
| target `1024/256` | high prefill → GPU1116/EMC2750 | +0.86% | **-19.84%** | 3157.9 ms | 104.6 ms | fail | pass |
| mixed `512/256 + 1024/256` | static GPU1116/EMC3200 | -1.25% | **-16.99%** | 3680.7 ms | 96.7 ms | fail | fail |
| target `1024/256` | static GPU1116/EMC3200 | -0.11% | -13.96% | 4007.7 ms | 96.7 ms | fail | fail |

这里最重要的对照关系有两个：

1. `EMC=2750` 确实更有利于压低峰值功率，但 TPOT 越过 100 ms，且目标长 prompt 下总能量上升；因此“功率更低”不能直接写成“能效更好”。
2. 高 prefill 保留了长 prompt 的 TTFT，而 decode 使用 `GPU1116/EMC3200`；mixed trace 中 8 次重复的配对能量变化约为 `[-0.94%, -0.60%, -1.43%, -0.99%, -0.76%, -0.53%, -1.56%, -0.09%]`，95% 配对 t 区间约为 `[-1.26%, -0.46%]`。这支持 mixed workload 下的小幅能量收益，但不支持把收益推广到单一 `1024/256` trace。

目标 `1024/256` trace 的同一点配对能量 95% 区间约为 `[-1.28%, +1.33%]`，因此其能量效果应报告为“基本持平/未确认收益”，而不是负能耗结论。

在严格 `TTFT <= 2 s` 的 `relaxed_2s` 口径下，本组长上下文 trace 没有可行点。这不是优化器漏搜，而是 20B 模型和当前长 prompt 在 Thor 上的绝对 TTFT 已经处于秒级；因此 `3.5s/100ms` 是本实验的探索性长上下文边端 SLO，不应冒充通用交互式 SLO。

## 14B 外部验证：削峰可迁移，能效依赖 workload

来源：[`thor_14b_phase_switch_interleaved_v1/full/RESULTS.md`](../../data/protocol_v2/thor_14b_phase_switch_interleaved_v1/full/RESULTS.md)。该实验沿用 20B 两个 seed 的硬件点、trace 结构、SLO 和交错顺序，使用 8 次重复、64 个 full trial。旧的 2-repeat strategy-blocked 结果保留在 `thor_14b_phase_switch_external_v1`，不再作为主要统计证据。

| Trace | 策略 | 能量变化 | 峰值功率变化 | TTFT p95 | TPOT p95 | `3.5s/100ms` |
|---|---|---:|---:|---:|---:|---|
| think40 | high prefill → GPU1116/EMC3200 | **+0.49%** `有统计支持` | **-15.13%** | 2468.9 ms | 79.2 ms | pass |
| think80 | high prefill → GPU1116/EMC3200 | **-0.76%** `CI 跨零` | **-15.08%** | 2567.1 ms | 79.1 ms | pass |
| think40 | high prefill → GPU1116/EMC2750 | +0.03% `CI 跨零` | **-20.77%** | 2468.7 ms | 84.9 ms | pass |
| think80 | high prefill → GPU1116/EMC2750 | -0.60% `CI 接近跨零` | **-20.27%** | 2628.3 ms | 85.1 ms | pass |

14B 的证据把跨模型结论收窄为两层：第一，GPU1116/EMC3200 和低 EMC 点在两个 think-time 下都稳定削峰，约为 15% 和 20%--21%；第二，能量排序随 think-time 和策略变化，phase-aware 点在 think40 略高于 native，在 think80 略低但置信区间跨零。因此应把“削峰/热约束结构可迁移”作为结论，把“能效收益”保留为 workload/model 条件下的 Pareto 分支。

## 7B 跨精度验证：量化主导绝对收益，调频提供二阶段小幅收益

来源：[`CROSS_PRECISION_SUMMARY.md`](../../reports/thor_precision_phase_interleaved_v1/CROSS_PRECISION_SUMMARY.md)。Q4_K_M、Q5_K_M 和 Q8_0 使用同一随机权重 F16 source、runtime、硬件点、trace 和交错顺序；每种精度完成 40 个 full trial，共 120 个，全部通过 fixed-work gate 并恢复硬件。

| 精度 | Native think40/80 能量 | Phase GPU1116/EMC3200 think40 | think80 | Phase 峰值变化 |
|---|---:|---:|---:|---:|
| Q4_K_M | 5683 / 9498 J | -0.56% `CI 跨零` | **-1.54%** | -15.5% / -15.2% |
| Q5_K_M | 5971 / 9744 J | **-1.17%** | **-1.20%** | -15.5% / -14.8% |
| Q8_0 | 6198 / 9945 J | -1.21% `接近跨零` | **-1.76%** | -8.0% / -8.5% |

Q4 native 相对 Q8 的固定窗口能量低约 8.3%（think40）和 4.5%（think80），显著大于同一精度内部约 1%--2% 的硬件控制收益。三种精度均有满足 100 ms TPOT 的低功率 Pareto 点，但能量最优策略会随精度和 think-time 改变：短 trace 更偏向静态 GPU1116/EMC3200，长 trace 才更容易摊薄 phase 切换成本。由此可成立的结论是“量化与 DVFS 可以组合”，而不是“低精度必然扩大相对调频空间”。

## Think-time 泛化结果：削峰比节能更稳健

来源：[`thor_20b_thinktime_generalization_v1/full/RESULTS.md`](../../data/protocol_v2/thor_20b_phase_switch_thinktime_v1/full/RESULTS.md)。该协议包含 4 个策略、20/40/80 秒三个 serial mixed trace、每点 3 次重复，共 36 个 full trial；所有行均完成固定工作量并已恢复硬件。

| Trace | high → GPU1116/EMC3200 能量 | 峰值功率 | TTFT p95 | TPOT p95 | SLO |
|---|---:|---:|---:|---:|---|
| think20 | +0.64% | **-12.30%** | 20.68 s | 96.8 ms | 无可行点 |
| think40 | +1.66% | **-12.89%** | 3167 ms | 96.4 ms | 100/110 ms 均可行 |
| think80 | +1.63% | **-13.04%** | 3191 ms | 96.4 ms | 100/110 ms 均可行 |

低 EMC phase 点在 think40/80 下进一步把峰值功率降到约 17.7%--18.0%，但 TPOT 约 104--105 ms，只在 `3.5s/110ms` 下可行。20 秒档因串行服务时间超过请求间隔形成排队，TTFT 达到 7--27 秒，适合做过载边界诊断，不应作为并发性能结论。

第一轮 3-repeat think-time 结果曾显示能量上升，说明策略分块和运行状态可能造成明显漂移；后续交错 8-repeat 复验已把 40/80 秒 trace 的能量差异稳定到负值。第二随机种子、14B 跨模型、7B 跨精度和首轮真正并发 capacity/admission 复验均已完成，当前剩余的主要外部有效性问题是真实权重/runtime、更多 workload composition，以及并发 SLO 边界的更大样本确认。

## Think-time controlled confirmation：交错顺序后能效收益成立

来源：[`thor_20b_phase_switch_thinktime_confirmation_v2/full/RESULTS.md`](../../data/protocol_v2/thor_20b_phase_switch_thinktime_confirmation_v2/full/RESULTS.md)。该协议包含 4 个策略、40/80 秒两个 serial mixed trace、每点 8 次重复，共 64 个 full trial；全部请求完整完成并已恢复硬件。

| Trace | high → GPU1116/EMC3200 能量 | 峰值功率 | TTFT p95 | TPOT p95 | `3.5s/100ms` |
|---|---:|---:|---:|---:|---|
| think40 | **-1.78%** | **-15.84%** | 2694 ms | 97.9 ms | pass |
| think80 | **-2.37%** | **-15.10%** | 3013 ms | 99.6 ms | pass |

配对 repeat 的 95% t 区间约为 `[-3.09%, -0.43%]`（think40）和 `[-3.03%, -1.71%]`（think80），但 runner 是按策略分块执行：先完成一个策略的所有 repeat，再执行下一个策略。因此该统计结果仍可能受到温度、后台负载和时钟状态漂移影响。前一轮 3-repeat 同 seed 结果为约 `+1.6%`，两者不能直接平均。

静态 GPU1116/EMC3200 的能量也下降约 1.8%--2.6%，但 think80 的 TTFT p95 达到 3899 ms，SLO 达标率为 90.625%；phase-aware 点以相近能量保留了约 3.0 秒的 TTFT p95 和完整 SLO 达标。因此当前更可靠的机制假设是：phase-aware 的主要价值可能是“在低 decode 资源下恢复 prefill 延迟”，而不是单独创造额外能量收益。

随后完成的交错顺序复验见 [`thor_20b_thinktime_interleaved_v1.md`](../experiments/thor_20b_thinktime_interleaved_v1.md)：runner 按 repeat 交错策略，并在不同 repeat 旋转策略顺序。phase-aware GPU1116/EMC3200 的配对 95% t 区间为 think40 `[-3.41%, -1.59%]`、think80 `[-2.52%, -1.69%]`，均不跨零；对应峰值功率下降约 16.5% 和 15.2%，两个 trace 均满足 `3.5s/100ms`。

因此当前可以把“20B dense、两个随机 seed、串行低并发 mixed trace 下的 phase-aware 能效与削峰收益”作为已确认系统结果。第二 seed 的完整记录见 [`thor_20b_second_seed_external_v1.md`](../experiments/thor_20b_second_seed_external_v1.md)；它把结论从单 seed 现象提升为同一模型架构内的跨 seed 系统证据。14B 的 interleaved confirmation 进一步表明削峰方向可跨模型迁移，但能效收益不能直接迁移到所有模型和 workload。

## Second-seed external validity：方向稳定，幅度有 seed 依赖

来源：[`thor_20b_phase_switch_seed2_interleaved_v1/full/RESULTS.md`](../../data/protocol_v2/thor_20b_phase_switch_seed2_interleaved_v1/full/RESULTS.md)。该协议保持主实验的 runtime、硬件点、request seed、trace、SLO 和交错顺序，仅替换为第二个确定性随机权重 seed；共 4 个策略、2 个 trace、每点 8 次重复，64 个 full trial，全部通过固定工作完整性检查并恢复硬件。

相对同一 trace/repeat 的 `Native dynamic throughout`，第二 seed 的 phase-aware 主点结果为：

| Trace | 能量变化（95% 配对区间） | 峰值功率变化（95% 配对区间） | TTFT p95 | TPOT p95 | `3.5s/100ms` |
|---|---:|---:|---:|---:|---|
| think40 | **-1.76%** `[-2.80,-0.71]` | **-16.00%** `[-18.08,-13.92]` | 3021.6 ms | 99.34 ms | pass |
| think80 | **-2.01%** `[-2.58,-1.44]` | **-14.97%** `[-16.73,-13.22]` | 3094.0 ms | 99.53 ms | pass |

主 seed 的对应能量变化约为 `-2.50%/-2.10%`，峰值功率变化约为
`-16.5%/-15.2%`；因此两个 seed 的方向一致，幅度约有 0.5--0.7 个百分点
波动，但没有改变 100 ms TPOT 下的可部署判断。低 EMC2750 点在第二 seed
仍然获得更强的削峰（约 `-20.0%-- -21.8%`），但 TPOT 为约 106.8--107.1 ms，
只在 110 ms 放宽口径下可行。这进一步说明 SLO 是 Pareto 目标的一部分，
而不是实验结束后的简单筛选。

当前可以成立的范围是：在 20B dense Qwen2.5 的两个随机 seed 上，
phase-aware 点的能效/削峰收益具有跨 seed 稳定性；在 14B 上，削峰/热约束
收益仍然稳定，但能效需要按 workload 重新选择策略。当前仍不能把它推广为
跨并发度、跨 runtime 或真实电池续航的普适结论。

## Phase-switch 控制路径的边界

20B attribution 和 serving 实验已经把两个成本拆开：

- 同点切换本身约为 4.2--4.6 ms；切换到平衡/低 EMC 点约为 23--28 ms；
- serving 中的 `p95_first_decode_gap_ms` 约为 130--142 ms，明显大于 sysfs 写入时间；
- 因此当前损失主要体现在硬件切换后的首个 decode 间隔、CUDA 调度或流式服务回调，而不是简单的文件写入延迟；
- 输出只有 64 token 时，一次切换成本难以摊薄；输出扩展到 256 token 后，才出现小幅总能量收益。

这决定了 phase-aware 控制的正确定位：它是长 decode、低并发、请求边界清晰时的候选策略，不是并发请求之间随意切换全局频率的通用控制器。首轮并发验证已经采用全局安全的 singleton phase + admission；更高并发仍需要资源隔离、按 batch/phase 的调度协议或保守的全局控制。

## 20B 并发 singleton-phase admission：安全可运行，但收益受容量边界约束

来源：[`thor_20b_concurrent_phase_admission_v1/full/RESULTS.md`](../../data/protocol_v2/thor_20b_concurrent_phase_admission_v1/full/RESULTS.md)。该协议完成 4 个策略、3 个 offered rate、每点 3 次重复，共 36 个 full trial；所有 accepted request 均精确完成，telemetry gap 为 0，硬件恢复通过。

| Offered rate | 策略 | 接受率 | `relaxed_2s` 需求侧 SLO | 平均功率变化 | 峰值功率变化 | 每完成 token 能量变化 |
|---:|---|---:|---:|---:|---:|---:|
| 4 | native dynamic | 100% | 100.0% | baseline | baseline | baseline |
| 4 | singleton phase + 576 budget | 100% | 100.0% | -1.1% | -12.3% | -1.1% |
| 8 | native dynamic | 100% | 83.3% | baseline | baseline | baseline |
| 8 | singleton phase + 576 budget | 100% | 61.1% | -4.9% | -17.9% | -4.9% |
| 12 | native dynamic | 100% | 44.4% | baseline | baseline | baseline |
| 12 | singleton phase + 576 budget | 83.3% | 38.9% | -31.4% | -17.7% | **+14.3%** |

这里的 `-31.4%` 不能解释为纯调频能效提升：rate 12 有 18 个 offered request、15 个 accepted request，拒绝率为 16.7%，需求侧 SLO 低于 native，且 accepted-request 每 token 能量上升 14.3%。因此它是一个“功率/服务率折中”的过载点，而不是可部署的全面改进。rate 4 才是本协议中同时满足 95% 需求侧 relaxed SLO 的 singleton 点：能量/token 约降 1.1%，峰值功率约降 12.3%。rate 8 和 rate 12 在本协议的 95% 需求侧门槛下均无可行点。

该实验确认了一个重要的实现边界：Thor 的全局频率控制可以与显式 admission 和 singleton prefill phase 组合，但不能对重叠请求分别施加独立 phase。下一步应把 admission budget、batch/ubatch、并发构成和需求侧 SLO 作为联合搜索维度，避免用拒绝请求制造“低功率”假象。

## 20B 并发容量联合搜索：计算策略扩展了 soft Pareto

来源：[`thor_20b_concurrent_capacity_frontier_v1/full/RESULTS.md`](../../data/protocol_v2/thor_20b_concurrent_capacity_frontier_v1/full/RESULTS.md)。该协议完成 6 个策略、3 个 trace、每点 3 次重复，共 54 个 full trial；accepted request 全部精确完成，telemetry gap 为 0，硬件已恢复。报告按需求侧 SLO 判定 hard feasibility，并同时保留 SLO、接受率和 goodput 参与的 soft Pareto。

- `rate_004` 下，balanced `p2/b256/u128` 和 `p2/b256/u256 + 576 budget` 均达到 100% 需求侧 relaxed SLO；相对 native，平均功率和每 token 能量约下降 1.35%，峰值功率下降约 10.4%--11.2%，构成 hard Pareto；
- singleton phase 在 rate 4 的功率/能量约下降 1.9%、峰值约下降 13.8%，但 18 个请求中有 1 个未达 relaxed SLO，94.4% 低于预设 95% 门槛，只能保留为 soft-boundary 点；
- `rate_008` 下，balanced `p2/b256/u128` 把需求侧 SLO 从 native 的 83.3% 提高到 88.9%，goodput 从 7.60 提高到 7.73 tok/s，同时平均功率/能量约下降 3.17%、峰值下降 14.85%；仍未达到 hard gate；
- `burst_010` 下，balanced `p2/b256/u256` 相对 native 同时改善需求侧 SLO（33.3%→44.4%）、goodput（8.53→8.89 tok/s）、平均功率（-8.66%）、峰值功率（-12.70%）和能量/token（-8.64%），说明计算策略确实扩展了 soft Pareto；
- 576-token admission 在 burst 中拒绝 50% 请求，虽然平均功率下降约 33%，每完成 token 能量却上升约 33%；这是降载点，不是能效收益。

该结果把下一步方向从“继续加频率挡位”收窄到 `p2` 邻域的 batch/ubatch 精细搜索。`p4` 在 burst 中反而把 TPOT p95 推高到约 158 ms，说明更高并行槽数会增加同时 decode 压力，不能直接等价为更高 SLO 容量。

随后完成的 `p2` batch/microbatch local frontier 在 strategy-blocked 口径下曾
显示 rate 8/9 的 hard 点，但 72-trial 交错顺序确认没有复现该 hard-SLO
结论：rate 8 的 `p2/b256/u256` 和 `p2/b128/u64` 需求侧达标率分别为
83.3%/87.5%，rate 9 分别为 81.2%/75.0%。不过能效方向稳定，rate 8/9
两组 p2 点平均功率和能量约下降 2.8%--4.0%，峰值下降约 12.7%--14.3%。
在 105 ms TPOT 敏感性下，`p2/b256/u256` 的 rate 8/9 可全部通过，说明
当前主要矛盾是 100 ms 附近的 SLO 边界，而不是没有调频收益。现阶段不再
把 rate 9 写成已确认 hard 点，下一步应做明确的 100/105/110 ms SLO 敏感性
和更大请求样本确认。

该敏感性分析已实现为离线报告流程：它直接重评估交错确认的冻结
`rows.jsonl`，分别计算 100/105/110 ms TPOT，不重新启动模型、不改变硬件，
从而把 SLO 阈值变化与新的性能测量明确分离。详见
[`thor_20b_p2_batch_slo_sensitivity_v1.md`](../experiments/thor_20b_p2_batch_slo_sensitivity_v1.md)。
实际重评估显示，`p2/b256/u256` 在 105 ms 下 rate8/9/10 分别达到
100%/100%/100% 需求侧达标率，而 100 ms 下分别为 83.3%/81.2%/62.5%；
对应能量/token 约下降 2.97%/3.97%/8.05%，峰值功率约下降
13.35%/14.29%/13.71%。这把当前结论明确为“功率/能效收益稳定、部署可行性
取决于 TPOT 预算”，而不是笼统声称存在一个无条件 hard 点。

## 当前 Pareto 解释

当前结果不应归结为单一“最优点”，而应按使用者偏好保留多个候选：

| 偏好 | 代表点 | 适用解释 |
|---|---|---|
| 能量/续航优先且要求 TPOT < 100 ms | high prefill → GPU1116/EMC3200 | 20B think40/80 交错 mixed trace、两个 seed 约 -1.76%-- -2.50% 能量，峰值约 -15.0%-- -16.5%；仍不代表单一 workload 的通用最优 |
| 峰值功率/热约束优先 | high prefill → GPU1116/EMC2750 | 峰值约 -18%--19%，但需要接受约 105 ms TPOT 和能量退化风险 |
| 不希望运行时切换 | static GPU1116/EMC3200 | mixed trace 可行，但长 prompt TTFT 可能变差 |
| 低延迟优先 | native dynamic 或高资源点 | 牺牲一部分峰值功率，换取更低 TPOT/TTFT |

因此，SLO 不是简单的预过滤条件，而是 Pareto 的一部分：它决定哪些功率/能效点具有部署资格；在软约束分析中，还应保留 SLO 违反率，避免把“极低功率但无法服务”的点误判为优化结果。

## 当前尚未成立的结论

- 尚不能声称 Thor 相对 native dynamic 存在所有负载、所有模型上的全面能量优势；
- 14B 的 8-repeat interleaved external confirmation 已完成，但它显示能效收益并不跨 workload 稳定；
- 尚不能把两个 20B seed 当作 128 次同分布重复；第二 seed 证明的是同一模型架构内的方向稳定性；
- 尚不能把 singleton phase 的低功率结果推广为并发请求的普适能效优势；当前结果只证明了全局安全的 admission + phase 控制路径，且高负载下存在明确拒绝和 SLO 退化；
- 尚不能由随机权重实验推断真实模型质量、准确率、MoE 路由或真实电池续航；
- 尚不能用 `3.5s/100ms` 的长上下文探索性 SLO 代表所有边端交互业务。

## 下一步实验顺序

### 1. 完成 p2/SLO 边界确认，转向真实系统外部有效性

- 20B 8-repeat confirmation 已完成，并已报告均值、p95、每重复达标率和配对置信区间；
- 不同 think-time 的 mixed trace 已完成，结果显示峰值功率收益比能量收益更稳定；
- strategy-blocked 和交错顺序的受控确认、第二随机种子、14B external confirmation、7B Q4/Q5/Q8 phase-aware 跨精度、20B global-safe concurrent singleton-phase admission、首轮容量/批处理联合搜索，以及 12-repeat p2 交错确认均已完成。当前无需继续重复同一组 p2 点；下一步转向真实权重/runtime 和不同 workload composition，不把 admission 造成的降载误称为纯调频收益。

第一阶段 8-repeat confirmation、think-time 泛化、14B interleaved external confirmation、7B 三精度 interleaved comparison、全局安全并发 admission、首轮 capacity/batch 联合 Pareto，以及 12-repeat p2/SLO 边界确认均已完成。两个 20B seed 显示 phase-aware 点有小幅能量收益和约 15%--17% 削峰；14B 显示削峰稳定而能效依赖 workload；7B 精度实验显示量化本身的绝对收益大于相对 DVFS 收益；并发实验显示 `p2` 计算策略能扩展 soft Pareto，而 admission-only 低功率主要伴随请求拒绝。因此下一步应做真实权重/runtime、真实 workload composition 和模型/精度交叉验证：

```bash
cd /home/wt/energyinfra/Energyinfra-main
cat data/protocol_v2/thor_20b_phase_switch_thinktime_v1/full/RESULTS.md
```

结果位于 `data/protocol_v2/thor_20b_phase_switch_thinktime_v1/full/`。20 秒档故意观察调度排队压力，不能解释为并发服务能力；20B 模型仍使用 NAS 归档及本地符号链接。

### 2. 把控制路径和服务路径分离

- 在请求边界完成 prefill/decode 切换，避免首 token 流式回调中写硬件；
- 对首个 decode gap、后续 ITL、切换恢复分别计时；
- 只有当切换尾延迟不再吞掉能量收益时，才进入在线 phase-aware serving 验证。

### 3. 扩展资源维度，而不是继续盲目增加频率挡位

- 联合搜索 GPU、EMC、CPU floor、batch/ubatch、parallel 和 admission control；
- 对低并发边端和共享容量分别建 Pareto；
- 在真实可用磁盘空间允许时，加入一个真实权重 dense 模型和一个 MoE/稀疏模型，验证访存、专家路由和 offload 是否扩大控制空间。

### 4. 保持可复现边界

每个新结果必须同时提交：配置文件、模型/runtime hash、trace hash、SLO 配置、重复数、原始摘要和硬件恢复状态。大模型、telemetry 原始日志和构建产物继续留在实验机或 NAS，不提交到代码仓库。

## 结果入口

- 20B phase confirmation（8 repeats）：[RESULTS.md](../../data/protocol_v2/thor_20b_phase_switch_confirmation_v2/full/RESULTS.md)
- 20B think-time generalization（36 trials）：[RESULTS.md](../../data/protocol_v2/thor_20b_phase_switch_thinktime_v1/full/RESULTS.md)
- 20B think-time generalization protocol：[实验方案](../experiments/thor_20b_thinktime_generalization_v1.md)
- 20B think-time confirmation v2（64 trials）：[RESULTS.md](../../data/protocol_v2/thor_20b_phase_switch_thinktime_confirmation_v2/full/RESULTS.md)
- 20B think-time interleaved（64 trials）：[RESULTS.md](../../data/protocol_v2/thor_20b_phase_switch_thinktime_interleaved_v1/full/RESULTS.md)
- 20B think-time interleaved protocol：[实验方案](../experiments/thor_20b_thinktime_interleaved_v1.md)
- 20B second random seed external validity（64 trials，已完成）：[实验方案](../experiments/thor_20b_second_seed_external_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_20b_phase_switch_seed2_interleaved_v1/full/RESULTS.md)
- 14B phase-switch interleaved external confirmation（64 trials，已完成）：[实验方案](../experiments/thor_14b_phase_switch_interleaved_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_14b_phase_switch_interleaved_v1/full/RESULTS.md)
- 7B Q4/Q5/Q8 phase-aware interleaved（120 trials，已完成）：[实验方案](../experiments/thor_precision_phase_interleaved_v1.md)；[统一汇总](../../reports/thor_precision_phase_interleaved_v1/CROSS_PRECISION_SUMMARY.md)
- 20B concurrent singleton-phase admission（36 trials，已完成）：[实验方案](../experiments/thor_20b_concurrent_phase_admission_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_20b_concurrent_phase_admission_v1/full/RESULTS.md)
- 20B concurrent capacity/admission frontier（54 trials，已完成）：[实验方案](../experiments/thor_20b_concurrent_capacity_frontier_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_20b_concurrent_capacity_frontier_v1/full/RESULTS.md)
- 20B p2 batch/microbatch local frontier（60 trials，已完成）：[实验方案](../experiments/thor_20b_p2_batch_frontier_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_20b_p2_batch_frontier_v1/full/RESULTS.md)
- 20B p2 batch interleaved confirmation（72 trials，已完成）：[实验方案](../experiments/thor_20b_p2_batch_interleaved_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_20b_p2_batch_interleaved_v1/full/RESULTS.md)
- 20B p2 batch SLO sensitivity（冻结数据重评估）：[实验方案](../experiments/thor_20b_p2_batch_slo_sensitivity_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_20b_p2_batch_slo_sensitivity_v1/full/RESULTS.md)
- 20B p2 batch 12-repeat interleaved confirmation（108 trials，已完成）：[实验方案](../experiments/thor_20b_p2_batch_interleaved_confirmation_v2.md)；[RESULTS.md](../../data/protocol_v2/thor_20b_p2_batch_interleaved_confirmation_v2/full/RESULTS.md)
- 20B workload × SLO matrix（45 trials，已完成）：[实验方案](../experiments/thor_20b_workload_slo_matrix_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_20b_workload_slo_matrix_v1/full/RESULTS.md)
- Phase/control path separation（control-only 120 samples + serving exact steady-ITL，已完成）：[实验方案](../experiments/thor_phase_control_path_v1.md)；[RESULTS.md](../../data/protocol_v2/thor_phase_control_path_v1/full/RESULTS.md)
- 20B phase confirmation（4-repeat historical v1）：[RESULTS.md](../../data/protocol_v2/thor_20b_phase_switch_confirmation_v1/full/RESULTS.md)
- 14B external validation：[RESULTS.md](../../data/protocol_v2/thor_14b_phase_switch_external_v1/full/RESULTS.md)
- 20B phase attribution and local grid：[实验记录](../experiments/thor_20b_phase_switch_next_v1.md)
- 20B model-scale pilot：[模型规模结论](thor_model_scale_v3_findings.md)
- 20B offered-rate capacity frontier confirm：[容量前沿结论](thor_slo_capacity_frontier_saturation_v3_findings_20261224.md)
- Thor reproduction：[复现实验指南](../operations/thor_reproduction.md)
