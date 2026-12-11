"""Build an auditable, hardware-free serving policy plan.

The serving runners own hardware application, server lifecycle and telemetry.
This module only joins their frozen aggregate rows with the strategy catalog in
an experiment manifest. Keeping this boundary pure makes a policy decision
safe to inspect before it is allowed to touch a device.
"""

from __future__ import annotations

from typing import Any, Mapping

from .multi_objective import Preference, SLOConstraint, SelectionResult, select_candidates


class ServingPlanError(ValueError):
    """Raised when a summary cannot be mapped to a serving manifest."""


def normalize_row(row: Mapping[str, Any], slo_name: str) -> dict[str, Any]:
    """Adapt Stage 1B and fixed-trace aliases to selector field names."""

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
    result.setdefault("comparable_fixed_work", bool(result.get("complete", False)))
    nested = result.get("slo")
    if "observed_attainment" not in result and isinstance(nested, Mapping):
        selected_slo = nested.get(slo_name)
        if isinstance(selected_slo, Mapping) and "attainment" in selected_slo:
            result["observed_attainment"] = selected_slo["attainment"]
    result.setdefault("strategy", result.get("label", "unnamed"))
    return result


def _summary_rows(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, Mapping) and isinstance(raw.get("rows"), list):
        rows = raw["rows"]
    else:
        raise ServingPlanError("summary must be a JSON list or an object with a 'rows' list")
    if not rows or not all(isinstance(row, Mapping) for row in rows):
        raise ServingPlanError("summary must contain at least one object row")
    return [dict(row) for row in rows]


def _source_trace_hashes(rows: list[Mapping[str, Any]]) -> dict[str, list[str]]:
    values: dict[str, set[str]] = {}
    for row in rows:
        profile = str(row.get("profile", "default"))
        hashes = row.get("trace_hashes", [])
        if isinstance(hashes, str):
            hashes = [hashes]
        if not isinstance(hashes, list):
            continue
        values.setdefault(profile, set()).update(str(value) for value in hashes)
    return {profile: sorted(hashes) for profile, hashes in sorted(values.items()) if hashes}


def _catalog(serving_config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    strategies = serving_config.get("strategies")
    if not isinstance(strategies, list) or not strategies:
        raise ServingPlanError("serving config has no strategies")
    result: dict[str, dict[str, Any]] = {}
    for strategy in strategies:
        if not isinstance(strategy, Mapping) or not strategy.get("name"):
            raise ServingPlanError("every serving strategy needs a name")
        name = str(strategy["name"])
        if name in result:
            raise ServingPlanError(f"duplicate serving strategy: {name}")
        hardware = strategy.get("hardware")
        if hardware not in serving_config.get("hardware_points", {}):
            raise ServingPlanError(f"strategy {name} references unknown hardware point {hardware!r}")
        missing = [key for key in ("parallel", "batch", "ubatch", "method_class") if key not in strategy]
        if missing:
            raise ServingPlanError(f"strategy {name} is missing {', '.join(missing)}")
        result[name] = dict(strategy)
    return result


def _slo_profiles(serving_config: Mapping[str, Any], selected: str) -> list[dict[str, Any]]:
    profiles = serving_config.get("slo_profiles")
    if not isinstance(profiles, list) or not profiles:
        raise ServingPlanError("serving config has no slo_profiles")
    result = [dict(profile) for profile in profiles if isinstance(profile, Mapping)]
    if selected != "all":
        result = [profile for profile in result if profile.get("name") == selected]
    if not result:
        raise ServingPlanError(f"unknown SLO profile: {selected}")
    for profile in result:
        if not profile.get("name") or "ttft_ms" not in profile or "tpot_ms" not in profile:
            raise ServingPlanError(f"invalid SLO profile: {profile}")
    return result


def _projection(row: Mapping[str, Any], catalog: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    strategy = str(row["strategy"])
    catalog_row = catalog[strategy]
    return {
        "strategy": strategy,
        "label": catalog_row.get("label", row.get("label", strategy)),
        "method_class": catalog_row["method_class"],
        "hardware": catalog_row["hardware"],
        "parallel": catalog_row["parallel"],
        "batch": catalog_row["batch"],
        "ubatch": catalog_row["ubatch"],
        "avg_power_w": row.get("avg_power_w"),
        "energy_per_token_j": row.get("energy_per_token_j"),
        "ttft_p95_ms": row.get("ttft_p95_ms"),
        "tpot_p95_ms": row.get("tpot_p95_ms"),
        "observed_attainment": row.get("observed_attainment"),
        "slo_violation_rate": row.get("slo_violation_rate"),
        "hard_slo_feasible": row.get("hard_slo_feasible", False),
        "multiobjective_pareto": row.get("multiobjective_pareto", False),
        "normalized_score": row.get("normalized_score"),
    }


def _decision(
    profile: str,
    slo: Mapping[str, Any],
    result: SelectionResult,
    catalog: Mapping[str, Mapping[str, Any]],
    hardware_points: Mapping[str, Any],
) -> dict[str, Any]:
    selected = result.selected
    selected_plan = None
    if selected is not None:
        strategy_name = str(selected["strategy"])
        strategy = catalog[strategy_name]
        selected_plan = {
            **_projection(selected, catalog),
            "hardware_point": hardware_points[strategy["hardware"]],
            "runner": {
                "strategy_name": strategy_name,
                "parallel": strategy["parallel"],
                "batch": strategy["batch"],
                "ubatch": strategy["ubatch"],
                "hardware": strategy["hardware"],
            },
        }
    return {
        "profile": profile,
        "slo": dict(slo),
        "mode": result.mode,
        "objectives": list(result.objectives),
        "eligible_count": len(result.eligible),
        "pareto_count": len(result.pareto),
        "eligible_strategies": [str(row["strategy"]) for row in result.eligible],
        "pareto_strategies": [str(row["strategy"]) for row in result.pareto],
        "pareto": [_projection(row, catalog) for row in result.pareto],
        "selected": selected_plan,
        "status": "selected" if selected_plan is not None else "no_eligible_candidate",
    }


def build_serving_plan(
    summary: Any,
    serving_config: Mapping[str, Any],
    policy_config: Mapping[str, Any],
    *,
    mode: str,
    preference_name: str,
    slo_name: str = "all",
) -> dict[str, Any]:
    """Build one plan for every workload profile and requested SLO profile."""

    catalog = _catalog(serving_config)
    hardware_points = serving_config.get("hardware_points", {})
    rows = _summary_rows(summary)
    unknown = sorted({str(row.get("strategy")) for row in rows} - set(catalog))
    if unknown:
        raise ServingPlanError("summary strategies are not in the serving config: " + ", ".join(unknown))
    policy_preferences = policy_config.get("preferences", {})
    if preference_name not in policy_preferences:
        raise ServingPlanError(f"unknown preference: {preference_name}")
    preference = Preference(policy_preferences[preference_name])
    slo_profiles = _slo_profiles(serving_config, slo_name)
    required_attainment = float(
        policy_config.get("hard_slo", {}).get(
            "required_attainment", serving_config.get("required_attainment", 0.95)
        )
    )
    profiles = sorted({str(row.get("profile", "default")) for row in rows})
    decisions: list[dict[str, Any]] = []
    for profile in profiles:
        profile_rows = [row for row in rows if str(row.get("profile", "default")) == profile]
        for slo in slo_profiles:
            normalized = [normalize_row(row, str(slo["name"])) for row in profile_rows]
            constraint = SLOConstraint(
                required_attainment=required_attainment,
                ttft_p95_ms=float(slo["ttft_ms"]),
                tpot_p95_ms=float(slo["tpot_ms"]),
            )
            selection = select_candidates(normalized, mode=mode, slo=constraint, preference=preference)
            decisions.append(_decision(profile, slo, selection, catalog, hardware_points))
    return {
        "schema": "energyinfra-thor-serving-policy-plan-v1",
        "mode": mode,
        "preference": preference_name,
        "required_attainment": required_attainment,
        "slo_selection": slo_name,
        "strategy_catalog": sorted(catalog),
        "profiles": profiles,
        "source_trace_hashes": _source_trace_hashes(rows),
        "decisions": decisions,
        "hardware_mutation": False,
        "execution_status": "plan_only",
    }


def validate_plan_for_serving(
    plan: Mapping[str, Any],
    serving_config: Mapping[str, Any],
    *,
    profiles: list[str],
    slo_name: str,
    current_trace_hashes: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Validate a hard plan and return the runner strategy for each profile.

    This is deliberately stricter than offline planning.  A serving runner may
    only execute a named strategy if every runtime and hardware field in the
    plan still matches the current experiment manifest.
    """

    if plan.get("schema") != "energyinfra-thor-serving-policy-plan-v1":
        raise ServingPlanError("unsupported serving policy plan schema")
    if plan.get("mode") != "hard":
        raise ServingPlanError("online serving requires a hard-SLO policy plan")
    if plan.get("hardware_mutation") is not False or plan.get("execution_status") != "plan_only":
        raise ServingPlanError("policy plan has an invalid execution-safety marker")
    catalog = _catalog(serving_config)
    hardware_points = serving_config.get("hardware_points", {})
    source_trace_hashes = plan.get("source_trace_hashes")
    if not isinstance(source_trace_hashes, Mapping) or not source_trace_hashes:
        raise ServingPlanError("policy plan has no frozen trace provenance")
    decisions = plan.get("decisions")
    if not isinstance(decisions, list):
        raise ServingPlanError("policy plan has no decisions")
    result: dict[str, dict[str, Any]] = {}
    for profile in profiles:
        expected_hashes = {str(value) for value in source_trace_hashes.get(profile, [])}
        actual_hashes = {str(value) for value in current_trace_hashes.get(profile, [])}
        if not expected_hashes or expected_hashes != actual_hashes:
            raise ServingPlanError(
                f"policy plan trace provenance mismatch for {profile}; regenerate from this frozen trace"
            )
        matches = [
            decision for decision in decisions
            if decision.get("profile") == profile and decision.get("slo", {}).get("name") == slo_name
        ]
        if len(matches) != 1:
            raise ServingPlanError(f"policy plan needs exactly one decision for {profile}/{slo_name}")
        selected = matches[0].get("selected")
        if matches[0].get("status") != "selected" or not isinstance(selected, Mapping):
            raise ServingPlanError(f"policy plan has no hard-SLO candidate for {profile}/{slo_name}")
        name = str(selected.get("strategy", ""))
        if name not in catalog:
            raise ServingPlanError(f"policy plan selected unknown strategy {name!r}")
        strategy = catalog[name]
        expected_runner = {
            "strategy_name": name,
            "parallel": strategy["parallel"],
            "batch": strategy["batch"],
            "ubatch": strategy["ubatch"],
            "hardware": strategy["hardware"],
        }
        if selected.get("runner") != expected_runner:
            raise ServingPlanError(f"policy plan runner mapping drifted for {profile}: {name}")
        if selected.get("hardware_point") != hardware_points[strategy["hardware"]]:
            raise ServingPlanError(f"policy plan hardware mapping drifted for {profile}: {name}")
        result[profile] = dict(strategy)
    return result


def render_plan(plan: Mapping[str, Any], *, source_summary: str, serving_config: str) -> str:
    """Render a concise plan while keeping full provenance in JSON."""

    lines = [
        "# Thor multi-objective serving policy plan",
        "",
        "> Plan-only artifact: no hardware frequency, server process or telemetry was changed.",
        "",
        f"- Summary: `{source_summary}`",
        f"- Serving config: `{serving_config}`",
        f"- Mode: `{plan['mode']}`",
        f"- Preference: `{plan['preference']}`",
        f"- Required attainment: `{float(plan['required_attainment']):.3f}`",
        "",
        "| Profile | SLO | Status | Selected | Pareto set | Avg W | J/token | TTFT p95 | TPOT p95 | HW | P/B/U |",
        "|---|---|---|---|---|---:|---:|---:|---:|---|---:|",
    ]
    for decision in plan["decisions"]:
        selected = decision.get("selected") or {}
        fmt = lambda key: "--" if selected.get(key) is None else f"{float(selected[key]):.4f}"
        lines.append(
            f"| {decision['profile']} | {decision['slo']['name']} | {decision['status']} | "
            f"{selected.get('strategy', '--')} | {', '.join(decision['pareto_strategies']) or '--'} | "
            f"{fmt('avg_power_w')} | {fmt('energy_per_token_j')} | {fmt('ttft_p95_ms')} | "
            f"{fmt('tpot_p95_ms')} | {selected.get('hardware', '--')} | "
            f"{selected.get('parallel', '--')}/{selected.get('batch', '--')}/{selected.get('ubatch', '--')} |"
        )
    lines += [
        "",
        "The selected strategy names and hardware/runtime fields are copied from the serving manifest.",
        "The serving runner must validate this plan again before applying hardware or launching a server.",
        "",
    ]
    return "\n".join(lines)
