import asyncio
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, DefaultAsyncHttpxClient

from stronghold.providers import DeepSeekProvider, IncompleteModelResponse, ModelInputLimitExceeded, OpenAIProvider, ToolCall
from stronghold.progress import capture_progress
from stronghold.routing import AnalysisProfile, RouteResult, Topic
from stronghold.settings import make_provider, make_topic_router
from stronghold.usage import mark_model_timeout, measure_usage


FUNCTION_TOOL = {
    "type": "function",
    "name": "lookup",
    "description": "Read a game datum.",
    "strict": True,
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_openai_proxy_failover_after_five_retries(self):
        from stronghold.providers import proxy_session

        for mode in ("success", "both_fail", "backup_timeout", "denied"):
            with self.subTest(mode=mode):
                primary, backup, stages = [], [], []

                def handler(request):
                    if request.url.path.endswith("/responses/input_tokens"):
                        return httpx.Response(200, json={"input_tokens": 12})
                    primary.append(request)
                    if mode == "denied":
                        return httpx.Response(401, json={"error": {"message": "denied"}})
                    raise httpx.ConnectError("primary link down")

                def alternate(request):
                    if request.url.path.endswith("/responses/input_tokens"):
                        return httpx.Response(200, json={"input_tokens": 12})
                    backup.append(request)
                    if mode == "both_fail":
                        raise httpx.ConnectTimeout("alternate link down")
                    if mode == "backup_timeout":
                        raise httpx.ReadTimeout("alternate response timed out")
                    return httpx.Response(200, json={
                        "id": "rsp_backup", "object": "response", "status": "completed", "output": [],
                        "model": "gpt-6.2-sol", "service_tier": "default",
                    })

                async def progress(stage):
                    stages.append(stage)

                def transport(target, **options):
                    return DefaultAsyncHttpxClient(transport=httpx.MockTransport(target),
                                                   event_hooks=options.get("event_hooks"))

                with (
                    patch("stronghold.settings.DefaultAsyncHttpxClient",
                          side_effect=lambda **options: transport(handler, **options)),
                    patch("stronghold.providers.DefaultAsyncHttpxClient",
                          side_effect=lambda **options: transport(alternate, **options)),
                    patch.object(AsyncOpenAI, "_calculate_retry_timeout", return_value=0),
                ):
                    provider = make_provider(values={"OPENAI_API_KEY": "fixture-api-key-for-retry",
                                                    "OPENAI_FALLBACK_PROXY_URL": "http://backup.example.test:8000"})
                    async with provider.client, proxy_session():
                        with measure_usage() as usage, capture_progress(progress):
                            if mode == "success":
                                await provider.request("initial", [], [])
                                await provider.request("continue", [], [])
                            elif mode in {"both_fail", "backup_timeout"}:
                                with self.assertRaises(APIConnectionError):
                                    await provider.request("initial", [], [])
                            else:
                                with self.assertRaises(APIStatusError):
                                    await provider.request("initial", [], [])
                if mode == "denied":
                    self.assertEqual((len(primary), len(backup), stages), (1, 0, []))
                    continue
                self.assertEqual([r.headers["x-stainless-retry-count"] for r in primary], list("012345"))
                self.assertEqual(json.loads(primary[-1].content), json.loads(backup[0].content))
                outcome = {"success": "proxy_restored", "both_fail": "proxy_failed", "backup_timeout": "proxy_timeout"}
                self.assertEqual(stages, ["proxy_switch", outcome[mode]])
                self.assertEqual((len(backup), usage.calls), (2, 8) if mode == "success" else (1, 7))

    async def test_default_jev_fallback_uses_terra_without_web_tools_and_records_its_cost(self):
        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body["model"], "gpt-6.1-terra")
            self.assertEqual(body["reasoning"], {"effort": "low"})
            self.assertEqual(body["tools"], [])
            self.assertEqual(body["text"]["format"]["type"], "json_schema")
            self.assertTrue(body["text"]["format"]["strict"])
            self.assertEqual(len(body["input"]), 1)
            self.assertFalse(body["store"])
            return httpx.Response(200, json={
                "id": "rsp_router", "object": "response", "status": "completed", "service_tier": "default",
                "model": "gpt-6.1-terra", "reasoning": {"effort": "low"},
                "output": [{"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
                            "content": [{"type": "output_text", "text": '{"topic":"stronghold","profile":"decision"}',
                                         "annotations": []}]}],
                "usage": {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
                          "input_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 100}},
            })

        async with AsyncOpenAI(
            api_key="sample", base_url="https://api.example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")
            router = make_topic_router(values={"JEV_MODE": "jev"}, model_provider=provider)
            self.addAsyncCleanup(router.aclose)
            with measure_usage() as usage:
                result = await router.route("卫戍协议的叙拉古要转谢还是转维？")
        self.assertEqual(result, RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION))
        self.assertEqual((usage.calls, usage.jev_calls, usage.priced_calls), (1, 0, 1))
        self.assertEqual(usage.totals().cost_nanos, 1_335_000)

    async def test_configured_model_retries_transport_and_rate_limit_and_counts_attempts(self):
        attempts = []

        def handler(request):
            if request.url.path.endswith("/responses/input_tokens"):
                return httpx.Response(200, json={"input_tokens": 1000})
            attempts.append(request.headers["x-stainless-retry-count"])
            if len(attempts) == 1:
                raise httpx.RemoteProtocolError("disconnect")
            if 2 <= len(attempts) <= 5:
                return httpx.Response(429, headers={"Retry-After-Ms": "1"}, json={"error": {"message": "test"}})
            if len(attempts) == 7:
                return httpx.Response(401, json={"error": {"message": "test"}})
            return httpx.Response(200, json={
                "id": "rsp_retry", "object": "response", "status": "completed", "output": [],
                "model": "gpt-6.2-sol", "service_tier": "default",
                "usage": {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
                          "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0}},
            })

        def mock_sdk_transport(**kwargs):
            return DefaultAsyncHttpxClient(transport=httpx.MockTransport(handler), **kwargs)

        with patch("stronghold.settings.DefaultAsyncHttpxClient", mock_sdk_transport):
            provider = make_provider(values={"OPENAI_API_KEY": "fixture-api-key-for-retry"})
        async with provider.client:
            with measure_usage() as usage:
                await provider.request("temporary failure", [], [])
            with self.assertRaises(APIStatusError) as denied:
                await provider.request("invalid credentials", [], [])
        self.assertEqual(attempts, ["0", "1", "2", "3", "4", "5", "0"])
        self.assertEqual(denied.exception.status_code, 401)
        self.assertEqual((usage.calls, usage.priced_calls), (6, 1))
        self.assertIn("$0.00（约 ¥0.02） · 已计价 1/6", usage.footer(1))
        self.assertIn("API 自动重试，前次未收到用量（5 次）", usage.footer(1))

    async def test_openai_counts_full_input_before_generation_and_blocks_at_threshold(self):
        for token_count in (271_999, 272_000):
            with self.subTest(input_tokens=token_count):
                requests = []

                def handler(request):
                    requests.append((request.url.path, json.loads(request.content)))
                    if request.url.path.endswith("/responses/input_tokens"):
                        if len(requests) == 1:
                            return httpx.Response(429, headers={"Retry-After-Ms": "1"}, json={"error": {"message": "retry"}})
                        return httpx.Response(200, json={"input_tokens": token_count})
                    return httpx.Response(200, json={
                        "id": "rsp_preview", "object": "response", "status": "completed", "output": [],
                        "model": "gpt-6.2-sol", "service_tier": "default",
                    })

                def transport(**options):
                    return DefaultAsyncHttpxClient(transport=httpx.MockTransport(handler), **options)

                with patch("stronghold.settings.DefaultAsyncHttpxClient", transport):
                    provider = make_provider(values={"OPENAI_API_KEY": "fixture-api-key-for-token-count"})
                history = [
                    {"role": "user", "content": "核对上轮实测结果" * 12000},
                    {"type": "function_call", "call_id": "call_1", "name": "lookup", "arguments": "{}"},
                    provider.tool_result("call_1", '{"armor":500}'),
                ]
                async with provider.client:
                    with measure_usage() as usage:
                        if token_count == 272_000:
                            with self.assertRaises(ModelInputLimitExceeded) as blocked:
                                await provider.request("system", history, [FUNCTION_TOOL])
                            self.assertEqual((blocked.exception.input_tokens, blocked.exception.limit), (272_000, 271_999))
                        else:
                            await provider.request("system", history, [FUNCTION_TOOL])
                self.assertEqual(requests[:2], [("/v1/responses/input_tokens", {
                    "model": "gpt-6.2-sol", "instructions": "system", "input": history, "tools": [FUNCTION_TOOL],
                    "parallel_tool_calls": True, "reasoning": {"effort": "max"},
                })] * 2)
                allowed = token_count == 271_999
                self.assertEqual((len(requests), usage.calls), (2 + allowed, int(allowed)))
                if allowed:
                    self.assertEqual(requests[2][0], "/v1/responses")
                    self.assertEqual(requests[2][1]["max_output_tokens"], 64_000)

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
            "处理记录 · GPT-6.2 Sol/Max · 12.3s · API 2 次\n"
            "Token 20,000 in / 550 out · $0.04（约 ¥0.26） · 已计价 1/2\n"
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

        self.assertIn("Token ? in / ? out · 费用未知", timed_out.footer(300))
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
        self.assertIn("API 1 次", one)
        self.assertIn("API 1 次", two)
        self.assertIn("300 in", one)
        self.assertIn("700 in", two)
        with measure_usage() as no_api:
            self.assertTrue(no_api.footer(0).endswith("API 0 次 · $0.00（约 ¥0.00）"))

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

    async def test_deepseek_retries_a_truncated_tool_turn_once_without_replaying_it(self):
        for recovered in (True, False):
            with self.subTest(recovered=recovered):
                payloads = []
                calls = [{"type": "function", "id": "call_fresh", "function": {"name": "lookup", "arguments": "{}"}}]

                def handler(request):
                    payload = json.loads(request.content)
                    payloads.append(payload)
                    full = recovered and len(payloads) == 2
                    message = {"role": "assistant", "content": None, "reasoning_content": "synthetic",
                               "tool_calls": calls if full else [
                                   {"type": "function", "id": "call_truncated",
                                    "function": {"name": "lookup", "arguments": "{"}},
                               ]}
                    return httpx.Response(200, json={
                        "id": "chat_length", "object": "chat.completion", "created": 1, "model": "deepseek-flash",
                        "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if full else "length"}],
                    })

                async with AsyncOpenAI(
                    api_key="sample", base_url="https://deepseek.example.test",
                    http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                ) as client:
                    provider = DeepSeekProvider(client, "deepseek-flash", reasoning_effort="high")
                    history = [{"role": "user", "content": "继续核对上一轮结果"},
                               provider.tool_result("earlier_call", '{"damage":500}')]
                    with measure_usage() as usage:
                        if recovered:
                            turn = await provider.request("system", history, [FUNCTION_TOOL])
                            self.assertEqual(turn.calls, [ToolCall("lookup", "{}", "call_fresh")])
                        else:
                            with self.assertRaises(IncompleteModelResponse) as caught:
                                await provider.request("system", history, [FUNCTION_TOOL])
                            self.assertEqual(caught.exception.reason, "max_output_tokens")
                self.assertEqual(usage.calls, 2)
                self.assertEqual(payloads[0]["messages"], payloads[1]["messages"])
                self.assertEqual(payloads[0]["reasoning_effort"], payloads[1]["reasoning_effort"])
                self.assertEqual([item["max_tokens"] for item in payloads], [98_304, 196_608])

    async def test_deepseek_prices_reported_cache_usage_by_beijing_time(self):
        for moment, currency, expected in (
            (datetime(2026, 12, 10, 1, tzinfo=timezone.utc), "USD", 253_460_340),
            (datetime(2026, 12, 10, 4, tzinfo=timezone.utc), "USD", 126_730_170),
            (datetime(2026, 12, 12, 1, tzinfo=timezone.utc), "USD", 126_730_170),
            (datetime(2026, 10, 1, 1, tzinfo=timezone.utc), "USD", 126_730_170),
            (datetime(2026, 12, 10, 6, tzinfo=timezone.utc), "CNY", 252_000_000),
        ):
            with self.subTest(moment=moment, currency=currency):
                result = {
                    "id": "chat_1", "object": "chat.completion", "created": int(moment.timestamp()),
                    "model": "deepseek-flash", "choices": [{"index": 0, "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "OK"}}],
                    "usage": {"prompt_tokens": 400_000, "completion_tokens": 5_000, "total_tokens": 405_000,
                              "prompt_cache_hit_tokens": 300_000, "prompt_cache_miss_tokens": 100_000},
                }
                async with AsyncOpenAI(
                    api_key="sample", base_url="https://deepseek.example.test",
                    http_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=result))),
                ) as client:
                    with measure_usage() as usage:
                        await DeepSeekProvider(client, "deepseek-flash", billing_currency=currency).probe()
                self.assertEqual(usage.totals().priced_calls, 1)
                self.assertEqual(usage.totals().cost_nanos, 0)
                self.assertEqual(usage.totals().deepseek_cost_cny_nanos, expected)
                self.assertIn("DeepSeek V4.1 Flash/High", usage.footer(1))
                self.assertNotIn("费用未知", usage.footer(1))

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
