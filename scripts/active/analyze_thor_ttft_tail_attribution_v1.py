#!/usr/bin/env python3
"""Aggregate Stage 1B responses by prompt/output workload for TTFT-tail attribution."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.active.run_energyinfra_v2 import atomic


def resolve(value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def percentile(values: list[float], fraction: float) -> float | None:
    ordered = sorted(value for value in values if value is not None)
    if not ordered:
        return None
    index = max(0, min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


def number(value: Any, digits: int = 2) -> str:
    return "--" if value is None else f"{float(value):.{digits}f}"


def load_results(run_dir: Path) -> list[dict[str, Any]]:
    values = []
    for path in sorted((run_dir / "results").glob("result_*.json")):
        value = json.loads(path.read_text())
        if value.get("schema") != "energyinfra-thor-joint-serving-result-v2":
            raise RuntimeError(f"Unexpected result schema: {path}")
        if not value.get("comparable_fixed_work"):
            raise RuntimeError(f"Fixed-work integrity failed: {path}")
        values.append(value)
    if not values:
        raise RuntimeError(f"No Stage 1B results found in {run_dir / 'results'}")
    return values


def response_metrics(response: dict[str, Any]) -> dict[str, Any]:
    timings = response.get("server_timings") or {}
    ttft = float(response["ttft_end_to_end_ms"])
    tpot = float(response["tpot_ms"])
    prompt_ms = timings.get("prompt_ms")
    predicted_ms = timings.get("predicted_ms")
    return {
        "prompt_tokens": int(response["prompt_tokens"]),
        "output_tokens": int(response["requested_output_tokens"]),
        "completion_exact": bool(response["completion_exact"]),
        "ttft_ms": ttft,
        "tpot_ms": tpot,
        "dispatch_lag_ms": float(response.get("dispatch_lag_ms", 0.0)),
        "prompt_eval_ms": None if prompt_ms is None else float(prompt_ms),
        "decode_total_ms": None if predicted_ms is None else float(predicted_ms),
        "tail_gt_1s": ttft > 1000.0,
        "tail_gt_2s": ttft > 2000.0,
    }


def aggregate_workloads(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, int, int], list[dict[str, Any]]] = defaultdict(list)
    for trial in values:
        strategy = trial["strategy"]["name"]
        for response in trial["responses"]:
            groups[(trial["profile"], strategy, int(response["prompt_tokens"]), int(response["requested_output_tokens"]))].append(response_metrics(response))

    native_p95: dict[tuple[str, int, int], float | None] = {}
    for (profile, strategy, prompt, output), responses in groups.items():
        if strategy.startswith("native_dynamic"):
            native_p95[(profile, prompt, output)] = percentile([item["ttft_ms"] for item in responses], 0.95)

    rows = []
    for (profile, strategy, prompt, output), responses in sorted(groups.items()):
        exact = [item for item in responses if item["completion_exact"]]
        row = {
            "profile": profile,
            "strategy": strategy,
            "workload": f"p{prompt}_o{output}",
            "prompt_tokens": prompt,
            "output_tokens": output,
            "requests": len(responses),
            "completed_exact": len(exact),
            "ttft_p50_ms": percentile([item["ttft_ms"] for item in responses], 0.50),
            "ttft_p95_ms": percentile([item["ttft_ms"] for item in responses], 0.95),
            "tpot_p50_ms": percentile([item["tpot_ms"] for item in responses], 0.50),
            "tpot_p95_ms": percentile([item["tpot_ms"] for item in responses], 0.95),
            "prompt_eval_p50_ms": percentile([item["prompt_eval_ms"] for item in responses], 0.50),
            "prompt_eval_p95_ms": percentile([item["prompt_eval_ms"] for item in responses], 0.95),
            "decode_total_p50_ms": percentile([item["decode_total_ms"] for item in responses], 0.50),
            "dispatch_lag_p95_ms": percentile([item["dispatch_lag_ms"] for item in responses], 0.95),
            "tail_gt_1s_fraction": statistics.fmean(item["tail_gt_1s"] for item in responses),
            "tail_gt_2s_fraction": statistics.fmean(item["tail_gt_2s"] for item in responses),
        }
        baseline = native_p95.get((profile, prompt, output))
        row["ttft_p95_delta_vs_native_ms"] = None if baseline is None or row["ttft_p95_ms"] is None else row["ttft_p95_ms"] - baseline
        rows.append(row)
    return rows


def render(config: dict[str, Any], preset: str, workload_rows: list[dict[str, Any]], summary: list[dict[str, Any]]) -> str:
    lines = [
        "# Thor TTFT tail attribution",
        "",
        f"Preset: `{preset}`. Results are grouped by prompt/output workload from the frozen Stage 1B traces.",
        "`prompt_eval_ms` is the llama.cpp server prompt-evaluation timing proxy; it is not a rail-level phase-energy measurement.",
        "",
        "## Workload-level latency attribution",
        "",
        "| Rate | Strategy | Workload | N | TTFT p50 | TTFT p95 | Prompt eval p95 | TPOT p95 | >1 s | >2 s | TTFT p95 Δ vs native |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in workload_rows:
        lines.append(
            f"| {row['profile']} | {row['strategy']} | {row['workload']} | {row['requests']} | "
            f"{number(row['ttft_p50_ms'])} | {number(row['ttft_p95_ms'])} | {number(row['prompt_eval_p95_ms'])} | "
            f"{number(row['tpot_p95_ms'])} | {100 * row['tail_gt_1s_fraction']:.1f}% | "
            f"{100 * row['tail_gt_2s_fraction']:.1f}% | {number(row['ttft_p95_delta_vs_native_ms'])} |"
        )

    lines += [
        "",
        "## Load-level energy context",
        "",
        "| Rate | Strategy | Avg W | J/token | Edge-relaxed attainment | Edge-relaxed goodput |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for row in sorted(summary, key=lambda value: (value["profile"], value["strategy"])):
        slo = row["slo"]["edge_relaxed"]
        lines.append(
            f"| {row['profile']} | {row['strategy']} | {number(row['fixed_horizon_avg_power_w'])} | "
            f"{number(row['energy_per_completed_token_j'], 4)} | {100 * slo['attainment']:.1f}% | "
            f"{number(slo['goodput_tps'])} |"
        )

    lines += [
        "",
        "## Interpretation guardrails",
        "",
        "- A large TTFT p95 with stable TPOT p95 indicates a queue/prefill-side tail, but does not alone identify the exact kernel or scheduler source.",
        "- Prompt-evaluation timing is a runtime proxy; phase-specific power attribution requires the separate phase diagnostic protocol.",
        "- Energy/token remains a whole-request/fixed-horizon metric and must not be assigned to a prompt bucket without a separate energy measurement design.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--preset", choices=("quick", "full"), required=True)
    parser.add_argument("--run-dir", required=True)
    args = parser.parse_args()
    config_path = resolve(args.config)
    run_dir = resolve(args.run_dir)
    config = json.loads(config_path.read_text())
    values = load_results(run_dir)
    workload_rows = aggregate_workloads(values)
    summary_path = run_dir / "summary.json"
    if not summary_path.exists():
        raise RuntimeError("Stage 1B summary.json is missing; run report first")
    summary = json.loads(summary_path.read_text())
    payload = {
        "schema": "energyinfra-thor-ttft-tail-attribution-v1",
        "config": str(config_path),
        "preset": args.preset,
        "requests": sum(len(trial["responses"]) for trial in values),
        "workload_rows": workload_rows,
        "load_summary": summary,
    }
    atomic(run_dir / "ttft_attribution_summary.json", payload)
    (run_dir / "TTFT_ATTRIBUTION.md").write_text(render(config, args.preset, workload_rows, summary) + "\n")
    print(json.dumps({"event": "attribution_report", "rows": len(workload_rows), "output": str(run_dir / "TTFT_ATTRIBUTION.md")}, sort_keys=True))


if __name__ == "__main__":
    main()
