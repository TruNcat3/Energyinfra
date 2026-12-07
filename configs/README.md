# 配置文件组织

配置目录按“平台 / 模型 / 工作负载 / 实验身份”分层。目录中的 README 是
schema 约定，不替代具体配置文件；实验使用的 JSON/YAML 仍然是结果身份的一部分。

| 路径 | 作用 |
|---|---|
| `platform*.yaml` | 平台和频率接口描述 |
| `power_modes.yaml` | 电源模式和硬件策略 |
| `models/` | 模型路径、provenance 和精度 |
| `experiments/` | 可复现实验身份、trace、策略和输出目录 |
| `slo*.yaml/json` | SLO、重复和达标规则 |

## 分层目录

| 目录 | 内容 | 变更规则 |
|---|---|---|
| `platforms/` | 平台能力、sysfs/debugfs 路径和版本指纹 | 平台适配变更创建新 profile/version |
| `models/` | 模型路径、参数规模、量化、随机种子和 provenance | 模型文件不提交 Git；manifest 必须保留哈希 |
| `workloads/` | trace 生成参数、请求长度、到达过程和冻结协议 | frozen trace 生成后不可原地修改 |
| `experiments/` | 小型实验 manifest，引用上述身份并声明输出目录 | 协议变化创建新的 `vN` 和 run directory |

当前历史配置仍保留在 `configs/` 根目录，作为兼容输入；新实验优先放入对应
子目录。迁移期间不移动已用于生成结果的文件，避免改变旧实验的相对路径和哈希。

实验配置使用 `<platform>_<scenario>_<purpose>_v<N>.json`。配置一旦用于生成 frozen trace，不应原地修改；协议变化应创建新版本和新 output directory。

Thor serving 配置至少需要明确 hardware config、runtime manifest、model path、workload mix、arrival mode、batch、ubatch、parallel、repeats、telemetry 规则和 SLO 规则。

配置是实验身份的一部分。不要只在 shell 命令行中覆盖关键频率或 SLO，否则结果无法审计。
