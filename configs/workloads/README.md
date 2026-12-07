# Workload manifests

工作负载 manifest 描述 prompt/output token bucket、到达过程、并发度、think-time、
batch/ubatch/parallel 以及 trace 冻结哈希。`prepare` 生成的 trace 是实验输入，
`run` 阶段不得临时改变长度、顺序或请求数。

报告必须同时给出 workload 身份、完成请求数、拒绝/超时数和 SLO 分母；不能只报告
已完成请求的平均功率或能量/token。

