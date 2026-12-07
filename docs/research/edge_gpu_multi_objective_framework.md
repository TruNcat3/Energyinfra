# 面向边端 GPU 的多目标能耗调优框架

**项目**：EnergyInfra<br>
**当前平台**：Jetson AGX Thor；Orin 结果作为历史基线<br>
**当前运行时**：隔离构建的 llama.cpp<br>
**当前主证据模型**：随机权重 Qwen2.5 20B Q4_K_M；Qwen2.5 14B Q4_K_M 作为外部规模验证<br>
**文档日期**：2026-11-15

截至本文日期，最新的 Thor 结果、数值表格、SLO 边界和后续计划集中在
[`Thor 当前研究状态与多目标结果总览`](thor_current_status_20261113.md)。本文保留框架定义、场景分层和实验方法；早期 7B 结果仍可作为历史系统基线，但不再代表当前主证据。

## 1. 研究问题

边端 LLM 推理不是单一的“最快”或“最低功率”优化问题。降低 GPU/EMC/CPU 频率可能降低平均功率，却也可能增加排队和 decode 时间，使每 token 能量上升；提高频率可能缩短 busy time，也不一定降低平台总能耗。

EnergyInfra 将目标定义为：在固定工作量和指定 SLO 下，测量并搜索 `Power`、`Energy/token`、`TTFT`、`TPOT`、`Throughput` 和 `Temperature` 之间的非支配解集。最终策略由部署者在 Pareto 前沿上按偏好选择，而不是由框架宣称一个适用于所有负载的全局最优点。

## 2. 系统架构

```text
Hardware profiles → Resource screening → Frozen serving traces
        → Measurement → SLO-aware analysis → Pareto decision
        → static cap / phase switch / thermal feedback
```

`configs/` 描述实验身份和硬件策略，`scripts/active/` 负责编排，`src/` 保留通用控制器和指标模块，`data/protocol_v2/` 保存不可变 trace、摘要和结果，`docs/` 保存协议和解释。

## 3. 优化变量和指标

控制变量包括 GPU cap/lock、EMC cap、CPU frequency/floor、governor、batch、microbatch、parallel slots、prefill/decode 策略以及请求到达过程。

对每个固定 workload 和硬件策略记录：

```text
f(x) = (average_power_w,
        energy_per_output_token_j,
        TTFT_P95_ms,
        TPOT_P95_ms,
        temperature_max_c)
```

吞吐和 SLO 达标率是约束或分层筛选条件，不与能效指标混成一个未经说明的加权分数。

报告必须明确 TTFT 是否按 prompt length 分层、TPOT 阈值、重复规则、prompt bucket 规则、最低样本数、telemetry gap 和 stream coverage 门槛。

## 4. 实验场景分层

### A. 单用户串行边端

请求之间存在明确 think-time，主要观察 idle energy、单请求尾延迟和低并发功率。当前协议为每 30 秒提交一个请求。

### B. 低平均负载但有突发

平均 token rate 较低，但短时间内可能有多个请求接近到达，更接近事件驱动或间歇式 agent 请求，不能称为纯单用户场景。

### C. P8 共享容量

用于网关或小型共享服务，重点是 capacity、吞吐和功率/能效，而不是单用户交互延迟。

三类场景不能合并成一张“总排行榜”。同一个频率点在 A 中可能因 idle energy 占主导，在 C 中可能因 queueing 和 batch efficiency 获益。

## 5. Thor 当前证据

已确认：

- CPU/GPU/EMC 控制、硬件恢复、tegrastats 采集和固定工作完整性检查已经接入；
- Stage 1A 资源筛选和 Stage 1B serving 已形成可重复流程；
- 静态候选点至少包含 native dynamic、max clock、低功耗 EMC、c1/c3；
- 低并发 bursty full campaign 共 90 个 trial，已完成并恢复硬件；
- 30 秒 think-time 串行协议已完成运行，用于补充真正单用户边端证据。
- 20B phase-aware confirmation 已完成 64/64 个试验点：长 prompt/长 decode 的 mixed trace 上，高 prefill → GPU1116/EMC3200 相对 native dynamic 约降低 0.86% 固定工作量能量和 16.86% 峰值功率，并满足探索性 `3.5s/100ms` SLO；
- 同一策略在已有 14B 随机权重模型上完成 16/16 个外部验证试验点，mixed trace 能量约降低 1.01%，但目标长 prompt 的能量排序发生变化，说明策略结构可迁移而固定频点不普适。

`edge_c3_p2 @ rate_012` 在 bursty 低并发 full 数据中，TPOT 100 ms 下总体达标率约 90%，三次重复为 `[100%, 80%, 80%]`，平均功率约 40.5 W，TPOT P95 约 30.9 ms。由于未达到 95% 保守门槛，它应标记为“接近可行候选”，不能写成“满足 SLO”。

## 6. 结果边界

- 随机权重模型适合系统测量，不代表模型质量或准确率；
- Orin 旧实验数字不能与 Thor 直接合并统计；
- quick 结果只能作为 gate 或探索性证据；
- 功率下降必须和 Energy/token、TTFT、TPOT 一起解释；
- 没有统一 workload、runtime、trace 和 SLO 时，不能声称 Thor 全面超越原生动态策略。

## 7. 研究定位

量化和模型压缩是部署前置条件，调度和 continuous batching 是可组合的上层优化，GPU DVFS 是直接优化对象，SLO/Thermal feedback 是运行时约束，Pareto 是结果表达方式。EnergyInfra 提供位于运行时和硬件控制之间的能耗调优层，不替代量化、调度或 kernel 优化。

## 8. 后续路线

1. 对 20B phase-aware 候选做 8--10 repeat 和低并发 mixed trace confirmation；
2. 对 A/B/C 三类场景使用同一指标表输出绝对值、相对 native dynamic 的变化和置信区间；
3. 将首 decode gap 与硬件写入、CUDA 调度、流式回调分离，确认 phase-switch tail 的真正来源；
4. 增加不同量化精度和至少一个非随机权重 dense/MoE sanity check；
5. 将静态 Pareto 点转化为 phase-aware 和 workload-aware 在线选择器，并单独验证全局频率下的并发安全性；
6. 同一模型、同一 runtime、同一 trace 和同一 SLO 对齐后，再汇报“超越”结论。
