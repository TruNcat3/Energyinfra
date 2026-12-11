from __future__ import annotations

import unittest

from src.energyinfra.control.serving_plan import (
    ServingPlanError,
    build_serving_plan,
    validate_plan_for_serving,
)


SERVING = {
    "required_attainment": 0.95,
    "slo_profiles": [{"name": "edge", "ttft_ms": 1000, "tpot_ms": 100}],
    "hardware_points": {
        "dynamic": {"mode": "dynamic"},
        "cap": {"mode": "cap", "gpu_hz": 100},
    },
    "strategies": [
        {"name": "native_dynamic_serial", "label": "Native", "hardware": "dynamic", "parallel": 1, "batch": 512, "ubatch": 256, "method_class": "native"},
        {"name": "energyinfra_balanced", "label": "Balanced", "hardware": "cap", "parallel": 2, "batch": 256, "ubatch": 128, "method_class": "energyinfra"},
    ],
}

POLICY = {
    "hard_slo": {"required_attainment": 0.95},
    "preferences": {
        "power_first": {"avg_power_w": 1.0},
        "energy_first": {"energy_per_token_j": 1.0},
        "latency_first": {"ttft_p95_ms": 1.0, "tpot_p95_ms": 1.0},
    },
}


def row(strategy: str, power: float, energy: float, ttft: float, tpot: float) -> dict:
    return {
        "profile": "edge_light",
        "strategy": strategy,
        "complete_repeats": True,
        "comparable_fixed_work": True,
        "avg_power_w": power,
        "energy_per_completed_token_j": energy,
        "ttft_p95_ms": ttft,
        "tpot_p95_ms": tpot,
        "trace_hashes": ["trace-edge-0"],
        "slo": {"edge": {"attainment": 1.0}},
    }


class ServingPolicyPlanTests(unittest.TestCase):
    def test_plan_maps_selected_strategy_to_runner_fields(self):
        plan = build_serving_plan(
            [row("native_dynamic_serial", 50, 5, 500, 50), row("energyinfra_balanced", 40, 4, 700, 70)],
            SERVING, POLICY, mode="hard", preference_name="power_first",
        )
        decision = plan["decisions"][0]
        self.assertEqual(decision["status"], "selected")
        selected = decision["selected"]
        self.assertEqual(selected["strategy"], "energyinfra_balanced")
        self.assertEqual(selected["runner"]["parallel"], 2)
        self.assertEqual(selected["runner"]["batch"], 256)
        self.assertEqual(selected["hardware_point"], {"mode": "cap", "gpu_hz": 100})
        self.assertFalse(plan["hardware_mutation"])

    def test_plan_can_report_no_hard_candidate(self):
        plan = build_serving_plan(
            [row("native_dynamic_serial", 50, 5, 1500, 150)],
            SERVING, POLICY, mode="hard", preference_name="power_first",
        )
        self.assertEqual(plan["decisions"][0]["status"], "no_eligible_candidate")
        self.assertIsNone(plan["decisions"][0]["selected"])

    def test_unknown_strategy_is_rejected_before_selection(self):
        with self.assertRaises(ServingPlanError):
            build_serving_plan(
                [row("not_in_manifest", 1, 1, 1, 1)],
                SERVING, POLICY, mode="hard", preference_name="power_first",
            )

    def test_online_validation_returns_manifest_strategy(self):
        plan = build_serving_plan(
            [
                row("native_dynamic_serial", 50, 5, 500, 50),
                row("energyinfra_balanced", 40, 4, 700, 70),
            ],
            SERVING,
            POLICY,
            mode="hard",
            preference_name="power_first",
        )
        selected = validate_plan_for_serving(
            plan,
            SERVING,
            profiles=["edge_light"],
            slo_name="edge",
            current_trace_hashes={"edge_light": ["trace-edge-0"]},
        )
        self.assertEqual(selected["edge_light"]["name"], "energyinfra_balanced")

    def test_online_validation_rejects_mapping_drift(self):
        plan = build_serving_plan(
            [row("native_dynamic_serial", 50, 5, 500, 50)],
            SERVING,
            POLICY,
            mode="hard",
            preference_name="power_first",
        )
        plan["decisions"][0]["selected"]["runner"]["batch"] = 1
        with self.assertRaises(ServingPlanError):
            validate_plan_for_serving(
                plan,
                SERVING,
                profiles=["edge_light"],
                slo_name="edge",
                current_trace_hashes={"edge_light": ["trace-edge-0"]},
            )

    def test_online_validation_rejects_trace_provenance_drift(self):
        plan = build_serving_plan(
            [row("native_dynamic_serial", 50, 5, 500, 50)],
            SERVING,
            POLICY,
            mode="hard",
            preference_name="power_first",
        )
        with self.assertRaises(ServingPlanError):
            validate_plan_for_serving(
                plan,
                SERVING,
                profiles=["edge_light"],
                slo_name="edge",
                current_trace_hashes={"edge_light": ["different-trace"]},
            )


if __name__ == "__main__":
    unittest.main()
