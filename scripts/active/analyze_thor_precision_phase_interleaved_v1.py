#!/usr/bin/env python3
"""Build a paired cross-precision summary for the Thor phase-aware experiment."""

from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PRECISIONS = ("Q4_K_M", "Q5_K_M", "Q8_0")
TRACES = ("mixed_think40_serial", "mixed_think80_serial")
STRATEGIES = (
    "static_gpu1116_emc3200",
    "phase_high_to_gpu1116_emc3200",
    "phase_high_to_low_emc",
)
LABELS = {
    "static_gpu1116_emc3200": "Static GPU1116/EMC3200",
    "phase_high_to_gpu1116_emc3200": "High prefill -> GPU1116/EMC3200",
    "phase_high_to_low_emc": "High prefill -> GPU1116/EMC2750",
}
T_CRIT_95 = {5: 2.776445105}


def atomic(path: Path, value: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(value)
    temporary.replace(path)


def interval(values: list[float]) -> tuple[float, float, float]:
    count = len(values)
    if count not in T_CRIT_95:
        raise RuntimeError(f"No registered 95% t critical value for n={count}")
    mean = statistics.mean(values)
    half = T_CRIT_95[count] * statistics.stdev(values) / math.sqrt(count)
    return mean, mean - half, mean + half


def paired_delta(candidate: dict, baseline: dict, field: str) -> float:
    base = float(baseline[field])
    return 100.0 * (float(candidate[field]) - base) / base


def load_precision(directory: Path, precision: str) -> tuple[list[dict], dict, list[dict]]:
    run = directory / precision / "full"
    required = ("rows.jsonl", "manifest.json", "aggregate.json", "restore_pending.json")
    missing = [name for name in required if not (run / name).is_file()]
    if missing:
        raise FileNotFoundError(f"{precision} is missing: {', '.join(missing)}")
    rows = [json.loads(line) for line in (run / "rows.jsonl").read_text().splitlines() if line.strip()]
    manifest = json.loads((run / "manifest.json").read_text())
    aggregates = json.loads((run / "aggregate.json").read_text())
    restore = json.loads((run / "restore_pending.json").read_text())
    if len(rows) != manifest["trials_expected"] or manifest["trials_expected"] != 40:
        raise RuntimeError(f"{precision}: expected 40 rows, found {len(rows)}")
    if manifest.get("trial_order") != "repeat_interleaved":
        raise RuntimeError(f"{precision}: trial order is not repeat_interleaved")
    if not all(bool(row["comparable_fixed_horizon"]) and bool(row["completed_exact"]) for row in rows):
        raise RuntimeError(f"{precision}: fixed-work integrity gate failed")
    if restore.get("pending"):
        raise RuntimeError(f"{precision}: hardware restoration is still pending")
    return rows, manifest, aggregates


def analyze(directory: Path) -> dict:
    result: dict = {"schema": "energyinfra-thor-precision-phase-summary-v1", "precisions": {}}
    for precision in PRECISIONS:
        rows, manifest, aggregates = load_precision(directory, precision)
        aggregate = {(row["trace"], row["strategy"]): row for row in aggregates}
        baseline = {(row["trace"], int(row["repeat"])): row for row in rows if row["strategy"] == "static_native_dynamic"}
        precision_result = {
            "model": manifest["model"],
            "model_sha256": manifest["model_sha256"],
            "binary_sha256": manifest["binary_sha256"],
            "trials": len(rows),
            "traces": {},
        }
        for trace in TRACES:
            native = aggregate[(trace, "static_native_dynamic")]
            trace_result = {
                "native": {
                    "energy_j": native["mean_fixed_total_energy_j"],
                    "average_power_w": native["mean_fixed_avg_power_w"],
                    "peak_power_w": native["mean_fixed_peak_power_w"],
                    "ttft_p95_ms": native["p95_ttft_end_to_end_ms"],
                    "tpot_p95_ms": native["p95_tpot_ms"],
                },
                "strategies": {},
            }
            for strategy in STRATEGIES:
                selected = [row for row in rows if row["trace"] == trace and row["strategy"] == strategy]
                energy = interval([
                    paired_delta(row, baseline[(trace, int(row["repeat"]))], "fixed_total_energy_j")
                    for row in selected
                ])
                peak = interval([
                    paired_delta(row, baseline[(trace, int(row["repeat"]))], "fixed_peak_power_w")
                    for row in selected
                ])
                summary = aggregate[(trace, strategy)]
                trace_result["strategies"][strategy] = {
                    "energy_delta_pct": energy[0],
                    "energy_ci95_pct": [energy[1], energy[2]],
                    "peak_delta_pct": peak[0],
                    "peak_ci95_pct": [peak[1], peak[2]],
                    "ttft_p95_ms": summary["p95_ttft_end_to_end_ms"],
                    "tpot_p95_ms": summary["p95_tpot_ms"],
                    "slo_100_attainment": summary["attainment_precision_3p5s_tpot100"],
                }
            precision_result["traces"][trace] = trace_result
        result["precisions"][precision] = precision_result
    return result


def pct(value: float) -> str:
    return f"{value:+.2f}%"


def render(summary: dict) -> str:
    lines = [
        "# Thor 7B Q4/Q5/Q8 phase-aware cross-precision summary",
        "",
        "All three formats use the same random-weight source, runtime, traces, hardware points and repeat-interleaved order. Each format completed 40 full trials and restored hardware.",
        "",
        "## Native precision baseline",
        "",
        "| Precision | Trace | Energy J | Average W | Peak W | TTFT p95 ms | TPOT p95 ms |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for precision in PRECISIONS:
        for trace in TRACES:
            native = summary["precisions"][precision]["traces"][trace]["native"]
            lines.append(
                f"| {precision} | {trace} | {native['energy_j']:.2f} | {native['average_power_w']:.2f} | "
                f"{native['peak_power_w']:.2f} | {native['ttft_p95_ms']:.1f} | {native['tpot_p95_ms']:.2f} |"
            )
    lines += [
        "",
        "## Paired strategy effects versus native dynamic",
        "",
        "Intervals are 95% paired t intervals over five repeats.",
        "",
        "| Precision | Trace | Strategy | Energy delta [95% CI] | Peak delta [95% CI] | TTFT p95 | TPOT p95 | SLO100 |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for precision in PRECISIONS:
        for trace in TRACES:
            for strategy in STRATEGIES:
                row = summary["precisions"][precision]["traces"][trace]["strategies"][strategy]
                energy_ci = row["energy_ci95_pct"]
                peak_ci = row["peak_ci95_pct"]
                lines.append(
                    f"| {precision} | {trace} | {LABELS[strategy]} | {pct(row['energy_delta_pct'])} "
                    f"[{pct(energy_ci[0])}, {pct(energy_ci[1])}] | {pct(row['peak_delta_pct'])} "
                    f"[{pct(peak_ci[0])}, {pct(peak_ci[1])}] | {row['ttft_p95_ms']:.1f} | "
                    f"{row['tpot_p95_ms']:.2f} | {100.0 * row['slo_100_attainment']:.1f}% |"
                )
    lines += [
        "",
        "## Interpretation",
        "",
        "- Q4/Q5/Q8 all retain SLO-feasible lower-power operating points, but the energy winner is precision- and trace-dependent.",
        "- Static GPU1116/EMC3200 is the most consistent short-trace energy point. Phase-aware control becomes more competitive on think80, where switch overhead is amortized.",
        "- Q8 phase-aware peak reduction is smaller than its static reduction because high-frequency prefill contributes to the fixed-horizon peak; peak power and energy therefore select different Pareto points.",
        "- These are random-weight llama.cpp systems results. They do not establish accuracy or quality equivalence between quantization formats.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=ROOT / "data/protocol_v2/thor_precision_phase_interleaved_v1",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "reports/thor_precision_phase_interleaved_v1",
    )
    args = parser.parse_args()
    run_dir = args.run_dir.resolve()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = analyze(run_dir)
    atomic(output_dir / "CROSS_PRECISION_SUMMARY.json", json.dumps(summary, indent=2) + "\n")
    atomic(output_dir / "CROSS_PRECISION_SUMMARY.md", render(summary))
    print(json.dumps({"summary": str(output_dir / 'CROSS_PRECISION_SUMMARY.md'), "precisions": list(PRECISIONS), "trials": 120}))


if __name__ == "__main__":
    main()
