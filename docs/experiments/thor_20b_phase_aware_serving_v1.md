# Thor 20B phase-aware serving

20B Stage 1B full 已显示：edge-light 下联合并行/硬件策略可以降低约 18% 的功率和单位 token 能耗，但 saturation 下没有策略达到 95% 的 SLO attainment。本实验先隔离 prefill/decode 阶段切换，验证阶段感知控制是否能保留 prefill 延迟、降低长 decode 的功率，再进入并发 admission control。

## 实验边界

- 模型：20B dense random-weight Q4_K_M，仅用于系统行为比较；
- workload：64/64 短请求和 512/512 长请求；
- traces：混合短/长请求和长请求 burst；
- 策略：原生动态、静态 balanced/memory-aware、high-prefill 到 balanced/memory-aware decode；
- SLO：interactive 1.5 s / 75 ms，relaxed 2 s / 100 ms；
- 阶段切换只在顺序 trace 中进行，避免多个请求同时触发全局频率写入。

## 运行

quick：

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_20b_phase_aware_nohup.sh quick run
```

full：

```bash
sudo -E bash scripts/active/run_thor_20b_phase_aware_nohup.sh full run
```

长 full trace 默认允许 5 s 的 telemetry sample gap，但结果会保留实际最大 gap；quick 保持 0.5 s 严格门控。报告阶段不需要 sudo：

```bash
bash scripts/active/run_thor_20b_phase_aware_nohup.sh quick report
```

## 下一阶段

如果 phase-aware 在长 decode 上有效，再建立带显式 rejection/accepted-goodput 指标的并发 admission-control 实验。不能把被拒绝请求从 SLO 分母中静默删除；可行性必须同时报告 acceptance rate、SLO attainment、goodput、功率和能耗/token。
