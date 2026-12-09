# 脚本组织

`scripts/active/` 是当前可复现实验入口，按职责分为：

- `prepare_*`：模型、runtime、trace 和协议准备；
- `run_*_nohup.sh`：长时间实验 wrapper，负责权限、日志和 graceful stop；
- `run_*_v1.py`：硬件/serving 实验主程序；
- `analyze_*_v1.py`：离线分析，默认不触碰硬件；
- `compare_*`、`explore_*`：结果比较和探索性分析；
- `select_*_policy_v1.py`：从冻结 summary 离线应用统一 hard/soft SLO 和用户偏好策略；
- `plan_*_serving_v1.py`：把冻结 serving summary 转成按 workload/SLO 的 plan-only 策略计划，校验策略目录和硬件映射，但不触碰硬件；
- `analyze_*_policy_sensitivity_v1.py`：对同一冻结 summary 枚举 hard/soft SLO 和用户偏好，生成策略敏感性矩阵；
- `setup_*`、`verify_*`：环境和运行时检查。

每个新实验至少提供一个配置、prepare/protocol freeze 入口、带日志和 PID 的 run wrapper、report/analyze 入口以及一份 `docs/experiments/` 协议说明。硬件实验脚本必须具备恢复路径；分析脚本必须默认不修改硬件频率。

Thor 的跨协议收口入口为 `active/analyze_thor_unified_evidence_v1.py`。它只读取已完成协议的摘要 CSV，按场景生成 `evidence_rows.csv`、源文件 hash 清单和 Markdown 汇总，不替代各协议的原始 `RESULTS.md`。

Thor P1 定向确认入口为 `active/run_thor_edge_confirmation_nohup.sh`，通过 `serial` 或 `bursty` 模式选择独立 protocol；它只验证既有候选，不重新扫描静态频率表。

`scripts/_legacy/` 仅保留历史入口。新实验不要从 legacy 脚本复制未审计的硬件控制逻辑，应复用当前 `run_energyinfra_v2.py`、Thor protocol 和 runtime manifest 机制。

Stage 1B 可选通过 `--policy-plan <policy_plan.json> --policy-slo <name>`
执行已经离线选择的策略；该 gate 只允许 hard-SLO、且与当前 serving manifest
完全一致的计划进入硬件 runner。
