# Platform manifests

平台 manifest 描述硬件身份和可写控制面，不描述某一次实验的策略。至少应记录：

- board / SoC / 系统版本和内核版本；
- GPU、EMC、CPU policy 的可用频率与控制 governor；
- tegrastats 电源 rail、采样间隔和最大允许 sample gap；
- debugfs/sysfs 路径、root 要求以及恢复方式。

Thor 当前仍使用 `configs/platform_thor.yaml` 及其兼容路径；迁移到此目录时只做
manifest 重定位，不改变能力值和实验结果。

