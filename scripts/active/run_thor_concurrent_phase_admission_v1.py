#!/usr/bin/env python3
"""Measure singleton-safe phase-aware admission under concurrent Thor load."""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import fcntl
import json
import os
import signal
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.active.run_energyinfra_v2 import Hardware, Power, atomic, file_hash
from scripts.active.run_thor_joint_serving_stage1b_v1 import (
    Server,
    enforce_thermal_limit,
    load_json,
    object_hash,
    prompt_tokens,
    release_ownership,
    resolve,
)


STOP = False


def emit(**values: Any) -> None:
    print(json.dumps(values, sort_keys=True), flush=True)


def trace_name(trace: dict[str, Any]) -> str:
    """Return the stable identifier for legacy and generated trace schemas."""
    value = trace.get("name", trace.get("profile"))
    if not value:
        raise KeyError("trace requires name or profile")
    return str(value)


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
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                rows[(row["strategy"], row["trace"], int(row["repeat"]))] = row
    return rows


def peak_power(power: Power, start: float, end: float) -> float | None:
    with power.lock:
        values = [value for timestamp, value in power.samples if start <= timestamp <= end]
    return max(values) if values else None


class AdmissionController:
    """Serialize global hardware changes and make singleton phase admission explicit."""

    def __init__(self, hw: Hardware, points: dict[str, Any], strategy: dict[str, Any]):
        self.hw = hw
        self.points = points
        self.strategy = strategy
        self.lock = threading.RLock()
        self.active: dict[int, int] = {}
        self.prefill_reserved = False
        self.current = strategy["hardware"]
        self.mode = strategy.get("mode", "static")
        self.budget = strategy.get("admission", {}).get("max_inflight_output_tokens")
        self.singleton_classes = set(strategy.get("singleton_classes", ["long"]))

    def _apply(self, name: str) -> None:
        if self.current != name:
            self.hw.apply(self.points[name])
            self.current = name

    def admit(self, request: dict[str, Any]) -> tuple[bool, str, bool]:
        request_id = int(request["request_id"])
        output_tokens = int(request["output_tokens"])
        with self.lock:
            if self.budget is not None and sum(self.active.values()) + output_tokens > int(self.budget):
                return False, "inflight_output_budget", False
            phase = False
            if self.mode == "singleton_phase":
                if self.prefill_reserved:
                    return False, "singleton_prefill_reserved", False
                if not self.active and request.get("class", "unknown") in self.singleton_classes:
                    self._apply(self.strategy["prefill_hardware"])
                    self.prefill_reserved = True
                    phase = True
                else:
                    self._apply(self.strategy["decode_hardware"])
            self.active[request_id] = output_tokens
            return True, "singleton_prefill" if phase else "shared_decode", phase

    def first_token(self, request_id: int, phase: bool) -> None:
        if not phase:
            return
        with self.lock:
            self._apply(self.strategy["decode_hardware"])
            self.prefill_reserved = False

    def finish(self, request_id: int) -> None:
        with self.lock:
            self.active.pop(request_id, None)
            if not self.active:
                self.prefill_reserved = False


def request_once(
    server: Server,
    request: dict[str, Any],
    epoch: float,
    power: Power,
    controller: AdmissionController,
    phase: bool,
) -> dict[str, Any]:
    scheduled = epoch + float(request["scheduled_time_s"])
    wait_until(scheduled)
    enforce_thermal_limit(power)
    dispatched = time.monotonic()
    token_times: list[float] = []
    final: dict[str, Any] = {}
    received_final_stop = False
    final_stop_time = None
    error = None
    first_seen = False
    try:
        payload = {
            "prompt": prompt_tokens(int(request["prompt_tokens"]), int(request["prompt_seed"])),
            "n_predict": int(request["output_tokens"]),
            "temperature": 0,
            "ignore_eos": True,
            "cache_prompt": False,
            "stream": True,
            "logit_bias": [[int(token_id), -100.0] for token_id in server.settings.get("suppressed_token_ids", [])],
        }
        http_request = urllib.request.Request(
            server.url + "/completion",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(http_request, timeout=float(server.settings["request_timeout_s"])) as response:
            for raw in response:
                enforce_thermal_limit(power)
                line = raw.decode(errors="replace").strip()
                if not line.startswith("data: "):
                    continue
                value = json.loads(line[6:])
                now = time.monotonic()
                if value.get("tokens"):
                    if not first_seen:
                        controller.first_token(int(request["request_id"]), phase)
                        first_seen = True
                    token_times.extend([now] * len(value["tokens"]))
                if value.get("stop"):
                    final = value
                    received_final_stop = True
                    final_stop_time = now
    except BaseException as exc:
        error = repr(exc)
    finally:
        controller.finish(int(request["request_id"]))
    ended = time.monotonic()
    predicted = int(final.get("tokens_predicted", len(token_times)))
    exact = bool(
        error is None
        and received_final_stop
        and final.get("stop_type") == str(server.settings.get("required_stop_type", "limit"))
        and predicted == int(request["output_tokens"])
    )
    first = token_times[0] if token_times else None
    return {
        "request_id": request["request_id"],
        "scheduled_time_s": request["scheduled_time_s"],
        "prompt_tokens": request["prompt_tokens"],
        "requested_output_tokens": request["output_tokens"],
        "output_tokens": predicted,
        "stream_token_events": len(token_times),
        "completion_exact": exact,
        "received_final_stop": received_final_stop,
        "ttft_end_to_end_ms": None if first is None else (first - scheduled) * 1000.0,
        "ttft_after_dispatch_ms": None if first is None else (first - dispatched) * 1000.0,
        "tpot_ms": None if first is None or final_stop_time is None or predicted < 2 else (final_stop_time - first) * 1000.0 / (predicted - 1),
        "end_to_end_ms": (ended - scheduled) * 1000.0,
        "stop_type": final.get("stop_type"),
        "error": error,
    }


def run_trace(
    server: Server,
    trace: dict[str, Any],
    power: Power,
    controller: AdmissionController,
    measurement: dict[str, Any],
) -> dict[str, Any]:
    epoch = time.monotonic() + float(server.settings["launch_lead_s"])
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=max(8, int(server.strategy["parallel"]) * 4))
    records: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    try:
        for request in trace["requests"]:
            wait_until(epoch + float(request["scheduled_time_s"]))
            enforce_thermal_limit(power)
            accepted, reason, phase = controller.admit(request)
            if not accepted:
                rejected.append({**request, "admission_reason": reason})
                continue
            future = executor.submit(request_once, server, request, epoch, power, controller, phase)
            records.append({"request": request, "future": future, "admission_reason": reason, "phase": phase})
        horizon = epoch + float(trace["duration_s"])
        wait_until(horizon)
        fixed = power.energy(epoch, horizon, int(measurement["minimum_samples"]))
        responses = []
        for item in records:
            response = item["future"].result()
            response.update({"class": item["request"].get("class", "unknown"), "accepted": True, "admission_reason": item["admission_reason"], "phase": item["phase"]})
            responses.append(response)
        drain_end = max(horizon, time.monotonic())
        drained = power.energy(epoch, drain_end, int(measurement["minimum_samples"]))
        return {
            "trace_sha256": object_hash(trace),
            "duration_s": trace["duration_s"],
            "offered": len(trace["requests"]),
            "accepted": len(records),
            "rejected": len(rejected),
            "completed_exact": sum(bool(response["completion_exact"]) for response in responses),
            "offered_output_tokens": sum(int(item["output_tokens"]) for item in trace["requests"]),
            "accepted_output_tokens": sum(int(item["request"]["output_tokens"]) for item in records),
            "completed_output_tokens": sum(int(response["output_tokens"]) for response in responses if response["completion_exact"]),
            "fixed_total_energy_j": fixed["total_energy_j"],
            "fixed_avg_power_w": fixed["avg_power_w"],
            "fixed_peak_power_w": peak_power(power, epoch, horizon),
            "with_drain_total_energy_j": drained["total_energy_j"],
            "with_drain_duration_s": drain_end - epoch,
            "telemetry_observed_max_gap_s": max(fixed["telemetry_observed_max_gap_s"], drained["telemetry_observed_max_gap_s"]),
            "telemetry_gap_count": fixed["telemetry_gap_count"] + drained["telemetry_gap_count"],
            "responses": sorted(responses, key=lambda item: item["request_id"]),
            "rejected_requests": rejected,
        }
    finally:
        executor.shutdown(wait=True, cancel_futures=False)


def load_inputs(config_path: Path, config: dict[str, Any]) -> tuple[dict[str, Any], Path, Path]:
    hardware = load_json(resolve(config["hardware_config"]))
    runtime = config["runtime"]
    manifest = load_json(resolve(runtime["manifest"]))
    server = resolve(runtime["server_binary"])
    model = resolve(config["model"])
    if manifest.get("base_commit") != runtime["base_commit"]:
        raise RuntimeError("Concurrent phase runtime base commit mismatch")
    if manifest.get("server", {}).get("sha256") != file_hash(server):
        raise RuntimeError("Concurrent phase server hash differs from runtime manifest")
    for path in (server, model):
        if not path.is_file():
            raise FileNotFoundError(path)
    return hardware, server, model


def slo_pass(response: dict[str, Any], slo: dict[str, Any]) -> bool:
    return bool(response["completion_exact"] and response.get("ttft_end_to_end_ms") is not None and response.get("tpot_ms") is not None and float(response["ttft_end_to_end_ms"]) <= float(slo["ttft_ms"]) and float(response["tpot_ms"]) <= float(slo["tpot_ms"]))


def dominates(left: dict[str, float], right: dict[str, float], maximize: set[str]) -> bool:
    no_worse = True
    strictly_better = False
    for key, left_value in left.items():
        right_value = right[key]
        if key in maximize:
            no_worse &= left_value >= right_value
            strictly_better |= left_value > right_value
        else:
            no_worse &= left_value <= right_value
            strictly_better |= left_value < right_value
    return no_worse and strictly_better


def pareto_flags(rows: list[dict[str, Any]], slo_name: str) -> None:
    by_trace: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_trace[row["trace"]].append(row)
    for trace_rows in by_trace.values():
        valid = [
            row for row in trace_rows
            if row["completion_rate_accepted"] == 1.0
            and row["telemetry_gap_count"] == 0
            and row["accepted_energy_per_completed_token_j"] is not None
        ]
        hard = [row for row in valid if row["slo"][slo_name]["feasible"]]
        for row in trace_rows:
            row["slo"][slo_name]["hard_pareto"] = False
            row["slo"][slo_name]["soft_pareto"] = False
        for row in hard:
            values = {
                "goodput": float(row["slo"][slo_name]["goodput_tps"]),
                "power": float(row["fixed_avg_power_w"]),
                "peak": float(row["fixed_peak_power_w"]),
                "energy": float(row["accepted_energy_per_completed_token_j"]),
            }
            row["slo"][slo_name]["hard_pareto"] = not any(
                dominates({
                    "goodput": float(other["slo"][slo_name]["goodput_tps"]),
                    "power": float(other["fixed_avg_power_w"]),
                    "peak": float(other["fixed_peak_power_w"]),
                    "energy": float(other["accepted_energy_per_completed_token_j"]),
                }, values, {"goodput"})
                for other in hard if other is not row
            )
        for row in valid:
            values = {
                "acceptance": float(row["acceptance_rate"]),
                "demand_slo": float(row["slo"][slo_name]["attainment_demand"]),
                "goodput": float(row["slo"][slo_name]["goodput_tps"]),
                "power": float(row["fixed_avg_power_w"]),
                "peak": float(row["fixed_peak_power_w"]),
                "energy": float(row["accepted_energy_per_completed_token_j"]),
            }
            row["slo"][slo_name]["soft_pareto"] = not any(
                dominates({
                    "acceptance": float(other["acceptance_rate"]),
                    "demand_slo": float(other["slo"][slo_name]["attainment_demand"]),
                    "goodput": float(other["slo"][slo_name]["goodput_tps"]),
                    "power": float(other["fixed_avg_power_w"]),
                    "peak": float(other["fixed_peak_power_w"]),
                    "energy": float(other["accepted_energy_per_completed_token_j"]),
                }, values, {"acceptance", "demand_slo", "goodput"})
                for other in valid if other is not row
            )


def aggregate(config: dict[str, Any], run_dir: Path) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in load_rows(run_dir / "rows.jsonl").values():
        groups[(row["strategy"], row["trace"])].append(row)
    result = []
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
            "accepted_energy_per_completed_token_j": sum(float(row["with_drain_total_energy_j"]) for row in group) / completed_tokens if completed_tokens else None,
            "telemetry_max_gap_s": max(float(row["telemetry_observed_max_gap_s"]) for row in group),
            "telemetry_gap_count": sum(int(row["telemetry_gap_count"]) for row in group),
            "slo": {},
        }
        for slo in config["slo_profiles"]:
            passed = sum(slo_pass(response, slo) for response in responses)
            passed_tokens = sum(int(response["output_tokens"]) for response in responses if slo_pass(response, slo))
            accepted_attainment = passed / accepted if accepted else 0.0
            demand_attainment = passed / offered if offered else 0.0
            feasibility_scope = config.get("feasibility_scope")
            if feasibility_scope is None:
                feasibility_scope = "demand" if "capacity-frontier" in config.get("schema", "") else "accepted"
            if feasibility_scope not in {"accepted", "demand"}:
                raise RuntimeError(f"Unsupported feasibility_scope: {feasibility_scope}")
            selected_attainment = demand_attainment if feasibility_scope == "demand" else accepted_attainment
            item["slo"][slo["name"]] = {
                "accepted_slo_passed": passed,
                "attainment_accepted": accepted_attainment,
                "attainment_demand": demand_attainment,
                "goodput_tps": passed_tokens / duration if duration else 0.0,
                "feasibility_scope": feasibility_scope,
                "feasible": bool(accepted / offered >= float(config["minimum_acceptance_rate"]) and selected_attainment >= float(config["required_slo_attainment"]) and completed == accepted) if accepted else False,
            }
        result.append(item)
    baseline_strategy = config.get("baseline_strategy")
    if baseline_strategy is None:
        baseline_strategy = next(
            (
                strategy["name"] for strategy in config["strategies"]
                if strategy.get("hardware") == "native_dynamic"
                and strategy.get("admission", {}).get("mode", "all") == "all"
            ),
            "native_all",
        )
    baselines = {item["trace"]: item for item in result if item["strategy"] == baseline_strategy}
    for item in result:
        baseline = baselines.get(item["trace"])
        item["fixed_power_delta_vs_native_pct"] = None if not baseline else (item["fixed_avg_power_w"] / baseline["fixed_avg_power_w"] - 1.0) * 100.0
        base_energy = baseline.get("accepted_energy_per_completed_token_j") if baseline else None
        current_energy = item["accepted_energy_per_completed_token_j"]
        item["energy_per_completed_token_delta_vs_native_pct"] = None if not base_energy or current_energy is None else (current_energy / base_energy - 1.0) * 100.0
    for slo in config["slo_profiles"]:
        pareto_flags(result, slo["name"])
    return result


def report(config: dict[str, Any], run_dir: Path, source_dir: Path | None = None) -> None:
    """Recompute summaries from an existing measurement journal.

    ``source_dir`` is intentionally separate from ``run_dir`` so that SLO
    sensitivity studies can re-evaluate frozen measurements without touching
    the original campaign outputs or changing hardware.
    """
    source_dir = source_dir or run_dir
    if not (source_dir / "rows.jsonl").exists():
        raise RuntimeError(f"Measurement journal is missing: {source_dir / 'rows.jsonl'}")
    run_dir.mkdir(parents=True, exist_ok=True)
    rows = aggregate(config, source_dir)
    atomic(run_dir / "summary.json", rows)
    flat = []
    for row in rows:
        value = {key: item for key, item in row.items() if key != "slo"}
        for name, slo in row["slo"].items():
            for key, item in slo.items():
                value[f"{name}_{key}"] = item
        flat.append(value)
    if flat:
        csv_path = run_dir / "summary.csv"
        csv_tmp = csv_path.with_name(csv_path.name + ".tmp")
        with csv_tmp.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(flat[0]))
            writer.writeheader()
            writer.writerows(flat)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(csv_tmp, csv_path)
    lines = [
        f"# {config['report_title']}",
        "",
        (
            "Global hardware is shared. This protocol disables admission rejection and varies only p2 batch/microbatch settings against a native baseline."
            if config.get("report_mode") == "shared_static_batch" or "p2-batch" in config.get("schema", "")
            else "Global hardware is shared. The singleton phase policy may use high prefill only when no request is in flight; otherwise it uses the decode cap. Rejected demand remains in the denominator."
        ),
        "",
        "| Trace | Strategy | Offered | Accepted | Reject % | W | Peak W | J/completed token | Power vs native | Energy/token vs native |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        energy = "--" if row["accepted_energy_per_completed_token_j"] is None else f"{row['accepted_energy_per_completed_token_j']:.4f}"
        power_delta = "--" if row["fixed_power_delta_vs_native_pct"] is None else f"{row['fixed_power_delta_vs_native_pct']:.2f}%"
        energy_delta = "--" if row["energy_per_completed_token_delta_vs_native_pct"] is None else f"{row['energy_per_completed_token_delta_vs_native_pct']:.2f}%"
        lines.append(f"| {row['trace']} | {row['label']} | {row['offered']} | {row['accepted']} | {100 * row['rejected'] / row['offered']:.1f}% | {row['fixed_avg_power_w']:.2f} | {row['fixed_peak_power_w']:.2f} | {energy} | {power_delta} | {energy_delta} |")
    for slo in config["slo_profiles"]:
        lines += ["", f"## {slo['name']}", "", "| Trace | Strategy | Accepted SLO | Demand SLO | Goodput tok/s | Feasible | Hard Pareto | Soft Pareto |", "|---|---|---:|---:|---:|---:|---:|---:|"]
        for row in rows:
            value = row["slo"][slo["name"]]
            lines.append(f"| {row['trace']} | {row['label']} | {100 * value['attainment_accepted']:.1f}% | {100 * value['attainment_demand']:.1f}% | {value['goodput_tps']:.2f} | {'Y' if value['feasible'] else 'N'} | {'Y' if value['hard_pareto'] else 'N'} | {'Y' if value['soft_pareto'] else 'N'} |")
    lines += ["", "Hard Pareto is computed only among points satisfying the configured feasibility scope. Soft Pareto keeps SLO attainment, acceptance and goodput as maximization objectives alongside average power, peak power and completed-token energy minimization.", "", "Telemetry quality: successful rows must have zero gap count and bounded observed gaps. A phase switch is reported as an explicit controller event, not an independent per-request frequency domain.", ""]
    (run_dir / "RESULTS.md").write_text("\n".join(lines))
    emit(event="report", rows=len(rows), source=str(source_dir), output=str(run_dir / "RESULTS.md"))


def run(config_path: Path, config: dict[str, Any], preset: str, run_dir: Path) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("Concurrent phase run requires sudo -E")
    hardware_cfg, server_binary, model = load_inputs(config_path, config)
    points = config["hardware_points"]
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "server_logs").mkdir(exist_ok=True)
    (run_dir / "telemetry").mkdir(exist_ok=True)
    journal = run_dir / "rows.jsonl"
    existing = load_rows(journal)
    selected = [item for item in config["strategies"] if item["name"] in config["presets"][preset]["strategies"]]
    trace_names = config["presets"][preset].get("traces")
    if trace_names is None:
        selected_traces = list(config["traces"])
    else:
        trace_names = set(trace_names)
        selected_traces = [trace for trace in config["traces"] if trace_name(trace) in trace_names]
        if len(selected_traces) != len(trace_names):
            missing = sorted(trace_names - {trace_name(trace) for trace in selected_traces})
            raise RuntimeError(f"Preset references unknown traces: {missing}")
    if not selected_traces:
        raise RuntimeError(f"Preset {preset} has no traces")
    repeats = int(config["presets"][preset]["repeats"])
    if config.get("execution_order", "blocked") == "interleaved":
        jobs = []
        for repeat in range(repeats):
            rotation = repeat % len(selected)
            ordered = selected[rotation:] + selected[:rotation]
            for trace in selected_traces:
                jobs.extend((strategy, trace, repeat) for strategy in ordered)
    elif config.get("execution_order", "blocked") == "blocked":
        jobs = [(strategy, trace, repeat) for strategy in selected for trace in selected_traces for repeat in range(repeats)]
    else:
        raise RuntimeError(f"Unsupported execution_order: {config['execution_order']}")
    pending = [job for job in jobs if (job[0]["name"], trace_name(job[1]), job[2]) not in existing]
    if not pending:
        report(config, run_dir)
        return
    with (run_dir / "campaign.lock").open("a") as campaign_lock:
        fcntl.flock(campaign_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with open("/run/energyinfra-v2-hardware.lock", "a") as hardware_lock:
            fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            hw = Hardware(hardware_cfg)
            snapshot = hw.state()
            atomic(run_dir / "hardware_snapshot.json", snapshot)
            atomic(run_dir / "restore_pending.json", {"pending": True})
            try:
                signal.signal(signal.SIGTERM, on_signal)
                signal.signal(signal.SIGINT, on_signal)
                emit(event="start", preset=preset, pending_jobs=len(pending), total_jobs=len(selected) * len(selected_traces) * repeats)
                for index, (strategy, trace, repeat) in enumerate(pending, 1):
                    name = trace_name(trace)
                    emit(event="trial_start", progress=f"{index}/{len(pending)}", strategy=strategy["name"], trace=name, repeat=repeat)
                    initial_point = points[strategy["hardware"]]
                    applied = hw.apply(initial_point)
                    log = run_dir / "server_logs" / f"server_{name}_{repeat}_{strategy['name']}.log"
                    active_server = Server(server_binary, model, config["runtime"], strategy, log)
                    power = None
                    try:
                        active_server.warmup()
                        time.sleep(float(config["runtime"]["settle_s"]))
                        power = Power(run_dir / "telemetry", hardware_cfg)
                        controller = AdmissionController(hw, points, strategy)
                        measured = run_trace(active_server, trace, power, controller, config["measurement"])
                        row = {"schema": "energyinfra-thor-concurrent-phase-admission-result-v1", "preset": preset, "strategy": strategy["name"], "label": strategy["label"], "trace": name, "repeat": repeat, "model": str(model), "model_sha256": file_hash(model), "config_sha256": file_hash(config_path), "applied_hardware": applied, **measured}
                        append_jsonl(journal, row)
                        emit(event="trial_complete", strategy=strategy["name"], trace=name, repeat=repeat, accepted=row["accepted"], rejected=row["rejected"], completed=row["completed_exact"], avg_power_w=row["fixed_avg_power_w"])
                    finally:
                        if power is not None:
                            power.close()
                        active_server.close()
                    time.sleep(float(config["runtime"]["cooldown_s"]))
                report(config, run_dir)
            finally:
                hw.restore(snapshot)
                atomic(run_dir / "restore_pending.json", {"pending": False})
                release_ownership(run_dir)
                emit(event="hardware_restored")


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
    parser.add_argument("--config", default="configs/experiments/thor_20b_concurrent_phase_admission_v1.json")
    parser.add_argument("--run-dir", default=None)
    parser.add_argument(
        "--source-run-dir",
        default=None,
        help="Report-only source directory containing rows.jsonl; keep outputs in --run-dir",
    )
    args = parser.parse_args()
    config_path = resolve(args.config).resolve()
    raw_config = load_json(config_path)
    base_config = raw_config.pop("base_config", None)
    if base_config:
        inherited = load_json(resolve(base_config).resolve())
        inherited.update(raw_config)
        config = inherited
    else:
        config = raw_config
    run_dir = resolve(args.run_dir or (Path(config["output_dir"]) / args.preset)).resolve()
    if args.stage == "run":
        if config.get("report_only"):
            raise RuntimeError("This configuration is report-only; use stage=report")
        run(config_path, config, args.preset, run_dir)
    elif args.stage == "report":
        source_dir = resolve(args.source_run_dir).resolve() if args.source_run_dir else None
        report(config, run_dir, source_dir)
        release_ownership(run_dir)
    else:
        restore(config, run_dir)


if __name__ == "__main__":
    main()
