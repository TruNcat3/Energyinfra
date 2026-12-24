# Thor 复现实验指南

## 1. 权限边界

准备、报告和离线分析使用普通用户；真实硬件 run 使用 root。这样可以避免把整个仓库和结果目录写成 root-owned。

```bash
cd /home/wt/energyinfra/Energyinfra-main
source .venv-thor/bin/activate
```

如果历史 sudo 实验导致新目录没有写权限，应先处理目标目录 owner，不要对整个仓库执行无差别 `chmod -R 777`。

## 2. 串行边端协议

```bash
bash scripts/active/run_thor_edge_interactive_think_nohup.sh full prepare
sudo -E bash scripts/active/run_thor_edge_interactive_think_nohup.sh full run
bash scripts/active/run_thor_edge_interactive_think_nohup.sh full report
bash scripts/active/run_thor_edge_interactive_think_nohup.sh full analyze
```

协议固定 10 个 workload 请求，每个请求间隔 30 秒，使用同一组 P1/P2 策略，full 为 3 次重复。它用于单用户低并发，不代表 bursty 或 P8 capacity。

## 3. bursty 低并发协议

```bash
bash scripts/active/run_thor_edge_low_concurrency_nohup.sh full prepare
sudo -E bash scripts/active/run_thor_edge_low_concurrency_nohup.sh full run
bash scripts/active/run_thor_edge_low_concurrency_nohup.sh full report
bash scripts/active/run_thor_edge_low_concurrency_nohup.sh full analyze
```

该协议包含低平均输出速率和短时突发，结果应标记为 bursty edge，而不是 pure single-user。

## 4. 日志和恢复

启动命令会输出 PID、日志和 graceful stop 命令：

```bash
tail -f logs/<run-log>.log
sudo kill -TERM <pid>
```

优先使用脚本输出的 supervisor PID。中断后必须确认硬件已经恢复 dynamic 状态，再开始下一组测试。

## 5. 常见故障

| 现象 | 含义 | 处理 |
|---|---|---|
| `PermissionError` | 结果目录由 root 创建 | 修复目标目录 owner，或使用新的用户可写 run-dir |
| `fixed-work integrity gate failed` | stream 事件或 stop frame 不完整 | 不纳入结果，检查 runtime/server 日志 |
| `Telemetry sample gap exceeds protocol limit` | tegrastats 采样间断 | 检查后台进程、采样间隔和负载；不要静默删除该 trial |
| `llama-server startup timed out` | 服务未在期限内就绪 | 检查对应的 `server_logs/`。如果停在 `loading model`，先核对模型路径和所在文件系统 |
| `Telemetry sample gap exceeds protocol limit` | 遥测进程被系统或 GPU profiler 暂停 | 检查 `ncu`、Nsight Compute、`TreeLauncher` 和其他 GPU profiling 进程。结束后只续跑没有结果文件的任务，不要把失败 trial 纳入汇总 |
| `KeyError` in report | config 与 runner schema 不一致 | 创建新 protocol 目录并补齐配置字段 |
| `lock failed` on EMC | 当前 Thor EMC 接口不接受目标值 | 使用已验证的 EMC 候选，记录 actual/configured 值 |

### 20B 容量实验的本地暂存与续跑

NAS 保存原始归档。运行前用普通用户把 Q4 模型暂存到本机 NVMe，给临时副本预留至少 11 GiB 可用空间。当前模型有 11,621,351,008 字节，在 100 Mb/s 链路上完整冷读一次至少约 930 秒，超过单次 180 秒的启动期限。页缓存会影响后续加载时间。

```bash
mkdir -p logs
log="logs/thor_stage_20b_$(date +%Y%m%d_%H%M%S)_$$.log"
nohup .venv-thor/bin/python -u scripts/active/thor_model_storage_v1.py \
  stage --model qwen25_20b_q4 >"$log" 2>&1 </dev/null &
printf 'PID %s  Log %s\n' "$!" "$log"
ls -lah models/staged/qwen25_20b_q4/
tail -f "$log"
```

复制时可以重复运行 `ls -lah` 查看隐藏临时文件的大小。等待日志出现 `"status": "staged"` 再启动实验。

`stage` 按归档清单校验 SHA-256，缺少对应记录时读取归档计算校验值。通过校验后才把临时文件替换到目标路径，保留原文件修改时间。复制失败时原路径和 NAS 归档保持不变。v3 的 `run` 会在后台启动前检查冻结路径，拒绝模型软链接和 NFS、SMB 等网络挂载。

v3 的 `run` 还会检查整台 Thor 上的 GPU profiler。检测到 Nsight Compute 或其子进程时会在硬件控制前退出，避免 profiler 影响 VIN 采样和 CUDA 调度。

如果 v3 的 `refine` 已准备好，先确认上次日志有 `hardware_restored`，再确认模型内容、路径、大小和修改时间与原实验一致。直接续跑即可，已有的有效结果会保留。

```bash
sudo -E bash scripts/active/run_thor_slo_capacity_frontier_saturation_v3_nohup.sh run refine
```

如果校验失败，先检查归档清单和冻结协议。更换权重时另建实验目录。记录各阶段的存储位置，模型加载和预热发生在请求计量窗口之前。

## 6. 发布前检查

报告发布前应同时保存 config、runtime manifest、trace hash、trial 数量、重复次数、失败数、Power、Energy/token、TTFT、TPOT、SLO 规则和 hardware restored 记录。
