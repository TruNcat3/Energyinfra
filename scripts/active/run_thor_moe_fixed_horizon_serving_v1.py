#!/usr/bin/env python3
"""Validate Thor MoE/DVFS candidates with fixed arrival traces and horizons."""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import fcntl
import hashlib
import json
import os
import random
import signal
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from run_energyinfra_v2 import Hardware, Power, atomic
from run_thor_moe_placement_power_v1 import fmt, percentile, release_ownership
from run_thor_moe_runtime_gate_v1 import (
    file_hash,
    load,
    resolve,
    run_request,
    start_server,
    stop_server,
)


def object_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def wait_until(target: float) -> None:
    while True:
        remaining = target - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 0.05))


def peak_power(power: Power, start: float, end: float) -> float | None:
    with power.lock:
        values = [value for timestamp, value in power.samples if start <= timestamp <= end]
    return max(values) if values else None


def load_rows(journal: Path) -> dict[tuple[str, str, int], dict[str, Any]]:
    rows: dict[tuple[str, str, int], dict[str, Any]] = {}
    if not journal.exists():
        return rows
    for line in journal.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        rows[(row["strategy"], row["trace"], int(row["repeat"]))] = row
    return rows


def append_row(journal: Path, row: dict[str, Any]) -> None:
    with journal.open("a") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def request_worker(
    url: str,
    epoch: float,
    request_id: int,
    request: dict[str, Any],
    workloads: dict[str, Any],
    seed: int,
    timeout: float,
) -> dict[str, Any]:
    scheduled = epoch + float(request["scheduled_time_s"])
    wait_until(scheduled)
    dispatched = time.monotonic()
    workload_name = request["workload"]
    workload = {"name": workload_name, **workloads[workload_name]}
    result = run_request(url, workload, seed, timeout)
    ended = time.monotonic()
    dispatch_lag_ms = (dispatched - scheduled) * 1000.0
    ttft = result.get("ttft_ms")
    return {
        "request_id": request_id,
        "workload": workload_name,
        "scheduled_time_s": request["scheduled_time_s"],
        "dispatch_lag_ms": dispatch_lag_ms,
        "ttft_end_to_end_ms": None if ttft is None else dispatch_lag_ms + float(ttft),
        "end_to_end_ms": (ended - scheduled) * 1000.0,
        "completed_monotonic": ended,
        **result,
    }


def run_trace(
    url: str,
    trace: dict[str, Any],
    workloads: dict[str, Any],
    seed: int,
    timeout: float,
    power: Power,
    measurement: dict[str, Any],
) -> dict[str, Any]:
    power.wait_after(time.monotonic())
    epoch = time.monotonic() + float(measurement["launch_lead_s"])
    requests = trace["requests"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(requests)) as executor:
        futures = [
            executor.submit(
                request_worker, url, epoch, request_id, request, workloads,
                seed + request_id * 7919, timeout,
            )
            for request_id, request in enumerate(requests)
        ]
        responses = [future.result() for future in concurrent.futures.as_completed(futures)]
    responses.sort(key=lambda item: item["request_id"])
    horizon = epoch + float(trace["duration_s"])
    wait_until(horizon)
    drain_end = max(horizon, max(response["completed_monotonic"] for response in responses))
    minimum_samples = int(measurement["minimum_samples"])
    fixed = power.energy(epoch, horizon, minimum_samples)
    drained = power.energy(epoch, drain_end, minimum_samples)
    completed_by_horizon = sum(
        response["completion_exact"] and response["completed_monotonic"] <= horizon
        for response in responses
    )
    total_tokens = sum(int(response["output_tokens"]) for response in responses if response["completion_exact"])
    for response in responses:
        response.pop("completed_monotonic", None)
    return {
        "trace_sha256": object_hash(trace),
        "duration_s": trace["duration_s"],
        "offered": len(requests),
        "completed_exact": sum(bool(response["completion_exact"]) for response in responses),
        "completed_by_horizon": completed_by_horizon,
        "comparable_fixed_horizon": completed_by_horizon == len(requests),
        "output_tokens": total_tokens,
        "fixed_total_energy_j": fixed["total_energy_j"],
        "fixed_avg_power_w": fixed["avg_power_w"],
        "fixed_peak_power_w": peak_power(power, epoch, horizon),
        "fixed_energy_per_output_token_j": None if total_tokens <= 0 else fixed["total_energy_j"] / total_tokens,
        "with_drain_total_energy_j": drained["total_energy_j"],
        "with_drain_duration_s": drain_end - epoch,
        "telemetry_observed_max_gap_s": max(
            fixed["telemetry_observed_max_gap_s"], drained["telemetry_observed_max_gap_s"]
        ),
        "responses": responses,
    }


def aggregate_rows(
    rows: list[dict[str, Any]],
    expected_repeats: int,
    slos: list[dict[str, Any]],
    required_attainment: float,
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["strategy"], row["trace"])].append(row)
    aggregates: list[dict[str, Any]] = []
    scalar_metrics = [
        "fixed_total_energy_j", "fixed_avg_power_w", "fixed_peak_power_w",
        "fixed_energy_per_output_token_j", "with_drain_total_energy_j",
        "temperature_max_c",
    ]
    for (strategy, trace), group in sorted(groups.items()):
        first = group[0]
        responses = [response for row in group for response in row["responses"]]
        item: dict[str, Any] = {
            "strategy": strategy,
            "trace": trace,
            "placement": first["placement"],
            "hardware_id": first["hardware_id"],
            "repeats": len(group),
            "expected_repeats": expected_repeats,
            "complete": len(group) == expected_repeats,
            "fixed_horizon_success_rate": statistics.fmean(
                row["completed_by_horizon"] / row["offered"] for row in group
            ),
            "p95_ttft_end_to_end_ms": percentile(
                [float(response["ttft_end_to_end_ms"]) for response in responses], 0.95
            ),
            "p95_tpot_ms": percentile(
                [float(response["tpot_ms"]) for response in responses], 0.95
            ),
            "p95_dispatch_lag_ms": percentile(
                [float(response["dispatch_lag_ms"]) for response in responses], 0.95
            ),
        }
        for metric in scalar_metrics:
            values = [float(row[metric]) for row in group if row.get(metric) is not None]
            item[f"mean_{metric}"] = statistics.fmean(values) if values else None
            item[f"p95_{metric}"] = percentile(values, 0.95) if values else None
        for slo in slos:
            passed = sum(
                response["completion_exact"]
                and float(response["tpot_ms"]) <= float(slo["tpot_ms"])
                and float(response["ttft_end_to_end_ms"]) <= float(slo["ttft_ms"][response["workload"]])
                for response in responses
            )
            attainment = passed / len(responses)
            item[f"attainment_{slo['name']}"] = attainment
            item[f"feasible_{slo['name']}"] = bool(
                item["complete"]
                and item["fixed_horizon_success_rate"] == 1.0
                and attainment >= required_attainment
            )
        aggregates.append(item)
    baselines = {
        row["trace"]: row for row in aggregates if row["strategy"] == "native_dynamic_gpu"
    }
    for row in aggregates:
        baseline = baselines.get(row["trace"])
        for metric in ("fixed_total_energy_j", "fixed_avg_power_w", "fixed_peak_power_w"):
            value = row.get(f"mean_{metric}")
            reference = None if baseline is None else baseline.get(f"mean_{metric}")
            row[f"{metric}_delta_vs_native_pct"] = (
                None if value is None or reference in (None, 0)
                else (value / reference - 1.0) * 100.0
            )
    return aggregates


def dominates(left: dict[str, Any], right: dict[str, Any]) -> bool:
    keys = (
        "mean_fixed_total_energy_j", "mean_fixed_avg_power_w", "mean_fixed_peak_power_w",
        "p95_ttft_end_to_end_ms", "p95_tpot_ms",
    )
    return all(left[key] <= right[key] for key in keys) and any(left[key] < right[key] for key in keys)


def analyze(
    aggregates: list[dict[str, Any]], slos: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    frontiers: list[dict[str, Any]] = []
    winners: list[dict[str, Any]] = []
    for slo in slos:
        for trace in sorted({row["trace"] for row in aggregates}):
            feasible = [
                row for row in aggregates
                if row["trace"] == trace and row[f"feasible_{slo['name']}"]
            ]
            frontier = [
                row for row in feasible
                if not any(dominates(other, row) for other in feasible if other is not row)
            ]
            frontiers.append({
                "slo": slo["name"], "trace": trace,
                "feasible": [row["strategy"] for row in feasible],
                "pareto": [row["strategy"] for row in frontier],
            })
            for objective, metric in {
                "minimum_fixed_energy": "mean_fixed_total_energy_j",
                "minimum_average_power": "mean_fixed_avg_power_w",
                "minimum_peak_power": "mean_fixed_peak_power_w",
            }.items():
                if not feasible:
                    continue
                winner = min(feasible, key=lambda row: row[metric])
                winners.append({
                    "slo": slo["name"], "trace": trace, "objective": objective,
                    "strategy": winner["strategy"],
                    "energy_delta_pct": winner["fixed_total_energy_j_delta_vs_native_pct"],
                    "average_power_delta_pct": winner["fixed_avg_power_w_delta_vs_native_pct"],
                    "peak_power_delta_pct": winner["fixed_peak_power_w_delta_vs_native_pct"],
                    "ttft_p95_ms": winner["p95_ttft_end_to_end_ms"],
                    "tpot_p95_ms": winner["p95_tpot_ms"],
                })
    return frontiers, winners


def render(
    preset: str,
    aggregates: list[dict[str, Any]],
    frontiers: list[dict[str, Any]],
    winners: list[dict[str, Any]],
) -> str:
    lines = [
        "# Thor MoE fixed-horizon serving",
        "",
        f"Preset: `{preset}`. Energy is integrated over identical trace horizons.",
        "",
        "## Native dynamic baseline",
        "",
        "| Trace | Energy J | Average power W | Peak power W | TTFT p95 ms | TPOT p95 ms |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in aggregates:
        if row["strategy"] == "native_dynamic_gpu":
            lines.append(
                f"| {row['trace']} | {fmt(row['mean_fixed_total_energy_j'])} | "
                f"{fmt(row['mean_fixed_avg_power_w'])} | {fmt(row['mean_fixed_peak_power_w'])} | "
                f"{fmt(row['p95_ttft_end_to_end_ms'])} | {fmt(row['p95_tpot_ms'])} |"
            )
    lines += [
        "",
        "## Objective-specific winners",
        "",
        "| SLO | Trace | Objective | Strategy | Energy delta | Average-power delta | Peak-power delta | TTFT p95 | TPOT p95 |",
        "|---|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in winners:
        lines.append(
            f"| {row['slo']} | {row['trace']} | {row['objective']} | {row['strategy']} | "
            f"{fmt(row['energy_delta_pct'], 1)}% | {fmt(row['average_power_delta_pct'], 1)}% | "
            f"{fmt(row['peak_power_delta_pct'], 1)}% | {fmt(row['ttft_p95_ms'])} | "
            f"{fmt(row['tpot_p95_ms'])} |"
        )
    lines += [
        "",
        "## Pareto sets",
        "",
        "| SLO | Trace | Feasible | Pareto strategies |",
        "|---|---|---:|---|",
    ]
    for row in frontiers:
        lines.append(
            f"| {row['slo']} | {row['trace']} | {len(row['feasible'])} | "
            f"{', '.join(row['pareto']) or '-'} |"
        )
    lines += [
        "",
        "All strategies execute identical frozen schedules and fixed output-token counts. "
        "VIN remains an uncalibrated platform input-power rail.",
        "",
    ]
    return "\n".join(lines)


def write_outputs(config: dict[str, Any], preset: str, run_dir: Path) -> None:
    rows = list(load_rows(run_dir / "rows.jsonl").values())
    if not rows:
        raise RuntimeError("No fixed-horizon rows available")
    aggregates = aggregate_rows(
        rows, int(config["presets"][preset]["repeats"]), config["slo_profiles"],
        float(config["measurement"]["required_attainment"]),
    )
    frontiers, winners = analyze(aggregates, config["slo_profiles"])
    atomic(run_dir / "results.json", rows)
    atomic(run_dir / "aggregate.json", aggregates)
    atomic(run_dir / "pareto.json", frontiers)
    atomic(run_dir / "recommendations.json", winners)
    fields = [key for key in rows[0] if key not in ("responses", "server_command", "applied_hardware")]
    with (run_dir / "results.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: row.get(key) for key in fields} for row in rows)
    aggregate_fields = list(aggregates[0])
    with (run_dir / "aggregate.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=aggregate_fields)
        writer.writeheader()
        writer.writerows(aggregates)
    (run_dir / "RESULTS.md").write_text(render(preset, aggregates, frontiers, winners))
    print(json.dumps({"event": "report", "rows": len(rows), "output": str(run_dir / "RESULTS.md")}), flush=True)


def execute(
    config_path: Path, config: dict[str, Any], preset: str, model: Path, run_dir: Path
) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("Fixed-horizon serving requires sudo -E")
    if not model.is_file():
        raise FileNotFoundError(model)
    runtime = config["runtime"]
    binary = resolve(runtime["server_binary"]).resolve()
    if not binary.is_file():
        raise FileNotFoundError(binary)
    runtime_manifest = resolve(runtime["manifest"])
    if runtime_manifest.is_file() and load(runtime_manifest).get("base_commit") != runtime["base_commit"]:
        raise RuntimeError("Pinned runtime base commit mismatch")
    hardware_config = load(resolve(config["hardware_config"]))
    hardware_config["measurement"]["abort_temperature_c"] = config["measurement"]["abort_temperature_c"]
    placement_map = {item["name"]: item for item in config["placements"]}
    strategy_map = {item["name"]: item for item in config["strategies"]}
    strategies = [strategy_map[name] for name in config["presets"][preset]["strategies"]]
    repeats = int(config["presets"][preset]["repeats"])
    run_dir.mkdir(parents=True, exist_ok=True)
    for directory in (run_dir / "server_logs", run_dir / "telemetry"):
        directory.mkdir(parents=True, exist_ok=True)
    journal = run_dir / "rows.jsonl"
    existing = load_rows(journal)
    model_sha256 = file_hash(model)
    snapshot_path = run_dir / "hardware_snapshot.json"
    pending_path = run_dir / "restore_pending.json"

    def interrupted(signum: int, frame: Any) -> None:
        raise InterruptedError(f"received signal {signum}")

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        with (run_dir / "campaign.lock").open("a") as campaign_lock:
            fcntl.flock(campaign_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with open("/run/energyinfra-v2-hardware.lock", "a") as hardware_lock:
                fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                hw = Hardware(hardware_config)
                if pending_path.exists() and load(pending_path).get("pending"):
                    raise RuntimeError("Hardware restoration is pending; run restore first")
                snapshot = hw.state()
                atomic(snapshot_path, snapshot)
                atomic(pending_path, {"pending": True})
                try:
                    total = len(strategies) * len(config["traces"]) * repeats
                    print(json.dumps({"event": "start", "preset": preset, "trials": total}), flush=True)
                    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
                    for strategy in strategies:
                        grouped[strategy["placement"]].append(strategy)
                    placement_order = list(grouped)
                    random.Random(int(config["seed"])).shuffle(placement_order)
                    for placement_index, placement_name in enumerate(placement_order):
                        placement = placement_map[placement_name]
                        process, url, command, server_handle = start_server(
                            binary, model, runtime, placement,
                            int(runtime["port_base"]) + placement_index,
                            run_dir / "server_logs" / f"server_{placement_name}.log",
                        )
                        try:
                            strategy_order = list(grouped[placement_name])
                            random.Random(int(config["seed"]) + placement["cpu_moe_layers"]).shuffle(strategy_order)
                            for strategy in strategy_order:
                                pending = [
                                    (trace, repeat)
                                    for trace in config["traces"]
                                    for repeat in range(repeats)
                                    if not existing.get((strategy["name"], trace["name"], repeat), {}).get("comparable_fixed_horizon")
                                ]
                                if not pending:
                                    continue
                                applied = hw.apply(strategy["hardware"])
                                warmup = run_request(
                                    url, {"name": "warmup", "prompt_tokens": 128, "output_tokens": 16},
                                    17, float(runtime["request_timeout_s"]),
                                )
                                if not warmup["completion_exact"]:
                                    raise RuntimeError(f"warmup failed for {strategy['name']}")
                                time.sleep(float(config["measurement"]["settle_after_apply_s"]))
                                random.Random(int(config["seed"]) + sum(map(ord, strategy["name"]))).shuffle(pending)
                                for trace, repeat in pending:
                                    measured = None
                                    last_error = None
                                    attempts = int(config["measurement"]["telemetry_attempts"])
                                    for attempt in range(1, attempts + 1):
                                        power = Power(run_dir / "telemetry", hardware_config)
                                        try:
                                            measured = run_trace(
                                                url, trace, config["workloads"],
                                                int(config["seed"]) + repeat * 1009,
                                                float(runtime["request_timeout_s"]), power,
                                                config["measurement"],
                                            )
                                            measured["telemetry_attempt"] = attempt
                                            thermal = power.thermal_state()
                                            measured["temperature_latest_c"] = thermal["latest_c"]
                                            measured["temperature_max_c"] = thermal["maximum_c"]
                                            if thermal["exceeded"]:
                                                raise RuntimeError(
                                                    f"thermal safety limit reached: {thermal['maximum_c']} C"
                                                )
                                            break
                                        except RuntimeError as exc:
                                            measured = None
                                            last_error = exc
                                        finally:
                                            power.close()
                                    if measured is None:
                                        raise RuntimeError(
                                            f"trace failed after {attempts} attempts for "
                                            f"{strategy['name']}/{trace['name']}: {last_error}"
                                        )
                                    row = {
                                        "schema": "energyinfra-thor-moe-fixed-horizon-result-v1",
                                        "preset": preset,
                                        "strategy": strategy["name"],
                                        "placement": placement_name,
                                        "hardware_id": strategy["hardware"]["id"],
                                        "trace": trace["name"],
                                        "repeat": repeat,
                                        "model": str(model),
                                        "model_sha256": model_sha256,
                                        "server_command": command,
                                        "applied_hardware": applied,
                                        **measured,
                                    }
                                    append_row(journal, row)
                                    existing[(strategy["name"], trace["name"], repeat)] = row
                                    print(json.dumps({
                                        "event": "trial", "strategy": strategy["name"],
                                        "trace": trace["name"], "repeat": repeat,
                                        "energy_j": row["fixed_total_energy_j"],
                                        "avg_power_w": row["fixed_avg_power_w"],
                                        "comparable": row["comparable_fixed_horizon"],
                                    }), flush=True)
                        finally:
                            stop_server(process, server_handle)
                    atomic(run_dir / "manifest.json", {
                        "schema": "energyinfra-thor-moe-fixed-horizon-manifest-v1",
                        "config": str(config_path), "config_sha256": file_hash(config_path),
                        "preset": preset, "model": str(model), "model_sha256": model_sha256,
                        "binary": str(binary), "binary_sha256": file_hash(binary),
                        "strategies": [item["name"] for item in strategies],
                        "trace_hashes": {trace["name"]: object_hash(trace) for trace in config["traces"]},
                        "trials_expected": total, "quality_scope": config["quality_scope"],
                        "power_scope": hardware_config["platform"]["power_scope"],
                    })
                    write_outputs(config, preset, run_dir)
                finally:
                    hw.restore(snapshot)
                    atomic(pending_path, {"pending": False})
    finally:
        release_ownership(run_dir)
    print(json.dumps({"event": "complete", "run_dir": str(run_dir)}, indent=2), flush=True)


def restore(config: dict[str, Any], run_dir: Path) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("Restore requires sudo -E")
    snapshot = run_dir / "hardware_snapshot.json"
    if not snapshot.exists():
        raise FileNotFoundError(snapshot)
    hardware_config = load(resolve(config["hardware_config"]))
    with open("/run/energyinfra-v2-hardware.lock", "a") as hardware_lock:
        fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        Hardware(hardware_config).restore(load(snapshot))
        atomic(run_dir / "restore_pending.json", {"pending": False})
    release_ownership(run_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("run", "report", "restore"))
    parser.add_argument("--preset", choices=("quick", "full"), default="quick")
    parser.add_argument("--model", default="models/moe_random_v1/Qwen3MoE-13B-A1.8B-random-v151936-Q4_K_M.gguf")
    parser.add_argument("--config", default="configs/experiments/thor_moe_fixed_horizon_serving_v1.json")
    parser.add_argument("--run-dir", default=None)
    args = parser.parse_args()
    config_path = resolve(args.config).resolve()
    config = load(config_path)
    run_dir = resolve(args.run_dir or (Path(config["output_dir"]) / args.preset)).resolve()
    if args.stage == "run":
        execute(config_path, config, args.preset, resolve(args.model).resolve(), run_dir)
    elif args.stage == "report":
        write_outputs(config, args.preset, run_dir)
        release_ownership(run_dir)
    else:
        restore(config, run_dir)


if __name__ == "__main__":
    main()
