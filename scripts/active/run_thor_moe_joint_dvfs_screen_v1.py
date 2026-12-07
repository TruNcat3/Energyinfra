#!/usr/bin/env python3
"""Screen the joint MoE placement and Thor GPU/EMC/CPU DVFS space."""

from __future__ import annotations

import argparse
import csv
import fcntl
import itertools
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
from run_thor_moe_placement_power_v1 import (
    fmt,
    measure_idle,
    measure_request,
    percentile,
    release_ownership,
)
from run_thor_moe_runtime_gate_v1 import (
    file_hash,
    load,
    resolve,
    run_request,
    start_server,
    stop_server,
)


def hardware_points(preset: dict[str, Any]) -> list[dict[str, Any]]:
    if "explicit_hardware_points" in preset:
        return [dict(point) for point in preset["explicit_hardware_points"]]
    points: list[dict[str, Any]] = []
    if preset.get("include_dynamic"):
        points.append({"id": "native_dynamic", "mode": "dynamic"})
    if preset.get("include_max_clock"):
        points.append({"id": "max_clock", "mode": "max_clock"})
    for gpu_hz, emc_hz, cpu_khz in itertools.product(
        preset["gpu_hz"], preset["emc_hz"], preset["cpu_khz"]
    ):
        if (
            gpu_hz == max(preset["gpu_hz"])
            and emc_hz == max(preset["emc_hz"])
            and cpu_khz == max(preset["cpu_khz"])
        ):
            continue
        points.append({
            "id": f"g{gpu_hz // 1000000}_e{emc_hz // 1000000}_c{cpu_khz // 1000}",
            "mode": "cap",
            "gpu_hz": gpu_hz,
            "emc_hz": emc_hz,
            "cpu_khz": cpu_khz,
        })
    return points


def load_rows(journal: Path) -> dict[tuple[str, str, int, str], dict[str, Any]]:
    rows: dict[tuple[str, str, int, str], dict[str, Any]] = {}
    if not journal.exists():
        return rows
    for line in journal.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        key = (row["placement"], row["hardware_id"], int(row["repeat"]), row["prompt"])
        rows[key] = row
    return rows


def append_row(journal: Path, row: dict[str, Any]) -> None:
    with journal.open("a") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def aggregate_rows(
    rows: list[dict[str, Any]],
    expected_repeats: int,
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("completion_exact"):
            groups[(row["placement"], row["hardware_id"], row["prompt"])].append(row)
    metrics = [
        "ttft_ms", "tpot_ms", "elapsed_ms", "total_energy_j", "incremental_energy_j",
        "energy_per_output_token_j", "incremental_energy_per_output_token_j",
        "avg_power_w", "peak_power_w", "idle_power_w", "temperature_max_c",
    ]
    aggregates: list[dict[str, Any]] = []
    for (placement, hardware_id, workload), group in sorted(groups.items()):
        first = group[0]
        item: dict[str, Any] = {
            "strategy": f"{placement}@{hardware_id}",
            "placement": placement,
            "placement_label": first["placement_label"],
            "cpu_moe_layers": first["cpu_moe_layers"],
            "hardware_id": hardware_id,
            "hardware_mode": first["hardware_mode"],
            "target_gpu_mhz": first.get("target_gpu_mhz"),
            "target_emc_mhz": first.get("target_emc_mhz"),
            "target_cpu_mhz": first.get("target_cpu_mhz"),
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
        row["workload"]: row
        for row in aggregates
        if row["placement"] == "all_gpu" and row["hardware_id"] == "native_dynamic"
    }
    for row in aggregates:
        baseline = baselines.get(row["workload"])
        for metric in (
            "total_energy_j", "incremental_energy_j", "avg_power_w", "peak_power_w",
            "ttft_ms", "tpot_ms",
        ):
            value = row.get(f"mean_{metric}")
            reference = None if baseline is None else baseline.get(f"mean_{metric}")
            row[f"{metric}_delta_vs_native_gpu_pct"] = (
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


def analyze(
    aggregates: list[dict[str, Any]],
    slos: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    frontiers: list[dict[str, Any]] = []
    recommendations: list[dict[str, Any]] = []
    workloads = sorted({row["workload"] for row in aggregates})
    for slo in slos:
        for workload in workloads:
            feasible = [
                row for row in aggregates
                if row["workload"] == workload
                and row["complete"]
                and row["p95_tpot_ms"] <= float(slo["tpot_ms"])
                and row["p95_ttft_ms"] <= float(slo["ttft_ms"][workload])
            ]
            frontier = [
                row for row in feasible
                if not any(dominates(other, row) for other in feasible if other is not row)
            ]
            frontiers.append({
                "slo": slo["name"],
                "workload": workload,
                "tpot_limit_ms": slo["tpot_ms"],
                "ttft_limit_ms": slo["ttft_ms"][workload],
                "feasible_count": len(feasible),
                "pareto_count": len(frontier),
                "pareto": [row["strategy"] for row in frontier],
            })
            objectives = {
                "minimum_total_energy": "mean_total_energy_j",
                "minimum_average_power": "mean_avg_power_w",
                "minimum_peak_power": "mean_peak_power_w",
                "minimum_tpot": "p95_tpot_ms",
            }
            for objective, metric in objectives.items():
                if not feasible:
                    continue
                winner = min(feasible, key=lambda row: float(row[metric]))
                recommendations.append({
                    "slo": slo["name"],
                    "workload": workload,
                    "objective": objective,
                    "strategy": winner["strategy"],
                    "placement": winner["placement"],
                    "hardware_id": winner["hardware_id"],
                    "value": winner[metric],
                    "total_energy_delta_pct": winner["total_energy_j_delta_vs_native_gpu_pct"],
                    "average_power_delta_pct": winner["avg_power_w_delta_vs_native_gpu_pct"],
                    "peak_power_delta_pct": winner["peak_power_w_delta_vs_native_gpu_pct"],
                    "ttft_p95_ms": winner["p95_ttft_ms"],
                    "tpot_p95_ms": winner["p95_tpot_ms"],
                })
    return frontiers, recommendations


def render_report(
    preset: str,
    aggregates: list[dict[str, Any]],
    frontiers: list[dict[str, Any]],
    recommendations: list[dict[str, Any]],
) -> str:
    lines = [
        "# Thor joint MoE placement and DVFS screen",
        "",
        f"Preset: `{preset}`. Screening results are candidate discovery, not repeated validation.",
        "",
        "## Native dynamic all-GPU baseline",
        "",
        "| Workload | TTFT p95 ms | TPOT p95 ms | Average power W | Peak power W | Total energy J |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in aggregates:
        if row["placement"] == "all_gpu" and row["hardware_id"] == "native_dynamic":
            lines.append(
                f"| {row['workload']} | {fmt(row['p95_ttft_ms'])} | {fmt(row['p95_tpot_ms'])} | "
                f"{fmt(row['mean_avg_power_w'])} | {fmt(row['mean_peak_power_w'])} | "
                f"{fmt(row['mean_total_energy_j'])} |"
            )
    lines += [
        "",
        "## SLO feasibility and Pareto set size",
        "",
        "| SLO | Workload | Feasible | Pareto |",
        "|---|---|---:|---:|",
    ]
    for item in frontiers:
        lines.append(
            f"| {item['slo']} | {item['workload']} | {item['feasible_count']} | {item['pareto_count']} |"
        )
    lines += [
        "",
        "## Objective-specific winners",
        "",
        "| SLO | Workload | Objective | Strategy | Energy delta | Average-power delta | Peak-power delta | TTFT p95 | TPOT p95 |",
        "|---|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in recommendations:
        lines.append(
            f"| {row['slo']} | {row['workload']} | {row['objective']} | {row['strategy']} | "
            f"{fmt(row['total_energy_delta_pct'], 1)}% | {fmt(row['average_power_delta_pct'], 1)}% | "
            f"{fmt(row['peak_power_delta_pct'], 1)}% | {fmt(row['ttft_p95_ms'])} | "
            f"{fmt(row['tpot_p95_ms'])} |"
        )
    lines += [
        "",
        "The complete point table is in `aggregate.csv`; exact Pareto members are in `pareto.json`. "
        "VIN is an uncalibrated input-power rail. Random weights preserve runtime shape only.",
        "",
    ]
    return "\n".join(lines)


def write_outputs(config: dict[str, Any], preset_name: str, run_dir: Path) -> None:
    rows = list(load_rows(run_dir / "rows.jsonl").values())
    if not rows:
        raise RuntimeError("No joint-screen rows are available")
    repeats = int(config["presets"][preset_name]["repeats"])
    aggregates = aggregate_rows(rows, repeats)
    frontiers, recommendations = analyze(aggregates, config["slo_profiles"])
    atomic(run_dir / "results.json", rows)
    atomic(run_dir / "aggregate.json", aggregates)
    atomic(run_dir / "pareto.json", frontiers)
    atomic(run_dir / "recommendations.json", recommendations)
    result_fields = [key for key in rows[0] if key not in ("server_command", "applied_hardware")]
    with (run_dir / "results.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=result_fields)
        writer.writeheader()
        writer.writerows({key: row.get(key) for key in result_fields} for row in rows)
    aggregate_fields = list(aggregates[0])
    with (run_dir / "aggregate.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=aggregate_fields)
        writer.writeheader()
        writer.writerows(aggregates)
    (run_dir / "RESULTS.md").write_text(
        render_report(preset_name, aggregates, frontiers, recommendations)
    )
    print(json.dumps({"event": "report", "rows": len(rows), "output": str(run_dir / "RESULTS.md")}), flush=True)


def execute(
    config_path: Path,
    config: dict[str, Any],
    preset_name: str,
    model: Path,
    run_dir: Path,
) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("Joint MoE/DVFS screening requires sudo -E")
    if not model.is_file():
        raise FileNotFoundError(model)
    runtime = config["runtime"]
    binary = resolve(runtime["server_binary"]).resolve()
    if not binary.is_file():
        raise FileNotFoundError(binary)
    persisted_runtime = resolve(runtime["manifest"])
    if persisted_runtime.is_file() and load(persisted_runtime).get("base_commit") != runtime["base_commit"]:
        raise RuntimeError("Pinned runtime base commit mismatch")
    hardware_config = load(resolve(config["hardware_config"]))
    hardware_config["measurement"]["abort_temperature_c"] = config["measurement"]["abort_temperature_c"]
    preset = config["presets"][preset_name]
    placement_map = {item["name"]: item for item in config["placements"]}
    placements = [placement_map[name] for name in preset["placements"]]
    points = hardware_points(preset)
    repeats = int(preset["repeats"])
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
                    total = len(placements) * len(points) * repeats * len(config["workloads"])
                    complete = sum(
                        bool(existing.get((placement["name"], point["id"], repeat, workload["name"]), {}).get("completion_exact"))
                        for placement in placements
                        for point in points
                        for repeat in range(repeats)
                        for workload in config["workloads"]
                    )
                    print(json.dumps({
                        "event": "start", "preset": preset_name, "complete": complete,
                        "total": total, "hardware_points": len(points),
                        "placements": len(placements),
                    }), flush=True)
                    placement_order = list(placements)
                    random.Random(int(config["seed"])).shuffle(placement_order)
                    for placement_index, placement in enumerate(placement_order):
                        placement_pending = any(
                            not existing.get((placement["name"], point["id"], repeat, workload["name"]), {}).get("completion_exact")
                            for point in points
                            for repeat in range(repeats)
                            for workload in config["workloads"]
                        )
                        if not placement_pending:
                            continue
                        process, url, command, server_handle = start_server(
                            binary, model, runtime, placement,
                            int(runtime["port_base"]) + placement_index,
                            run_dir / "server_logs" / f"server_{placement['name']}.log",
                        )
                        try:
                            point_order = list(points)
                            random.Random(int(config["seed"]) + placement["cpu_moe_layers"]).shuffle(point_order)
                            for point in point_order:
                                cases = [
                                    (repeat, workload_index, workload)
                                    for repeat in range(repeats)
                                    for workload_index, workload in enumerate(config["workloads"])
                                    if not existing.get((placement["name"], point["id"], repeat, workload["name"]), {}).get("completion_exact")
                                ]
                                if not cases:
                                    continue
                                applied = hw.apply(point)
                                warmup = run_request(
                                    url, {"name": "warmup", "prompt_tokens": 128, "output_tokens": 16},
                                    17, float(runtime["request_timeout_s"]),
                                )
                                if not warmup["completion_exact"]:
                                    raise RuntimeError(f"warmup failed for {placement['name']}@{point['id']}")
                                time.sleep(float(config["measurement"]["settle_after_apply_s"]))
                                power = Power(run_dir / "telemetry", hardware_config)
                                try:
                                    idle = measure_idle(
                                        power,
                                        float(config["measurement"]["idle_window_s"]),
                                        int(config["measurement"]["minimum_samples"]),
                                    )
                                    random.Random(
                                        int(config["seed"]) + placement["cpu_moe_layers"] + sum(map(ord, point["id"]))
                                    ).shuffle(cases)
                                    for repeat, workload_index, workload in cases:
                                        time.sleep(float(config["measurement"]["inter_case_s"]))
                                        measured = None
                                        last_error = None
                                        attempts = int(config["measurement"]["telemetry_attempts"])
                                        for attempt in range(1, attempts + 1):
                                            try:
                                                measured = measure_request(
                                                    url, workload,
                                                    int(config["seed"]) + repeat * 1009 + workload_index,
                                                    float(runtime["request_timeout_s"]), power,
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
                                                f"telemetry failed for {placement['name']}@{point['id']}: {last_error}"
                                            )
                                        thermal = power.thermal_state()
                                        if thermal["exceeded"]:
                                            raise RuntimeError(
                                                f"thermal safety limit reached: {thermal['maximum_c']} C"
                                            )
                                        row = {
                                            "schema": "energyinfra-thor-moe-joint-dvfs-result-v1",
                                            "preset": preset_name,
                                            "placement": placement["name"],
                                            "placement_label": placement["label"],
                                            "cpu_moe_layers": placement["cpu_moe_layers"],
                                            "hardware_id": point["id"],
                                            "hardware_mode": point["mode"],
                                            "target_gpu_mhz": None if point.get("gpu_hz") is None else point["gpu_hz"] / 1000000,
                                            "target_emc_mhz": None if point.get("emc_hz") is None else point["emc_hz"] / 1000000,
                                            "target_cpu_mhz": None if point.get("cpu_khz") is None else point["cpu_khz"] / 1000,
                                            "repeat": repeat,
                                            "model": str(model),
                                            "model_sha256": model_sha256,
                                            "server_command": command,
                                            "applied_hardware": applied,
                                            "idle_peak_power_w": idle["peak_power_w"],
                                            "temperature_latest_c": thermal["latest_c"],
                                            "temperature_max_c": thermal["maximum_c"],
                                            **measured,
                                        }
                                        append_row(journal, row)
                                        existing[(placement["name"], point["id"], repeat, workload["name"])] = row
                                        print(json.dumps({
                                            "event": "case", "placement": placement["name"],
                                            "hardware_id": point["id"], "workload": workload["name"],
                                            "repeat": repeat, "tpot_ms": row["tpot_ms"],
                                            "avg_power_w": row["avg_power_w"],
                                            "total_energy_j": row["total_energy_j"],
                                        }), flush=True)
                                        if not row["completion_exact"]:
                                            raise RuntimeError(f"fixed-output gate failed: {row}")
                                finally:
                                    power.close()
                        finally:
                            stop_server(process, server_handle)
                    atomic(run_dir / "manifest.json", {
                        "schema": "energyinfra-thor-moe-joint-dvfs-manifest-v1",
                        "config": str(config_path),
                        "config_sha256": file_hash(config_path),
                        "preset": preset_name,
                        "model": str(model),
                        "model_sha256": model_sha256,
                        "binary": str(binary),
                        "binary_sha256": file_hash(binary),
                        "placements": [item["name"] for item in placements],
                        "hardware_points": len(points),
                        "rows_expected": total,
                        "quality_scope": config["quality_scope"],
                        "power_scope": hardware_config["platform"]["power_scope"],
                    })
                    write_outputs(config, preset_name, run_dir)
                finally:
                    hw.restore(snapshot)
                    atomic(pending_path, {"pending": False})
    finally:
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
    parser.add_argument("--preset", choices=("quick", "screen"), default="quick")
    parser.add_argument("--model", default="models/moe_random_v1/Qwen3MoE-13B-A1.8B-random-v151936-Q4_K_M.gguf")
    parser.add_argument("--config", default="configs/experiments/thor_moe_joint_dvfs_screen_v1.json")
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
