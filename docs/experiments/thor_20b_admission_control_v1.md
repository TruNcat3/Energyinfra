# Thor 20B admission-control serving

phase-aware full 已表明：降频可以降低峰值功率，但在 saturation/长请求下会牺牲尾延迟。本实验把控制对象改为请求准入，明确区分“需求是否被接纳”和“已接纳请求是否满足 SLO”。

## 关键指标

- `acceptance_rate`：accepted / offered；
- `attainment_accepted`：满足 SLO 的 accepted 请求 / accepted 请求；
- `attainment_demand`：满足 SLO 的 accepted 请求 / 全部需求；
- `goodput_tps`：满足 SLO 的输出 token / trace duration；
- 平均功率、峰值功率、完成请求的能耗/token；
- rejected 请求必须保留在 demand 分母中，不能静默删除。

quick trace 提供约 21 output token/s 的过载需求，包含 512/512 长请求和 64/64 短请求。策略包括原生/平衡 baseline、token-budget admission 和 short-request admission。

## 运行

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_admission_control_nohup.sh quick run
```

查看日志：

```bash
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_20b_admission_control_quick_run_*.log
```

quick 结果满足基本完整性后，再运行 full：

```bash
sudo -E bash scripts/active/run_thor_20b_admission_control_nohup.sh full run
```

只有同时满足最低 acceptance rate 和 accepted-request SLO attainment 的策略，才会进入 admission-control Pareto 集。该实验不把 rejection 当作性能成功，而是把它作为显式服务质量代价。

## Full 结果

full 共完成 18 个 trial（6 个策略 × 3 repeats），所有 accepted 请求精确完成，telemetry gap count 为 0，最大观测 gap 约 0.258 s。

| 策略 | Acceptance | Accepted relaxed-2s SLO | Demand relaxed-2s SLO | Goodput | 平均功率 | 能耗/token |
|---|---:|---:|---:|---:|---:|---:|
| Native admit-all | 100% | 8.3% | 8.3% | 0.53 tok/s | 76.79 W | 3.6006 J |
| Balanced admit-all | 100% | 16.7% | 16.7% | 1.07 tok/s | 72.02 W | 3.9320 J |
| Balanced 1024-token budget | 83.3% | 50.0% | 41.7% | 6.40 tok/s | 65.29 W | 5.1034 J |
| Balanced 576-token budget | 50% | 83.3% | 41.7% | 10.13 tok/s | 63.63 W | 5.9681 J |
| Memory-aware 576-token budget | 50% | 0% | 0% | 0 tok/s | 47.64 W | 6.8741 J |
| Balanced short-only | 66.7% | 100% | 66.7% | 4.27 tok/s | 42.61 W | 9.9939 J |

当前 21.33 token/s 过载需求下，没有策略同时达到 95% accepted SLO、50% acceptance 和 95% demand-level SLO。`balanced_short_only` 是 accepted-request SLO 的 Pareto 点，但它通过拒绝全部长请求换取结果；因此它证明了“受控降级/负载舍弃”的收益边界，而不是完整服务能力提升。下一步应对 offered rate 做 frontier sweep，报告在不同需求强度下的 acceptance-goodput-SLO-power 曲线。
