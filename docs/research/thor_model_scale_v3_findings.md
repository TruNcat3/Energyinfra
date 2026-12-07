# Thor 20B 模型规模扩展结论

更新时间：2026-11-05

## 实验状态

20B-class random dense Q4_K_M 已完成 NAS 构建、本地 staging、CUDA load gate、quick hardware gate 和正式 pilot。正式 pilot 共 54 行：24 个 `pass_observed`、4 个 `fail`、26 个 `infeasible`，硬件已恢复。

统一 1.5B--20B 对比见 [MODEL_SCALE_V3_SUMMARY.md](../../reports/thor_model_scale_v3/MODEL_SCALE_V3_SUMMARY.md)。

## 20B 结果解释

- 64/64 在 interactive_1s 下仍有可行点，min-energy 约 5.96 J/token；min-power 约 6.82 J/token，体现功率和能耗/token 的折衷。
- 512/512 在 relaxed long-context_2s 下存在可行点；min-energy 约 6.11 J/token，min-power 约 6.90 J/token。
- 512/512 在 interactive_1s 下出现 fail，说明 20B 规模下 1 秒 TTFT 约束已经明显收紧。
- 2048/128 在 interactive 和 long-context 场景大多 infeasible；tpot-only 虽能通过部分 TPOT 约束，但 TTFT 已经达到秒级，不能作为交互式收益。

## 研究结论

扩大模型规模确实放大了计算策略的可见差异，但收益不会随参数量单调增加。模型越大，能效优化越依赖：

1. SLO 分层，而不是单一 TPOT 阈值；
2. batch/ubatch 和并发控制；
3. dense offload 或 MoE expert placement；
4. prefill/decode phase-aware 策略；
5. queue/admission control。

下一步优先对 20B 做 TTFT 1.0/1.5/2.0 秒 sensitivity，并只复测已通过 pilot gate 的 workload/策略组合，避免重复测量明确 infeasible 的点。

TTFT sensitivity 配置和 launcher 已加入仓库：

```bash
sudo -E bash scripts/active/run_thor_20b_slo_sensitivity_nohup.sh quick
sudo -E bash scripts/active/run_thor_20b_slo_sensitivity_nohup.sh pilot
```

## 复现汇总

```bash
cd /home/wt/energyinfra/Energyinfra-main
.venv-thor/bin/python scripts/active/analyze_thor_model_scale_v3.py
```
