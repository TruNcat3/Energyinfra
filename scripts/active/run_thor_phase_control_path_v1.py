#!/usr/bin/env python3
"""Separate Thor hardware control latency from serving-path token latency."""

from __future__ import annotations

import argparse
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

from scripts.active.run_energyinfra_v2 import file_hash  # noqa: E402
from scripts.active.run_phase_diagnostic_v1 import IsolatedHardware, points  # noqa: E402
from scripts.active.run_thor_joint_serving_stage1b_v1 import release_ownership  # noqa: E402
from src.energyinfra.control.phase_switch import PhaseSwitchController  # noqa: E402
from src.energyinfra.core.atomic import atomic_json, atomic_text  # noqa: E402
from src.energyinfra.core.locking import exclusive_flock  # noqa: E402
from src.energyinfra.core.paths import load_json, resolve  # noqa: E402
from src.energyinfra.metrics.latency import percentile  # noqa: E402

STOP = False


def emit(**values: Any) -> None:
    print(json.dumps(values, sort_keys=True), flush=True)


def on_signal(signum: int, _frame: Any) -> None:
    global STOP
    STOP = True
    emit(event="signal", signum=signum, action="finish_control_transition_then_restore")


def load_inputs(config_path: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    config = load_json(config_path)
    settings = load_json(resolve(config["diagnostic_config"]))
    base = load_json(resolve(settings["base_config"]))
    base["model"]["path"] = str(resolve(settings["model_path"]))
    base["measurement"].update(settings["measurement"])
    return config, settings, base


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def control_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row["transition"]].append(row)
    summary = []
    for name, items in sorted(grouped.items()):
        latencies = [float(item["latency_ms"]) for item in items if item.get("ok")]
        summary.append({
            "transition": name,
            "samples": len(items),
            "success_rate": sum(bool(item.get("ok")) for item in items) / len(items) if items else 0.0,
            "apply_latency_mean_ms": statistics.fmean(latencies) if latencies else None,
            "apply_latency_p50_ms": percentile(latencies, 0.50),
            "apply_latency_p95_ms": percentile(latencies, 0.95),
            "apply_latency_max_ms": max(latencies) if latencies else None,
        })
    return summary


def serving_summary(config: dict[str, Any]) -> list[dict[str, Any]]:
    source = resolve(config["serving_source"])
    rows = read_jsonl(source / "raw_blocks.jsonl")
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    candidate_names = {
        transition["serving_candidate"]: transition["name"]
        for transition in config["transitions"]
    }
    for block in rows:
        transition = candidate_names.get(block.get("candidate"))
        if transition is None:
            continue
        for request in block.get("requests", []):
            grouped[transition].append(request)
    summary = []
    for transition, requests in sorted(grouped.items()):
        switches = [float(item["switch_latency_ms"]) for item in requests if item.get("switch_latency_ms") is not None]
        first = [float(item["first_itl_ms"]) for item in requests if item.get("first_itl_ms") is not None]
        has_exact_steady = any("steady_itl_p95_ms" in item for item in requests)
        steady = [
            float(item.get("steady_itl_p95_ms", item["itl_p95_ms"]))
            for item in requests
            if item.get("steady_itl_p95_ms", item.get("itl_p95_ms")) is not None
        ]
        summary.append({
            "transition": transition,
            "requests": len(requests),
            "serving_switch_p50_ms": percentile(switches, 0.50),
            "serving_switch_p95_ms": percentile(switches, 0.95),
            "first_decode_gap_p50_ms": percentile(first, 0.50),
            "first_decode_gap_p95_ms": percentile(first, 0.95),
            "steady_itl_p50_ms": percentile(steady, 0.50),
            "steady_itl_p95_ms": percentile(steady, 0.95),
            "steady_itl_source": "measured_steady_itl" if has_exact_steady else "legacy_itl_p95_fallback",
        })
    return summary


def report(config: dict[str, Any], run_dir: Path) -> None:
    control = {item["transition"]: item for item in control_summary(read_jsonl(run_dir / "control_rows.jsonl"))}
    serving = {item["transition"]: item for item in serving_summary(config)}
    rows = []
    for transition in config["transitions"]:
        name = transition["name"]
        rows.append({**control.get(name, {"transition": name}), **serving.get(name, {"transition": name})})
    atomic_json(run_dir / "summary.json", {"control": rows, "serving_source": str(resolve(config["serving_source"]))})
    lines = [
        "# Thor phase/control path separation",
        "",
        "Control latency is measured by hardware-only apply calls. Serving metrics are read from the fixed-work phase-switch gate and are not re-run here.",
        "",
        f"Serving source: `{resolve(config['serving_source'])}`.",
        "",
        "| Transition | Control samples | Control apply p50 ms | Control apply p95 ms | Serving switch p50 ms | Serving switch p95 ms | First decode gap p95 ms | Steady ITL p95 ms | Steady ITL source |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        def fmt(key: str) -> str:
            value = row.get(key)
            return "--" if value is None else f"{float(value):.2f}"
        lines.append(
            f"| {row['transition']} | {row.get('samples', 0)} | {fmt('apply_latency_p50_ms')} | "
            f"{fmt('apply_latency_p95_ms')} | {fmt('serving_switch_p50_ms')} | "
            f"{fmt('serving_switch_p95_ms')} | {fmt('first_decode_gap_p95_ms')} | {fmt('steady_itl_p95_ms')} | {row.get('steady_itl_source', '--')} |"
        )
    lines += [
        "",
        "The control columns describe only the hardware transition. The first decode gap includes token-stream timing plus the transition. The current v2 serving source contains the patched steady-ITL field; older v1 sources remain supported through an explicitly labeled legacy fallback.",
        "",
    ]
    atomic_text(run_dir / "RESULTS.md", "\n".join(lines))
    emit(event="report", rows=len(rows), output=str(run_dir / "RESULTS.md"))


def run(config_path: Path, config: dict[str, Any], run_dir: Path, preset: str) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("control-path run requires sudo -E")
    _settings, base = load_inputs(config_path)[1:]
    available = points(_settings)
    transitions = config["transitions"]
    repeats = int(config["quick_repeats"] if preset == "quick" else config["repeats"])
    run_dir.mkdir(parents=True, exist_ok=True)
    journal = run_dir / "control_rows.jsonl"
    existing = {
        (row["transition"], int(row["repeat"]))
        for row in read_jsonl(journal)
    }
    pending = [
        (transition, repeat)
        for repeat in range(repeats)
        for transition in transitions
        if (transition["name"], repeat) not in existing
    ]
    if not pending:
        report(config, run_dir)
        return
    if any(config["points"][key] not in available for key in config["points"]):
        missing = [config["points"][key] for key in config["points"] if config["points"][key] not in available]
        raise RuntimeError(f"Unknown hardware points: {missing}")
    campaign = run_dir / "campaign.lock"
    with exclusive_flock(campaign), exclusive_flock("/run/energyinfra-v2-hardware.lock"):
        hw = IsolatedHardware(base)
        controller = PhaseSwitchController(hw)
        snapshot = hw.state()
        atomic_json(run_dir / "hardware_snapshot.json", snapshot)
        atomic_json(run_dir / "restore_pending.json", {"pending": True})
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
        try:
            emit(event="start", preset=preset, pending_jobs=len(pending), total_jobs=len(transitions) * repeats)
            with journal.open("a", buffering=1) as stream:
                for transition, repeat in pending:
                    if STOP:
                        break
                    source_key = transition["from"]
                    target_key = transition["to"]
                    controller.apply(available[config["points"][source_key]], source_key)
                    time.sleep(float(config["measurement"]["settle_s"]))
                    measured = controller.apply(available[config["points"][target_key]], transition["name"])
                    row = {
                        "schema": "energyinfra-thor-phase-control-row-v1",
                        "transition": transition["name"],
                        "from": source_key,
                        "to": target_key,
                        "repeat": repeat,
                        "ok": True,
                        "latency_ms": measured["latency_ms"],
                        "result": measured["result"],
                    }
                    stream.write(json.dumps(row, sort_keys=True) + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                    emit(event="control_transition", transition=transition["name"], repeat=repeat, latency_ms=round(row["latency_ms"], 3))
        finally:
            hw.restore(snapshot)
            atomic_json(run_dir / "restore_pending.json", {"pending": False})
            release_ownership(run_dir)
            emit(event="hardware_restored")
    if not STOP:
        report(config, run_dir)


def restore(config_path: Path, run_dir: Path) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("restore requires sudo -E")
    _settings, base = load_inputs(config_path)[1:]
    snapshot = load_json(run_dir / "hardware_snapshot.json")
    with exclusive_flock("/run/energyinfra-v2-hardware.lock"):
        IsolatedHardware(base).restore(snapshot)
    atomic_json(run_dir / "restore_pending.json", {"pending": False})
    release_ownership(run_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("run", "report", "restore"))
    parser.add_argument("--config", default="configs/experiments/thor_phase_control_path_v1.json")
    parser.add_argument("--run-dir", default=None)
    parser.add_argument("--preset", choices=("quick", "full"), default="quick")
    args = parser.parse_args()
    config_path = resolve(args.config).resolve()
    config = load_json(config_path)
    run_dir = resolve(args.run_dir or config["output_dir"]).resolve()
    if args.stage == "run":
        run(config_path, config, run_dir, args.preset)
    elif args.stage == "report":
        report(config, run_dir)
    else:
        restore(config_path, run_dir)


if __name__ == "__main__":
    main()
