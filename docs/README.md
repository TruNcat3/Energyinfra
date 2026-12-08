# EnergyInfra 文档入口

## 当前主线

- [面向边端 GPU 的多目标能耗调优框架](research/edge_gpu_multi_objective_framework.md)
- [Thor 当前研究状态](research/thor_current_status_20261015.md)
- [Thor 当前研究状态与多目标结果总览（2026-12-01）](research/thor_current_status_20261113.md)
- [代码与实验组织方式](architecture/code_and_experiment_structure.md)
- [统一多目标策略选择](architecture/multi_objective_policy_v1.md)
- [Thor 复现实验指南](operations/thor_reproduction.md)

## 当前实验协议

- [串行边端 think-time 协议](experiments/thor_edge_interactive_think_v1.md)
- [Stage 1B 持久 serving](experiments/thor_joint_serving_stage1b_v2.md)
- [Prompt-aware SLO](experiments/thor_prompt_aware_slo_v1.md)
- [低并发 bursty trace](experiments/thor_q4_bursty_fixed_trace_v1.md)
- [20B think-time 受控重复确认](experiments/thor_20b_thinktime_confirmation_v2.md)
- [20B think-time 交错顺序复验](experiments/thor_20b_thinktime_interleaved_v1.md)
- [20B 第二随机种子外部有效性](experiments/thor_20b_second_seed_external_v1.md)
- [14B phase-switch 交错顺序外部确认](experiments/thor_14b_phase_switch_interleaved_v1.md)
- [7B Q4/Q5/Q8 phase-aware 交错精度对比](experiments/thor_precision_phase_interleaved_v1.md)
- [20B 并发 singleton-phase admission](experiments/thor_20b_concurrent_phase_admission_v1.md)
- [20B 并发 capacity/admission Pareto frontier](experiments/thor_20b_concurrent_capacity_frontier_v1.md)
- [20B p2 batch/microbatch 局部 frontier](experiments/thor_20b_p2_batch_frontier_v1.md)
- [20B p2 batch 交错顺序确认](experiments/thor_20b_p2_batch_interleaved_v1.md)

## 文档分层

| 目录 | 用途 |
|---|---|
| `docs/research/` | 研究主线、结果综合和技术报告 |
| `docs/architecture/` | 代码、配置、数据和实验组织规范 |
| `docs/operations/` | 环境部署、运行、权限和故障恢复 |
| `docs/experiments/` | 单个协议的设计、命令和结果解释 |
| `docs/实验文档/` | 原有 Orin/Phase 历史报告和中文实验记录 |
| `docs/开发文档/` | 开发过程记录；当前状态以 `docs/research/` 为准 |

历史文档不删除，但引用时必须标注平台、运行时、模型、数据有效性和是否可与 Thor 结果比较。
