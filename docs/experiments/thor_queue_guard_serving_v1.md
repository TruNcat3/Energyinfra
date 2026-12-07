# Thor queue-guard serving v1

This experiment tests a runtime policy that uses the already hardware-validated
`queue_power_min` point when the FIFO backlog is small, and temporarily raises
the device to `max_clock` when queue pressure threatens latency.

The policy is deliberately conservative:

- low-pressure point: GPU 1485 MHz, EMC 4266 MHz, CPU cap 1458 MHz, CPU floor
  486 MHz;
- high-pressure point: the existing MaxClock baseline;
- enter high pressure at two queued requests or 250 ms queue wait;
- keep the high-pressure state for at least 0.5 s;
- release to dynamic only after the queue drains.

This is a workload-serving experiment, not a new static frontier search. It
keeps the same frozen arrival traces, FIFO semantics, full drain and SLO
attainment rule as the queue-aware validation. The new policy is not claimed
as an improvement until the paired hardware run completes.

## Run

```bash
cd /home/wt/energyinfra/Energyinfra-main
sudo -E bash scripts/active/run_thor_queue_guard_serving_nohup.sh run
```

For a completed run, the report can be regenerated with:

```bash
bash scripts/active/run_thor_queue_guard_serving_nohup.sh report
```

The output is written to `data/protocol_v2/thor_queue_guard_serving_v1/`.
