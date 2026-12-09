import asyncio
import json
import unittest

import httpx
from openai import APIStatusError, APITimeoutError, AsyncOpenAI

from stronghold.providers import DeepSeekProvider, OpenAIProvider, ToolCall
from stronghold.usage import mark_model_timeout, measure_usage


FUNCTION_TOOL = {
    "type": "function",
    "name": "lookup",
    "description": "Read a game datum.",
    "strict": True,
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_message_usage_counts_cached_tokens_and_partial_failed_round(self):
        def handler(request):
            if json.loads(request.content)["instructions"] == "failure":
                return httpx.Response(503, json={"error": {"message": "test failure"}})
            return httpx.Response(200, json={
                "id": "rsp_1", "object": "response", "status": "completed", "output": [],
                "model": "gpt-6.2-sol", "service_tier": "default", "reasoning": {"effort": "max"},
                "usage": {
                    "input_tokens": 20_000, "output_tokens": 550, "total_tokens": 20_550,
                    "input_tokens_details": {"cached_tokens": 5_000, "cache_write_tokens": 6_000},
                    "output_tokens_details": {"reasoning_tokens": 350},
                },
            })

        async with AsyncOpenAI(
            api_key="sample", base_url="https://openai.example.test/v1", max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")
            with measure_usage() as usage:
                await provider.request("success", [], [])
                with self.assertRaises(APIStatusError):
                    await provider.request("failure", [], [])
        self.assertEqual(usage.footer(12.345), (
            "本次处理｜耗时 12.3 秒 · 模型 API 2 次 · gpt-6.2-sol/max\n"
            "Token 输入 20,000 / 输出 550（含推理 350） · 模型费用估算 US$0.0390（仅计 1/2 次）\n"
            "API 返回 HTTP 503，未收到用量（1 次）"
        ))

    async def test_timeout_and_api_response_without_usage_have_different_notes(self):
        async def handler(request):
            message = json.loads(request.content)["instructions"]
            if message == "timeout":
                raise httpx.ReadTimeout("synthetic provider timeout", request=request)
            return httpx.Response(200, json={
                "id": "rsp_1", "object": "response", "status": "completed", "output": [],
                "model": "gpt-6.2-sol", "service_tier": "default", "reasoning": {"effort": "max"},
            })

        async with AsyncOpenAI(
            api_key="sample", base_url="https://openai.example.test/v1", max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")
            with measure_usage() as timed_out, self.assertRaises(APITimeoutError):
                await provider.request("timeout", [], [])
            with measure_usage() as missing:
                await provider.request("no usage", [], [])

        self.assertIn("Token 用量未知 · 费用暂无法估算", timed_out.footer(300))
        self.assertIn("等待模型超时，未收到用量（1 次）", timed_out.footer(300))
        self.assertIn("API 响应缺少用量（1 次）", missing.footer(1))

    async def test_model_deadline_can_label_a_cancelled_request(self):
        started = asyncio.Event()

        async def handler(request):
            started.set()
            await asyncio.Event().wait()

        async with AsyncOpenAI(
            api_key="sample", base_url="https://openai.example.test/v1", max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")
            with measure_usage() as tracking:
                request = asyncio.create_task(provider.request("system", [], []))
                await asyncio.wait_for(started.wait(), 2)
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request
                self.assertIn("等待模型时中断，未收到用量（1 次）", tracking.footer(1))
                mark_model_timeout()
                self.assertIn("等待模型超时，未收到用量（1 次）", tracking.footer(300))
                self.assertNotIn("等待模型时中断", tracking.footer(300))

    async def test_concurrent_message_usage_keeps_separate_api_totals(self):
        ready = asyncio.Event()
        requests = []

        async def handler(request):
            size = int(json.loads(request.content)["instructions"])
            requests.append(size)
            if len(requests) == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), 1)
            return httpx.Response(200, json={
                "id": "rsp_1", "object": "response", "status": "completed", "output": [],
                "model": "gpt-6.2-sol", "service_tier": "default", "reasoning": {"effort": "max"},
                "usage": {
                    "input_tokens": size, "output_tokens": 10, "total_tokens": size + 10,
                    "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 1},
                },
            })

        async with AsyncOpenAI(
            api_key="sample", base_url="https://openai.example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")

            async def answer(size):
                with measure_usage() as usage:
                    await asyncio.create_task(provider.request(str(size), [], []))
                return usage.footer(0.2)

            one, two = await asyncio.gather(answer(300), answer(700))
        self.assertIn("模型 API 1 次", one)
        self.assertIn("模型 API 1 次", two)
        self.assertIn("输入 300", one)
        self.assertIn("输入 700", two)
        with measure_usage() as no_api:
            self.assertTrue(no_api.footer(0).endswith("模型 API 0 次 · 费用 US$0"))

    async def test_openai_standard_tier_reports_max_effort_and_token_usage(self):
        def handler(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["service_tier"], "default")
            self.assertEqual(payload["reasoning"], {"effort": "max"})
            return httpx.Response(200, json={
                "id": "rsp_1", "object": "response", "status": "completed",
                "service_tier": "default", "reasoning": {"effort": "max"},
                "model": "gpt-6.2-sol", "output": [],
                "usage": {"input_tokens": 20, "output_tokens": 15, "total_tokens": 35,
                          "input_tokens_details": {"cached_tokens": 0},
                          "output_tokens_details": {"reasoning_tokens": 12}},
            })

        async with AsyncOpenAI(
            api_key="sample", base_url="https://openai.example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")
            await provider.request("system", [], [], compact=True)
            report = await provider.probe()
        self.assertEqual(report["served_tier"], "default")
        self.assertEqual(report["served_reasoning_effort"], "max")
        self.assertEqual(report["reasoning_tokens"], 12)
        self.assertEqual(report["cached_input_tokens"], 0)
        self.assertIsNone(report["cache_write_tokens"])
        self.assertEqual(report["endpoint"], "/v1/responses")

    async def test_openai_reads_native_web_citations_and_replays_stateless_reasoning(self):
        fallback_definition = {
            "type": "web_search", "filters": {"allowed_domains": ["prts.wiki"]},
        }
        request_payloads = []
        reasoning = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "cipher"}
        function = {"type": "function_call", "name": "lookup", "call_id": "call_1", "arguments": "{}"}
        tool_output = {"type": "function_call_output", "call_id": "call_1", "output": '{"armor":500}'}
        annotation = {
            "type": "url_citation", "url": "https://prts.wiki/w/Example", "title": "Example",
            "start_index": 0, "end_index": 2,
        }

        def handler(request):
            self.assertEqual(request.url.path, "/v1/responses")
            payload = json.loads(request.content)
            self.assertFalse(payload["store"])
            self.assertEqual(payload["model"], "gpt-6.2-sol")
            self.assertEqual(payload["service_tier"], "ultrafast")
            self.assertEqual(payload["include"], ["reasoning.encrypted_content"])
            request_payloads.append(payload)
            if len(request_payloads) == 1:
                self.assertEqual(payload["tools"], [FUNCTION_TOOL])
                output = [reasoning, function]
            else:
                self.assertEqual(payload["tools"], [fallback_definition])
                self.assertEqual(payload["input"][-3:], [reasoning, function, tool_output])
                output = [{
                    "type": "message", "id": "msg_1", "status": "completed", "role": "assistant",
                    "content": [{"type": "output_text", "text": "防御力 500。", "annotations": [annotation, annotation]}],
                }]
            return httpx.Response(200, json={
                "id": "rsp_1", "model": "gpt-6.2-sol", "object": "response",
                "status": "completed", "service_tier": "ultrafast", "output": output,
            })

        async with AsyncOpenAI(
            api_key="sample", base_url="https://openai.example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "ultrafast", "medium")
            self.assertTrue(provider.supports_web_search)
            history = [{"role": "user", "content": "查防御力"}]
            turn = await provider.request("system", history, [FUNCTION_TOOL])
            self.assertEqual(turn.calls, [ToolCall("lookup", "{}", "call_1")])
            history.extend(turn.replay)
            history.append(provider.tool_result("call_1", '{"armor":500}'))
            answer = await provider.request("system", history, [fallback_definition])
        self.assertEqual(answer.text, "防御力 500。")
        self.assertEqual(answer.citations, [{"url": "https://prts.wiki/w/Example", "title": "Example"}])

    async def test_deepseek_round_trips_assistant_reasoning_and_function_calls(self):
        payloads = []
        tool_call = {"type": "function", "id": "call_1", "function": {"name": "lookup", "arguments": "{}"}}
        reasoning = "This is a synthetic reasoning placeholder."

        def handler(request):
            self.assertEqual(request.url.path, "/chat/completions")
            payload = json.loads(request.content)
            payloads.append(payload)
            self.assertEqual(payload["model"], "deepseek-flash")
            self.assertEqual(payload["thinking"], {"type": "enabled"})
            self.assertEqual(payload["reasoning_effort"], "high")
            self.assertNotIn("service_tier", payload)
            self.assertNotIn("tools", payload["messages"][0])
            self.assertEqual(payload["tools"], [{
                "type": "function",
                "function": {key: FUNCTION_TOOL[key] for key in ("name", "description", "parameters")},
            }])
            if len(payloads) == 1:
                message = {"role": "assistant", "content": None, "reasoning_content": reasoning, "tool_calls": [tool_call]}
                finish_reason = "tool_calls"
            else:
                self.assertEqual(payload["messages"][-2], {
                    "role": "assistant", "content": None, "reasoning_content": reasoning, "tool_calls": [tool_call],
                })
                self.assertEqual(payload["messages"][-1], {
                    "role": "tool", "tool_call_id": "call_1", "content": '{"armor":500}',
                })
                message = {"role": "assistant", "content": "防御力 500。", "reasoning_content": reasoning}
                finish_reason = "stop"
            return httpx.Response(200, json={
                "id": "chat_1", "object": "chat.completion", "created": 1, "model": "deepseek-flash",
                "choices": [{"index": 0, "finish_reason": finish_reason, "message": message}],
            })

        async with AsyncOpenAI(
            api_key="sample", base_url="https://deepseek.example.test",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = DeepSeekProvider(client, "deepseek-flash")
            self.assertFalse(provider.supports_web_search)
            self.assertTrue(provider.requires_tool_reasoning_replay)
            history = [{"role": "user", "content": "查防御力"}]
            turn = await provider.request("system", history, [FUNCTION_TOOL])
            self.assertEqual(turn.calls, [ToolCall("lookup", "{}", "call_1")])
            history.extend(turn.replay)
            history.append(provider.tool_result("call_1", '{"armor":500}'))
            answer = await provider.request("system", history, [FUNCTION_TOOL])
        self.assertEqual(answer.text, "防御力 500。")
        self.assertEqual(answer.calls, [])

    async def test_deepseek_probe_sends_thinking_disabled_when_selected(self):
        def handler(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["thinking"], {"type": "disabled"})
            self.assertNotIn("reasoning_effort", payload)
            self.assertNotIn("tools", payload)
            return httpx.Response(200, json={
                "id": "chat_2", "object": "chat.completion", "created": 1, "model": "deepseek-v4-pro",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}],
            })

        async with AsyncOpenAI(
            api_key="sample", base_url="https://deepseek.example.test",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = DeepSeekProvider(client, "deepseek-v4-pro", thinking=False)
            self.assertFalse(provider.requires_tool_reasoning_replay)
            self.assertEqual(await provider.probe(), {
                "provider": "deepseek", "model": "deepseek-v4-pro", "thinking": False, "reply": "OK",
            })

    async def test_deepseek_standalone_search_limits_query_and_rejects_untrusted_urls(self):
        def handler(request):
            self.assertEqual(request.url.path, "/v1/tools/search")
            self.assertEqual(request.headers["authorization"], "Bearer synthetic-deepseek-key")
            payload = json.loads(request.content)
            self.assertLessEqual(len(payload["query"]), 128)
            self.assertIn("site:prts.wiki OR site:ak.hypergryph.com OR site:arknights.hypergryph.com", payload["query"])
            self.assertFalse(payload["need_content"])
            return httpx.Response(200, json={"results": [
                {"url": "https://prts.wiki.untrusted.example/guide", "title": "untrusted"},
                {"url": "https://prts.wiki@untrusted.example/guide", "title": "untrusted"},
                {"url": "https://prts.wiki:6100/w/Guide", "title": "untrusted"},
                {"url": "//prts.wiki/w/Guide", "title": "untrusted"},
                {"url": "https://prts.wiki/w/Guide", "title": "PRTS", "summary": "unverified full summary"},
                {"url": "https://prts.wiki/w/Guide", "title": "duplicate"},
                {"url": "https://ak.hypergryph.com/news/6239", "title": "公告", "snippet": "检索摘要"},
            ]})

        async with AsyncOpenAI(
            api_key="synthetic-deepseek-key", base_url="https://deepseek.example.test",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = DeepSeekProvider(client, "deepseek-flash")
            result = await provider.search_public("卫戍协议 " * 50)
        self.assertFalse(result["verified"])
        self.assertEqual([item["title"] for item in result["results"]], ["PRTS", "公告"])
        self.assertNotIn("unverified full summary", json.dumps(result))
