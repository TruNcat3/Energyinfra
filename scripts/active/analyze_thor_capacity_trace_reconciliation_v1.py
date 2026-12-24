#!/usr/bin/env python3
"""Compare the trace families in the Thor capacity reconciliation campaign."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import fmean


ROOT = Path(__file__).resolve().parents[2]


def resolve(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def load(path: Path):
    return json.loads(path.read_text())


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * fraction
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/experiments/thor_capacity_trace_reconciliation_v2.json")
    parser.add_argument("--run-dir", required=True)
    args = parser.parse_args()
    config = load(resolve(args.config))
    run_dir = resolve(args.run_dir)
    summary = load(run_dir / "summary.json")
    journal = {}
    for line in (run_dir / "rows.jsonl").read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            journal[(row["trace"], row["strategy"], int(row["repeat"]))] = row
    trace_meta = {item["profile"]: item for item in config["traces"]}
    groups = defaultdict(list)
    for row in summary:
        profile = row["trace"]
        meta = trace_meta[profile]
        rate = int(profile.rsplit("_", 1)[-1])
        family = meta["trace_family"]
        groups[(rate, family, row["strategy"])].append(row)

    def metric(rows, key):
        return fmean(float(row[key]) for row in rows)

    def slo_metric(rows, name, key):
        return fmean(float(row["slo"][name][key]) for row in rows)

    values = {}
    for key, rows in groups.items():
        raw_responses = []
        for row in rows:
            raw = journal.get((row["trace"], row["strategy"], int(row["repeat"])))
            if raw:
                raw_responses.extend(raw.get("responses", []))
        ttft = [float(item["ttft_end_to_end_ms"]) for item in raw_responses if item.get("ttft_end_to_end_ms") is not None]
        tpot = [float(item["tpot_ms"]) for item in raw_responses if item.get("tpot_ms") is not None]
        values[key] = {
            "label": rows[0]["label"],
            "power": metric(rows, "fixed_avg_power_w"),
            "energy": metric(rows, "accepted_energy_per_completed_token_j"),
            "edge_attainment": slo_metric(rows, "edge_relaxed", "attainment_demand"),
            "edge_goodput": slo_metric(rows, "edge_relaxed", "goodput_tps"),
            "ttft_p95": percentile(ttft, 0.95),
            "tpot_p95": percentile(tpot, 0.95),
        }

    lines = [
        "# Thor capacity trace reconciliation",
        "",
        "This report compares matched trace families from the same run directory.",
        "The legacy trace has a different total output budget and is shown as a historical reference.",
        "",
        "| Rate | Strategy | Legacy W | Matched homogeneous W | Coupled heterogeneous W | Homogeneous vs coupled |",
        "|---:|---|---:|---:|---:|---:|",
    ]
    rates = sorted({rate for rate, _, _ in values})
    strategies = sorted({strategy for _, _, strategy in values})
    for rate in rates:
        for strategy in strategies:
            legacy = values.get((rate, "legacy_six_request_spread", strategy))
            homogeneous = values.get((rate, "matched_homogeneous_10", strategy))
            coupled = values.get((rate, "coupled_stratified_10", strategy))
            if not all((legacy, homogeneous, coupled)):
                continue
            delta = (homogeneous["power"] / coupled["power"] - 1.0) * 100.0
            lines.append(
                f"| {rate} | {homogeneous['label']} | {legacy['power']:.2f} | "
                f"{homogeneous['power']:.2f} | {coupled['power']:.2f} | {delta:+.2f}% |"
            )

    lines += [
        "",
        "| Rate | Strategy | Family | J/token | TTFT p95 ms | TPOT p95 ms | Edge SLO attainment | Goodput tok/s |",
        "|---:|---|---|---:|---:|---:|---:|---:|",
    ]
    for (rate, family, strategy), value in sorted(values.items()):
        ttft = "--" if value["ttft_p95"] is None else f"{value['ttft_p95']:.2f}"
        tpot = "--" if value["tpot_p95"] is None else f"{value['tpot_p95']:.2f}"
        lines.append(
            f"| {rate} | {value['label']} | {family} | {value['energy']:.4f} | {ttft} | {tpot} | "
            f"{100 * value['edge_attainment']:.1f}% | {value['edge_goodput']:.2f} |"
        )

    output = run_dir / "RECONCILIATION.md"
    output.write_text("\n".join(lines) + "\n")
    print(json.dumps({"output": str(output), "rows": len(values)}, sort_keys=True))


if __name__ == "__main__":
    main()
