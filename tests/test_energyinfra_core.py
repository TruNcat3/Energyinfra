from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.controller.phase_switch import PhaseSwitchController as LegacyPhaseSwitch
from src.energyinfra.control.phase_switch import PhaseSwitchController
from src.energyinfra.core.atomic import atomic_json, atomic_text
from src.energyinfra.core.paths import load_config
from src.energyinfra.metrics.latency import percentile


class FakeHardware:
    def __init__(self, result=None):
        self.result = {"ok": True} if result is None else result

    def apply(self, point):
        return {**self.result, "point": point}


class EnergyInfraCoreTests(unittest.TestCase):
    def test_percentile_is_interpolated_and_empty_safe(self):
        self.assertIsNone(percentile([], 0.95))
        self.assertEqual(percentile([1, 2, 3], 0.5), 2.0)
        self.assertAlmostEqual(percentile([1, 2, 3, 4], 0.95), 3.85)
        with self.assertRaises(ValueError):
            percentile([1], 1.1)

    def test_base_config_keeps_historical_shallow_merge(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "base.json").write_text(
                json.dumps({"measurement": {"interval_ms": 250}, "seed": 1})
            )
            (root / "child.json").write_text(
                json.dumps({"base_config": "base.json", "seed": 2, "name": "child"})
            )
            loaded = load_config(root / "child.json", root=root)
            self.assertEqual(loaded["seed"], 2)
            self.assertEqual(loaded["measurement"]["interval_ms"], 250)
            self.assertEqual(loaded["name"], "child")

    def test_atomic_writers_create_parent_and_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "nested" / "result.json"
            atomic_json(destination, {"ok": True})
            self.assertTrue(json.loads(destination.read_text())["ok"])
            text_destination = destination.with_suffix(".md")
            atomic_text(text_destination, "complete\n")
            self.assertEqual(text_destination.read_text(), "complete\n")

    def test_phase_switch_and_legacy_import_are_same_contract(self):
        self.assertIs(LegacyPhaseSwitch, PhaseSwitchController)
        record = PhaseSwitchController(FakeHardware()).apply({"gpu_hz": 1}, "test")
        self.assertEqual(record["label"], "test")
        self.assertEqual(record["result"]["point"]["gpu_hz"], 1)
        with self.assertRaises(RuntimeError):
            PhaseSwitchController(FakeHardware({"ok": False})).apply({}, "bad")


if __name__ == "__main__":
    unittest.main()

