# EnergyInfra

## 面向边端 GPU 的多目标能耗调优框架

EnergyInfra 面向 Jetson Orin、Jetson AGX Thor 等边端 GPU 上的 LLM 推理，围绕以下目标构建可复现实验和在线调优链路：

- 在满足 TTFT、TPOT、吞吐和温度约束的前提下降低平均功率；
- 降低固定工作量的每 token 能量；
- 用 Pareto 前沿表达功率、能效和延迟之间的取舍，而不是输出一个脱离场景的“全局最优点”；
- 将离线 profiling 结果转化为可部署的 GPU/EMC/CPU cap、phase-aware 和 SLO-aware 控制策略。

## 当前研究主线

```text
固定模型/运行时/硬件配置
          ↓
资源筛选与静态 profiling
          ↓
固定 trace + 重复 serving 测量
          ↓
TTFT / TPOT / Power / J per token / Thermal 数据
          ↓
SLO 过滤 + 多目标 Pareto 分析
          ↓
按用户偏好选择功率优先、能效优先或延迟优先策略
          ↓
在线 cap / phase / thermal feedback 控制
```

当前主平台是 Thor，运行时为隔离构建的 llama.cpp。当前主证据使用两个随机权重 seed 的 Qwen2.5 20B Q4_K_M，并完成了 14B 跨模型和同源 7B Q4/Q5/Q8 跨精度验证；随机权重只用于控制变量和系统性能实验，不用于模型质量结论。长 prompt/长 decode 负载存在候选 phase-aware Pareto 点，但它依赖模型、精度、trace、负载率和 SLO，不能视为固定全局最优。最新的 20B offered-rate confirm 覆盖 3、10、11 output token/s、8 个策略和 3 次重复，共 72 个 full trial。`2000/100 ms` 下只有 3 token/s 的 joint c3 P2 达到 95% 硬 SLO，相对 native dynamic 约降低 2.7% 功率和 2.7% J/token；10/11 token/s 的功率和 J/token 下降约 8%--13%，但需求侧达标率只有 80%--86.7%，属于软 Pareto。严格 `500/30` 和 `1000/50` 没有可行点。20B 上能效和削峰方向跨 seed 稳定，14B 上削峰方向跨模型稳定；三精度结果表明量化主导绝对能量差异，硬件控制再提供约 1%--2% 的 workload-dependent 二阶段收益。下一步转向真实权重/runtime、真实 workload composition 和模型/精度交叉验证。

## 当前 Thor 证据

| 场景 | 当前状态 | 解释 |
|---|---|---|
| P8 共享容量 | 已完成 | c1/c3 在 TPOT 100 ms 约束下可支持到 64 tok/s，存在明确功率/能效收益 |
| 低并发突发负载 | 已完成 | 90 个测试点完成；严格的全重复、全 prompt bucket 门槛下暂无最终可行点 |
| 单用户串行 think-time | 已完成运行 | 已覆盖 20/40/80 秒间隔；20 秒是排队压力诊断，40/80 秒用于判断功率和能耗收益是否跨占用水平保持 |
| 静态硬件候选 | 已完成初版 | 已覆盖动态、最高频、低 EMC、c1/c3 等候选配置 |
| 20B/14B phase-aware 长上下文 | 已完成确认 | 20B 两个 seed 各 8 repeats/64 trials，14B 8 repeats/64 trials；削峰收益跨模型稳定，能效收益需按 workload 和模型重新求解 |
| 7B Q4/Q5/Q8 phase-aware 精度 | 已完成确认 | 同源三精度共 120 trials；量化绝对收益大于相对 DVFS 收益，最优策略随精度和 think-time 改变 |
| 20B 全局安全并发 admission | 已完成初步验证 | 36 trials；rate 4 同时满足 95% 需求侧 relaxed SLO、能量/token 约降 1.1%、峰值约降 12.3%；高负载低功率伴随拒绝，不能作为纯调频收益 |
| 20B 并发 capacity/batch 联合搜索 | 已完成 | 54 trials；rate 4 获得 hard Pareto；rate 8 和 burst 尚未满足 95% SLO，但 p2/b256/u128 或 u256 同时改善 SLO、goodput、功率和能量，扩展了 soft Pareto |
| 运行时和采集 | 已完成 | 硬件恢复、tegrastats、固定工作完整性和 telemetry gap 防护已接入 |

最新的 20B/14B phase-aware 结果、SLO 边界、功率与每 token 能量的区别，以及下一步实验计划见 [Thor 当前研究状态与多目标结果总览](docs/research/thor_current_status_20261113.md)。

最新的 20B 饱和负载策略确认见 [Thor 20B 饱和负载策略确认](docs/research/thor_policy_confirmation_saturation_20261214.md)。该实验覆盖 13 种策略和 3 次重复，结果显示功率、每 token 能耗和延迟偏好形成明显权衡，但在 32 output tokens/s 下尚无满足硬 SLO 的部署点。

最新的 offered-rate 容量前沿确认见 [Thor 20B SLO 容量前沿与联合策略确认](docs/research/thor_slo_capacity_frontier_saturation_v3_findings_20261224.md)。该实验覆盖 3、10、11 output token/s，共 72 个 full trial，确认当前 `2000/100 ms` 需求侧容量为 3 output token/s。

低并发突发场景中，目前最接近严格可行的是 `edge_c3_p2 @ rate_012`：TPOT 100 ms 下总体达标率约 90%，三次重复为 `[100%, 80%, 80%]`，平均功率约 40.5 W，TPOT P95 约 30.9 ms。它是候选点，不应标记为已经满足 95% SLO。

## 文档入口

- [项目研究总报告](docs/research/edge_gpu_multi_objective_framework.md)
- [Thor 当前研究状态](docs/research/thor_current_status_20261015.md)
- [Thor 当前研究状态与多目标结果总览（2026-12-01）](docs/research/thor_current_status_20261113.md)
- [代码与实验组织方式](docs/architecture/code_and_experiment_structure.md)
- [Thor 复现实验指南](docs/operations/thor_reproduction.md)
- [7B Q4/Q5/Q8 phase-aware 精度对比](docs/experiments/thor_precision_phase_interleaved_v1.md)
- [20B 并发 singleton-phase admission](docs/experiments/thor_20b_concurrent_phase_admission_v1.md)
- [20B 并发 capacity/admission Pareto frontier](docs/experiments/thor_20b_concurrent_capacity_frontier_v1.md)
- [20B p2 batch/microbatch 局部 frontier](docs/experiments/thor_20b_p2_batch_frontier_v1.md)
- [20B p2 batch 交错顺序确认](docs/experiments/thor_20b_p2_batch_interleaved_v1.md)
- [20B p2 batch SLO 敏感性重评估](docs/experiments/thor_20b_p2_batch_slo_sensitivity_v1.md)
- [20B p2 batch 12-repeat 交错确认](docs/experiments/thor_20b_p2_batch_interleaved_confirmation_v2.md)
- [20B workload × SLO 矩阵](docs/experiments/thor_20b_workload_slo_matrix_v1.md)
- [20B 饱和负载策略确认](docs/research/thor_policy_confirmation_saturation_20261214.md)
- [20B SLO 容量前沿与联合策略确认](docs/research/thor_slo_capacity_frontier_saturation_v3_findings_20261224.md)
- [20B 容量 trace 对齐实验](docs/research/thor_capacity_trace_reconciliation_v2.md)
- [Phase/control 路径分离实验](docs/experiments/thor_phase_control_path_v1.md)
- [代码与实验重构计划](docs/architecture/refactor_plan_20261205.md)
- [统一多目标策略选择](docs/architecture/multi_objective_policy_v1.md)
- [串行边端协议说明](docs/experiments/thor_edge_interactive_think_v1.md)
- [配置文件组织](configs/README.md)
- [脚本组织](scripts/README.md)
- [历史实验文档索引](docs/实验文档/README.md)

## 快速开始

```bash
cd /home/wt/energyinfra/Energyinfra-main
source .venv-thor/bin/activate

# 普通用户：生成固定 trace 和协议文件
bash scripts/active/run_thor_edge_interactive_think_nohup.sh full prepare

# root：运行硬件实验
sudo -E bash scripts/active/run_thor_edge_interactive_think_nohup.sh full run

# 普通用户：生成报告
bash scripts/active/run_thor_edge_interactive_think_nohup.sh full report
bash scripts/active/run_thor_edge_interactive_think_nohup.sh full analyze
```

硬件控制和 `/sys`、DebugFS 写入需要 root。准备、分析和报告阶段尽量使用普通用户；只有实际 serving run 使用 `sudo -E`。

## 结果解释边界

EnergyInfra 当前报告严格区分平均功率、每 token 能量、TTFT/TPOT、SLO 达标率和 Pareto 前沿。Orin 早期结果和旧 Phase 文档仍保留，但属于历史基线，不能与 Thor 的随机权重、llama.cpp 版本和 serving trace 结果直接合并统计。

大型模型、原始 telemetry 日志和中间构建产物不应提交到代码仓库；发布结果时应提交配置、摘要、哈希和可复现命令。
## 最新研究更新（2026-12-15）

Thor 已完成 1.5B、3B、7B、14B 四档 Q4_K_M 随机权重模型的 matched pilot，并按 `模型 × workload × SLO` 独立计算 hard-SLO/soft-SLO 多目标 Pareto。结果表明：小模型更容易出现 race-to-idle；模型变大后，SLO 可行域收缩，GPU、EMC、CPU floor 的联合控制以及容量/排队策略更重要。详细结果见 [Thor 多规模随机模型实验结论](docs/research/thor_model_scale_v2_findings.md) 和 [统一汇总报告](reports/thor_model_scale_v2b/MODEL_SCALE_SUMMARY.md)。

最新的两个 seed 交错 think-time 复验显示：40/80 秒间隔下高 prefill → GPU1116/EMC3200 在第二 seed 分别降低约 1.76%/2.01% 固定工作量能量，主 seed 分别约为 2.50%/2.10%，峰值功率下降约 15.0%--16.5%，并满足 `3.5s/100ms` SLO。新增的 14B/64-trial 交错复验显示峰值功率仍下降约 15%--21%，但能量在 think40 略升、think80 接近持平，说明能效收益必须按模型和 workload 重新求解。20 秒压力档因排队无法满足长上下文 SLO。完整边界和下一步计划见 [Thor 当前研究状态与多目标结果总览](docs/research/thor_current_status_20261113.md)。

7B 同源 Q4/Q5/Q8 phase-aware interleaved comparison 也已完成，共 120 个 full trials。Q4 native 固定窗口能量比 Q8 低约 4.5%--8.3%，而同一精度内部硬件控制通常再改善约 1%--2%；三种精度都能满足本组 100 ms TPOT SLO，但能量和峰值功率会选择不同 Pareto 点。完整跨精度结果见 [统一汇总](reports/thor_precision_phase_interleaved_v1/CROSS_PRECISION_SUMMARY.md)。

本轮结论仍属于随机权重系统实验：它用于定位模型规模、精度与硬件资源控制的机制，不等价于真实模型质量或真实业务收益。全局安全 concurrent singleton-phase admission 和首轮 capacity/batch 联合搜索均已完成，说明在共享全局频率控制下可以把 phase control、计算策略与 admission 放进同一 Pareto；但高负载下必须把拒绝率、需求侧 SLO、goodput 和每 token 能量一起报告，不能只看功率下降。下一步转向真实权重/runtime，并在 `p2` 邻域细化 batch/ubatch 和负载率边界。

并发 capacity/admission 联合搜索已完成 54 个 full trials；随后完成的 p2 batch/microbatch local frontier 又完成 60 个 full trials，并完成了 72-trial 交错顺序确认。交错结果显示：p2 配置的能效方向稳定，平均功率/能量约下降 2.8%--4.0%、峰值下降约 12.7%--14.3%，但 100 ms 需求侧 SLO 在 rate 8/9 尚未稳定达到 95%；在 105 ms TPOT 敏感性下，`p2/b256/u256` 的 rate 8/9 可以全部通过。当前应把 SLO 敏感性和请求样本规模纳入结论，而不是把 strategy-blocked 的 rate 9 直接称为 hard 点。

已新增冻结测量的 SLO 重评估流程：对同一份 72-trial 交错 `rows.jsonl` 分别计算 100/105/110 ms TPOT 阈值，不重复运行模型或修改硬件，结果写入 `data/protocol_v2/thor_20b_p2_batch_slo_sensitivity_v1/full/`。

随后完成的 12-repeat 交错确认共 108 个 trials、648 个请求，遥测 gap 为 0 且硬件已恢复。扩大样本后，p2 在 100 ms 下仍未达到 95% 需求侧 SLO，但在 105 ms 下 rate8/9/10 均达到 100%；能量/token 约下降 2.4%--8.1%，峰值功率约下降 13.3%--14.2%。

新增 workload × SLO 矩阵完成 45 个 trials、252 个请求，覆盖短请求、mixed rate6/rate8、长 decode 和 burst mixed。短/串行 workload 的 p2 能量约下降 0%--4.2%、峰值约下降 12%--15%，mixed workload 在 105 ms 下达到 100% 需求侧 SLO；burst mixed 虽然能量约下降 5.5%--6.4%，但 105 ms 下达标率仅 33%--50%，应作为 overload 边界而不是部署点。新增 control-only phase path 完成 120 次转换，硬件 apply p95 约 10 ms；更新后的 serving gate 显示首个 decode gap 约为 36.6--64.8 ms，steady ITL p95 约为 27.1--35.0 ms。

2026-12-14 完成的 20B 饱和策略确认覆盖 13 种策略、3 次重复和 36 个完整任务。32 output tokens/s 下所有策略都通过固定工作量完整性检查，但 `500/30`、`1000/50` 和 `2000/100 ms` 三组 SLO 均没有达到 95% 需求侧门槛。`memory_aware` 的固定窗口功率约下降 15%，`joint_balanced` 的 J/token 约下降 46.9%，但它们分别牺牲服务时长或 TPOT。该结果把当前压力点定位为 Thor 的容量边界，下一步先扫描 offered rate，再在边界附近细化 batch、ubatch、并行度和 phase-aware 策略。详见 [Thor 20B 饱和负载策略确认](docs/research/thor_policy_confirmation_saturation_20261214.md)。
