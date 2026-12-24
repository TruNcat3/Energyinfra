# Thor 20B 容量 trace 对齐实验

更新时间：2026-12-24

## 实验目的

旧容量实验在 12--16 output token/s 附近出现过可行点，v3 offered-rate confirm 在 10--11 output token/s 已经没有硬可行点。两套实验的 rate 数值不能直接比较，因为请求数量、请求长度和 trace 组成不同。

本实验固定相同的 runtime、硬件策略和 SLO，比较三类 trace。

- 旧的 6 请求长短混合 trace
- 与 v3 使用相同 2432 output token 总量的 10 请求长短 trace
- 与 v3 使用相同到达时序和总 output token 的 10 请求异构 trace

每类 trace覆盖 4、8、10 output token/s。quick 使用 1 次重复，full 使用 3 次交错重复。4 个代表策略包括 native dynamic、balanced P2、balanced P4 和当前 v3 的 joint static c3 P2。

## 解释范围

这项实验用于解释旧结果与 v3 结果的差异，不能单独作为新的容量上限。只有在三类 trace 使用相同请求预算、相同 SLO 门槛和完整重复后，才把结果写入容量结论。

## 运行入口

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_capacity_trace_reconciliation_v2_nohup.sh quick run
```

日志位于 `logs/thor_capacity_trace_reconciliation_quick_run_*.log`。结束后检查 `RESULTS.md` 和 `summary.json`。

完整确认使用下面的命令。

```bash
sudo -E bash scripts/active/run_thor_capacity_trace_reconciliation_v2_nohup.sh full run
```

## 预期判别

如果旧的 6 请求 trace 仍然明显优于两个 10 请求 trace，差异主要来自请求总量和并发构成。如果两个同预算 10 请求 trace 的结果接近，说明请求数量和队列压力是主要因素。如果异构 trace显著差于同预算长短 trace，说明 prompt/output 组成和 prefill/decode 比例是主要因素。

实验仍使用随机权重模型，结果只用于系统性能分析。
