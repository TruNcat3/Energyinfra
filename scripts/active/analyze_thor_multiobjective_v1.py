#!/usr/bin/env python3
"""Score a fixed-trace serving summary with constrained multi-objective metrics."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


OBJECTIVES = (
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


def dominates(left, right):
    values_left = [float(left[key]) for key in OBJECTIVES]
    values_right = [float(right[key]) for key in OBJECTIVES]
    return all(a <= b for a, b in zip(values_left, values_right)) and any(
        a < b for a, b in zip(values_left, values_right)
    )


def hypervolume(points):
    """Exact normalized hypervolume against the all-ones reference point."""
    if not points:
        return 0.0
    if len(points) > 20:
        raise RuntimeError("Exact hypervolume is limited to 20 Pareto points")
    total = 0.0
    count = len(points)
    for mask in range(1, 1 << count):
        lower = [0.0] * len(OBJECTIVES)
        bits = 0
        for index, point in enumerate(points):
            if mask & (1 << index):
                bits += 1
                for dimension, value in enumerate(point):
                    lower[dimension] = max(lower[dimension], value)
        volume = math.prod(max(0.0, 1.0 - value) for value in lower)
        total += volume if bits % 2 else -volume
    return max(0.0, min(1.0, total))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    summary_path = args.summary.resolve()
    rows = load(summary_path)
    if not isinstance(rows, list):
        raise RuntimeError("summary must be a JSON list")
    output_dir = (args.output or summary_path.parent).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    feasible = [
        row for row in rows
        if row.get("complete")
        and row.get("comparable_fixed_work")
        and row.get("all_repeats_observed_slo_pass")
        and all(finite(row.get(key)) for key in OBJECTIVES)
    ]
    ideal = {key: min(float(row[key]) for row in feasible) for key in OBJECTIVES} if feasible else {}
    nadir = {key: max(float(row[key]) for row in feasible) for key in OBJECTIVES} if feasible else {}

    normalized = {}
    for key in OBJECTIVES:
        span = nadir[key] - ideal[key] if feasible else 0.0
        normalized[key] = span if span > 0 else 1.0

    for row in rows:
        row["multiobjective_feasible"] = row in feasible
        row["multiobjective_pareto"] = False
        row["normalized_distance_to_ideal"] = None
        row["hypervolume_contribution"] = None
        if row in feasible:
            row["normalized_objectives"] = {
                key: (float(row[key]) - ideal[key]) / normalized[key]
                for key in OBJECTIVES
            }
            row["normalized_distance_to_ideal"] = math.sqrt(sum(
                value * value for value in row["normalized_objectives"].values()
            ))
        else:
            row["normalized_objectives"] = None

    frontier = [
        row for row in feasible
        if not any(dominates(other, row) for other in feasible if other is not row)
    ]
    for row in frontier:
        row["multiobjective_pareto"] = True

    frontier_points = [
        [row["normalized_objectives"][key] for key in OBJECTIVES]
        for row in frontier
    ]
    frontier_hv = hypervolume(frontier_points)
    for index, row in enumerate(frontier):
        without = frontier_points[:index] + frontier_points[index + 1:]
        row["hypervolume_contribution"] = max(0.0, frontier_hv - hypervolume(without))

    result = {
        "schema": "energyinfra-thor-multiobjective-evaluation-v1",
        "source_summary": str(summary_path),
        "objectives": list(OBJECTIVES),
        "direction": "lower_is_better",
        "constraints": {
            "complete": True,
            "comparable_fixed_work": True,
            "all_repeats_observed_slo_pass": True,
        },
        "feasible_design_count": len(feasible),
        "pareto_design_count": len(frontier),
        "ideal_point": ideal,
        "nadir_point": nadir,
        "normalized_hypervolume": frontier_hv,
        "rows": rows,
    }
    json_path = output_dir / "MULTIOBJECTIVE.json"
    md_path = output_dir / "MULTIOBJECTIVE.md"
    json_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    lines = [
        "# Constrained multi-objective evaluation",
        "",
        "Infeasible rows are excluded before Pareto and hypervolume calculation.",
        "All four objectives are minimized: average power, energy/token, TTFT p95 and TPOT p95.",
        "Hypervolume is normalized to the feasible-set ideal/nadir box and uses an all-ones reference.",
        "",
        f"Feasible designs: **{len(feasible)}**",
        f"Pareto designs: **{len(frontier)}**",
        f"Normalized hypervolume: **{frontier_hv:.6f}**",
        "",
        "| Strategy | Feasible | Pareto | HV contribution | Distance to ideal | W | J/token | TTFT p95 ms | TPOT p95 ms |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        def number(value):
            return "--" if value is None else f"{float(value):.4f}"

        lines.append(
            f"| {row.get('strategy', '--')} | "
            f"{'yes' if row['multiobjective_feasible'] else 'no'} | "
            f"{'yes' if row['multiobjective_pareto'] else 'no'} | "
            f"{number(row['hypervolume_contribution'])} | "
            f"{number(row['normalized_distance_to_ideal'])} | "
            f"{number(row.get('avg_power_w'))} | {number(row.get('energy_per_token_j'))} | "
            f"{number(row.get('ttft_end_to_end_p95_ms'))} | {number(row.get('tpot_p95_ms'))} |"
        )
    lines.extend([
        "",
        "A Pareto label means non-dominated among feasible rows only; it is not a unique optimum.",
        "Hypervolume contribution measures the loss in frontier volume when removing one frontier row.",
        "The metric does not convert SLO failures into wins or compensate for missing fixed work.",
    ])
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({
        "feasible_designs": len(feasible),
        "pareto_designs": len(frontier),
        "normalized_hypervolume": frontier_hv,
        "json": str(json_path),
        "markdown": str(md_path),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
