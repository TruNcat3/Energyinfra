# Thor 多规模模型 interactive TTFT 复测

多规模 long trace 的结果表明，`tpot_only / 75 ms` 下四档模型都能通过 TPOT，但 TTFT p95 会随模型规模显著放大。因此本实验在相同模型和相同策略集合上加入 `interactive_1s` 约束，并降低到达压力，避免把明显过载误判为硬件调频收益。

模型相关的 workload 集合遵循 pilot 可行域：1.5B/3B 使用 64/64、512/512、2048/128；7B/14B 只使用 64/64、512/512，因为它们在 pilot 的 interactive TTFT 场景下已经无法保证 2048/128。

## 准备轨迹

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_model_scale_ttft_nohup.sh prepare
```

## 运行

```bash
sudo -E bash scripts/active/run_thor_model_scale_ttft_nohup.sh run
```

结果目录为 `data/protocol_v2/thor_model_scale_ttft_serving_v1/{1p5b,3b,7b,14b}/`。重点观察：满足 TTFT 和 TPOT 的策略是否仍能同时降低能耗/token；如果 7B/14B 全部 infeasible，则下一阶段转向容量、并发和 admission control，而不是继续压低频率。
