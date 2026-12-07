#!/usr/bin/env python3
"""Add hard/soft multi-objective metrics to a capacity-frontier summary."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.active.analyze_thor_multiobjective_v2 import evaluate


def load(path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def finite(value):
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def adapt(row, slo_name):
    slo = row["slo"][slo_name]
    metrics = {
        "avg_power_w": row.get("fixed_horizon_avg_power_w"),
        "energy_per_token_j": row.get("energy_per_completed_token_j"),
        "ttft_end_to_end_p95_ms": row.get("ttft_p95_ms"),
        "tpot_p95_ms": row.get("tpot_p95_ms"),
    }
    return {
        "strategy": row["strategy"],
        "profile": row["profile"],
        "offered_output_tps": int(row["profile"].rsplit("_", 1)[1]),
        "complete": bool(row.get("complete_repeats")),
        "comparable_fixed_work": bool(row.get("comparable_fixed_work")),
        "all_repeats_observed_slo_pass": bool(slo.get("all_repeats_feasible")),
        "observed_attainment": float(slo["attainment"]),
        **metrics,
    }


def case_report(rows, profile, slo_name):
    selected = [adapt(row, slo_name) for row in rows if row["profile"] == profile]
    selected = [
        row for row in selected
        if all(finite(row.get(key)) for key in (
            "avg_power_w", "energy_per_token_j", "ttft_end_to_end_p95_ms", "tpot_p95_ms"
        ))
    ]
    hard = evaluate(selected, "constrained")
    soft = evaluate(selected, "soft_slo")
    return {
        "profile": profile,
        "offered_output_tps": int(profile.rsplit("_", 1)[1]),
        "slo": slo_name,
        "hard": hard,
        "soft": soft,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary_path = args.summary.resolve()
    output_dir = args.output.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = load(summary_path)
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("summary must be a non-empty JSON list")
    profiles = sorted({row["profile"] for row in rows}, key=lambda value: int(value.rsplit("_", 1)[1]))
    slo_names = sorted({name for row in rows for name in row.get("slo", {})})
    cases = [case_report(rows, profile, slo_name) for slo_name in slo_names for profile in profiles]

    capacity = []
    for slo_name in slo_names:
        slo_cases = [case for case in cases if case["slo"] == slo_name]
        hard_rates = [case["offered_output_tps"] for case in slo_cases if case["hard"]["eligible_design_count"]]
        capacity.append({
            "slo": slo_name,
            "hard_capacity_tps": max(hard_rates) if hard_rates else None,
            "rates": [{
                "offered_output_tps": case["offered_output_tps"],
                "hard_feasible_designs": case["hard"]["eligible_design_count"],
                "hard_pareto_designs": case["hard"]["pareto_design_count"],
                "hard_hypervolume": case["hard"]["normalized_hypervolume"],
                "soft_pareto_designs": case["soft"]["pareto_design_count"],
                "soft_hypervolume": case["soft"]["normalized_hypervolume"],
                "soft_pareto_strategies": [
                    row["strategy"] for row in case["soft"]["rows"]
                    if row["multiobjective_pareto"]
                ],
            } for case in slo_cases],
        })

    result = {
        "schema": "energyinfra-thor-capacity-multiobjective-v1",
        "source_summary": str(summary_path),
        "objectives": {
            "hard": ["avg_power_w", "energy_per_token_j", "ttft_end_to_end_p95_ms", "tpot_p95_ms"],
            "soft": ["slo_violation_rate", "avg_power_w", "energy_per_token_j",
                     "ttft_end_to_end_p95_ms", "tpot_p95_ms"],
        },
        "capacity": capacity,
        "cases": cases,
    }
    json_path = output_dir / "CAPACITY_MULTIOBJECTIVE.json"
    md_path = output_dir / "CAPACITY_MULTIOBJECTIVE.md"
    json_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    lines = [
        "# Thor capacity multi-objective evaluation",
        "",
        "Hard SLO metrics exclude designs that fail every-repeat feasibility.",
        "Soft SLO metrics retain complete designs and minimize SLO violation rate together with power, energy/token, TTFT and TPOT.",
        "Hypervolume values are normalized within each SLO and offered-rate case; values across different cases are not directly comparable.",
        "",
    ]
    for item in capacity:
        lines.extend([
            f"## {item['slo']}",
            "",
            f"Hard-SLO capacity: **{item['hard_capacity_tps'] if item['hard_capacity_tps'] is not None else 'none'} output-token/s**",
            "",
            "| Offered tps | Hard feasible | Hard Pareto | Hard HV | Soft Pareto | Soft HV | Soft Pareto strategies |",
            "|---:|---:|---:|---:|---:|---:|---|",
        ])
        for rate in item["rates"]:
            lines.append(
                f"| {rate['offered_output_tps']} | {rate['hard_feasible_designs']} | "
                f"{rate['hard_pareto_designs']} | {rate['hard_hypervolume']:.6f} | "
                f"{rate['soft_pareto_designs']} | {rate['soft_hypervolume']:.6f} | "
                f"{', '.join(rate['soft_pareto_strategies']) or '--'} |"
            )
        lines.append("")
    lines.extend([
        "## Interpretation",
        "",
        "The hard frontier answers which designs can be deployed under the SLO.",
        "The soft frontier answers how energy and service quality trade off after the offered load exceeds that capacity.",
        "A soft-SLO Pareto point is not an SLO-compliant win.",
    ])
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({
        "cases": len(cases),
        "slos": len(slo_names),
        "profiles": len(profiles),
        "json": str(json_path),
        "markdown": str(md_path),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
