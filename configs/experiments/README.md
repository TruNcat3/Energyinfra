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

