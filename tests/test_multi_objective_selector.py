from __future__ import annotations

import unittest

from src.energyinfra.control.multi_objective import (
    Preference,
    SLOConstraint,
    hard_slo_feasible,
    select_candidates,
)


def candidate(name: str, *, power: float, energy: float, ttft: float, tpot: float,
              attainment: float = 1.0, complete: bool = True) -> dict:
    return {
        "strategy": name,
        "complete": complete,
        "comparable_fixed_work": complete,
        "observed_attainment": attainment,
        "avg_power_w": power,
        "energy_per_token_j": energy,
        "ttft_p95_ms": ttft,
        "tpot_p95_ms": tpot,
    }


class MultiObjectiveSelectorTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            candidate("balanced", power=40, energy=4.0, ttft=900, tpot=80),
            candidate("power", power=35, energy=5.0, ttft=1100, tpot=90),
            candidate("fast", power=50, energy=4.8, ttft=500, tpot=40),
            candidate("failed", power=20, energy=2.0, ttft=800, tpot=70, attainment=0.8),
        ]

    def test_hard_view_excludes_incomplete_or_slo_failed_rows(self):
        slo = SLOConstraint(required_attainment=0.95, ttft_p95_ms=1000, tpot_p95_ms=100)
        result = select_candidates(self.rows, mode="hard", slo=slo)
        self.assertEqual({row["strategy"] for row in result.eligible}, {"balanced", "fast"})
        self.assertNotIn("failed", {row["strategy"] for row in result.pareto})
        self.assertTrue(all(row["hard_slo_feasible"] for row in result.pareto))
        self.assertTrue(all(row["multiobjective_pareto"] for row in result.pareto))
        self.assertIsNotNone(result.selected)

    def test_soft_view_retains_complete_slo_violation_tradeoff(self):
        result = select_candidates(
            self.rows,
            mode="soft",
            preference=Preference({"avg_power_w": 1.0}),
        )
        self.assertEqual(len(result.eligible), 4)
        failed = next(row for row in result.eligible if row["strategy"] == "failed")
        self.assertAlmostEqual(failed["slo_violation_rate"], 0.2)
        scored = [row for row in result.eligible if row["multiobjective_pareto"]]
        self.assertTrue(scored)
        self.assertTrue(all(row["normalized_score"] is not None for row in scored))

    def test_preferences_choose_different_pareto_points(self):
        slo = SLOConstraint(ttft_p95_ms=1200, tpot_p95_ms=100)
        power = select_candidates(
            self.rows, mode="hard", slo=slo,
            preference=Preference({"avg_power_w": 1.0}),
        )
        latency = select_candidates(
            self.rows, mode="hard", slo=slo,
            preference=Preference({"ttft_p95_ms": 1.0, "tpot_p95_ms": 1.0}),
        )
        self.assertEqual(power.selected["strategy"], "power")
        self.assertEqual(latency.selected["strategy"], "fast")

    def test_hard_feasibility_requires_fixed_work(self):
        row = candidate("partial", power=1, energy=1, ttft=1, tpot=1, complete=False)
        self.assertFalse(hard_slo_feasible(row, SLOConstraint()))


if __name__ == "__main__":
    unittest.main()

