# Thor TTFT tail attribution

低负载确认实验显示：TPOT p95 大致稳定，但 TTFT p95 随 offered rate 快速增大。本实验固定 4 和 6 tok/s 两个边界点，进一步按 workload 分解 TTFT，区分 prompt/prefill proxy、decode 输出长度、请求到达率和硬件频率点的影响。

## Workload 维度

每个 block 包含四类请求：

- `p128_o64`：短 prompt、短输出；
- `p512_o64`：长 prompt、短输出；
- `p1024_o64`：超长 prompt、短输出；
- `p128_o256`：短 prompt、较长输出，用于观察 decode 影响。

full 使用 5 个 block、2 次重复，因此每个 rate/strategy 有 40 个请求，每个 workload 类别约 10 个样本。quick 只使用一个 block，用于验证链路。

## 指标边界

分析器按 response 读取：TTFT p50/p95、TPOT p50/p95、dispatch lag、llama.cpp `prompt_ms`（prompt evaluation proxy）以及 >1 s/>2 s 的 TTFT tail 比例。它会同时关联已有的 fixed-horizon 平均功率、能耗/token 和 goodput。

`prompt_ms` 不是独立功率轨的 prefill 能耗测量；本实验也不会把整段请求能耗错误分摊到 prompt bucket。若需要 phase-specific 能耗，仍需单独运行 phase diagnostic/profiling protocol。

## 运行

准备 quick：

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_ttft_tail_attribution_nohup.sh quick prepare
```

运行 quick：

```bash
sudo -E bash scripts/active/run_thor_ttft_tail_attribution_nohup.sh quick run
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_ttft_tail_attribution_quick_run_*.log
```

quick 正常后准备并运行 full：

```bash
bash scripts/active/run_thor_ttft_tail_attribution_nohup.sh full prepare
sudo -E bash scripts/active/run_thor_ttft_tail_attribution_nohup.sh full run
```

运行完成后生成 workload-level attribution：

```bash
bash scripts/active/run_thor_ttft_tail_attribution_nohup.sh full analyze
less data/protocol_v2/thor_ttft_tail_attribution_v2/full/TTFT_ATTRIBUTION.md
```

full 仅按 trace duration 估算约 2 小时，实际还会增加启动、drain 和 cooldown。实验使用新的端口和 run directory，不会覆盖此前 frontier/confirmation 数据。

## Full 实测结果

full 已完成 8/8 个聚合 trial，共 320 个 response；所有请求精确完成，最低 stream event coverage 为 0.996，硬件已恢复。完整分析见 `TTFT_ATTRIBUTION.md`。

结果呈现出三个稳定特征：

1. Prompt 长度显著影响 TTFT。以 native dynamic 为例，4 tok/s 下 `p128_o64` 的 TTFT p50/p95 为约 405/9120 ms，`p512_o64` 为约 567/3037 ms，`p1024_o64` 为约 937/5228 ms；而 `p128_o256` 只有约 387/536 ms。
2. Decode-heavy workload 并没有产生同等规模的 TTFT tail。`p128_o256` 的 TPOT 较高，但 TTFT p95 通常明显低于 `p512_o64` 和 `p1024_o64`，因此当前长尾主要指向 prompt evaluation、到达排队或 prefill 调度，而不是 decode 长度本身。
3. 频率策略主要改善 prompt evaluation 和 TPOT 的常规部分，同时降低部分长尾，但不能完全消除排队 tail。4 tok/s 下 edge-relaxed attainment 为 native 90.0%、queue-power minimum 92.5%、低 EMC 90.0%、c3 95.0%；6 tok/s 下分别为 85.0%、90.0%、87.5%、92.5%。

相对于 native，queue-power minimum 的 load-level 能耗/token 约低 2.2%–3.9%，c3 约低 2.0%–3.1%；但这些收益仍然伴随 SLO attainment 下降，不能单独作为端到端优势。`prompt_eval_ms` 是 runtime timing proxy，不是 phase-specific 功率测量，因此下一步若要做严格的 prefill/decode 能效归因，还需要 phase diagnostic 的独立 fixed-work 测量。
