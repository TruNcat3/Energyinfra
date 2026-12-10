#!/usr/bin/env python3
"""Enumerate multi-objective policy choices for one frozen serving summary."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.energyinfra.control.serving_plan import build_serving_plan
from src.energyinfra.core.atomic import atomic_json, atomic_text
from src.energyinfra.core.paths import load_json, resolve


DEFAULT_PLAN_CONFIG = ROOT / "configs/experiments/thor_multiobjective_serving_plan_v1.json"
PREFERENCES = ("power_first", "energy_first", "latency_first")
MODES = ("hard", "soft")


def _decision_row(mode: str, preference: str, decision: dict[str, Any]) -> dict[str, Any]:
    selected = decision.get("selected") or {}
    return {
        "mode": mode,
        "preference": preference,
        "profile": decision["profile"],
        "slo": decision["slo"]["name"],
        "status": decision["status"],
        "eligible_count": decision["eligible_count"],
        "pareto_count": decision["pareto_count"],
        "pareto_strategies": decision["pareto_strategies"],
        "selected_strategy": selected.get("strategy"),
        "avg_power_w": selected.get("avg_power_w"),
        "energy_per_token_j": selected.get("energy_per_token_j"),
        "ttft_p95_ms": selected.get("ttft_p95_ms"),
        "tpot_p95_ms": selected.get("tpot_p95_ms"),
        "observed_attainment": selected.get("observed_attainment"),
        "hard_slo_feasible": selected.get("hard_slo_feasible"),
    }


def analyze(summary: Any, serving_config: dict[str, Any], policy_config: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for mode in MODES:
        for preference in PREFERENCES:
            plan = build_serving_plan(
                summary,
                serving_config,
                policy_config,
                mode=mode,
                preference_name=preference,
                slo_name="all",
            )
            rows.extend(_decision_row(mode, preference, decision) for decision in plan["decisions"])
    return rows


def _fmt(value: Any) -> str:
    if value is None:
        return "--"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def render(rows: list[dict[str, Any]], *, source_summary: str, serving_config: str) -> str:
    lines = [
        "# Thor policy sensitivity matrix",
        "",
        "> Offline analysis only: no hardware frequency, server process or telemetry was changed.",
        "",
        f"- Summary: `{source_summary}`",
        f"- Serving config: `{serving_config}`",
        "",
        "| Mode | Preference | Profile | SLO | Status | Selected | Pareto set | Avg W | J/token | TTFT p95 | TPOT p95 | Attainment |",
        "|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f"| {row['mode']} | {row['preference']} | {row['profile']} | {row['slo']} | {row['status']} | "
            f"{row['selected_strategy'] or '--'} | {', '.join(row['pareto_strategies']) or '--'} | "
            f"{_fmt(row['avg_power_w'])} | {_fmt(row['energy_per_token_j'])} | "
            f"{_fmt(row['ttft_p95_ms'])} | {_fmt(row['tpot_p95_ms'])} | "
            f"{_fmt(row['observed_attainment'])} |"
        )
    lines += [
        "",
        "Hard mode is the deployment gate; soft mode keeps SLO violations as an explicit objective.",
        "A selected strategy is a policy choice for the stated preference, not a global optimum.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--plan-config", default=str(DEFAULT_PLAN_CONFIG), type=Path)
    args = parser.parse_args()

    plan_config = load_json(resolve(args.plan_config))
    serving_path = resolve(plan_config["serving_config"])
    policy_path = resolve(plan_config["policy_config"])
    summary_path = args.summary.resolve()
    rows = analyze(
        json.loads(summary_path.read_text(encoding="utf-8")),
        load_json(serving_path),
        load_json(policy_path),
    )
    output = args.output.resolve()
    document = {
        "schema": "energyinfra-thor-policy-sensitivity-v1",
        "source_summary": str(summary_path),
        "serving_config": str(serving_path),
        "rows": rows,
        "hardware_mutation": False,
    }
    atomic_json(output / "sensitivity.json", document)
    atomic_text(output / "RESULTS.md", render(rows, source_summary=str(summary_path), serving_config=str(serving_path)))
    print(json.dumps({"output": str(output), "rows": len(rows)}, sort_keys=True))


if __name__ == "__main__":
    main()
