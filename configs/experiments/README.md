# Experiment manifests

实验 manifest 是连接平台、模型、工作负载、策略、遥测和输出目录的最小可复现
单位。一个新实验应至少声明：

1. `platform` / `hardware_config` 和系统版本指纹；
2. `model`、runtime manifest、量化和 provenance；
3. workload/trace 及其冻结哈希；
4. strategies、SLO profiles、repeats 和 required attainment；
5. `measurement`、输出目录和恢复策略。

可以使用 `base_config` 继承旧配置，但当前兼容层采用浅合并语义。若修改嵌套字段，
请在子配置中显式给出完整嵌套对象，并创建新的版本号。

多目标 serving 计划使用
`thor_multiobjective_serving_plan_v1.json`：它同时引用冻结 summary、serving
策略目录和多目标偏好，不包含硬件写入。计划生成后，实际 runner 仍需重新校验
策略名、硬件点和 batch/ubatch/parallel，再进入 root 权限的执行阶段。

`thor_policy_confirmation_saturation_v1.json` 是 saturation-only 的三重复确认
配置，用于在 `interactive` SLO 下验证选中的 serving 策略；它避免 full preset
中其他负载没有 hard-SLO 候选而阻塞策略 gate。

