"""Regression tests for model calls, usage commits and bounded read batches."""

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from openai import APIConnectionError, AsyncOpenAI, AuthenticationError, DefaultAsyncHttpxClient

from stronghold.assistant import _independent_reads
from stronghold.group_memory import GroupMemory
from stronghold.providers import (
    DeepSeekProvider, OpenAIProvider, OPENAI_INPUT_LIMIT, ToolCall, _small_text_input,
)
from stronghold.settings import make_provider
from stronghold.task_context import task_context
from stronghold.tasks import TaskStore
from stronghold.usage import measure_usage, UsageTotals


def provider(handler, model="deepseek"):
    def transport(**kwargs):
        return DefaultAsyncHttpxClient(transport=httpx.MockTransport(handler), **kwargs)

    with patch("stronghold.settings.DefaultAsyncHttpxClient", transport):
        return make_provider(values={"MODEL_PROVIDER": model, model.upper()+"_API_KEY": "sample-testing-key-not-valid"})


class LatencyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = TaskStore(GroupMemory(Path(folder.name)/"memory.db"), "bot", "group")
        job = SimpleNamespace(message_id=1, user_id="test", reply_message_id=None, pause_revision=(0, 0),
                              command=SimpleNamespace(argument="test", reasoning_effort=None))
        self.ticket = self.store.begin(self.store.admit(job).id, {})

    def usage(self):
        return measure_usage(on_change=lambda totals: self.store.meter(self.ticket, totals))

    def test_limits_and_nontext_require_remote_count(self):
        body = {"input": [{"role": "user", "content": "技能"}]}
        self.assertTrue(_small_text_input(body, OPENAI_INPUT_LIMIT))
        for extra in ({"tools": [{"type": "web_search"}]}, {"instructions": "甲"*70000},
                      {"input": [{"type": "item_reference", "id": "ref"}]},
                      {"input": [{"role": "user", "content": [{"type": "input_image"}]}]}):
            self.assertFalse(_small_text_input({**body, **extra}, OPENAI_INPUT_LIMIT))

    def test_only_prefetch_enabled_unique_local_reads_in_budget(self):
        reads = [ToolCall("lookup_operator", json.dumps({"name": name}), name) for name in ("甲", "乙", "丙")]
        enabled = {"lookup_operator", "calculate_python"}
        calc = ToolCall("calculate_python", "{}", "other")
        self.assertEqual(_independent_reads(reads, None, enabled, {}, 2), reads[:2])
        self.assertEqual(_independent_reads(reads, None, set(), {}, 3), [])
        self.assertEqual(_independent_reads([*reads[:2], calc, reads[2]], None, enabled, {}, 4), reads[:2])
        self.assertEqual(_independent_reads([*reads, reads[0]], None, enabled, {}, 4), reads)

    async def test_one_durable_write_per_model_boundary(self):
        paths = []

        def handler(req):
            paths.append(req.url.path)
            if req.url.path.endswith("/input_tokens"):
                return httpx.Response(200, json={"input_tokens": 20})
            with closing(self.store.memory._connect()) as db:
                row = db.execute("SELECT inflight,usage FROM answer_tasks").fetchone()
                self.assertEqual((row[0], json.loads(row[1])["calls"]), (1, 1))
            return httpx.Response(200, json={
                "id": "r", "object": "response", "status": "completed", "output": [],
                "model": "gpt-6.2-sol", "service_tier": "default",
                "usage": {"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
            })

        p = provider(handler, "openai")
        self.assertIsInstance(p, OpenAIProvider)
        async with p.client:
            with (patch.object(self.store, "write", wraps=self.store.write) as writes,
                  task_context(self.store, self.ticket) as run, self.usage() as usage):
                run.note = "分析中"
                run.advance(["状态"], 1)
                await p.request("system", [{"role": "user", "content": "查表"}], [])
                await run.checkpoint(usage)
            self.assertEqual((paths, writes.call_count), (["/v1/responses"], 2))
            saved = self.store.get(self.ticket.id)
            self.assertEqual(saved.usage["output_tokens"], 5)
            self.assertEqual((saved.note, saved.plan["pending"]), ("分析中", ["状态"]))
            self.assertEqual(len(self.store.interrupted()), 1)

    async def test_flash_partial_http_200_then_recover(self):
        seen = []

        def handler(req):
            seen.append(json.loads(req.content))
            if len(seen) == 1:
                return httpx.Response(200, content=b'  {"choices":[', headers={"content-type": "application/json"})
            return httpx.Response(200, json={
                "id": "c", "object": "chat.completion", "created": 1, "model": "deepseek-v4.1-flash-1214",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "42"}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
            })

        p = provider(handler)
        self.assertIsInstance(p, DeepSeekProvider)
        async with p.client:
            with task_context(self.store, self.ticket), self.usage() as meter:
                answer = await p.request("sys", [dict(role="user", content="test")], [])
            self.assertEqual(answer.text, "42")
            self.assertEqual((meter.calls, meter.api_retries), (2, 1))
            self.assertEqual(seen[0], seen[1])
            total = self.store.memory.record_group_usage("group", UsageTotals())
            self.assertEqual((total.calls, total.priced_calls), (2, 1))
            self.assertGreater(total.deepseek_cost_cny_nanos, 0)

    async def test_flash_retry_ceiling_and_auth(self):
        for status, error, count in [(200, APIConnectionError, 6), (401, AuthenticationError, 1)]:
            requests = []

            def handler(req):
                requests.append(req)
                return httpx.Response(status, content=b" \n\n", headers={"content-type": "application/json"})

            p = provider(handler)
            async with p.client:
                with (patch.object(AsyncOpenAI, "_calculate_retry_timeout", return_value=0),
                      measure_usage() as meter, self.assertRaises(error)):
                    await p.probe()
                self.assertEqual((len(requests), meter.calls, meter.api_retries), (count, count, count-1))
