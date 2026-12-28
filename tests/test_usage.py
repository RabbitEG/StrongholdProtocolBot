import unittest

import httpx

from stronghold.usage import (
    UsageTotals, mark_jev_call, measure_usage, record_jev_usage, record_model_retry, track_api_call,
)


class UsageSnapshotTests(unittest.IsolatedAsyncioTestCase):
    def test_astra_standard_and_fast_pricing(self):
        for tier, multiplier in (("default", 1), ("fast", 2)):
            with measure_usage() as meter:
                with track_api_call() as current:
                    current.record_openai({
                        "model": "gpt-6.3-astra", "served_tier": tier, "served_reasoning_effort": "max",
                        "input_tokens": 3000, "output_tokens": 1000, "reasoning_tokens": 800,
                        "cached_input_tokens": 1000, "cache_write_tokens": 1000,
                    })
            self.assertEqual(meter.totals().cost_nanos, multiplier * 58_400_000)
            self.assertEqual(meter.totals().priced_calls, 1)

    async def test_incremental_snapshots_follow_attempts_and_both_providers(self):
        snapshots = []
        with measure_usage(on_change=snapshots.append) as meter:
            with track_api_call() as current:
                await record_model_retry(httpx.Request(
                    "POST", "https://example.test/v1/responses",
                    headers={"x-stainless-retry-count": "1"},
                ))
                current.record_openai({
                    "model": "gpt-6.2-sol", "served_tier": "default", "served_reasoning_effort": "high",
                    "input_tokens": 1000, "output_tokens": 300, "reasoning_tokens": 100,
                    "cached_input_tokens": 0, "cache_write_tokens": 0,
                })
            mark_jev_call()
            record_jev_usage(
                {"model": "jev-1.14", "usage": {"input_tokens": 1_000_000, "output_tokens": 20}},
                provider="typesafe", requested_model="jev-1.14",
            )
        self.assertEqual(len(snapshots), 5)
        self.assertEqual([item.calls for item in snapshots], [1, 2, 2, 2, 2])
        self.assertEqual([item.jev_calls for item in snapshots], [0, 0, 0, 1, 1])
        self.assertEqual((snapshots[2].input_tokens, snapshots[2].output_tokens, snapshots[2].reasoning_tokens),
                         (1000, 300, 100))
        self.assertEqual((snapshots[4].jev_input_tokens, snapshots[4].jev_output_tokens), (1_000_000, 20))
        self.assertEqual(snapshots[-1], meter.totals())
        self.assertEqual(len(set(snapshots)), len(snapshots))

    async def test_failed_callback_does_not_fail_model_and_next_snapshot_recovers(self):
        received = []

        def save(snapshot):
            if not received:
                received.append(None)
                raise OSError("fixture")
            received.append(snapshot)

        with self.assertLogs("stronghold.usage", level="ERROR"):
            with measure_usage(on_change=save) as meter:
                with track_api_call() as current:
                    current.record_response(model="unpriced", input_tokens=10, output_tokens=2)
        self.assertEqual(received[-1], meter.totals())
        self.assertEqual((received[-1].calls, received[-1].input_tokens), (1, 10))

    async def test_preflight_retry_does_not_increment_generation_attempts(self):
        snapshots = []
        with measure_usage(on_change=snapshots.append):
            await record_model_retry(httpx.Request(
                "POST", "https://example.test/v1/responses/input_tokens",
                headers={"x-stainless-retry-count": "1"},
            ))
        self.assertEqual(snapshots, [])

    def test_failed_last_snapshot_is_retried_when_measurement_closes(self):
        saved = []

        def save(snapshot):
            if not saved:
                saved.append(None)
                raise OSError("fixture")
            saved.append(snapshot)

        with self.assertLogs("stronghold.usage", level="ERROR"):
            with measure_usage(on_change=save) as meter:
                mark_jev_call()
        self.assertEqual(saved[-1], meter.totals())
        self.assertEqual(len(saved), 2)

    def test_group_total_includes_jev_and_separate_unknown_counts(self):
        totals = UsageTotals(
            cost_nanos=2_000_000_000, calls=4, priced_calls=3,
            jev_cost_nanos=1_000_000_000, jev_calls=2, jev_priced_calls=1,
            deepseek_cost_cny_nanos=500_000_000,
        )
        self.assertEqual(
            totals.group_footer(),
            "本群累计 OpenAI $2.0000 · DeepSeek ￥0.50 · Jev $1.000000 · 本期待核 2 次",
        )


if __name__ == "__main__":
    unittest.main()
