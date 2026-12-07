# Thor 20B fixed-work phase diagnostic

TTFT attribution 已显示 prompt evaluation/排队侧存在明显长尾。本实验切断 serving arrival 和排队因素，使用当前 20B random Q4_K_M 模型做 fixed-work phase diagnostic，分别观察 prefill 和 decode 对频率、功率和能耗的敏感性。

## 配置

- GPU/EMC 主网格：3 个 GPU 点（1116、1359、1575 MHz）× 3 个 EMC 点（2750、3200、4266 MHz），CPU 固定 1458 MHz；
- CPU probe：GPU 1575 MHz、EMC 4266 MHz 下测试 CPU 972/1458/2601 MHz、CPU dynamic cap 和 CAP reference；
- full 共 15 个资源点、4 类 workload、2 次重复，即 120 个 fixed-work blocks；
- workload：128/64、512/64、1024/64、128/256；
- quick 仅测试 512/64 和 5 个代表点。

prefill 定义为 prompt evaluation 加首 token，decode 从首 token 后开始。phase energy 是同一 tegrastats VIN 流在 phase 边界上的粗粒度插值估计，不是 kernel-level 或独立电源轨能耗。短 phase 或 telemetry 样本不足时保留为空，不用估算值填充。

## 运行

先查看 quick 计划，不修改硬件：

```bash
cd /home/wt/energyinfra/Energyinfra-main
bash scripts/active/run_thor_20b_phase_diagnostic_nohup.sh quick plan
```

运行 quick：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_diagnostic_nohup.sh quick sweep
tail -f /home/wt/energyinfra/Energyinfra-main/logs/thor_20b_phase_diagnostic_quick_sweep_*.log
```

quick 通过后运行 full：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_diagnostic_nohup.sh full sweep
```

重建报告：

```bash
bash scripts/active/run_thor_20b_phase_diagnostic_nohup.sh full report
```

如果 sweep 通过 sudo 执行并且报告目录仍由 root 持有，也可以安全地只用 sudo 重建报告；report 阶段不修改硬件：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_diagnostic_nohup.sh full report
```

查看结果：

```bash
less /home/wt/energyinfra/Energyinfra-main/data/protocol_v2/thor_20b_phase_diagnostic_v1/full/RESULTS.md
```

如 sweep 被中断且 `restore_pending.json` 为 true，先恢复：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_diagnostic_nohup.sh full restore
```

## 解释边界

本实验是 phase/frequency attribution，不是原始 EnergyInfra controller 复现，也不是 serving SLO 或 phase-switch policy 的最终验证。它的作用是回答：降低 EMC 是否主要影响 decode，提升 GPU/CPU 是否主要改善 prefill，以及是否存在可用于 phase-aware 控制的分离资源点。只有在 phase 差异稳定、实际时钟读数和 telemetry 完整后，才进入独立的 phase-switch A/B 实验。

## Full 实测结果

full 已完成 120/120 blocks，生成 60 个 workload/频点汇总行；所有 block 完整，decode phase energy coverage 为 60/60。短 prompt 的 prefill phase 通常短于 3 个 telemetry interval，因此 `128/64` 和 `128/256` 的 prefill energy 被正确留空；`512/64` 和 `1024/64` 的 30 个汇总行均具备完整 prefill/decode phase energy 窗口。

相对资源点表现出清晰 trade-off：

- `512/64` 下，dynamic 的 TTFT/TPOT 中位数约为 1052/77.1 ms；`g1575_e4266_c1458_lock` 降至约 953/63.7 ms，但平均功率升至约 89.1 W；低资源 `g1116_e2750_c1458_lock` 功率约 68.9 W，却把 TTFT/TPOT 推高到约 1342/91.9 ms。
- `1024/64` 下，dynamic 的 TTFT/TPOT 约为 2161/76.7 ms、能耗约 9.00 J/token；`g1575_e4266_c1458_lock` 约为 2064/65.2 ms、8.29 J/token；`g1116_e2750_c1458_lock` 虽将功率降至约 66.0 W，但 TTFT/TPOT 约为 2913/95.6 ms，能耗反而升至约 9.22 J/token。
- 对长 prompt，低 EMC/低 GPU 点确实降低 phase power，但延长的 prefill/decode 时间会抵消甚至反转能耗收益；高 GPU/EMC 点更可能改善 SLO 和单位能耗，但不保证降低平均功率。

因此 phase attribution 支持“GPU/EMC 对 prefill 和 decode 的影响不同”，但当前还不能直接推出 phase-switch policy。下一步应只选 `512/64`、`1024/64` 两类可测 prefill workload，做 fixed-work 的 high-prefill/low-EMC-decode paired A/B，并显式计入切换延迟、切换能耗和全请求 SLO。
