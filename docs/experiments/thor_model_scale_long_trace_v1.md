# Thor 多规模模型长 trace 复测

该实验把 1.5B、3B、7B、14B matched pilot 中共同可行的三个 workload（64/64、512/512、2048/128）放入同一组冻结 600 秒请求轨迹，在 `tpot_only / 75 ms` 下复测 Dynamic、MaxClock、MaxClock-Idle-Dynamic、min-energy 和 min-power。

它的目的不是重新搜索全频率网格，而是验证 pilot 中观察到的多目标折衷能否在更长请求序列和统一到达轨迹下保持。每个模型使用自身 pilot 的 `comparison.json` 和模型路径，四个模型串行运行，避免硬件状态互相污染。

## 准备轨迹

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_model_scale_long_trace_nohup.sh prepare
```

## 运行长 trace

```bash
sudo -E bash scripts/active/run_thor_model_scale_long_trace_nohup.sh run
```

## 查看或恢复

```bash
tail -f logs/thor_model_scale_long_trace_run_*.log
sudo -E bash scripts/active/run_thor_model_scale_long_trace_nohup.sh report
sudo -E bash scripts/active/run_thor_model_scale_long_trace_nohup.sh restore
```

结果目录为 `data/protocol_v2/thor_model_scale_long_trace_v1/{1p5b,3b,7b,14b}/`。报告中的 SLO 失败点保留在比较表中；功率或能耗更低但未达到 95% 观测满足率的策略不作为约束下收益。

## 本轮结果摘要

四档模型均完成 3 次重复、每次 60 请求的长 trace，五种策略的 TPOT 观测满足率均为 100%。但本轮使用的是 `tpot_only / 75 ms`，没有 TTFT 硬约束；TTFT p95 从 1.5B 的约 2.1 秒增长到 14B 的约 327.7 秒。因此，本轮证明了长时能耗趋势可以复现，不证明 14B 在交互式边端场景下满足体验要求。

统一汇总见 [LONG_TRACE_SUMMARY.md](../../reports/thor_model_scale_long_trace_v1/LONG_TRACE_SUMMARY.md)。下一步是在同一轨迹上加入 interactive TTFT 分层约束，优先复测 7B/14B 的 Dynamic、MaxClock 和 min-energy 代表点。
