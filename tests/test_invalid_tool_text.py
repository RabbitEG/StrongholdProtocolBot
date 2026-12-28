import asyncio
import json
import unittest

import httpx
from openai import AsyncOpenAI

from stronghold.providers import DeepSeekProvider, IncompleteModelResponse, contains_invalid_tool_markup
from stronghold.usage import measure_usage


BAD = '<｜｜DSML｜｜ calls><｜｜DSML｜｜ invoke name="danger">{}</｜｜DSML｜｜ invoke></｜｜DSML｜｜ calls>'
TOOL = {"type": "function", "name": "lookup", "description": "lookup", "parameters": {"type": "object", "properties": {}}}


def response(message, finish="stop"):
    return httpx.Response(200, json={
        "id": "sample", "object": "chat.completion", "created": 1, "model": "deepseek-flash",
        "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", **message}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


class InvalidToolTextTests(unittest.IsolatedAsyncioTestCase):
    async def run_turn(self, replies):
        payloads = []
        def handler(request):
            payloads.append(json.loads(request.content))
            return replies[len(payloads) - 1]
        async with AsyncOpenAI(api_key="sample", base_url="https://deepseek.example.test",
                               http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))) as client:
            provider = DeepSeekProvider(client, "deepseek-flash")
            history = [{"role": "user", "content": "技能效果是多少？"}]
            with measure_usage() as usage:
                result = await provider.request("system", history, [TOOL])
            return result, payloads, usage, history

    def test_marker_variants_and_plain_text(self):
        for text in (BAD, '< | | dsml | | invoke name="x">', '＜｜｜ＤＳＭＬ｜｜ parameter＞', '</||DSML|| calls>',
                     '<｜DSML｜function_calls>', '<|DSML| function calls>'):
            self.assertTrue(contains_invalid_tool_markup(text), text)
        for text in ('这是普通话，计算技能。', 'DSML invoke calls', '<工具调用>', '输出 x | y', None):
            self.assertFalse(contains_invalid_tool_markup(text), text)

    async def test_retry_uses_no_leaked_text_and_counts_both_calls(self):
        result, payloads, usage, history = await self.run_turn([
            response({"content": BAD}), response({"content": "正确答案。"})])
        self.assertEqual(result.text, "正确答案。")
        self.assertEqual(len(payloads), 2)
        self.assertEqual(usage.calls, 2)
        self.assertNotIn("DSML", json.dumps(payloads[1], ensure_ascii=False))
        self.assertEqual(len(history), 1)
        self.assertEqual(result.replay[0]["content"], "正确答案。")

    async def test_continuous_errors_are_not_returned(self):
        payloads = []
        def handler(request):
            payloads.append(request)
            return response({"content": BAD})
        async with AsyncOpenAI(api_key="sample", base_url="https://deepseek.example.test",
                               http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))) as client:
            with measure_usage() as usage:
                with self.assertRaises(IncompleteModelResponse) as raised:
                    await DeepSeekProvider(client, "deepseek-flash").request("system", [], [TOOL])
        self.assertEqual(raised.exception.reason, "invalid_tool_markup")
        self.assertEqual(usage.calls, 2)
        self.assertEqual(len(payloads), 2)

    async def test_native_call_is_kept_and_polluted_text_discarded(self):
        call = {"type": "function", "id": "native", "function": {"name": "lookup", "arguments": "{}"}}
        result, payloads, usage, _ = await self.run_turn([
            response({"content": BAD, "reasoning_content": "ok", "tool_calls": [call]}, "tool_calls")])
        self.assertEqual(len(payloads), 1)
        self.assertEqual(usage.calls, 1)
        self.assertEqual(result.text, "")
        self.assertEqual(result.calls[0].name, "lookup")
        self.assertIsNone(result.replay[0]["content"])
        self.assertNotIn("DSML", json.dumps(result.replay, ensure_ascii=False))

    async def test_plain_text_remains_unchanged(self):
        result, payloads, usage, _ = await self.run_turn([response({"content": "正常结论。"})])
        self.assertEqual(result.text, "正常结论。")
        self.assertEqual(len(payloads), 1)
        self.assertEqual(usage.calls, 1)

    async def test_retry_respects_caller_timeout(self):
        calls = 0
        async def handler(request):
            nonlocal calls
            calls += 1
            if calls == 2:
                await asyncio.sleep(10)
            return response({"content": BAD})
        async with AsyncOpenAI(api_key="sample", base_url="https://deepseek.example.test",
                               http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))) as client:
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(DeepSeekProvider(client, "deepseek-flash").request("system", [], [TOOL]), 0.05)
        self.assertEqual(calls, 2)


if __name__ == "__main__":
    unittest.main()
