# Thor 计算策略与模型规模扩展计划

更新时间：2026-11-05

## 当前实现

本计划把 Thor 的调优变量从 GPU/EMC/CPU 频率扩展到：

- `n_batch`、`n_ubatch`、parallel slots、closed-loop concurrency；
- dense GPU offload 和 MoE CPU expert placement；
- prefill/decode phase-aware 硬件策略；
- workload arrival、queue/admission 和多层 joint SLO。

统一矩阵见 `configs/experiments/thor_compute_strategy_matrix_v1.json`，离线展开器为 `scripts/active/prepare_thor_compute_strategy_plan_v1.py`。

## 模型路线

现有 14B dense 和 13B-A1.8B MoE 先作为 anchor。下一档是 NAS 上构建的 20B-class random dense probe；模型质量不在本实验范围内。所有 F16/Q4 中间文件先写 NAS，推理时一次只 staging 一个 Q4 模型到本地 NVMe。

模型归档和 staging 由 `configs/models/thor_model_archive_v1.json` 与 `scripts/active/thor_model_storage_v1.py` 管理。删除本地模型必须先完成 NAS checksum 校验，并显式使用 `remove-local --confirm`。

当前 5 个已有模型已经完成 NAS 归档并生成 manifest；本地副本暂时保留。20B-class 模型准备命令为：

```bash
bash scripts/active/run_thor_20b_random_prepare_nohup.sh
```

## Gate 顺序

1. NAS 归档、SHA256 和 staging gate；
2. 14B dense/13B MoE 的策略 screen；
3. 代表点 serving 和 hard/soft Pareto；
4. 20B dense 单模型加载、fixed-work、温度和恢复 gate；
5. 通过后再扩展完整策略矩阵；
6. 最后将 phase、placement、queue/admission 和模型规模联合分析。

功率或能耗/token 降低但 joint SLO 低于 95% 的点，不标记为约束下收益。
