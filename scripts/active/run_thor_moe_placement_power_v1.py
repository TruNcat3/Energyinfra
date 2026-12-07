#!/usr/bin/env python3
"""Measure the Thor MoE placement power/latency frontier under fixed hardware policy."""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import math
import os
import random
import signal
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from run_energyinfra_v2 import Hardware, Power, atomic
from run_thor_moe_runtime_gate_v1 import (
    ROOT,
    file_hash,
    load,
    resolve,
    run_request,
    start_server,
    stop_server,
)


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def release_ownership(path: Path) -> None:
    uid = os.environ.get("SUDO_UID")
    gid = os.environ.get("SUDO_GID")
    if uid is None or gid is None or not path.exists():
        return
    for current, directories, files in os.walk(path):
        os.chown(current, int(uid), int(gid))
        for name in directories + files:
            os.chown(Path(current) / name, int(uid), int(gid))


def latest_rows(journal: Path) -> dict[tuple[str, int, str], dict[str, Any]]:
    rows: dict[tuple[str, int, str], dict[str, Any]] = {}
    if not journal.exists():
        return rows
    for line in journal.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        rows[(row["placement"], int(row["repeat"]), row["prompt"])] = row
    return rows


def append_row(journal: Path, row: dict[str, Any]) -> None:
    with journal.open("a") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def peak_power(power: Power, start: float, end: float) -> float | None:
    with power.lock:
        values = [value for timestamp, value in power.samples if start <= timestamp <= end]
    return max(values) if values else None


def measure_idle(power: Power, seconds: float, minimum_samples: int) -> dict[str, Any]:
    power.wait_after(time.monotonic())
    started = time.monotonic()
    time.sleep(seconds)
    ended = time.monotonic()
    measured = power.energy(started, ended, minimum_samples)
    measured["peak_power_w"] = peak_power(power, started, ended)
    return measured


def measure_request(
    url: str,
    workload: dict[str, Any],
    seed: int,
    timeout: float,
    power: Power,
    idle_power_w: float,
    minimum_samples: int,
) -> dict[str, Any]:
    power.wait_after(time.monotonic())
    started = time.monotonic()
    result = run_request(url, workload, seed, timeout)
    ended = time.monotonic()
    measured = power.energy(started, ended, minimum_samples)
    duration = ended - started
    tokens = int(result["output_tokens"])
    total_energy = float(measured["total_energy_j"])
    incremental = total_energy - idle_power_w * duration
    return {
        **result,
        **measured,
        "measurement_duration_s": duration,
        "peak_power_w": peak_power(power, started, ended),
        "idle_power_w": idle_power_w,
        "incremental_energy_j": incremental,
        "energy_per_output_token_j": None if tokens <= 0 else total_energy / tokens,
        "incremental_energy_per_output_token_j": None if tokens <= 0 else incremental / tokens,
    }


def aggregate_rows(
    rows: list[dict[str, Any]],
    placements: dict[str, dict[str, Any]],
    expected_repeats: int,
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("completion_exact"):
            groups[(row["placement"], row["prompt"])].append(row)
    aggregates: list[dict[str, Any]] = []
    metrics = [
        "ttft_ms", "tpot_ms", "elapsed_ms", "measurement_duration_s",
        "total_energy_j", "incremental_energy_j", "energy_per_output_token_j",
        "incremental_energy_per_output_token_j", "avg_power_w", "peak_power_w",
        "idle_power_w", "temperature_max_c",
    ]
    for (placement_name, workload), group in sorted(groups.items()):
        item: dict[str, Any] = {
            "placement": placement_name,
            "placement_label": placements[placement_name]["label"],
            "cpu_moe_layers": placements[placement_name]["cpu_moe_layers"],
            "workload": workload,
            "repeats": len(group),
            "expected_repeats": expected_repeats,
            "complete": len(group) == expected_repeats,
        }
        for metric in metrics:
            values = [float(row[metric]) for row in group if row.get(metric) is not None]
            item[f"mean_{metric}"] = statistics.fmean(values) if values else None
            item[f"p95_{metric}"] = percentile(values, 0.95) if values else None
        aggregates.append(item)
    baselines = {
        row["workload"]: row for row in aggregates if row["placement"] == "all_gpu"
    }
    for row in aggregates:
        baseline = baselines.get(row["workload"])
        for metric in ("total_energy_j", "incremental_energy_j", "avg_power_w", "peak_power_w"):
            value = row.get(f"mean_{metric}")
            reference = None if baseline is None else baseline.get(f"mean_{metric}")
            row[f"{metric}_delta_vs_all_gpu_pct"] = (
                None if value is None or reference in (None, 0)
                else (value / reference - 1.0) * 100.0
            )
    return aggregates


def dominates(left: dict[str, Any], right: dict[str, Any]) -> bool:
    objectives = (
        "mean_total_energy_j", "mean_avg_power_w", "mean_peak_power_w",
        "p95_ttft_ms", "p95_tpot_ms",
    )
    return (
        all(float(left[key]) <= float(right[key]) for key in objectives)
        and any(float(left[key]) < float(right[key]) for key in objectives)
    )


def build_frontiers(
    aggregates: list[dict[str, Any]],
    slo_profiles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    frontiers: list[dict[str, Any]] = []
    workloads = sorted({row["workload"] for row in aggregates})
    for slo in slo_profiles:
        for workload in workloads:
            candidates = [
                row for row in aggregates
                if row["workload"] == workload
                and row["complete"]
                and row["p95_tpot_ms"] <= float(slo["tpot_ms"])
                and row["p95_ttft_ms"] <= float(slo["ttft_ms"][workload])
            ]
            frontier = [
                row for row in candidates
                if not any(dominates(other, row) for other in candidates if other is not row)
            ]
            frontiers.append({
                "slo": slo["name"],
                "workload": workload,
                "tpot_limit_ms": slo["tpot_ms"],
                "ttft_limit_ms": slo["ttft_ms"][workload],
                "feasible": [row["placement"] for row in candidates],
                "pareto": [row["placement"] for row in frontier],
            })
    return frontiers


def fmt(value: Any, digits: int = 2) -> str:
    return "-" if value is None else f"{float(value):.{digits}f}"


def render_report(
    config: dict[str, Any],
    preset: str,
    aggregates: list[dict[str, Any]],
    frontiers: list[dict[str, Any]],
) -> str:
    lines = [
        "# Thor MoE placement power frontier",
        "",
        f"Preset: `{preset}`. Hardware policy: native dynamic. Random-weight systems experiment only.",
        "",
    ]
    for workload in config["workloads"]:
        name = workload["name"]
        lines += [
            f"## {name}: {workload['prompt_tokens']} input / {workload['output_tokens']} output tokens",
            "",
            "| Placement | CPU MoE layers | Repeats | TTFT p95 ms | TPOT p95 ms | Mean power W | Peak power W | Energy J | Energy/token J | Energy vs GPU |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for row in sorted(
            (item for item in aggregates if item["workload"] == name),
            key=lambda item: item["cpu_moe_layers"],
        ):
            lines.append(
                f"| {row['placement_label']} | {row['cpu_moe_layers']} | "
                f"{row['repeats']}/{row['expected_repeats']} | {fmt(row['p95_ttft_ms'])} | "
                f"{fmt(row['p95_tpot_ms'])} | {fmt(row['mean_avg_power_w'])} | "
                f"{fmt(row['mean_peak_power_w'])} | {fmt(row['mean_total_energy_j'])} | "
                f"{fmt(row['mean_energy_per_output_token_j'], 4)} | "
                f"{fmt(row['total_energy_j_delta_vs_all_gpu_pct'], 1)}% |"
            )
        lines.append("")
    lines += [
        "## SLO-constrained frontiers",
        "",
        "| SLO | Workload | Feasible placements | Pareto placements |",
        "|---|---|---|---|",
    ]
    for item in frontiers:
        lines.append(
            f"| {item['slo']} | {item['workload']} | "
            f"{', '.join(item['feasible']) or '-'} | {', '.join(item['pareto']) or '-'} |"
        )
    lines += [
        "",
        "Total energy is measured over the request wall-time using tegrastats VIN input power. "
        "Incremental energy subtracts the placement-specific resident-server idle baseline. "
        "Neither value is calibrated battery energy.",
        "",
    ]
    return "\n".join(lines)


def write_report(config: dict[str, Any], preset: str, run_dir: Path) -> None:
    journal = run_dir / "rows.jsonl"
    rows = list(latest_rows(journal).values())
    if not rows:
        raise RuntimeError(f"No measurement rows found in {journal}")
    placement_map = {item["name"]: item for item in config["placements"]}
    expected_repeats = int(config["presets"][preset]["repeats"])
    aggregates = aggregate_rows(rows, placement_map, expected_repeats)
    frontiers = build_frontiers(aggregates, config["slo_profiles"])
    atomic(run_dir / "results.json", rows)
    atomic(run_dir / "aggregate.json", aggregates)
    atomic(run_dir / "pareto.json", frontiers)
    fields = [key for key in rows[0] if key != "server_command"]
    with (run_dir / "results.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: row.get(key) for key in fields} for row in rows)
    (run_dir / "RESULTS.md").write_text(render_report(config, preset, aggregates, frontiers))
    print(json.dumps({"event": "report", "rows": len(rows), "output": str(run_dir / "RESULTS.md")}), flush=True)


def execute(config_path: Path, config: dict[str, Any], preset: str, model: Path, run_dir: Path) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("MoE placement power run requires sudo -E for controlled native-dynamic state")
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
    selected_names = set(config["presets"][preset]["placements"])
    selected = [item for item in config["placements"] if item["name"] in selected_names]
    if len(selected) != len(selected_names):
        raise RuntimeError("Preset references an unknown placement")
    random.Random(int(config["seed"]) + (0 if preset == "quick" else 1)).shuffle(selected)
    repeats = int(config["presets"][preset]["repeats"])
    run_dir.mkdir(parents=True, exist_ok=True)
    for directory in (run_dir / "server_logs", run_dir / "telemetry"):
        directory.mkdir(parents=True, exist_ok=True)
    journal = run_dir / "rows.jsonl"
    existing = latest_rows(journal)
    model_sha256 = file_hash(model)
    snapshot_path = run_dir / "hardware_snapshot.json"
    pending_path = run_dir / "restore_pending.json"

    def interrupted(signum: int, frame: Any) -> None:
        raise InterruptedError(f"received signal {signum}")

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    with (run_dir / "campaign.lock").open("a") as campaign_lock:
        fcntl.flock(campaign_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with open("/run/energyinfra-v2-hardware.lock", "a") as hardware_lock:
            fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            hw = Hardware(hardware_config)
            if pending_path.exists() and load(pending_path).get("pending"):
                raise RuntimeError("Hardware restoration is pending; run the restore stage first")
            snapshot = hw.state()
            atomic(snapshot_path, snapshot)
            atomic(pending_path, {"pending": True})
            applied = hw.apply(config["hardware_point"])
            try:
                total = len(selected) * repeats * len(config["workloads"])
                complete = sum(
                    bool(existing.get((placement["name"], repeat, workload["name"]), {}).get("completion_exact"))
                    for placement in selected
                    for repeat in range(repeats)
                    for workload in config["workloads"]
                )
                print(json.dumps({"event": "start", "preset": preset, "complete": complete, "total": total}), flush=True)
                for placement_index, placement in enumerate(selected):
                    pending_cases = [
                        (repeat, workload_index, workload)
                        for repeat in range(repeats)
                        for workload_index, workload in enumerate(config["workloads"])
                        if not existing.get((placement["name"], repeat, workload["name"]), {}).get("completion_exact")
                    ]
                    if not pending_cases:
                        continue
                    port = int(runtime["port_base"]) + placement_index
                    log_path = run_dir / "server_logs" / f"server_{placement['name']}.log"
                    process, url, command, server_handle = start_server(
                        binary, model, runtime, placement, port, log_path
                    )
                    power = None
                    try:
                        warmup = run_request(
                            url, {"name": "warmup", "prompt_tokens": 128, "output_tokens": 16},
                            17, float(runtime["request_timeout_s"]),
                        )
                        if not warmup["completion_exact"]:
                            raise RuntimeError(f"warmup failed for {placement['name']}: {warmup}")
                        power = Power(run_dir / "telemetry", hardware_config)
                        idle = measure_idle(
                            power,
                            float(config["measurement"]["idle_window_s"]),
                            int(config["measurement"]["minimum_samples"]),
                        )
                        cases = list(pending_cases)
                        random.Random(int(config["seed"]) + placement["cpu_moe_layers"]).shuffle(cases)
                        for repeat, workload_index, workload in cases:
                            time.sleep(float(config["measurement"]["inter_case_s"]))
                            measured = None
                            last_error = None
                            attempts = int(config["measurement"]["telemetry_attempts"])
                            for attempt in range(1, attempts + 1):
                                try:
                                    measured = measure_request(
                                        url,
                                        workload,
                                        int(config["seed"]) + repeat * 1009 + workload_index,
                                        float(runtime["request_timeout_s"]),
                                        power,
                                        float(idle["avg_power_w"]),
                                        int(config["measurement"]["minimum_samples"]),
                                    )
                                    measured["telemetry_attempt"] = attempt
                                    break
                                except RuntimeError as exc:
                                    last_error = exc
                                    if attempt < attempts:
                                        time.sleep(float(config["measurement"]["inter_case_s"]))
                            if measured is None:
                                raise RuntimeError(
                                    f"telemetry failed after {attempts} attempts for "
                                    f"{placement['name']}/{workload['name']}: {last_error}"
                                )
                            thermal = power.thermal_state()
                            if thermal["exceeded"]:
                                raise RuntimeError(
                                    f"thermal safety limit reached: {thermal['maximum_c']} C"
                                )
                            row = {
                                "schema": "energyinfra-thor-moe-placement-power-result-v1",
                                "preset": preset,
                                "placement": placement["name"],
                                "placement_label": placement["label"],
                                "cpu_moe_layers": placement["cpu_moe_layers"],
                                "repeat": repeat,
                                "model": str(model),
                                "model_sha256": model_sha256,
                                "hardware_mode": config["hardware_point"]["mode"],
                                "server_command": command,
                                "idle_peak_power_w": idle["peak_power_w"],
                                "temperature_latest_c": thermal["latest_c"],
                                "temperature_max_c": thermal["maximum_c"],
                                **measured,
                            }
                            append_row(journal, row)
                            existing[(placement["name"], repeat, workload["name"])] = row
                            print(json.dumps({
                                "event": "case",
                                "placement": placement["name"],
                                "workload": workload["name"],
                                "repeat": repeat,
                                "tpot_ms": row["tpot_ms"],
                                "avg_power_w": row["avg_power_w"],
                                "total_energy_j": row["total_energy_j"],
                            }), flush=True)
                            if not row["completion_exact"]:
                                raise RuntimeError(f"fixed-output gate failed: {row}")
                    finally:
                        if power is not None:
                            power.close()
                        stop_server(process, server_handle)
                manifest = {
                    "schema": "energyinfra-thor-moe-placement-power-manifest-v1",
                    "config": str(config_path),
                    "config_sha256": file_hash(config_path),
                    "preset": preset,
                    "model": str(model),
                    "model_sha256": model_sha256,
                    "binary": str(binary),
                    "binary_sha256": file_hash(binary),
                    "hardware_point": config["hardware_point"],
                    "applied_hardware": applied,
                    "placements": [item["name"] for item in selected],
                    "quality_scope": config["quality_scope"],
                    "power_scope": hardware_config["platform"]["power_scope"],
                }
                atomic(run_dir / "manifest.json", manifest)
                write_report(config, preset, run_dir)
            finally:
                hw.restore(snapshot)
                atomic(pending_path, {"pending": False})
    release_ownership(run_dir)
    print(json.dumps({"event": "complete", "run_dir": str(run_dir)}, indent=2), flush=True)


def restore(config: dict[str, Any], run_dir: Path) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("Restore requires sudo -E")
    snapshot_path = run_dir / "hardware_snapshot.json"
    if not snapshot_path.exists():
        raise FileNotFoundError(snapshot_path)
    hardware_config = load(resolve(config["hardware_config"]))
    with open("/run/energyinfra-v2-hardware.lock", "a") as hardware_lock:
        fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        Hardware(hardware_config).restore(load(snapshot_path))
        atomic(run_dir / "restore_pending.json", {"pending": False})
    release_ownership(run_dir)
    print(json.dumps({"event": "hardware_restored", "run_dir": str(run_dir)}), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("run", "report", "restore"))
    parser.add_argument("--preset", choices=("quick", "full"), default="quick")
    parser.add_argument("--model", default="models/moe_random_v1/Qwen3MoE-13B-A1.8B-random-v151936-Q4_K_M.gguf")
    parser.add_argument("--config", default="configs/experiments/thor_moe_placement_power_v1.json")
    parser.add_argument("--run-dir", default=None)
    args = parser.parse_args()
    config_path = resolve(args.config).resolve()
    config = load(config_path)
    run_dir = resolve(args.run_dir or (Path(config["output_dir"]) / args.preset)).resolve()
    if args.stage == "run":
        execute(config_path, config, args.preset, resolve(args.model).resolve(), run_dir)
    elif args.stage == "report":
        write_report(config, args.preset, run_dir)
        release_ownership(run_dir)
    else:
        restore(config, run_dir)


if __name__ == "__main__":
    main()
