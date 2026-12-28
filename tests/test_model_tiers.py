from types import SimpleNamespace
import unittest

from stronghold.providers import OpenAIProvider
from stronghold.usage import measure_usage, track_api_call


class ModelTierTests(unittest.TestCase):
    def test_fast_response_accepts_both_labels_but_not_downgrade(self):
        for requested in ("fast", "priority"):
            provider = OpenAIProvider(None, "gpt-6-luna", requested, "max")
            for actual in ("fast", "priority"):
                provider._check_response(SimpleNamespace(status="completed", service_tier=actual))
            with self.assertRaises(ValueError):
                provider._check_response(SimpleNamespace(status="completed", service_tier="default"))

    def test_luna_rates_by_served_tier(self):
        for tier, nanos in [("fast", 12_200_000), ("priority", 12_200_000), ("default", 6_100_000)]:
            with measure_usage() as usage, track_api_call() as call:
                call.record_openai(dict(model="gpt-6-luna", served_tier=tier, served_reasoning_effort="max",
                                        input_tokens=50_000, cached_input_tokens=10_000, cache_write_tokens=20_000,
                                        reasoning_tokens=100, output_tokens=3000))
            self.assertEqual(usage.totals().priced_calls, 1)
            self.assertEqual(usage.totals().cost_nanos, nanos)

    def test_independent_grading_rejects_mixed_turns(self):
        from tests.run_model_acceptance import independent_calls
        route = dict(stage="model_response", model="gpt-6-luna", provider="openai",
                     served_tier="fast", served_reasoning_effort="low")
        run = dict(route, served_reasoning_effort="max")
        self.assertTrue(independent_calls([route, run], "luna"))
        for changed in [dict(model="gpt-6.2-sol"), dict(served_tier="default"), dict(served_reasoning_effort="high")]:
            self.assertFalse(independent_calls([route, run | changed, run], "luna"))
        ds = dict(stage="model_response", provider="deepseek", model="deepseek-flash")
        self.assertTrue(independent_calls([ds, dict(ds, effort="high")], "ds"))
        self.assertFalse(independent_calls([ds, ds, dict(ds, effort="high")], "ds"))
