#!/usr/bin/env python3
"""Select a Thor policy from an existing summary without running hardware."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.energyinfra.control.multi_objective import Preference, SLOConstraint, select_candidates
from src.energyinfra.core.atomic import atomic_json, atomic_text
from src.energyinfra.core.paths import load_json, resolve


def adapt_row(row: dict[str, Any], slo_key: str | None) -> dict[str, Any]:
    """Normalize common fixed-trace and capacity-summary field names."""

    result = dict(row)
    aliases = {
        "avg_power_w": ("avg_power_w", "fixed_horizon_avg_power_w", "drain_avg_power_w"),
        "energy_per_token_j": ("energy_per_token_j", "energy_per_completed_token_j"),
        "ttft_p95_ms": ("ttft_p95_ms", "ttft_end_to_end_p95_ms"),
        "tpot_p95_ms": ("tpot_p95_ms",),
    }
    for target, names in aliases.items():
        if target not in result:
            for name in names:
                if name in result:
                    result[target] = result[name]
                    break
    if "complete" not in result:
        result["complete"] = bool(result.get("complete_repeats", False))
    if "observed_attainment" not in result and slo_key and isinstance(result.get("slo"), dict):
        selected_slo = result["slo"].get(slo_key, {})
        if "attainment" in selected_slo:
            result["observed_attainment"] = selected_slo["attainment"]
    result.setdefault("strategy", result.get("label", "unnamed"))
    return result


def render(result: Any, source: Path, preference_name: str | None) -> str:
    lines = [
        "# Thor multi-objective policy selection",
        "",
        f"Source summary: `{source}`",
        f"Mode: `{result.mode}`",
        f"Objectives: `{', '.join(result.objectives)}`",
        f"Eligible candidates: **{len(result.eligible)}**",
        f"Pareto candidates: **{len(result.pareto)}**",
        f"Preference: `{preference_name or 'lexicographic objective order'}`",
        "",
        "| Strategy | Hard SLO feasible | Pareto | Avg W | J/token | TTFT p95 ms | TPOT p95 ms | SLO violation | Score |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in result.eligible:
        fmt = lambda key: "--" if row.get(key) is None else f"{float(row[key]):.4f}"
        lines.append(
            f"| {row.get('strategy', '--')} | {'yes' if row.get('hard_slo_feasible') else 'no'} | "
            f"{'yes' if row.get('multiobjective_pareto') else 'no'} | {fmt('avg_power_w')} | "
            f"{fmt('energy_per_token_j')} | {fmt('ttft_p95_ms')} | {fmt('tpot_p95_ms')} | "
            f"{fmt('slo_violation_rate')} | {fmt('normalized_score')} |"
        )
    lines += ["", f"Selected strategy: **{(result.selected or {}).get('strategy', '--')}**", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--mode", choices=("hard", "soft"), default="hard")
    parser.add_argument("--policy", default="configs/experiments/thor_multiobjective_policy_v1.json")
    parser.add_argument("--preference", choices=("power_first", "energy_first", "latency_first"), default=None)
    parser.add_argument("--slo-key", default=None, help="Nested capacity-summary SLO key used for attainment")
    parser.add_argument("--ttft-p95-ms", type=float, default=None)
    parser.add_argument("--tpot-p95-ms", type=float, default=None)
    args = parser.parse_args()

    source = args.summary.resolve()
    raw = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise RuntimeError("summary must be a non-empty JSON list")
    rows = [adapt_row(row, args.slo_key) for row in raw]
    policy = load_json(resolve(args.policy))
    preference = None
    if args.preference:
        preference = Preference(policy["preferences"][args.preference])
    hard_config = policy.get("hard_slo", {})
    slo = SLOConstraint(
        required_attainment=float(hard_config.get("required_attainment", 0.95)),
        ttft_p95_ms=args.ttft_p95_ms,
        tpot_p95_ms=args.tpot_p95_ms,
    )
    result = select_candidates(rows, mode=args.mode, slo=slo, preference=preference)
    output = args.output.resolve()
    atomic_json(output / "selection.json", {
        "schema": "energyinfra-thor-policy-selection-v1",
        "source_summary": str(source),
        "mode": result.mode,
        "objectives": list(result.objectives),
        "preference": args.preference,
        "eligible": list(result.eligible),
        "pareto": list(result.pareto),
        "selected": result.selected,
    })
    atomic_text(output / "RESULTS.md", render(result, source, args.preference))
    print(json.dumps({
        "mode": result.mode,
        "eligible": len(result.eligible),
        "pareto": len(result.pareto),
        "selected": (result.selected or {}).get("strategy"),
        "output": str(output),
    }, sort_keys=True))


if __name__ == "__main__":
    main()

