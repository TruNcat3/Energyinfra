#!/usr/bin/env python3
"""Measure explicit request admission under an overloaded 20B Thor trace."""

from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import json
import os
import signal
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.active.run_energyinfra_v2 import Hardware, Power, atomic, file_hash
from scripts.active.run_thor_joint_serving_stage1b_v1 import (
    Server,
    apply_hardware,
    enforce_thermal_limit,
    load_json,
    object_hash,
    prompt_tokens,
    release_ownership,
    request_once,
    resolve,
)


STOP = False


def emit(**values: Any) -> None:
    print(json.dumps(values, sort_keys=True), flush=True)


def on_signal(signum: int, _frame: Any) -> None:
    global STOP
    STOP = True
    raise InterruptedError(f"received signal {signum}")


def wait_until(target: float) -> None:
    while True:
        if STOP:
            raise InterruptedError("campaign interrupted")
        remaining = target - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.05, remaining))


def append_jsonl(path: Path, value: dict[str, Any]) -> None:
    with path.open("a") as handle:
        handle.write(json.dumps(value, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def load_rows(path: Path) -> dict[tuple[str, str, int], dict[str, Any]]:
    rows: dict[tuple[str, str, int], dict[str, Any]] = {}
    if not path.exists():
        return rows
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            rows[(row["strategy"], row["trace"], int(row["repeat"]))] = row
    return rows


def peak_power(power: Power, start: float, end: float) -> float | None:
    with power.lock:
        values = [value for timestamp, value in power.samples if start <= timestamp <= end]
    return max(values) if values else None


def active_output_tokens(records: list[dict[str, Any]]) -> int:
    return sum(
        int(item["request"]["output_tokens"])
        for item in records
        if not item["future"].done()
    )


def active_count(records: list[dict[str, Any]]) -> int:
    return sum(1 for item in records if not item["future"].done())


def admission_decision(strategy: dict[str, Any], request: dict[str, Any], records: list[dict[str, Any]]) -> tuple[bool, str]:
    policy = strategy.get("admission", {"mode": "all"})
    mode = policy.get("mode", "all")
    if mode == "all":
        return True, "admit_all"
    if mode == "max_output_tokens":
        limit = int(policy["max_output_tokens"])
        if int(request["output_tokens"]) > limit:
            return False, "output_token_limit"
        return True, "within_output_token_limit"
    if mode == "token_budget":
        budget = int(policy["max_inflight_output_tokens"])
        current = active_output_tokens(records)
        if current + int(request["output_tokens"]) > budget:
            return False, "inflight_output_budget"
        return True, "within_inflight_output_budget"
    if mode == "inflight":
        limit = int(policy["max_inflight"])
        if active_count(records) >= limit:
            return False, "inflight_request_limit"
        return True, "within_inflight_request_limit"
    raise RuntimeError(f"Unsupported admission mode: {mode}")


def run_trace(
    server: Server,
    trace: dict[str, Any],
    strategy: dict[str, Any],
    power: Power,
    measurement: dict[str, Any],
) -> dict[str, Any]:
    epoch = time.monotonic() + float(measurement["launch_lead_s"])
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=max(8, int(strategy["parallel"]) * 4))
    records: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    try:
        for request in trace["requests"]:
            scheduled = epoch + float(request["scheduled_time_s"])
            wait_until(scheduled)
            enforce_thermal_limit(power)
            accepted, reason = admission_decision(strategy, request, records)
            if not accepted:
                rejected.append({
                    "request_id": request["request_id"],
                    "scheduled_time_s": request["scheduled_time_s"],
                    "class": request.get("class", "unknown"),
                    "prompt_tokens": request["prompt_tokens"],
                    "requested_output_tokens": request["output_tokens"],
                    "admission_reason": reason,
                })
                continue
            future = executor.submit(request_once, server, request, epoch, power)
            records.append({"request": request, "future": future, "admission_reason": reason})
        horizon = epoch + float(trace["duration_s"])
        wait_until(horizon)
        fixed = power.energy(epoch, horizon, int(measurement["min_samples"]))
        responses: list[dict[str, Any]] = []
        for item in records:
            response = item["future"].result()
            response["class"] = item["request"].get("class", "unknown")
            response["admission_reason"] = item["admission_reason"]
            response["accepted"] = True
            responses.append(response)
        drain_end = max(horizon, time.monotonic())
        drained = power.energy(epoch, drain_end, int(measurement["min_samples"]))
        return {
            "trace_sha256": object_hash(trace),
            "duration_s": trace["duration_s"],
            "offered": len(trace["requests"]),
            "accepted": len(records),
            "rejected": len(rejected),
            "completed_exact": sum(bool(response["completion_exact"]) for response in responses),
            "offered_output_tokens": sum(int(item["output_tokens"]) for item in trace["requests"]),
            "accepted_output_tokens": sum(int(item["request"]["output_tokens"]) for item in records),
            "completed_output_tokens": sum(
                int(response["output_tokens"])
                for response in responses
                if response["completion_exact"]
            ),
            "fixed_total_energy_j": fixed["total_energy_j"],
            "fixed_avg_power_w": fixed["avg_power_w"],
            "fixed_peak_power_w": peak_power(power, epoch, horizon),
            "with_drain_total_energy_j": drained["total_energy_j"],
            "with_drain_duration_s": drain_end - epoch,
            "telemetry_observed_max_gap_s": max(
                fixed["telemetry_observed_max_gap_s"],
                drained["telemetry_observed_max_gap_s"],
            ),
            "telemetry_gap_count": fixed["telemetry_gap_count"] + drained["telemetry_gap_count"],
            "responses": responses,
            "rejected_requests": rejected,
        }
    finally:
        executor.shutdown(wait=True, cancel_futures=False)


def load_inputs(config_path: Path) -> tuple[dict[str, Any], dict[str, Any], Path, Path, Path]:
    config = load_json(config_path)
    hardware = load_json(resolve(config["hardware_config"]))
    runtime = config["runtime"]
    manifest_path = resolve(runtime["manifest"])
    manifest = load_json(manifest_path)
    server = resolve(runtime["server_binary"])
    model = resolve(config["model"])
    if manifest.get("base_commit") != runtime["base_commit"]:
        raise RuntimeError("Admission-control runtime base commit mismatch")
    if manifest.get("server", {}).get("sha256") != file_hash(server):
        raise RuntimeError("Admission-control server hash differs from runtime manifest")
    for path in (server, model):
        if not path.is_file():
            raise FileNotFoundError(path)
    return config, hardware, server, model, manifest_path


def run(config_path: Path, config: dict[str, Any], preset: str, run_dir: Path) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("Admission-control run requires sudo -E")
    hardware_cfg = load_json(resolve(config["hardware_config"]))
    server_binary = resolve(config["runtime"]["server_binary"])
    model = resolve(config["model"])
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results").mkdir(exist_ok=True)
    (run_dir / "server_logs").mkdir(exist_ok=True)
    (run_dir / "telemetry").mkdir(exist_ok=True)
    journal = run_dir / "rows.jsonl"
    existing = load_rows(journal)
    selected_names = config["presets"][preset]["strategies"]
    selected = [item for item in config["strategies"] if item["name"] in selected_names]
    traces = config["traces"]
    repeats = int(config["presets"][preset]["repeats"])
    total = len(selected) * len(traces) * repeats
    pending = [
        (strategy, trace, repeat)
        for strategy in selected
        for trace in traces
        for repeat in range(repeats)
        if (strategy["name"], trace["name"], repeat) not in existing
    ]
    if not pending:
        report(config, preset, run_dir)
        return
    snapshot_path = run_dir / "hardware_snapshot.json"
    pending_path = run_dir / "restore_pending.json"
    with (run_dir / "campaign.lock").open("a") as campaign_lock:
        fcntl.flock(campaign_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with open("/run/energyinfra-v2-hardware.lock", "a") as hardware_lock:
            fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            hw = Hardware(hardware_cfg)
            snapshot = hw.state()
            atomic(snapshot_path, snapshot)
            atomic(pending_path, {"pending": True})
            try:
                signal.signal(signal.SIGTERM, on_signal)
                signal.signal(signal.SIGINT, on_signal)
                emit(event="start", preset=preset, pending_jobs=len(pending), total_jobs=total)
                for index, (strategy, trace, repeat) in enumerate(pending, 1):
                    if STOP:
                        raise InterruptedError("campaign interrupted")
                    emit(event="trial_start", progress=f"{index}/{len(pending)}", strategy=strategy["name"], trace=trace["name"], repeat=repeat)
                    point = config["hardware_points"][strategy["hardware"]]
                    applied = apply_hardware(hw, point)
                    log = run_dir / "server_logs" / f"server_{trace['name']}_{repeat}_{strategy['name']}.log"
                    active_server = Server(server_binary, model, config["runtime"], strategy, log)
                    power = None
                    try:
                        active_server.warmup()
                        time.sleep(float(config["runtime"]["settle_s"]))
                        power = Power(run_dir / "telemetry", hardware_cfg)
                        measurement = {
                            **hardware_cfg["measurement"],
                            "launch_lead_s": config["runtime"]["launch_lead_s"],
                        }
                        measured = run_trace(active_server, trace, strategy, power, measurement)
                        row = {
                            "schema": "energyinfra-thor-20b-admission-control-result-v1",
                            "preset": preset,
                            "strategy": strategy["name"],
                            "label": strategy["label"],
                            "trace": trace["name"],
                            "repeat": repeat,
                            "strategy_config": strategy,
                            "hardware_point": point,
                            "applied_hardware": applied,
                            "model": str(model),
                            "model_sha256": file_hash(model),
                            "config_sha256": file_hash(config_path),
                            **measured,
                        }
                        append_jsonl(journal, row)
                        emit(event="trial_complete", strategy=strategy["name"], trace=trace["name"], repeat=repeat,
                             accepted=row["accepted"], rejected=row["rejected"], completed=row["completed_exact"],
                             avg_power_w=row["fixed_avg_power_w"])
                    finally:
                        if power is not None:
                            power.close()
                        active_server.close()
                    time.sleep(float(config["runtime"]["cooldown_s"]))
                report(config, preset, run_dir)
            finally:
                hw.restore(snapshot)
                atomic(pending_path, {"pending": False})
                release_ownership(run_dir)
                emit(event="hardware_restored")


def slo_pass(response: dict[str, Any], slo: dict[str, Any]) -> bool:
    return bool(
        response["completion_exact"]
        and response.get("ttft_end_to_end_ms") is not None
        and response.get("tpot_ms") is not None
        and float(response["ttft_end_to_end_ms"]) <= float(slo["ttft_ms"])
        and float(response["tpot_ms"]) <= float(slo["tpot_ms"])
    )


def aggregate(config: dict[str, Any], preset: str, run_dir: Path) -> list[dict[str, Any]]:
    rows = load_rows(run_dir / "rows.jsonl").values()
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["strategy"], row["trace"])].append(row)
    result: list[dict[str, Any]] = []
    for (strategy, trace), group in sorted(groups.items()):
        responses = [response for row in group for response in row["responses"]]
        offered = sum(int(row["offered"]) for row in group)
        accepted = sum(int(row["accepted"]) for row in group)
        completed = sum(int(row["completed_exact"]) for row in group)
        completed_tokens = sum(int(row["completed_output_tokens"]) for row in group)
        duration = sum(float(row["duration_s"]) for row in group)
        item = {
            "strategy": strategy,
            "label": group[0]["label"],
            "trace": trace,
            "repeats": len(group),
            "offered": offered,
            "accepted": accepted,
            "rejected": offered - accepted,
            "acceptance_rate": accepted / offered if offered else 0.0,
            "completed_exact": completed,
            "completion_rate_accepted": completed / accepted if accepted else 0.0,
            "fixed_total_energy_j": statistics.fmean(float(row["fixed_total_energy_j"]) for row in group),
            "fixed_avg_power_w": statistics.fmean(float(row["fixed_avg_power_w"]) for row in group),
            "fixed_peak_power_w": statistics.fmean(float(row["fixed_peak_power_w"]) for row in group if row["fixed_peak_power_w"] is not None),
            "accepted_energy_per_completed_token_j": (
                sum(float(row["with_drain_total_energy_j"]) for row in group) / completed_tokens
                if completed_tokens else None
            ),
            "telemetry_max_gap_s": max(float(row["telemetry_observed_max_gap_s"]) for row in group),
            "telemetry_gap_count": sum(int(row["telemetry_gap_count"]) for row in group),
            "slo": {},
        }
        for slo in config["slo_profiles"]:
            passed = sum(slo_pass(response, slo) for response in responses)
            tokens = sum(int(response["output_tokens"]) for response in responses if slo_pass(response, slo))
            item["slo"][slo["name"]] = {
                "accepted_slo_passed": passed,
                "attainment_accepted": passed / accepted if accepted else 0.0,
                "attainment_demand": passed / offered if offered else 0.0,
                "goodput_tps": tokens / duration if duration else 0.0,
                "feasible": bool(
                    accepted / offered >= float(config["minimum_acceptance_rate"])
                    and passed / accepted >= float(config["required_slo_attainment"])
                    and completed == accepted
                ) if accepted else False,
            }
        result.append(item)
    baselines = {item["trace"]: item for item in result if item["strategy"] == "native_all"}
    for item in result:
        baseline = baselines.get(item["trace"])
        item["fixed_power_delta_vs_native_pct"] = None if not baseline else (item["fixed_avg_power_w"] / baseline["fixed_avg_power_w"] - 1.0) * 100.0
        base_energy = baseline.get("accepted_energy_per_completed_token_j") if baseline else None
        current_energy = item["accepted_energy_per_completed_token_j"]
        item["energy_per_completed_token_delta_vs_native_pct"] = None if not base_energy or current_energy is None else (current_energy / base_energy - 1.0) * 100.0
    for slo in config["slo_profiles"]:
        name = slo["name"]
        feasible = [item for item in result if item["slo"][name]["feasible"]]
        for item in feasible:
            item["slo"][name]["pareto"] = not any(
                other["fixed_avg_power_w"] <= item["fixed_avg_power_w"]
                and (other["accepted_energy_per_completed_token_j"] or float("inf")) <= (item["accepted_energy_per_completed_token_j"] or float("inf"))
                and other["acceptance_rate"] >= item["acceptance_rate"]
                and any((
                    other["fixed_avg_power_w"] < item["fixed_avg_power_w"],
                    (other["accepted_energy_per_completed_token_j"] or float("inf")) < (item["accepted_energy_per_completed_token_j"] or float("inf")),
                    other["acceptance_rate"] > item["acceptance_rate"],
                ))
                for other in feasible if other is not item
            )
        for item in result:
            item["slo"][name].setdefault("pareto", False)
    return result


def render(config: dict[str, Any], preset: str, rows: list[dict[str, Any]]) -> str:
    lines = [
        f"# {config['report_title']}",
        "",
        "Rejected requests remain in the demand denominator. SLO attainment is reported separately over accepted requests and over total demand.",
        "",
        "| Trace | Strategy | Offered | Accepted | Reject % | W | J/completed token | Power vs native |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        energy = "--" if row["accepted_energy_per_completed_token_j"] is None else f"{row['accepted_energy_per_completed_token_j']:.4f}"
        delta = "--" if row["fixed_power_delta_vs_native_pct"] is None else f"{row['fixed_power_delta_vs_native_pct']:.2f}%"
        lines.append(f"| {row['trace']} | {row['label']} | {row['offered']} | {row['accepted']} | {100 * row['rejected'] / row['offered']:.1f}% | {row['fixed_avg_power_w']:.2f} | {energy} | {delta} |")
    for slo in config["slo_profiles"]:
        name = slo["name"]
        lines += ["", f"## {name}", "", "| Trace | Strategy | Accepted SLO | Demand SLO | Goodput tok/s | Feasible | Pareto |", "|---|---|---:|---:|---:|---:|---:|"]
        for row in rows:
            value = row["slo"][name]
            lines.append(f"| {row['trace']} | {row['label']} | {100 * value['attainment_accepted']:.1f}% | {100 * value['attainment_demand']:.1f}% | {value['goodput_tps']:.2f} | {'Y' if value['feasible'] else 'N'} | {'Y' if value['pareto'] else 'N'} |")
    lines += ["", "Telemetry quality: successful rows must have zero gap count and a bounded observed maximum gap. Rejection is an explicit control outcome, not a hidden SLO pass.", ""]
    return "\n".join(lines)


def report(config: dict[str, Any], preset: str, run_dir: Path) -> None:
    rows = aggregate(config, preset, run_dir)
    atomic(run_dir / "summary.json", rows)
    flat = []
    for row in rows:
        value = {key: item for key, item in row.items() if key != "slo"}
        for name, slo in row["slo"].items():
            for key, item in slo.items():
                value[f"{name}_{key}"] = item
        flat.append(value)
    if flat:
        import csv
        with (run_dir / "summary.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(flat[0]))
            writer.writeheader()
            writer.writerows(flat)
    (run_dir / "RESULTS.md").write_text(render(config, preset, rows))
    emit(event="report", rows=len(rows), output=str(run_dir / "RESULTS.md"))


def restore(config: dict[str, Any], run_dir: Path) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("Restore requires sudo -E")
    snapshot = load_json(run_dir / "hardware_snapshot.json")
    with open("/run/energyinfra-v2-hardware.lock", "a") as hardware_lock:
        fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        Hardware(load_json(resolve(config["hardware_config"]))).restore(snapshot)
    atomic(run_dir / "restore_pending.json", {"pending": False})
    release_ownership(run_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("run", "report", "restore"))
    parser.add_argument("--preset", choices=("quick", "full"), default="quick")
    parser.add_argument("--config", default="configs/experiments/thor_20b_admission_control_v1.json")
    parser.add_argument("--run-dir", default=None)
    args = parser.parse_args()
    config_path = resolve(args.config).resolve()
    config = load_json(config_path)
    run_dir = resolve(args.run_dir or (Path(config["output_dir"]) / args.preset)).resolve()
    if args.stage == "run":
        run(config_path, config, args.preset, run_dir)
    elif args.stage == "report":
        report(config, args.preset, run_dir)
        release_ownership(run_dir)
    else:
        restore(config, run_dir)


if __name__ == "__main__":
    main()
