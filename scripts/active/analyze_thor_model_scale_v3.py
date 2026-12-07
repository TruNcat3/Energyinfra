#!/usr/bin/env python3
"""Unify the 1.5B--20B Thor model-scale pilot CSVs."""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODEL_RUNS = {
    "1p5b": ROOT / "data/protocol_v2/thor_model_scale_v2b/1p5b_pilot/comparison.csv",
    "3b": ROOT / "data/protocol_v2/thor_model_scale_v2b/3b_pilot/comparison.csv",
    "7b": ROOT / "data/protocol_v2/thor_model_scale_v2b/7b_pilot/comparison.csv",
    "14b": ROOT / "data/protocol_v2/thor_model_scale_v2b/14b_pilot/comparison.csv",
    "20b": ROOT / "data/protocol_v2/thor_model_scale_v3/20b_pilot/comparison.csv",
}


def number(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def truth(value):
    return str(value).strip().lower() in {"1", "true", "yes", "pass", "passed"}


def read_rows(path, model):
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        row["model"] = model
    return rows


def objective(row):
    attainment = number(row.get("observed_attainment"))
    if attainment is None:
        attainment = 1.0 if truth(row.get("passed")) else 0.0
    return {
        "power_w": number(row.get("avg_power_w")),
        "energy_j_per_token": number(row.get("energy_per_token_j")),
        "ttft_p95_ms": number(row.get("ttft_p95_ms"),),
        "tpot_p95_ms": number(row.get("tpot_p95_ms"),),
        "attainment": attainment,
        "violation_rate": max(0.0, min(1.0, 1.0 - attainment)),
    }


def comparable(row):
    if str(row.get("status", "")).lower() in {"infeasible", "error", "incomplete"}:
        return False
    values = objective(row)
    return all(values[key] is not None for key in ("power_w", "energy_j_per_token", "ttft_p95_ms", "tpot_p95_ms"))


def dominates(left, right, keys):
    return all(left[key] <= right[key] for key in keys) and any(left[key] < right[key] for key in keys)


def pareto(rows, keys):
    return [row for row in rows if not any(dominates(other, row, keys) for other in rows if other is not row)]


def case_key(row):
    return (row.get("workload"), row.get("scenario"), row.get("tpot_limit_ms"), row.get("ttft_limit_ms"))


def model_report(model, rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[case_key(row)].append(row)
    cases = []
    for key, case_rows in sorted(grouped.items(), key=lambda item: str(item[0])):
        available = [row for row in case_rows if comparable(row)]
        hard = [row for row in available if truth(row.get("passed")) or row.get("status") == "pass_observed"]
        hard_keys = ("power_w", "energy_j_per_token", "ttft_p95_ms", "tpot_p95_ms")
        soft_keys = ("violation_rate", "power_w", "energy_j_per_token", "ttft_p95_ms", "tpot_p95_ms")
        hard_obj = [dict(objective(row), strategy=row.get("strategy")) for row in hard]
        soft_obj = [dict(objective(row), strategy=row.get("strategy")) for row in available]
        cases.append({
            "workload": key[0], "scenario": key[1], "tpot_limit_ms": key[2], "ttft_limit_ms": key[3],
            "status_counts": dict(Counter(row.get("status", "unknown") for row in case_rows)),
            "hard_pareto": [row["strategy"] for row in pareto(hard_obj, hard_keys)],
            "soft_pareto": [row["strategy"] for row in pareto(soft_obj, soft_keys)],
        })
    return {
        "model": model,
        "rows": len(rows),
        "status_counts": dict(Counter(row.get("status", "unknown") for row in rows)),
        "cases": len(cases),
        "cases": cases,
    }


def render(report):
    lines = [
        "# Thor 1.5B--20B 模型规模统一汇总", "",
        "> 统一聚合 1.5B、3B、7B、14B 和 20B 随机权重 Q4_K_M pilot。每个模型使用自己的 fixed-work 表和模型 provenance；结果用于系统机制分析，不代表模型质量。", "",
        "## 模型级状态", "",
        "| 模型 | rows | cases | pass_observed | fail | infeasible |", "|---|---:|---:|---:|---:|---:|",
    ]
    for model, item in report["models"].items():
        counts = item["status_counts"]
        lines.append(f"| {model} | {item['rows']} | {len(item['cases'])} | {counts.get('pass_observed', 0)} | {counts.get('fail', 0)} | {counts.get('infeasible', 0)} |")
    lines += [
        "", "## 20B 关键观察", "",
        "- 20B 的 2048/128 在 interactive 和 long-context 约束下基本不可行，说明模型规模扩大后容量和 TTFT 成为主导约束。",
        "- 20B 的 64/64 在 interactive 约束下仍有可行点，min-energy 约 5.96 J/token；min-power 约 6.82 J/token，功率更低但能耗/token 更高。",
        "- 20B 的 512/512 在 relaxed long-context 约束下出现可行点，min-energy 约 6.11 J/token，min-power 约 6.90 J/token。",
        "- 20B 的 tpot-only 可行结果不能直接当作交互式收益，因为 2048/128 的 TTFT p95 已达到秒级甚至更高。",
        "", "## Case 级 Pareto 策略", "",
        "| 模型 | workload | scenario | TPOT SLO | TTFT SLO | hard Pareto | soft Pareto |", "|---|---|---|---:|---:|---|---|",
    ]
    for model, item in report["models"].items():
        for case in item["cases"]:
            lines.append(f"| {model} | {case['workload']} | {case['scenario']} | {case['tpot_limit_ms']} | {case['ttft_limit_ms']} | {', '.join(case['hard_pareto']) or '--'} | {', '.join(case['soft_pareto']) or '--'} |")
    lines += [
        "", "## 研究结论", "",
        "模型规模扩大后，计算策略参数的研究价值确实增强，但可行域明显收缩。20B 不能沿用 7B 的单一 SLO；后续必须使用 TTFT 分层、batch/ubatch、placement、phase-aware 和 admission control 联合优化。", "",
        "下一步优先做 20B 的 TTFT sensitivity（1.0/1.5/2.0 秒）和代表点 serving，不再对明显 infeasible 的 2048/128 组合重复完整频率扫描。",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "reports/thor_model_scale_v3")
    args = parser.parse_args()
    output = args.output if args.output.is_absolute() else ROOT / args.output
    report = {"models": {model: model_report(model, read_rows(path, model)) for model, path in MODEL_RUNS.items()}}
    output.mkdir(parents=True, exist_ok=True)
    (output / "MODEL_SCALE_V3_SUMMARY.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "MODEL_SCALE_V3_SUMMARY.md").write_text(render(report), encoding="utf-8")
    print(json.dumps({"output_markdown": str(output / "MODEL_SCALE_V3_SUMMARY.md"), "output_json": str(output / "MODEL_SCALE_V3_SUMMARY.json"), "models": list(MODEL_RUNS)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
