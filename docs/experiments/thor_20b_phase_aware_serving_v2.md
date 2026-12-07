# Thor 20B phase-aware serving v2

这是对 v1 overload diagnostic 的修正版。v1 的请求间隔只有 15--20 秒，512/512 请求在固定 arrival horizon 外完成，适合暴露 saturation 排队，但不适合把 phase-aware 能效和 SLO 混在一起解释。v2 使用 completion-safe spacing，先测 prefill/decode 阶段控制本身。

## 协议

- 20B dense random-weight Q4_K_M；
- short request：64/64；long request：512/512；
- `mixed_serial_safe`：短请求、长请求、短请求，长请求前后留出足够完成时间；
- `long_serial_safe`：两个长请求，间隔 90 秒；
- 6 个策略：原生动态、balanced、memory-aware，以及 3 个 prefill/decode phase-aware 策略；
- SLO：1.5 s / 75 ms 和 2 s / 100 ms；
- `comparable_fixed_horizon` 必须为 true 才能用于正式能效比较。

## 运行

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_phase_aware_v2_nohup.sh quick run
```

quick 通过后再运行 full：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_aware_v2_nohup.sh full run
```

报告：

```bash
bash scripts/active/run_thor_20b_phase_aware_v2_nohup.sh quick report
```

v2 结果只回答 phase-aware 是否有独立收益；saturation admission-control 将另用 accepted/rejected/goodput 指标评估，不能把 overload trace 的超时请求从 SLO 分母中删除。
