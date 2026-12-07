# Thor 20B phase-switch attribution and long-decode follow-up

当前 20B phase-switch A/B 已证明：切换成功率为 100%，但首 token 后切换的 p95 延迟约 120 ms，导致 phase-aware 策略在 `output=64` 时无法形成满足 SLO 的 Pareto 点。本实验将问题拆成两个可验证假设：

1. 切换损失主要来自硬件控制插入路径，而不是 decode 频率本身；
2. 当 decode token 数增加到 256 时，低 EMC 的 decode 节能能够摊薄一次切换成本。

## A. 精确 token 的切换归因

`thor_20b_phase_switch_attribution_v1.json` 复用精确 token gate runner，prefill 固定为 GPU 1575 / EMC 4266 / CPU 1458，比较：

- 不切换；
- 切换到同一点，隔离“切换调用自身”的成本；
- 切换到平衡点 GPU 1359 / EMC 3200；
- 切换到低 EMC 点 GPU 1116 / EMC 2750；
- 高 GPU / 平衡 EMC。

它记录 TTFT、TPOT、首个 ITL、切换延迟、恢复延迟、逐请求能耗和配对 95% CI。该实验是控制路径归因，不替代 serving 结果。

Quick：`512/256`、4 个候选、1 次重复；Full：`512/256` 与 `1024/256`、5 个候选、5 次重复，共 50 个 block。

运行：

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_phase_switch_attribution_nohup.sh quick run
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_20b_phase_switch_attribution_quick_run_*.log
```

Quick 完成后再运行：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_attribution_nohup.sh full run
```

## B. 长 decode serving 验证

`thor_20b_phase_switch_long_decode_v1.json` 沿用当前 serving v3 runner，仅将输出长度扩展到 256：

- `long_512_o256`；
- `long_1024_o256`；
- 每条 trace 3 个串行请求，间隔 40 秒；
- 对照原生动态、静态平衡、静态高频、high→balanced、high→low EMC；
- SLO 同时报告 1.5 s/75 ms、2 s/100 ms 和探索性 3.5 s/110 ms。

运行：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_long_decode_nohup.sh quick run
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_20b_phase_switch_long_decode_quick_run_*.log
```

Quick 通过后：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_switch_long_decode_nohup.sh full run
```

## 判定逻辑

- 如果 `same_point_switch` 已产生明显首 ITL/TPOT 额外延迟，则当前首 token 回调路径是主要问题，后续应改为异步或请求边界外切换；
- 如果 `same_point_switch` 成本很小，但低 EMC 的 TPOT 仍明显恶化，则问题在 decode 频率/内存带宽工作点；
- 如果 256 token 下 phase 策略的能耗/token 和功率改善扩大，同时满足 3.5 s/110 ms，则说明收益需要长 decode 才能显现；
- 任何只降低峰值功率但不满足完整性、TPOT 或 TTFT 约束的结果，都不作为可行 Pareto 点。

质量范围仍是随机权重固定输出的系统测量，不包含模型质量结论。

## 已完成的 quick/full 归因结果

归因 full 已完成 50/50 个 block，硬件已恢复。`same_point_switch` 的切换中位数约 4.2--4.6 ms；平衡/低 EMC 切换约 23--28 ms，首个 ITL p95 则分别上升到约 121--137 ms。由此可见，serving A/B 中约 100--120 ms 的 phase-switch tail 不能简单归因于 sysfs 写入本身，还需要继续拆分服务端流式回调、CUDA 调度和硬件切换后的首个 decode 间隔。

归因结果中 `1024/256 + same_point_switch` 的配对能耗置信区间偶然略低于零，但它与 `no_switch` 使用相同硬件工作点，只能作为测量噪声/控制组结果，不能作为优化收益；报告逻辑已将该控制组排除在 energy gate 之外。

长 decode quick 已完成 10/10 个试验点。`512/256` 下 high→low EMC 的峰值功率比原生动态低约 18.5%，但能耗仍高约 0.4%，TPOT p95 约 103.9 ms；`1024/256` 下能耗高约 3.0%。这说明长 decode 可能扩大峰值功率差异，但尚未证明 phase switching 能降低总能耗，需 full 重复确认。

随后 long-decode full 已完成 30/30 个试验点，所有请求均完整完成且硬件已恢复。结果修正了 quick 的不确定性：

- `1024/256 + high→low EMC`：相对原生动态能耗下降约 0.52%，峰值功率下降约 21.1%，TTFT p95 为 3370 ms，TPOT p95 为 105.1 ms；在探索性 `3.5 s/110 ms` SLO 下可行；
- `1024/256 + high→balanced`：能耗基本持平（+0.07%），峰值功率下降约 14.9%，TPOT p95 为 92.8 ms，在同一探索性 SLO 下可行；
- `512/256` 下 phase-aware 点仍没有能耗优势，且 TTFT p95 约 2127--2164 ms，不能满足 `2 s/100 ms`，但可在 `3.5 s/110 ms` 下进行多目标比较；
- 没有策略满足 `1.5 s/75 ms`，说明该 SLO 对当前 20B Thor 长上下文配置过于严格。

因此目前已经出现一个小幅但可复现的多目标结果：对于长 prompt、长 decode、放宽的边端长上下文 SLO，降低 decode EMC 可以用约 0.5% 的总能耗收益换取约 21% 的峰值功率收益。下一步应在 `GPU=1116/1359`、`EMC=2750/3200` 附近做局部细搜，并将 phase-switch 控制路径从首 token 流回调中移出，以争取把 TPOT 从约 105 ms 降到 100 ms 以下。

## 下一轮：局部 GPU/EMC 网格

`thor_20b_phase_switch_local_grid_v1.json` 针对上述区域加入静态点和 phase-aware 点的成对对照：

- 静态：`(1116,2750)`、`(1116,3200)`、`(1359,2750)`、`(1359,3200)`；
- phase-aware：高 prefill 到上述 decode 点；
- 保留原生动态和高频点作为两端基线；
- 同时报告 `3.5s/100ms` 与 `3.5s/110ms`，区分“低 EMC 降峰值”与“真正满足 TPOT”的边界。

runner 现在额外记录 `first_decode_gap_ms`，即首个输出事件到下一个输出事件的间隔，用于区分硬件切换耗时和服务端首个 decode tail。

## 局部网格 full 结果

局部网格已完成 60/60 个试验点，所有请求完整完成且硬件已恢复。最有价值的点是：

- `1024/256 + high→GPU1116/EMC3200`：相对原生动态，能耗下降约 0.47%，峰值功率下降约 15.3%，TTFT p95 为 3339 ms，TPOT p95 为 96.8 ms；在 `3.5s/100ms` 和 `3.5s/110ms` 下均可行；
- `1024/256 + high→GPU1116/EMC2750`：能耗下降约 0.37%，峰值功率下降约 21.4%，但 TPOT p95 为 104.7 ms，只能满足 `3.5s/110ms`；
- `1024/256 + high→GPU1359/EMC2750`：峰值功率下降约 20.1%，但能耗增加约 0.68%，TPOT p95 为 101.3 ms；
- `512/256` 下，局部 phase-aware 点没有能耗优势，原生动态仍是最稳的能效基线。

这说明局部搜索不是没有收益，而是存在较窄的折中区域：GPU 1116 MHz 配 EMC 3200 MHz 比 GPU 1116/EMC 2750 更容易把 TPOT 压到 100 ms 内，同时保留约 15% 的峰值功率下降。下一步将只围绕这个候选做 5--10 次重复的确认，并加入低并发混合负载，检验它是否能从串行固定 trace 推广到实际边端 serving。

确认实验配置见 `thor_20b_phase_switch_confirmation_v1.json`：保留原生动态、静态 `1116/3200`、phase `high→1116/3200` 和 phase `high→1116/2750` 四个策略，使用纯 `1024/256` 目标 trace 与 `512/1024` 交替的 mixed serial trace。quick 为 8 个试验点，full 为 32 个试验点、每点 4 次重复。

### 4-repeat v1 confirmation（历史记录）

确认 full 已完成 32/32 个试验点，所有请求完整完成且硬件已恢复。以下数字属于 v1 探索记录，当前主结论以文末 8-repeat v2 为准：

- mixed `512/256 + 1024/256` trace：`high→GPU1116/EMC3200` 相对原生动态能耗下降约 1.83%，峰值功率下降约 16.1%，TTFT p95 为 2876 ms，TPOT p95 为 96.7 ms，在 `3.5s/100ms` 下可行；
- 目标 `1024/256` trace：同一点能耗下降约 0.19%，峰值功率下降约 12.3%，TTFT p95 为 3194 ms，TPOT p95 为 96.7 ms，在 `3.5s/100ms` 下可行；
- `high→GPU1116/EMC2750` 虽然峰值功率下降约 18.5--19.3%，但 TPOT p95 约 104.8--105.1 ms，只能在 `3.5s/110ms` 下可行；
- 静态 `GPU1116/EMC3200` 在 mixed trace 能耗下降约 1.12%，但目标 1024 trace 的 TTFT p95 达到 3893 ms；高频 prefill 是恢复长 prompt TTFT、同时保留 decode 能效的关键。

因此当前 Thor 20B 的可复现候选已经从“可能有效”提升为“在特定长上下文边端 SLO 下稳定有效”：高频 prefill → `GPU1116/EMC3200` decode，同时获得约 1.8% mixed-trace 能耗收益、约 16% 峰值功率收益和小于 100 ms 的 TPOT。该结论仍属于随机权重系统测量，后续需要在真实权重或至少不同随机种子上做外部有效性验证。

由于当前根分区仅剩约 2.3 GiB，无法安全再生成一个约 11 GiB 的 20B 随机种子模型。本轮外部有效性改用仓库中已有的 Qwen2.5-14B Q4 随机模型，保持同一 Thor 硬件配置、同一 workload、同一候选策略和同一 SLO 协议；这不是 20B 同种子复现，而是跨模型规模的系统外部验证。

14B 外部验证配置为 `thor_14b_phase_switch_external_v1.json`，quick 8 个试验点，full 16 个试验点。只有当 14B 上仍能观察到相同的候选排序和功率/能耗折中，才将该方法表述为跨模型规模的系统规律。

14B 外部验证 full 已完成 16/16 个试验点，所有请求完整完成且硬件已恢复：

- mixed trace 中 `high→GPU1116/EMC3200` 相对原生动态能耗下降约 1.0%，峰值功率下降约 12.9%，TPOT p95 为 77.1 ms；
- 1024/256 trace 中同一点能耗约增加 0.55%，但峰值功率下降约 11.4%，TTFT p95 为 2517 ms，仍明显优于静态 GPU1116/EMC3200 的 2887 ms；
- mixed trace 中 `high→GPU1116/EMC2750` 能耗下降约 0.53%、峰值功率下降约 18.8%，但整体不如 3200 EMC 点的能效/延迟折中；
- 14B 上所有候选在 `3.5s/100ms` 下均可行，因此该模型不能单独证明 20B 的 SLO 边界，但可以支持“高 prefill、较低 decode 资源、EMC 3200 更平衡”的跨规模趋势。

结论需要分层表述：`high→GPU1116/EMC3200` 是 20B 上的主要候选，在 14B mixed trace 上也保留能效优势；但收益大小和最优策略仍依赖模型规模与 prompt/decode 组成，不能宣称一个固定频率点对所有模型普适最优。

## 8-repeat confirmation 更新

随后完成的 `thor_20b_phase_switch_confirmation_v2` 将 20B confirmation 扩展到 8 次重复、64 个 full trial，所有请求完整完成且硬件已恢复。该结果覆盖同样的 `mixed_long_serial` 和 `target_1024_o256_serial` trace，并应作为当前 20B 主证据，v1 的 4-repeat 结果仅保留为早期探索记录。

- mixed trace 的 `high→GPU1116/EMC3200`：相对 native dynamic 能量约 **-0.86%**，峰值功率约 **-16.86%**，TTFT p95 为 3195.7 ms，TPOT p95 为 96.3 ms；8 个重复的配对能量变化全部为负，95% 配对 t 区间约为 `[-1.26%, -0.46%]`。
- target `1024/256` 的同一点：能量约 **+0.01%**，峰值功率约 **-13.26%**，TTFT p95 为 3148.9 ms，TPOT p95 为 97.1 ms；能量配对区间跨过零，因此这里只保留功率 Pareto 结论，不宣称能量收益。
- `high→GPU1116/EMC2750` 在 mixed trace 的峰值功率约下降 21.75%，但 TPOT p95 为 104.6 ms，只能满足 `3.5s/110ms`；在 target trace 上能量约增加 0.86%。
- 静态 `GPU1116/EMC3200` 的平均能量下降并没有转化为稳定可行点：mixed trace 的全重复达标率只有 2/8，target trace 为 3/8，TTFT 尾延迟是主要问题。

因此，8-repeat 结果把结论收紧为：phase-aware `high prefill → GPU1116/EMC3200` 在 mixed 长上下文低并发 trace 上具有小幅但统计上更稳定的能量收益，同时显著降低峰值功率；在单一固定长 prompt 上主要体现为峰值功率收益。下一步不再重复同一静态 confirmation，而是验证不同 think-time、低并发 mixed arrival 和请求边界切换路径。
