# Thor 多规模随机模型实验结论

更新时间：2026-10-25

## 实验范围

Thor 已完成 1.5B、3B、7B、14B 四档 Q4_K_M 随机权重 Qwen2.5 dense 模型的 matched pilot。四档模型使用同一套 workload、SLO、硬件策略和重复测量口径；结果位于：

- `data/protocol_v2/thor_model_scale_v2b/1p5b_pilot/`
- `data/protocol_v2/thor_model_scale_v2b/3b_pilot/`
- `data/protocol_v2/thor_model_scale_v2b/7b_pilot/`
- `data/protocol_v2/thor_model_scale_v2b/14b_pilot/`

统一的 case 级 hard/soft 多目标汇总见 [MODEL_SCALE_SUMMARY.md](../../reports/thor_model_scale_v2b/MODEL_SCALE_SUMMARY.md)。

## 主要结果

| 模型 | pass_observed | fail | infeasible | 结论 |
|---|---:|---:|---:|---|
| 1.5B | 54 | 0 | 0 | 可行域宽，低功率点和 race-to-idle 现象明显 |
| 3B | 54 | 0 | 0 | 仍有完整可行域，但每 token 能耗开始随负载放大 |
| 7B | 47 | 1 | 6 | 需要联合调 GPU/EMC/CPU floor，单一降频不稳定 |
| 14B | 37 | 3 | 14 | 容量和 SLO 约束主导，硬件调频收益集中在少数联合点 |

在代表性的 512/512 workload 上，Dynamic 与 MaxClock 的关系呈现出典型折衷：1.5B 约为 0.994 与 0.622 J/token，3B 约为 1.590 与 1.175 J/token，7B 约为 2.810 与 2.385 J/token，14B 约为 5.109 与 4.706 J/token。MaxClock 的每 token 能耗较低，但功率通常更高；这不是单目标优化可以覆盖的结果。

14B 的 512/512 case 还出现了一个有价值的联合点：GPU 1485 MHz、EMC 4266 MHz、CPU floor 972 MHz 的 cap 点约为 90.434 W、4.653 J/token，略优于 MaxClock 的 94.881 W、4.706 J/token，同时优于 Dynamic 的 82.386 W、5.109 J/token 中的能耗目标。这说明 Thor 并非没有可调空间，而是可行收益依赖 workload、SLO 和多资源组合。

## 研究解释

1. 小模型的主要机制是 race-to-idle：更高频率缩短运行时间，能耗/token 可能下降，但瞬时功率上升。
2. 模型变大后，访存、KV cache、GPU/EMC 带宽和容量上限共同影响 SLO；只扫 GPU 或只压 CPU 很难得到稳定收益。
3. 7B/14B 的 `fail` 和 `infeasible` 不是实验失败，而是可行域边界信息；后续 Pareto 选择必须区分“可行但折衷不同”和“硬件点根本无法满足 SLO”。
4. 当前模型为随机权重，适合隔离规模、执行阶段和硬件控制的关系，不适合直接证明模型质量、真实业务准确率或 MoE 路由收益。

## 下一步实验

- 从每个模型的 hard-SLO 和 soft-SLO 前沿各选代表点，做长 trace serving 复测。
- 优先补齐 7B/14B 的 GPU、EMC、CPU floor 联合点，并纳入容量上限、排队和 admission control。
- 再引入真实 dense/MoE 模型，固定精度、上下文长度和输出质量后，验证随机模型中发现的系统机制。

## 可复现命令

```bash
cd /home/wt/energyinfra/Energyinfra-main
.venv-thor/bin/python scripts/active/analyze_thor_model_scale_v2.py \
  --output reports/thor_model_scale_v2b
```
