#!/usr/bin/env python3
"""Aggregate the completed Thor model-scale long-trace serving runs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODELS = ("1p5b", "3b", "7b", "14b")
STRATEGIES = ("dynamic", "max_clock", "max_clock_idle_dynamic", "min_energy", "min_power")


def load_rows(run_root, model):
    path = run_root / model / "summary.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        row["model"] = model
    return rows


def average(values):
    values = [value for value in values if value is not None]
    return sum(values) / len(values) if values else None


def strategy_summary(rows):
    by_name = {row["strategy"]: row for row in rows}
    dynamic = by_name["dynamic"]
    output = []
    for name in STRATEGIES:
        row = by_name[name]
        output.append({
            "strategy": name,
            "observed_attainment": row["observed_attainment"],
            "all_repeats_observed_slo_pass": row["all_repeats_observed_slo_pass"],
            "ttft_end_to_end_p95_ms": row["ttft_end_to_end_p95_ms"],
            "tpot_p95_ms": row["tpot_p95_ms"],
            "avg_power_w": row["avg_power_w"],
            "energy_per_token_j": row["energy_per_token_j"],
            "energy_delta_vs_dynamic_pct": row["total_energy_delta_vs_dynamic_pct"],
            "ttft_delta_vs_dynamic_pct": 100.0 * (row["ttft_end_to_end_p95_ms"] / dynamic["ttft_end_to_end_p95_ms"] - 1.0),
            "serving_pareto": row["serving_pareto"],
            "switch_count": row["switch_count"],
        })
    return output


def render(report):
    lines = [
        "# Thor 多规模模型 long-trace serving 汇总", "",
        "> 本报告聚合 2026-11-04 完成的四档模型、三次重复、600 秒固定请求轨迹结果。实验约束为 `tpot_only / 75 ms`，因此 TTFT 只作为观测指标，并没有被硬性判定。", "",
        "## 结论摘要", "",
        "- 四档模型的 180/180 请求均完成，五种策略的 TPOT SLO 观测满足率均为 100%。",
        "- 这并不代表交互式体验都合格：TTFT p95 从 1.5B 的约 2.1 秒上升到 14B 的约 327.7 秒，说明 tpot-only SLO 明显放松了排队/首 token 约束。",
        "- 1.5B、3B、7B 的 min-energy 相对 Dynamic 分别降低约 1.36%、3.03%、4.32% 的总能耗；14B 降低约 8.04%，说明模型变大后联合策略的能耗空间更明显。",
        "- 7B/14B 的 min-energy 同时降低平均功率和能耗/token，但 14B 的 TTFT 仍然很高；这类结果必须放到 TTFT 约束下重新判断，不能直接作为边端交互收益。",
        "",
        "## 模型级结果", "",
        "| 模型 | 策略 | TPOT p95 ms | TTFT p95 ms | 功率 W | 能耗/token J | 能耗 vs Dynamic | 全部重复 SLO | serving Pareto |", "|---|---|---:|---:|---:|---:|---:|---|---|",
    ]
    for model in MODELS:
        for row in report["models"][model]:
            lines.append(
                f"| {model} | {row['strategy']} | {row['tpot_p95_ms']:.3f} | {row['ttft_end_to_end_p95_ms']:.3f} | "
                f"{row['avg_power_w']:.3f} | {row['energy_per_token_j']:.4f} | {row['energy_delta_vs_dynamic_pct']:.3f}% | "
                f"{row['all_repeats_observed_slo_pass']} | {row['serving_pareto']} |"
            )
    lines += [
        "", "## 解释边界", "",
        "本轮请求轨迹和策略比较适合验证长时能效趋势，但 `tpot_only` 没有 TTFT 上限。因此报告中的 serving Pareto 只表示在当前目标集合下不被支配，不表示满足交互式端到端体验。下一轮应在同一请求轨迹上加入 interactive TTFT 约束，并分别报告 hard-SLO 与 soft-SLO 前沿。", "",
        "## 下一步", "",
        "1. 固定同一组长 trace，切换到 `interactive_1s` 或更宽松的 TTFT 分层约束。",
        "2. 对 7B/14B 优先测试 min-energy、max-clock、dynamic 三类代表点，减少无效全策略重复。",
        "3. 将 TTFT、TPOT、功率、能耗/token 和切换次数共同纳入 Pareto；若所有点都无法满足 TTFT，则转向容量/并发/admission control 实验。",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-root", type=Path, default=ROOT / "data/protocol_v2/thor_model_scale_long_trace_v1")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/thor_model_scale_long_trace_v1")
    args = parser.parse_args()
    run_root = args.run_root if args.run_root.is_absolute() else ROOT / args.run_root
    output = args.output if args.output.is_absolute() else ROOT / args.output
    output.mkdir(parents=True, exist_ok=True)
    report = {"run_root": str(run_root), "models": {model: strategy_summary(load_rows(run_root, model)) for model in MODELS}}
    (output / "LONG_TRACE_SUMMARY.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "LONG_TRACE_SUMMARY.md").write_text(render(report), encoding="utf-8")
    print(json.dumps({"output_json": str(output / "LONG_TRACE_SUMMARY.json"), "output_markdown": str(output / "LONG_TRACE_SUMMARY.md"), "models": MODELS}, ensure_ascii=False))


if __name__ == "__main__":
    main()
