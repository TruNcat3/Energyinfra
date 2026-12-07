#!/usr/bin/env python3
"""Offline aggregation for the matched Thor model-scale pilot."""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUN_ROOT = ROOT / "data/protocol_v2/thor_model_scale_v2b"
MODELS = ("1p5b", "3b", "7b", "14b")


def num(value, default=None):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) else default


def yes(value):
    return str(value).strip().lower() in {"1", "true", "yes", "pass", "passed"}


def case_key(row):
    def key(name):
        value = num(row.get(name))
        return value if value is not None else row.get(name, "unknown")

    return (row.get("workload", "unknown"), row.get("scenario", "unknown"), key("tpot_limit_ms"), key("ttft_limit_ms"))


def metrics(row):
    attainment = num(row.get("observed_attainment"))
    if attainment is None:
        attainment = 1.0 if yes(row.get("passed")) else 0.0
    return {
        "power_w": num(row.get("avg_power_w")),
        "energy_j_per_token": num(row.get("energy_per_token_j")),
        "ttft_p95_ms": num(row.get("ttft_p95_ms"), num(row.get("ttft_ms"))),
        "tpot_p95_ms": num(row.get("tpot_p95_ms"), num(row.get("tpot_ms"))),
        "attainment": attainment,
        "violation_rate": max(0.0, min(1.0, 1.0 - attainment)),
    }


def comparable(row):
    status = str(row.get("status", "")).lower()
    if any(word in status for word in ("infeasible", "error", "incomplete")):
        return False
    values = metrics(row)
    return all(values[key] is not None for key in ("power_w", "energy_j_per_token", "ttft_p95_ms", "tpot_p95_ms"))


def dominates(left, right, keys):
    return all(left[key] <= right[key] for key in keys) and any(left[key] < right[key] for key in keys)


def pareto(rows, keys):
    return [row for row in rows if not any(dominates(other, row, keys) for other in rows if other is not row)]


def hypervolume(rows, keys):
    """Case-local normalized union volume for minimization objectives."""
    if not rows:
        return 0.0
    mins = {key: min(row[key] for row in rows) for key in keys}
    spans = {key: max(row[key] for row in rows) - mins[key] for key in keys}
    points = []
    for row in pareto(rows, keys):
        points.append(tuple((row[key] - mins[key]) / spans[key] if spans[key] else 0.0 for key in keys))
    reference = 1.05
    volume = 0.0
    for mask in range(1, 1 << len(points)):
        lower = [0.0] * len(keys)
        count = 0
        for index, point in enumerate(points):
            if mask & (1 << index):
                count += 1
                lower = [max(a, b) for a, b in zip(lower, point)]
        box = math.prod(max(0.0, reference - value) for value in lower)
        volume += box if count % 2 else -box
    return volume / (reference ** len(keys))


def strategy(row):
    return row.get("strategy", "unknown")


def read_model_rows(run_root, model):
    path = run_root / f"{model}_pilot" / "comparison.csv"
    if not path.exists():
        raise FileNotFoundError(path)
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        row["model"] = model
        row["metrics"] = metrics(row)
    return rows


def summarize_case(rows):
    candidates = [row for row in rows if comparable(row)]
    hard = [row for row in candidates if yes(row.get("passed")) and row["metrics"]["attainment"] >= 0.95]
    hard_keys = ("power_w", "energy_j_per_token", "ttft_p95_ms", "tpot_p95_ms")
    soft_keys = ("violation_rate", "power_w", "energy_j_per_token", "ttft_p95_ms", "tpot_p95_ms")

    def view(items, keys):
        objective_rows = []
        for row in items:
            objective = dict(row["metrics"])
            objective["strategy"] = strategy(row)
            objective_rows.append(objective)
        front = pareto(objective_rows, keys)
        return {"comparable_rows": len(items), "pareto_rows": len(front), "pareto_strategies": [row["strategy"] for row in front], "normalized_hypervolume": hypervolume(objective_rows, keys)}

    return {"hard_slo": view(hard, hard_keys), "soft_slo": view(candidates, soft_keys)}


def delta(value, baseline):
    if value is None or baseline in (None, 0):
        return None
    return 100.0 * (value - baseline) / baseline


def summarize_model(model, rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[case_key(row)].append(row)
    cases = []
    for key, case_rows in sorted(grouped.items(), key=lambda item: str(item[0])):
        item = summarize_case(case_rows)
        item.update({"workload": key[0], "scenario": key[1], "tpot_limit_ms": key[2], "ttft_limit_ms": key[3]})
        cases.append(item)

    by_case = defaultdict(dict)
    for row in rows:
        if comparable(row):
            by_case[case_key(row)][strategy(row)] = row["metrics"]
    baseline = []
    for key, values in by_case.items():
        dynamic = next((item for name, item in values.items() if "dynamic" in name.lower()), None)
        maximum = next((item for name, item in values.items() if "max_clock" in name.lower()), None)
        if dynamic is None or maximum is None:
            continue
        baseline.append({
            "workload": key[0], "scenario": key[1], "tpot_limit_ms": key[2], "ttft_limit_ms": key[3],
            "max_clock_vs_dynamic_power_pct": delta(maximum["power_w"], dynamic["power_w"]),
            "max_clock_vs_dynamic_energy_per_token_pct": delta(maximum["energy_j_per_token"], dynamic["energy_j_per_token"]),
        })

    def average(name):
        values = [item[name] for item in baseline if item[name] is not None]
        return sum(values) / len(values) if values else None

    return {
        "model": model,
        "rows": len(rows),
        "cases": len(cases),
        "status_counts": dict(Counter(str(row.get("status", "unknown")) for row in rows)),
        "case_reports": cases,
        "baseline_deltas": baseline,
        "baseline_delta_average": {
            "max_clock_vs_dynamic_power_pct": average("max_clock_vs_dynamic_power_pct"),
            "max_clock_vs_dynamic_energy_per_token_pct": average("max_clock_vs_dynamic_energy_per_token_pct"),
        },
    }


def display(value):
    return "n/a" if value is None else (f"{value:.4f}" if isinstance(value, float) else str(value))


def render(report):
    lines = [
        "# Thor 多规模随机模型 matched pilot 汇总", "",
        "> 生成于 2026-10-25。本报告只聚合已有 `comparison.csv`，不代表新增硬件测量。", "",
        "## 口径", "",
        "每个 `模型 × workload × SLO` 是独立 case。hard-SLO 只保留观测满足率至少 95% 的可比行；soft-SLO 保留所有可比行，并把 `1 - observed_attainment` 作为违约目标。两种模式都包含功率、每 token 能耗、TTFT p95、TPOT p95；soft 模式额外包含 SLO 违约率。", "",
        "normalized hypervolume 只在同一个 case 内归一化，不能跨 case 直接比较绝对值。", "",
        "## 模型级汇总", "",
        "| 模型 | rows | cases | 状态计数 | MaxClock 相对 Dynamic 功率变化 | MaxClock 相对 Dynamic 能耗/token 变化 |", "|---|---:|---:|---|---:|---:|",
    ]
    for model in MODELS:
        item = report["models"][model]
        counts = ", ".join(f"{key}={value}" for key, value in sorted(item["status_counts"].items()))
        avg = item["baseline_delta_average"]
        lines.append(f"| {model} | {item['rows']} | {item['cases']} | {counts} | {display(avg['max_clock_vs_dynamic_power_pct'])}% | {display(avg['max_clock_vs_dynamic_energy_per_token_pct'])}% |")
    lines += [
        "", "## 解读", "",
        "- 小模型的完整 SLO 可行域更宽，调频收益主要表现为 race-to-idle：降低功率不一定降低每 token 能耗。",
        "- 随模型变大，`infeasible` 和 `fail` 增多，单纯压低频率的空间变小；GPU、EMC 和 CPU floor 的联合设置更值得做 Pareto 选择。",
        "- MaxClock 往往降低每 token 能耗但提高功率，Dynamic 往往相反；这说明功率、能耗和 SLO 不能用单一最优点替代。",
        "- 当前模型是随机权重，结论用于隔离模型规模和执行形态的系统效应，不能直接宣称真实模型精度或真实业务收益。", "",
        "## Case 级详情", "",
        "| 模型 | workload | TPOT SLO | TTFT SLO | hard Pareto / HV | soft Pareto / HV |", "|---|---|---:|---:|---:|---:|",
    ]
    for model in MODELS:
        for case in report["models"][model]["case_reports"]:
            hard, soft = case["hard_slo"], case["soft_slo"]
            lines.append(f"| {model} | {case['workload']} | {display(case['tpot_limit_ms'])} | {display(case['ttft_limit_ms'])} | {hard['pareto_rows']} / {display(hard['normalized_hypervolume'])} | {soft['pareto_rows']} / {display(soft['normalized_hypervolume'])} |")
    lines += [
        "", "## 下一步", "", "1. 从每个模型的 hard/soft Pareto 前沿各选少量代表点，做更长 serving trace 复测。", "2. 对 7B/14B 优先增加可行的 GPU/EMC/CPU floor 联合点，并把容量上限、排队和 admission control 纳入同一目标集合。", "3. 真实模型或 MoE 只在随机模型的系统性结论稳定后引入，避免把模型质量变化和硬件优化效果混在一起。", "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-root", type=Path, default=DEFAULT_RUN_ROOT)
    parser.add_argument("--output", type=Path, default=ROOT / "reports/thor_model_scale_v2b")
    args = parser.parse_args()
    run_root = args.run_root if args.run_root.is_absolute() else ROOT / args.run_root
    output = args.output if args.output.is_absolute() else ROOT / args.output
    output.mkdir(parents=True, exist_ok=True)
    report = {"run_root": str(run_root), "models": {model: summarize_model(model, read_model_rows(run_root, model)) for model in MODELS}}
    (output / "MODEL_SCALE_SUMMARY.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "MODEL_SCALE_SUMMARY.md").write_text(render(report) + "\n", encoding="utf-8")
    print(json.dumps({"output_json": str(output / "MODEL_SCALE_SUMMARY.json"), "output_markdown": str(output / "MODEL_SCALE_SUMMARY.md"), "models": {model: {"rows": report["models"][model]["rows"], "cases": report["models"][model]["cases"]} for model in MODELS}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
