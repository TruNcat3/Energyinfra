#!/usr/bin/env python3
"""Evaluate fixed-trace designs with hard and soft SLO Pareto frontiers."""

from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path


HARD_OBJECTIVES = (
    "avg_power_w",
    "energy_per_token_j",
    "ttft_end_to_end_p95_ms",
    "tpot_p95_ms",
)
SOFT_OBJECTIVES = (
    "slo_violation_rate",
    "avg_power_w",
    "energy_per_token_j",
    "ttft_end_to_end_p95_ms",
    "tpot_p95_ms",
)


def load(path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def finite(value):
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def hypervolume(points):
    """Exact normalized hypervolume against the all-ones reference point."""
    if not points:
        return 0.0
    if len(points) > 20:
        raise RuntimeError("Exact hypervolume is limited to 20 Pareto points")
    dimensions = len(points[0])
    total = 0.0
    for mask in range(1, 1 << len(points)):
        lower = [0.0] * dimensions
        bits = 0
        for index, point in enumerate(points):
            if mask & (1 << index):
                bits += 1
                for dimension, value in enumerate(point):
                    lower[dimension] = max(lower[dimension], value)
        volume = math.prod(max(0.0, 1.0 - value) for value in lower)
        total += volume if bits % 2 else -volume
    return max(0.0, min(1.0, total))


def dominates(left, right, objectives):
    left_values = [float(left[key]) for key in objectives]
    right_values = [float(right[key]) for key in objectives]
    return all(a <= b for a, b in zip(left_values, right_values)) and any(
        a < b for a, b in zip(left_values, right_values)
    )


def evaluate(source_rows, mode):
    objectives = HARD_OBJECTIVES if mode == "constrained" else SOFT_OBJECTIVES
    rows = []
    for source in source_rows:
        row = copy.deepcopy(source)
        row["slo_violation_rate"] = 1.0 - float(row["observed_attainment"])
        eligible = bool(row.get("complete") and row.get("comparable_fixed_work"))
        if mode == "constrained":
            eligible = eligible and bool(row.get("all_repeats_observed_slo_pass"))
        eligible = eligible and all(finite(row.get(key)) for key in objectives)
        row["multiobjective_eligible"] = eligible
        row["multiobjective_pareto"] = False
        row["normalized_distance_to_ideal"] = None
        row["hypervolume_contribution"] = None
        if eligible:
            rows.append(row)

    if not rows:
        return {
            "mode": mode,
            "objectives": list(objectives),
            "eligible_design_count": 0,
            "pareto_design_count": 0,
            "ideal_point": {},
            "nadir_point": {},
            "normalized_hypervolume": 0.0,
            "rows": [
                dict(copy.deepcopy(source), slo_violation_rate=1.0 - float(source["observed_attainment"]),
                     multiobjective_eligible=False, multiobjective_pareto=False,
                     normalized_distance_to_ideal=None, hypervolume_contribution=None)
                for source in source_rows
            ],
        }

    ideal = {key: min(float(row[key]) for row in rows) for key in objectives}
    nadir = {key: max(float(row[key]) for row in rows) for key in objectives}
    scales = {key: max(1e-12, nadir[key] - ideal[key]) for key in objectives}
    for row in rows:
        row["normalized_objectives"] = {
            key: (float(row[key]) - ideal[key]) / scales[key] for key in objectives
        }
        row["normalized_distance_to_ideal"] = math.sqrt(sum(
            value * value for value in row["normalized_objectives"].values()
        ))

    frontier = [
        row for row in rows
        if not any(dominates(other, row, objectives) for other in rows if other is not row)
    ]
    for row in frontier:
        row["multiobjective_pareto"] = True
    points = [
        [row["normalized_objectives"][key] for key in objectives]
        for row in frontier
    ]
    total_hypervolume = hypervolume(points)
    for index, row in enumerate(frontier):
        remaining = points[:index] + points[index + 1:]
        row["hypervolume_contribution"] = max(0.0, total_hypervolume - hypervolume(remaining))

    by_name = {row["strategy"]: row for row in rows}
    output_rows = []
    for source in source_rows:
        row = by_name.get(source["strategy"])
        if row is None:
            row = dict(copy.deepcopy(source), slo_violation_rate=1.0 - float(source["observed_attainment"]),
                       multiobjective_eligible=False, multiobjective_pareto=False,
                       normalized_distance_to_ideal=None, hypervolume_contribution=None,
                       normalized_objectives=None)
        output_rows.append(row)
    return {
        "mode": mode,
        "objectives": list(objectives),
        "eligible_design_count": len(rows),
        "pareto_design_count": len(frontier),
        "ideal_point": ideal,
        "nadir_point": nadir,
        "normalized_hypervolume": total_hypervolume,
        "rows": output_rows,
    }


def format_number(value):
    return "--" if value is None else f"{float(value):.5f}"


def render_table(result):
    lines = [
        f"### {result['mode']}",
        "",
        f"Eligible designs: **{result['eligible_design_count']}**; "
        f"Pareto designs: **{result['pareto_design_count']}**; "
        f"normalized hypervolume: **{result['normalized_hypervolume']:.6f}**.",
        "",
        "| Strategy | Eligible | Pareto | SLO violation | HV contribution | Distance | W | J/token | TTFT p95 ms | TPOT p95 ms |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in result["rows"]:
        lines.append(
            f"| {row.get('strategy', '--')} | "
            f"{'yes' if row['multiobjective_eligible'] else 'no'} | "
            f"{'yes' if row['multiobjective_pareto'] else 'no'} | "
            f"{format_number(row.get('slo_violation_rate'))} | "
            f"{format_number(row.get('hypervolume_contribution'))} | "
            f"{format_number(row.get('normalized_distance_to_ideal'))} | "
            f"{format_number(row.get('avg_power_w'))} | "
            f"{format_number(row.get('energy_per_token_j'))} | "
            f"{format_number(row.get('ttft_end_to_end_p95_ms'))} | "
            f"{format_number(row.get('tpot_p95_ms'))} |"
        )
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary_path = args.summary.resolve()
    output_dir = args.output.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    source_rows = load(summary_path)
    if not isinstance(source_rows, list):
        raise RuntimeError("summary must be a JSON list")

    result = {
        "schema": "energyinfra-thor-multiobjective-evaluation-v2",
        "source_summary": str(summary_path),
        "hard_slo": evaluate(source_rows, "constrained"),
        "soft_slo": evaluate(source_rows, "soft_slo"),
        "interpretation": {
            "hard_slo": "deployment-feasible Pareto only",
            "soft_slo": "research comparison; SLO violation is an objective, not a pass",
            "slo_violation_rate": "1 - observed_attainment",
        },
    }
    json_path = output_dir / "MULTIOBJECTIVE_V2.json"
    md_path = output_dir / "MULTIOBJECTIVE_V2.md"
    json_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        "# Thor multi-objective evaluation v2",
        "",
        "The same serving summary is evaluated in two ways.",
        "Hard SLO excludes infeasible designs for deployment claims.",
        "Soft SLO retains every complete comparable design and minimizes SLO violation rate together with power, energy/token, TTFT and TPOT.",
        "Soft-SLO Pareto membership is a research tradeoff, not an SLO guarantee.",
        "",
    ]
    lines.extend(render_table(result["hard_slo"])); lines.extend(["", ""])
    lines.extend(render_table(result["soft_slo"])); lines.extend([
        "",
        "Hypervolume is normalized to each mode's ideal/nadir box with an all-ones reference point.",
        "A lower SLO violation rate is better; zero means all offered requests passed the declared SLO.",
    ])
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({
        "hard_slo_hypervolume": result["hard_slo"]["normalized_hypervolume"],
        "soft_slo_hypervolume": result["soft_slo"]["normalized_hypervolume"],
        "hard_slo_pareto": result["hard_slo"]["pareto_design_count"],
        "soft_slo_pareto": result["soft_slo"]["pareto_design_count"],
        "json": str(json_path),
        "markdown": str(md_path),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
