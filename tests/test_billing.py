import asyncio
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
from openai import AsyncOpenAI

from stronghold.providers import DeepSeekProvider, OpenAIProvider
from stronghold.usage import measure_usage, record_model_retry


class BillingTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_prices(self):
        client = Mock(post=AsyncMock(return_value={"results": []}))
        provider = DeepSeekProvider(client, "deepseek-flash", billing_currency="CNY")
        with measure_usage() as meter:
            await provider.search_public("test")
        self.assertEqual((meter.priced_calls, meter.totals().deepseek_cost_cny_nanos), (1, 5_000_000))

    async def test_openai_search_ultrafast_and_regular_token_cost(self):
        for tier, cost in (("ultrafast", 26_000_000), ("default", 22_000_000)):
            async def reply(request):
                return httpx.Response(200, json={
                    "id": "resp_example", "object": "response", "status": "completed",
                    "service_tier": tier, "model": "gpt-6.2-sol", "created_at": 1798070000,
                    "output": [{"type": "web_search_call", "id": key, "status": "completed",
                                "action": {"type": "search", "query": "test"}} for key in ("a", "b")],
                    "usage": {"input_tokens": 1000, "output_tokens": 0,
                              "input_tokens_details": {"cache_write_tokens": 0, "cached_tokens": 0}},
                })
            async with AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(
                    transport=httpx.MockTransport(reply))) as client:
                with measure_usage() as meter:
                    await OpenAIProvider(client, "gpt-6.2-sol", tier, "low").probe()
            self.assertEqual((meter.priced_calls, meter.totals().cost_nanos), (1, cost))

    async def test_attempts_and_external_calls_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.sqlite"
            async def reply(request):
                if request.headers.get("x-stainless-retry-count") == "0":
                    return httpx.Response(503, headers={"retry-after-ms": "1"})
                return httpx.Response(200, json={"results": []})
            async with AsyncOpenAI(api_key="test", base_url="https://ds.example.test", max_retries=1,
                    http_client=httpx.AsyncClient(transport=httpx.MockTransport(reply),
                                                  event_hooks={"request": [record_model_retry]})) as client:
                provider = DeepSeekProvider(client, "deepseek-flash", billing_currency="CNY", billing_db=path)
                await provider.search_public("private query")
                with measure_usage(group=True) as meter:
                    await asyncio.gather(provider.search_public("private query"), provider.search_public("private query"))
                self.assertEqual((meter.calls, meter.priced_calls), (4, 2))
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT scope,count(*),sum(cny_nanos) FROM charges GROUP BY scope").fetchall(),
                                 [("external", 2, 5_000_000), ("group", 4, 10_000_000)])
                self.assertEqual(db.execute("SELECT count(*) FROM charges WHERE status='retry'").fetchone()[0], 3)
            self.assertNotIn(b"private query", path.read_bytes())

    def test_account_switch_retains_original_counts_and_isolates_old_gaps(self):
        from stronghold.group_memory import GroupMemory
        from stronghold.usage import UsageTotals

        with tempfile.TemporaryDirectory() as tmp:
            memory = GroupMemory(Path(tmp) / "test.db")
            memory.record_group_usage("one", UsageTotals(calls=4, priced_calls=2, jev_calls=2))
            memory.archive_openai("before")
            total = memory.record_group_usage("one", UsageTotals(calls=3, priced_calls=2))
            self.assertEqual((total.calls, total.priced_calls, total.jev_calls), (7, 4, 2))
            self.assertIn("本期待核 1 次", total.group_footer())
            self.assertIn("往期待核 4 次", total.group_footer())

    async def test_jev_price_survives_alias_and_uses_reported_amount(self):
        from stronghold.usage import mark_jev_call, record_jev_usage
        with measure_usage() as meter:
            mark_jev_call()
            record_jev_usage({"model": "typesafe/jev-1.16.0", "usage": {
                "prompt_tokens": 1000000, "completion_tokens": 12, "created_at": 1798070000,
            }}, provider="typesafe", requested_model="jev-1.16.0")
            mark_jev_call()
            record_jev_usage({"usage": {"cost": "0.000015"}}, provider="openrouter", requested_model="unknown")
        self.assertEqual((meter.jev_priced_calls, meter.totals().jev_cost_nanos), (2, 21_015_000))

    def test_summary_does_not_double_count_group_or_reopen_previous_account(self):
        from stronghold.billing import Receipt, summary
        from stronghold.group_memory import GroupMemory
        from stronghold.usage import UsageTotals

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "charges.sqlite"
            memory = GroupMemory(Path(tmp) / "groups.sqlite")
            memory.archive_openai("empty")
            memory.record_group_usage("one", UsageTotals(cost_nanos=1000000000, calls=1, priced_calls=1))
            memory.archive_openai("old")
            memory.record_group_usage("one", UsageTotals(cost_nanos=2000000000, calls=1, priced_calls=1))
            for key, scope, stamp in (("old", "external", 1), ("live", "group", 4e9), ("test", "external", 4e9)):
                Receipt(path, scope, "openai", "test", key, stamp).save("priced", 3000000000)
            self.assertIn("合计估算  OpenAI $5.0000", summary(memory.path, path))

    def test_daily_exports_verified_idempotent_and_private(self):
        from zipfile import ZipFile
        from stronghold.invoices import import_days
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "charges.sqlite"
            csv = Path(tmp) / "cost.csv"
            csv.write_text("start_time,end_time,amount_value,amount_currency\n0,86400,0.012,usd\n0,86400,0.003,usd\n")
            archive = Path(tmp) / "usage.zip"
            def write(price):
                head = "start_time_iso,end_time_iso,"
                row = "2026-12-20T00:00:00+08:00,2026-12-21T00:00:00+08:00,"
                with ZipFile(archive, "w") as z:
                    z.writestr("daily.csv", head + "cost,currency\n" + row + "0.01,CNY\n")
                    z.writestr("details.csv", head + "api_key,price,amount\n" + row + f"private-api-value,{price},10000\n")
            write("0.000001")
            for _ in range(2):
                import_days(path, openai=csv, deepseek=archive)
            write("0.000002")
            with self.assertRaises(ValueError):
                import_days(path, deepseek=archive)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT count(*),sum(nanos) FROM invoices").fetchone(), (2, 25_000_000))
            self.assertNotIn(b"private-api-value", path.read_bytes())
