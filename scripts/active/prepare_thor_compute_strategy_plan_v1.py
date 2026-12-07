#!/usr/bin/env python3
"""Expand the Thor compute-strategy matrix into a deterministic offline plan."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "configs/experiments/thor_compute_strategy_matrix_v1.json"


def job_id(payload):
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output", type=Path, default=ROOT / "data/protocol_v2/thor_compute_strategy_matrix_v1/strategy_plan.json")
    args = parser.parse_args()
    config_path = args.config if args.config.is_absolute() else ROOT / args.config
    output = args.output if args.output.is_absolute() else ROOT / args.output
    config = json.loads(config_path.read_text(encoding="utf-8"))
    hardware = config["hardware"]
    runtime = config["runtime"]
    placement = config["placement"]
    phase = config["phase"]
    dimensions = {
        "gpu_hz": len(hardware["gpu_hz"]), "emc_hz": len(hardware["emc_hz"]),
        "cpu_floor_khz": len(hardware["cpu_floor_khz"]), "cpu_khz": len(hardware["cpu_khz"]),
        "n_batch": len(runtime["n_batch"]), "n_ubatch": len(runtime["n_ubatch"]),
        "parallel_slots": len(runtime["parallel_slots"]), "closed_loop_concurrency": len(runtime["closed_loop_concurrency"]),
        "context_tokens": len(runtime["context_tokens"]), "phase": len(phase),
        "workloads": len(config["workloads"]), "slo_profiles": len(config["slo_profiles"]),
    }
    quick_jobs = []
    for model in config["models"]:
        placement_values = placement["moe_cpu_layers"] if model["family"] == "moe" else placement["dense_gpu_layers"]
        # Keep the committed artifact small. Full expansion is represented by
        # dimensions and deterministic job IDs; Stage 1A/1B expands only after
        # screening has removed invalid combinations.
        for place, policy in itertools.product(placement_values[:1], phase):
            payload = {
                "model": model["id"], "gpu_hz": hardware["gpu_hz"][2], "emc_hz": hardware["emc_hz"][1],
                "cpu_floor_khz": hardware["cpu_floor_khz"][1], "cpu_khz": hardware["cpu_khz"][0],
                "n_batch": runtime["n_batch"][1], "n_ubatch": runtime["n_ubatch"][1],
                "parallel_slots": runtime["parallel_slots"][0], "concurrency": runtime["closed_loop_concurrency"][0],
                "context_tokens": runtime["context_tokens"][0], "placement": place, "phase": policy["id"],
                "workload": config["workloads"][0], "slo": config["slo_profiles"][1]["id"],
            }
            quick_jobs.append({"job_id": job_id(payload), **payload})
    per_model = math.prod(dimensions.values())
    full_job_count = per_model * len(config["models"])
    plan = {
        "schema": "energyinfra-thor-compute-strategy-plan-v1",
        "source_config": str(config_path),
        "dimensions": dimensions,
        "hardware_points": math.prod(len(values) for values in hardware.values()),
        "full_jobs_per_model": per_model,
        "job_count": full_job_count,
        "quick_jobs": quick_jobs,
        "execution_policy": {
            "stage1a": "screen hardware/runtime/placement without energy before serving expansion",
            "stage1b": "measure only validated candidates with frozen traces and joint SLO",
            "scale_gate": "do not expand 20B or 30B-class models until load and fixed-work checks pass",
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = output.with_suffix(".md")
    summary.write_text(
        "# Thor compute strategy plan\n\n"
        f"- Source: `{config_path}`\n- Models: {len(config['models'])}\n"
        f"- Hardware Cartesian points: {plan['hardware_points']}\n- Full jobs per model: {plan['full_jobs_per_model']}\n- Full jobs: {plan['job_count']}\n- Committed quick jobs: {len(quick_jobs)}\n\n"
        "The full space is represented compactly by dimensions and stable job IDs. Stage 1A must screen candidates before Stage 1B energy serving; no single scalar optimum is defined.\n",
        encoding="utf-8",
    )
    print(json.dumps({"plan": str(output), "summary": str(summary), "job_count": full_job_count, "quick_jobs": len(quick_jobs)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
