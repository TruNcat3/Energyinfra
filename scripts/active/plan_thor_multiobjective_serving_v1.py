#!/usr/bin/env python3
"""Generate a hardware-free, workload-conditioned Thor serving policy plan."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.energyinfra.control.serving_plan import build_serving_plan, render_plan
from src.energyinfra.core.atomic import atomic_json, atomic_text
from src.energyinfra.core.paths import load_json, resolve


DEFAULT_PLAN_CONFIG = ROOT / "configs/experiments/thor_multiobjective_serving_plan_v1.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", required=True, type=Path, help="Frozen serving summary.json")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--plan-config", default=str(DEFAULT_PLAN_CONFIG), type=Path)
    parser.add_argument("--serving-config", type=Path, default=None)
    parser.add_argument("--policy-config", type=Path, default=None)
    parser.add_argument("--mode", choices=("hard", "soft"), default=None)
    parser.add_argument("--preference", choices=("power_first", "energy_first", "latency_first"), default=None)
    parser.add_argument("--slo", default="all", help="SLO profile name or 'all'")
    args = parser.parse_args()

    plan_config = load_json(resolve(args.plan_config))
    serving_path = resolve(args.serving_config or plan_config["serving_config"])
    policy_path = resolve(args.policy_config or plan_config["policy_config"])
    summary_path = args.summary.resolve()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    serving_config = load_json(serving_path)
    policy_config = load_json(policy_path)
    plan = build_serving_plan(
        summary,
        serving_config,
        policy_config,
        mode=args.mode or plan_config.get("default_mode", "hard"),
        preference_name=args.preference or plan_config.get("default_preference", "power_first"),
        slo_name=args.slo,
    )
    plan["source_summary"] = str(summary_path)
    plan["source_summary_sha256"] = hashlib.sha256(summary_path.read_bytes()).hexdigest()
    plan["serving_config"] = str(serving_path)
    plan["policy_config"] = str(policy_path)
    output = args.output.resolve()
    atomic_json(output / "policy_plan.json", plan)
    atomic_text(output / "RESULTS.md", render_plan(plan, source_summary=str(summary_path), serving_config=str(serving_path)))
    selected = [
        {
            "profile": decision["profile"],
            "slo": decision["slo"]["name"],
            "strategy": (decision.get("selected") or {}).get("strategy"),
            "status": decision["status"],
        }
        for decision in plan["decisions"]
    ]
    print(json.dumps({"output": str(output), "decisions": selected}, sort_keys=True))


if __name__ == "__main__":
    main()
