"""Workload-conditioned multi-objective strategy selection.

This module is deliberately independent of pandas, hardware adapters and
serving clients. Runners provide completed candidate summaries; this module
applies hard/soft SLO semantics, computes a Pareto set, and optionally chooses
one point according to an explicit user preference.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping


HARD_OBJECTIVES = (
    "avg_power_w",
    "energy_per_token_j",
    "ttft_p95_ms",
    "tpot_p95_ms",
)
SOFT_OBJECTIVES = (
    "slo_violation_rate",
    "avg_power_w",
    "energy_per_token_j",
    "ttft_p95_ms",
    "tpot_p95_ms",
)


@dataclass(frozen=True)
class SLOConstraint:
    """SLO limits used by the deployment/hard-feasibility view."""

    required_attainment: float = 0.95
    ttft_p95_ms: float | None = None
    tpot_p95_ms: float | None = None

    def __post_init__(self) -> None:
        if not 0.0 < self.required_attainment <= 1.0:
            raise ValueError("required_attainment must be in (0, 1]")
        for value in (self.ttft_p95_ms, self.tpot_p95_ms):
            if value is not None and value <= 0:
                raise ValueError("SLO latency limits must be positive")


@dataclass(frozen=True)
class Preference:
    """Explicit user preference over the objective vector."""

    weights: Mapping[str, float]

    def __post_init__(self) -> None:
        if not self.weights or any(float(value) < 0 for value in self.weights.values()):
            raise ValueError("preference weights must be non-empty and non-negative")
        if not any(float(value) > 0 for value in self.weights.values()):
            raise ValueError("at least one preference weight must be positive")


@dataclass(frozen=True)
class SelectionResult:
    """Auditable output of a multi-objective selection operation."""

    mode: str
    objectives: tuple[str, ...]
    eligible: tuple[dict[str, Any], ...]
    pareto: tuple[dict[str, Any], ...]
    selected: dict[str, Any] | None


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def _attainment(row: Mapping[str, Any]) -> float:
    if _finite(row.get("observed_attainment")):
        return float(row["observed_attainment"])
    if _finite(row.get("slo_violation_rate")):
        return 1.0 - float(row["slo_violation_rate"])
    return 0.0


def _complete_fixed_work(row: Mapping[str, Any]) -> bool:
    return bool(row.get("complete")) and bool(row.get("comparable_fixed_work"))


def _with_common_fields(row: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(row)
    result["slo_violation_rate"] = max(0.0, min(1.0, 1.0 - _attainment(row)))
    result["hard_slo_feasible"] = False
    result["multiobjective_pareto"] = False
    result["normalized_score"] = None
    return result


def hard_slo_feasible(row: Mapping[str, Any], slo: SLOConstraint) -> bool:
    """Return whether one completed candidate is deployable under ``slo``."""

    if not _complete_fixed_work(row) or _attainment(row) < slo.required_attainment:
        return False
    if slo.ttft_p95_ms is not None and (
        not _finite(row.get("ttft_p95_ms")) or float(row["ttft_p95_ms"]) > slo.ttft_p95_ms
    ):
        return False
    if slo.tpot_p95_ms is not None and (
        not _finite(row.get("tpot_p95_ms")) or float(row["tpot_p95_ms"]) > slo.tpot_p95_ms
    ):
        return False
    return all(_finite(row.get(key)) for key in HARD_OBJECTIVES)


def _soft_eligible(row: Mapping[str, Any]) -> bool:
    return _complete_fixed_work(row) and all(_finite(row.get(key)) for key in SOFT_OBJECTIVES)


def _dominates(left: Mapping[str, Any], right: Mapping[str, Any], objectives: Iterable[str]) -> bool:
    left_values = [float(left[key]) for key in objectives]
    right_values = [float(right[key]) for key in objectives]
    return all(a <= b for a, b in zip(left_values, right_values)) and any(
        a < b for a, b in zip(left_values, right_values)
    )


def pareto_frontier(rows: Iterable[Mapping[str, Any]], objectives: Iterable[str]) -> list[dict[str, Any]]:
    """Return non-dominated copies of rows for all-minimize objectives."""

    objective_names = tuple(objectives)
    eligible = [dict(row) for row in rows if all(_finite(row.get(key)) for key in objective_names)]
    return [
        row for row in eligible
        if not any(_dominates(other, row, objective_names) for other in eligible if other is not row)
    ]


def _weighted_score(row: Mapping[str, Any], rows: list[dict[str, Any]], preference: Preference) -> float:
    score = 0.0
    for objective, weight in preference.weights.items():
        if objective not in row or not _finite(row.get(objective)):
            continue
        values = [float(other[objective]) for other in rows if _finite(other.get(objective))]
        minimum, maximum = min(values), max(values)
        normalized = 0.0 if maximum == minimum else (float(row[objective]) - minimum) / (maximum - minimum)
        score += float(weight) * normalized
    return score


def select_candidates(
    rows: Iterable[Mapping[str, Any]],
    *,
    mode: str = "hard",
    slo: SLOConstraint | None = None,
    preference: Preference | None = None,
) -> SelectionResult:
    """Evaluate and optionally select a workload-conditioned candidate.

    ``hard`` is the deployment view and excludes candidates that fail the
    declared SLO. ``soft`` is the research view and retains completed designs,
    making SLO violation an explicit objective. ``preference`` only affects
    the selected point; the full Pareto set is always returned.
    """

    if mode not in {"hard", "soft"}:
        raise ValueError("mode must be 'hard' or 'soft'")
    constraint = slo or SLOConstraint()
    prepared = [_with_common_fields(row) for row in rows]
    if mode == "hard":
        objectives = HARD_OBJECTIVES
        eligible = [row for row in prepared if hard_slo_feasible(row, constraint)]
    else:
        objectives = SOFT_OBJECTIVES
        eligible = [row for row in prepared if _soft_eligible(row)]

    frontier = pareto_frontier(eligible, objectives)
    frontier_names = {row.get("strategy") for row in frontier}
    for row in frontier:
        row["hard_slo_feasible"] = hard_slo_feasible(row, constraint)
        row["multiobjective_pareto"] = True
    for row in eligible:
        row["hard_slo_feasible"] = hard_slo_feasible(row, constraint)
        if row.get("strategy") in frontier_names:
            row["multiobjective_pareto"] = True

    selected: dict[str, Any] | None = None
    if frontier:
        if preference is None:
            selected = min(frontier, key=lambda row: tuple(float(row[key]) for key in objectives))
        else:
            for row in frontier:
                row["normalized_score"] = _weighted_score(row, frontier, preference)
            selected = min(frontier, key=lambda row: float(row["normalized_score"]))
            scores = {row.get("strategy"): row.get("normalized_score") for row in frontier}
            for row in eligible:
                if row.get("strategy") in scores:
                    row["normalized_score"] = scores[row.get("strategy")]

    return SelectionResult(
        mode=mode,
        objectives=objectives,
        eligible=tuple(eligible),
        pareto=tuple(frontier),
        selected=selected,
    )

