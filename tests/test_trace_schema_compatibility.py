import unittest

from scripts.active.run_thor_concurrent_phase_admission_v1 import trace_name


class TraceSchemaCompatibilityTests(unittest.TestCase):
    def test_legacy_trace_name_is_preserved(self):
        self.assertEqual(trace_name({"name": "rate_004"}), "rate_004")

    def test_generated_profile_name_is_supported(self):
        self.assertEqual(trace_name({"profile": "legacy_rate_004"}), "legacy_rate_004")

    def test_missing_trace_identifier_is_rejected(self):
        with self.assertRaises(KeyError):
            trace_name({"requests": []})

    def test_resume_key_uses_generated_profile_identifier(self):
        trace = {"profile": "coupled_stratified_10_rate_004"}
        existing = {("native", "coupled_stratified_10_rate_004", 0)}
        self.assertIn(("native", trace_name(trace), 0), existing)


if __name__ == "__main__":
    unittest.main()
