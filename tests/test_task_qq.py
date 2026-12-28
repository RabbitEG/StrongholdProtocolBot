"""End-to-end webhook, group DB, private task persistence and delivery with local transports."""

import asyncio
import base64
from io import BytesIO
from time import time
from contextlib import asynccontextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from openai import AsyncOpenAI
from PIL import Image

from stronghold.answer_receipt import record_answer_failure
from stronghold.assistant import Assistant
from stronghold.group_memory import GroupMemory
from stronghold.progress import notify_progress
from stronghold.providers import ModelTurn, OpenAIProvider, ToolCall
from stronghold.qq import create_app, _ReplyImages
from stronghold.runtime_config import RuntimeConfig
from stronghold.settings import save_config
from stronghold.tasks import TaskStore
from stronghold.usage import track_api_call, UsageTotals
from tests.test_assistant import SampleStore
from tests.test_qq import BOT, GROUP, MEMBER, SECRET, TOKEN, command_event, post_event
from tests.test_runtime_config import _Assistant


class DurableQQTest(unittest.IsolatedAsyncioTestCase):
    def runtime(self):
        path = Path(self.dir.name) / "runtime.env"
        save_config({"OPENAI_API_KEY":"sk-openai-private-fake-key", "DEEPSEEK_API_KEY":"sk-deepseek-private-fake-key",
                     "STRONGHOLD_SIM_WORKERS":"1", "OPENAI_REASONING_EFFORT":"high"}, path)
        runtime = RuntimeConfig(_Assistant, path=path, base_env={})
        self.addAsyncCleanup(runtime.aclose)
        return runtime

    @patch("stronghold.qq._RECEIPT_DELAYS", (0.01, 0.01))
    async def test_late_image_receipt_does_not_prompt_resend(self):
        import hashlib
        reads = []
        original = self.bridge
        def delayed(req):
            if req.url.path == "/send_group_msg":
                response = original(req)
                if self.sent[-1][0]["type"] == "image":
                    raise httpx.ReadTimeout("acknowledgement delayed")
                return response
            if req.url.path == "/get_group_msg_history":
                reads.append(1)
                if len(reads) == 1:
                    raise httpx.ReadTimeout("bridge busy")
                msg = dict(message_id=203, group_id=GROUP, sender={"user_id":BOT}, time=time(),
                           message=[dict(type="image", data=dict(file=hashlib.md5(b"png", usedforsecurity=False).hexdigest()+".png"))])
                return httpx.Response(200,json={"retcode":0, "data":{"messages":[msg]}})
            return original(req)
        self.bridge = delayed
        with patch("stronghold.qq._render_reply", return_value=_ReplyImages([b"png"], None)):
            async with self.service(render_images=True):
                await self.post("/ask 计算")
                async with asyncio.timeout(2):
                    while self.store.get(1).stage != "complete":
                        await asyncio.sleep(.01)
                self.assertEqual([msg[-1]["type"] for msg in self.sent], ["text", "image"])
                self.assertEqual(self.store.get(1).stage, "complete")
                self.assertEqual(len(self.calls), 1)

    @patch("stronghold.qq._RECEIPT_DELAYS", (.02, .02))
    async def test_unresolved_receipt_warns_once_without_resubmission(self):
        original = self.bridge
        history = []
        def delayed(req):
            if req.url.path == "/get_group_msg_history":
                history.append(1)
                return httpx.Response(200, json={"retcode":0,"data":{"messages":[]}})
            response = original(req)
            if req.url.path == "/send_group_msg" and "完成的答案" in str(self.sent[-1]):
                raise httpx.ReadTimeout("timeout")
            return response
        self.bridge = delayed
        async with self.service():
            await self.post("/ask 消息超时")
            self.assertEqual(self.store.get(1).stage, "uncertain")
            async with asyncio.timeout(2):
                while len(self.sent) < 3:
                    await asyncio.sleep(.01)
            self.assertEqual(len(history), 3)
            self.assertIn("/resume -task T1", self.last())
            self.assertEqual(sum("完成的答案" in str(m) for m in self.sent), 1)
            self.assertEqual(len(self.calls), 1)
        async with self.service():
            await asyncio.sleep(.1)
            self.assertEqual(len(self.sent), 3)

    async def test_delayed_bare_cancel_cannot_stop_a_newer_request(self):
        started = asyncio.Event()
        async def answer(*args):
            started.set()
            await asyncio.Event().wait()

        async with self.service(answer):
            await self.post("/ask 后来的问题", wait=False)
            await asyncio.wait_for(started.wait(), 2)
            await self.post("/cancel", time=int(time()) - 15, wait=False)
            self.assertEqual(self.store.get(1).stage, "running")
            await self.post("/cancel T1")
            self.assertEqual(self.store.get(1).stage, "cancelled")

    async def test_order_uses_send_time_then_local_arrival_and_never_preempts(self):
        started, release = asyncio.Event(), asyncio.Event()
        async def answer(question, *_):
            self.calls.append(question)
            started.set()
            await release.wait()
            return "完成"

        async with self.service(answer, max_pending=8):
            await self.post("/ask 进行中", time=1700000020, wait=False)
            await asyncio.wait_for(started.wait(), 2)
            try:
                await self.post("/ask 晚发先到", time=1700000010, wait=False)
                await self.post("/ask 同秒先收", time="1700000000", wait=False)
                await self.post("/ask 同秒后收", timestamp=1700000000, wait=False)
                await self.post("/ask 毫秒", time=1700000000500, wait=False)
                await self.post("/ask 收到时间", time="无效", wait=False)
                self.assertEqual(self.calls, ["进行中"])
                await self.post("/status -task T2", wait=False)
                self.assertIn("前面还有 4 个任务", self.last())
                self.assertEqual(self.store.get(6).sent_at, self.store.get(6).arrived)
            finally:
                release.set()
            await self.queue.join()
            self.assertEqual(self.calls, ["进行中", "同秒先收", "同秒后收", "毫秒", "晚发先到", "收到时间"])

    async def test_cancel_current_keeps_next_and_respects_owner_and_quote(self):
        first, second = asyncio.Event(), asyncio.Event()
        stopped = []
        async def answer(question, *_):
            (first if question == "甲" else second).set()
            try:
                with track_api_call():
                    await asyncio.Event().wait()
            finally:
                stopped.append(question)

        async with self.service(answer, max_pending=2):
            await self.post("/ask 甲", mid=810, wait=False)
            await asyncio.wait_for(first.wait(), 2)
            await self.post("/ask 乙", user=MEMBER+1, mid=811, wait=False)
            await self.post("/cancel", user=MEMBER+1, wait=False)
            await self.post("/cancel -task", wait=False)
            await self.post("/cancel", quote="坏编号", wait=False)
            self.assertEqual(self.store.get(1).stage, "running")
            await self.post("/cancel", wait=False)
            await asyncio.wait_for(second.wait(), 2)
            self.assertEqual(stopped, ["甲"])
            self.assertEqual(self.store.get(1).stage, "cancelled")
            self.assertIn("已取消", self.store.get(1).note)
            self.assertEqual(self.store.get(1).usage["calls"], 1)
            await self.post("/cancel", quote=810, sender={"role":"admin"}, wait=False)
            self.assertEqual(self.store.get(2).stage, "running")
            await self.post("/cancel", quote=811, sender={"role":"admin"})
            self.assertEqual(stopped, ["甲", "乙"])
            self.assertEqual(self.store.get(2).stage, "cancelled")
            self.assertEqual(self.queue.qsize(), 0)
        async with self.service():
            await self.queue.join()
            self.assertFalse(self.calls)
            await self.post("/resume -task T1")
            self.assertEqual(self.store.get(1).attempt, 2)
            self.assertEqual(self.store.get(1).stage, "complete")

    async def test_local_commands_and_cancel_queued_while_model_queue_full(self):
        started = asyncio.Event()
        runtime = self.runtime()
        async def slow(question, *_):
            self.calls.append(question)
            if question == "已完成":
                return "可重发"
            started.set()
            await asyncio.Event().wait()

        async with self.service(slow, configuration=runtime, config_users=[MEMBER],
                                memory=Assistant(None, None, public_search=False, group_memory=self.db),
                                max_pending=2):
            await self.post("/ask 已完成")
            await self.post("/ask 正在计算", wait=False)
            await asyncio.wait_for(started.wait(), 2)
            await self.post("/ask 等待", wait=False)
            for command, marker in [("/help", "快速入门"), ("/status", "T2"),
                                    ("/config reasoning low", "low"), ("/resend -task T1", "可重发"),
                                    ("/new", "第 2 段")]:
                before = len(self.sent)
                await self.post(command, sender={"role":"owner"}, wait=False)
                async with asyncio.timeout(3):
                    while not any(marker in str(item) for item in self.sent[before:]):
                        await asyncio.sleep(.01)
                self.assertEqual(self.queue.qsize(), 1)
            self.assertEqual(runtime.status()["reasoning"], "low")
            self.assertEqual(self.store.get(3).context_number, 1)
            await self.post("/cancel T3", wait=False)
            self.assertEqual(self.store.get(3).stage, "cancelled")
            self.assertEqual(self.queue.qsize(), 0)
            await self.post("/ask 新讨论", wait=False)
            self.assertEqual(self.store.get(4).context_number, 2)
            await self.post("/cancel -task T4", wait=False)
            await self.post("/cancel T2")
            self.assertEqual(self.calls, ["已完成", "正在计算"])

    async def test_json_preview_one_shot_permission_and_export(self):
        runtime = self.runtime()
        async with self.service(configuration=runtime, config_users=[MEMBER]):
            await self.post("/config prompt")
            self.assertIn("只输出 JSON", self.last())
            await self.post("/config export")
            original = self.last()
            self.assertNotIn("private", original)
            self.assertEqual(json.loads(original)["provider"], "openai")
            await self.post('/config apply {"preset":"ds"}', user=MEMBER+1)
            self.assertIn("授权", self.last())
            await self.post("/config preset")
            self.assertIn("全 DeepSeek", self.last())
            await self.post("ds")
            self.assertIn("确认以下设置", self.last())
            self.assertEqual(runtime.status()["provider"], "openai")
            await self.post("保存")
            self.assertEqual(runtime.status()["thinking"], "on")
            self.assertEqual(runtime.status()["model"], "deepseek-flash")
            await self.post("/config export")
            self.assertEqual(json.loads(self.last())["model"], "deepseek-flash")
            await self.post('/config apply {"workers":0,"citations":"on"}')
            self.assertFalse(runtime.show_citations)
            await self.post('/config apply {"preset":"openai","citations":true}')
            self.assertTrue(runtime.show_citations)
            self.assertEqual(runtime.status()["tier"], "default")
            await self.post("/config import")
            await self.post(original)
            self.assertIn("确认以下设置", self.last())
            self.assertTrue(runtime.show_citations)
            await self.post("/config 保存")
            self.assertFalse(runtime.show_citations)
            await self.post("/config export")
            self.assertEqual(self.last(), original)
            self.assertFalse(self.calls)

    async def test_profile_shortcuts_preview_and_reset_fast_tier(self):
        runtime = self.runtime()
        async with self.service(configuration=runtime, config_users=[MEMBER]):
            await self.post("/config ds", user=MEMBER+1)
            self.assertIn("授权", self.last())
            for name, label, title in (("ds", "DeepSeek V4.1 Flash High", "全 DeepSeek"),
                                       ("sol", "GPT-6.2 Sol High 标准档", "Sol 模式"),
                                       ("astra", "GPT-6.3 Astra High 标准档", "Astra 模式")):
                old = runtime.status()
                await self.post("/config " + name)
                self.assertIn(label, self.last())
                self.assertEqual(old, runtime.status())
                await self.post("保存")
                self.assertEqual(runtime.status()["provider"], "deepseek" if name == "ds" else "openai")
                await self.post("/config")
                self.assertIn(title, self.last())

    async def test_follow_and_fresh_route_through_ask_and_resume(self):
        async def answer(question, group, author, *, context_mode="auto"):
            self.calls.append((question, context_mode))
            return "已答"
        async with self.service(answer):
            await self.post("/ask -new 雪猎单段伤害")
            await self.post("/follow 换成300层")
        self.assertEqual(self.calls, [("雪猎单段伤害", "fresh"), ("换成300层", "follow")])
        self.store.update(2, stage="interrupted")
        with self.store.write() as db:
            db.execute("DELETE FROM task_reports WHERE task_id=2")
        async with self.service(answer):
            await self.post("/resume -task T2")
        self.assertEqual(self.calls[-1], ("换成300层", "follow"))
        self.assertEqual(len(self.calls), 3)

    async def test_ask_isolated_overrides_survive_resume_without_persisting_to_defaults(self):
        runtime = self.runtime()
        before = runtime._path.read_bytes()
        active = runtime.assistant
        async with self.service(runtime.answer, configuration=runtime):
            await self.post("/ask -preset ds -citations on 问题一")
            self.assertIn("DeepSeek V4.1 Flash High", self.sent[-2][-1]["data"]["text"])
            self.assertIn("deepseek-flash", self.last())
            task = self.store.get(1)
            self.assertEqual(task.question, "问题一")
            self.assertEqual(task.overrides, {"preset":"ds","citations":"on"})
            self.assertEqual(task.settings["citations"], "on")
            self.assertEqual(task.settings["provider"], "deepseek")
            await self.post("/ask 问题二")
            self.assertIn("gpt-6.2-sol", self.last())
            await self.post("/ask 问题三 -model pro -reason max")
            self.assertIn("deepseek-v4-pro / 1 / max", self.last())
            await self.post("/ask -model flash -tier default 问题四")
            self.assertIn("用于 OpenAI", self.last())
            self.assertEqual(self.store.get(4).stage, "interrupted")
            await self.post("/ask -preset astra 问题五")
            self.assertIn("GPT-6.3 Astra High", self.sent[-2][-1]["data"]["text"])
            self.assertIn("gpt-6.3-astra", self.last())
            self.assertEqual(self.store.get(5).settings["reasoning"], "high")
        self.assertIs(runtime.assistant, active)
        self.assertFalse(active.provider.client.is_closed())
        self.assertEqual(runtime._path.read_bytes(), before)
        self.store.update(1, stage="interrupted")
        with self.store.write() as db:
            db.execute("DELETE FROM task_reports WHERE task_id=1")
        async with self.service(runtime.answer, configuration=runtime):
            await self.post("/resume -task T1")
            self.assertIn("deepseek-flash", self.last())
            self.assertEqual(self.store.get(1).attempt, 2)

    async def test_only_real_analysis_calls_are_made_and_billed(self):
        requests = []

        async def model(request):
            body = json.loads(request.content)
            requests.append(body)
            text = None if len(requests) == 1 else "已完成对轴计算。"
            if text:
                await asyncio.sleep(0.12)
            item = {
                "type": "function_call", "call_id": "timing", "name": "compare_skill_timing",
                "arguments": '{"ammo_duration_s":40,"rounds":2}',
            } if text is None else {
                "type": "message", "id": "msg", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
            return httpx.Response(200, json={
                "id": "response", "object": "response", "status": "completed", "service_tier": "default",
                "model": body["model"], "reasoning": body["reasoning"], "output": [item],
                "usage": {"input_tokens": 1000, "output_tokens": 20, "total_tokens": 1020,
                          "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0}},
            })

        async with AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(model))) as client:
            assistant = Assistant(OpenAIProvider(client, "gpt-6.2-sol", "default", "high"), SampleStore())
            async with self.service(assistant.answer):
                await self.post("/ask 卫戍协议里红蒂怎么对轴，弹药 40 秒？")
        self.assertEqual([r["model"] for r in requests], ["gpt-6.2-sol"] * 2)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("已完成对轴计算。", self.last())
        self.assertIn("API 2 次", self.last())
        self.assertIn("2,000 in / 40 out", self.last())
        task = self.store.get(1)
        self.assertEqual(task.usage["priced_calls"], 2)
        self.assertEqual(task.usage["cost_nanos"], 4_400_000)
        group = self.db.record_group_usage(str(GROUP), UsageTotals())
        self.assertEqual((group.calls, group.cost_nanos), (2, 4_400_000))

    def setUp(self):
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.db = GroupMemory(Path(self.dir.name)/"db.sqlite3")
        self.sent = []
        self.calls = []
        self.store = TaskStore(self.db, str(BOT), str(GROUP))
        self.index = 0
        self.fail_send = set()

    def bridge(self, req):
        if req.url.path == "/send_group_msg":
            payload = json.loads(req.content)
            self.assertEqual(payload['group_id'], GROUP)
            self.sent.append(payload["message"])
            if len(self.sent) in self.fail_send:
                return httpx.Response(200, json={'retcode': 1})
            return httpx.Response(200, json={'retcode':0,'data':{'message_id':100 + len(self.sent)}})
        return httpx.Response(200, json={'retcode':1})

    @asynccontextmanager
    async def service(self, answer=None, **kwargs):
        async def simple(question, group_id, author):
            self.calls.append((question, group_id, author))
            with track_api_call() as meter:
                meter.record_openai(dict(model="gpt-6.2-sol",served_tier="default",served_reasoning_effort="high",
                                       input_tokens=1000,output_tokens=20,reasoning_tokens=10,
                                       cached_input_tokens=0,cache_write_tokens=0))
            return "完成的答案"
        app = create_app(answer or simple, allowed_groups=[str(GROUP)], bot_qq=str(BOT), onebot_api_token=TOKEN,
                         onebot_post_secret=SECRET, usage_store=self.db, service_store=self.db, task_memory=self.db,
                         processing_notice="开始处理", transport=httpx.MockTransport(self.bridge), **kwargs)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                self.client, self.queue = client, app.state.queue
                yield

    async def post(self, command, user=MEMBER, *, mid=None, wait=True, quote=None, **other):
        self.index += 1
        event = command_event(command, user_id=user, message_id=mid or self.index, **other)
        if quote:
            event['message'].insert(0, {"type":"reply", "data":{"id":str(quote)}})
        res = await post_event(self.client, event)
        self.assertEqual(res.status_code, 204)
        if wait:
            await asyncio.wait_for(self.queue.join(), timeout=8)

    def last(self):
        return self.sent[-1][-1]["data"]["text"]

    async def poke(self, user=MEMBER, **changes):
        event = {"post_type": "notice", "notice_type": "notify", "sub_type": "poke",
                 "self_id": BOT, "group_id": GROUP, "user_id": user, "target_id": BOT, **changes}
        self.assertEqual((await post_event(self.client, event)).status_code, 204)

    async def test_automatic_pokes_repeat_while_silent_then_stop_before_result(self):
        now = 1000
        waiting, advance, release = asyncio.Queue(), asyncio.Event(), asyncio.Event()
        sleep = asyncio.sleep

        async def timer(seconds, *args, **kwargs):
            if seconds != 180:
                return await sleep(seconds, *args, **kwargs)
            waiting.put_nowait(asyncio.current_task())
            await advance.wait()
            advance.clear()

        async def answer(*args):
            self.calls.append(args)
            await notify_progress("round:2")
            await notify_progress("tool_finished")
            await notify_progress("battle")
            await release.wait()
            return "计算完成"

        with (patch("stronghold.qq.monotonic", side_effect=lambda: now),
              patch("stronghold.qq.asyncio.sleep", new=timer)):
            async with self.service(answer):
                await self.post("/ask 不公开的题目", wait=False)
                try:
                    task = await asyncio.wait_for(waiting.get(), 2)
                    self.assertEqual(len(self.sent), 1)
                    for minutes in (3, 6):
                        now += 180
                        advance.set()
                        self.assertIs(await asyncio.wait_for(waiting.get(), 2), task)
                        self.assertEqual(self.sent[-1], [{"type":"text", "data":{"text":
                            "T1 · 第 2 轮 · 正在运行战斗仿真\n已完成 1 轮 · 工具执行 1 次\n"
                            f"本轮 {minutes} 分 0 秒 · 总计 {minutes} 分 0 秒"}}])
                    await self.poke()
                    self.assertEqual(self.sent[-2], self.sent[-1])
                    self.db.set_bot_service(str(GROUP), False)
                    now += 180
                    advance.set()
                    await asyncio.wait_for(waiting.get(), 2)
                    self.assertEqual(len(self.sent), 4)
                finally:
                    release.set()
                await asyncio.wait_for(self.queue.join(), 3)
                self.assertTrue(task.cancelled())
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(len(self.sent), 5)
                self.assertIn("计算完成", self.last())

    @patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": ""})
    async def test_answer_overlaps_slow_opening_but_delivery_keeps_order(self):
        waiting = asyncio.Event()
        computing = asyncio.Event()
        release = asyncio.Event()
        original = self.bridge

        async def bridge(request):
            if request.url.path == "/send_group_msg" and not waiting.is_set():
                waiting.set()
                await release.wait()
            return original(request)

        async def answer(*args):
            computing.set()
            return "已完成计算"

        self.bridge = bridge
        async with self.service(answer):
            try:
                await self.post("/ask 测试并行", wait=False)
                await asyncio.wait_for(waiting.wait(), 2)
                await asyncio.wait_for(computing.wait(), 2)
                self.assertEqual(self.sent, [])
            finally:
                release.set()
            await asyncio.wait_for(self.queue.join(), 4)
            self.assertEqual(len(self.sent), 2)
            self.assertIn("开始处理", self.sent[0][-1]["data"]["text"])
            self.assertIn("已完成计算", self.last())

    @patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": ""})
    async def test_poke_during_long_job_counts_actual_rounds_and_tools_without_extra_notices(self):
        started, release = asyncio.Event(), asyncio.Event()
        now = 1000

        async def delayed(*args):
            nonlocal now
            self.calls.append(args)
            await notify_progress("restoring")
            for number in range(1, 13):
                now += 20
                await notify_progress(f"round:{number}")
                for _ in range(2):
                    await notify_progress("retrieving")
                    await notify_progress("tool_finished")
            await notify_progress("battle")
            now += 23
            started.set()
            await release.wait()
            return "结果"

        self.pdf_bridge([0])
        with (patch("stronghold.qq.monotonic", side_effect=lambda: now),
              patch("stronghold.qq._render_reply", return_value=_ReplyImages([], pdf=b"%PDF-quiet"))):
            async with self.service(delayed, render_images=True, max_pending=1):
                await self.post("/ask 不应透露题目", wait=False)
                await asyncio.wait_for(started.wait(), 3)
                try:
                    self.assertEqual(len(self.sent), 1)
                    await self.poke()
                    self.assertEqual(len(self.sent), 2)
                    self.assertEqual(self.last(), "T1 · 第 12 轮 · 正在运行战斗仿真\n"
                                     "已完成 11 轮 · 工具执行 24 次\n本轮 23 秒 · 总计 4 分 23 秒")
                    await self.poke()
                    self.assertEqual(len(self.sent), 2)
                    now += 5
                    await self.poke()
                    self.assertIn("本轮 28 秒", self.last())
                    with patch("stronghold.qq.render_report", return_value=b"progress") as render:
                        await self.post("/status -task T1", wait=False)
                    self.assertEqual(self.sent[-1][-1]["type"], "image")
                    self.assertIn("第 12 轮", render.call_args.args[0])
                    self.assertIn("工具执行 24 次", render.call_args.args[0])
                    self.assertNotIn("不应透露题目", render.call_args.args[0])
                    self.assertEqual(self.queue.qsize(), 0)
                finally:
                    release.set()
                await self.queue.join()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.sent), 4)  # One receipt and three explicit queries.
        self.assertEqual(len(self.uploads), 1)
        self.assertEqual(self.store.get(1).stage, "accepted")

    async def test_poke_own_queue_or_running_job_without_question_or_second_opening(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed(*args):
            await notify_progress("round:1")
            started.set()
            await release.wait()
            return "结果"

        async with self.service(delayed):
            await self.post("/ask 题目一", wait=False)
            await asyncio.wait_for(started.wait(), 3)
            try:
                await self.post("/ask 题目二", user=MEMBER+1, wait=False)
                await asyncio.sleep(0)
                self.assertIn("T2", self.last())
                await self.poke(MEMBER+1)
                self.assertIn("T2 · 排队中，前面还有 1 个任务", self.last())
                await self.poke(MEMBER+2)
                self.assertIn("T1 · 第 1 轮", self.last())
                self.assertNotIn("题目", self.last())
                self.assertEqual(len(self.sent), 4)
            finally:
                release.set()
            await self.queue.join()
            self.assertEqual(len(self.sent), 6)
            await self.poke(MEMBER+3)
            self.assertIn("空闲", self.last())

    async def test_poke_respects_group_target_self_and_switches(self):
        async with self.service():
            for changes in ({"target_id": MEMBER}, {"user_id": BOT}, {"self_id": MEMBER},
                            {"group_id": GROUP+1}, {"group_id": None}, {"user_id": True},
                            {"sub_type": "honor"}, {"notice_type": "group_increase"}):
                await self.poke(**changes)
            self.db.set_bot_service(str(GROUP), False)
            await self.poke()
            self.db.set_bot_service(str(GROUP), True)
            self.db.set_bot_service(None, False)
            await self.poke()
            self.assertEqual(self.sent, [])
            self.db.set_bot_service(None, True)
            await self.poke()
            self.assertEqual(len(self.sent), 1)
            self.assertIn("空闲", self.last())
            self.assertEqual(self.calls, [])

    async def test_resend_and_restart_dedup_and_permission(self):
        async with self.service():
            await self.post('/ask 原题')
            self.assertIn('T1', self.last())
            self.assertEqual(self.store.get(1).stage,'complete')
            original = self.last()
            self.assertIn("完成的答案", original)
        async with self.service():
            await self.post('/ask 原题', mid=1)
            await self.post('/resend -task T1',user=MEMBER+1)
            self.assertIn("找不到", self.last())
            await self.post('/status -task',quote=101)
            self.assertIn('已交付', self.last())
            await self.post('/resend -task',quote=1)
            self.assertEqual(self.last(),original)
            await self.post('/resume -task T1')
            self.assertEqual(len(self.calls),1)
            await self.post('/ask 原题')
            self.assertEqual(len(self.calls),2)
            self.assertIn('T2', self.last())
            self.assertEqual(self.db.record_group_usage(str(GROUP), UsageTotals()).calls,2)

    async def test_status_bypasses_queue_and_resume_is_serial(self):
        enter, release = asyncio.Event(), asyncio.Event()
        async def delayed(*a):
            self.calls.append(a)
            enter.set()
            await release.wait()
            return "结果"
        async with self.service(delayed):
            await self.post('/ask 原题', wait=False)
            await asyncio.wait_for(enter.wait(), timeout=3)
            try:
                await self.post('/status -task T1', wait=False)
                self.assertIn("处理中", self.last())
                await self.post('/resume -task T1',wait=False)
                self.assertEqual(self.queue.qsize(),0)
            finally:
                release.set()
            await self.queue.join()
            self.assertEqual(len(self.calls),1)

    async def test_verified_long_ranking_survives_failed_summary_and_renderer(self):
        from tests.test_battle_delivery import measured
        from stronghold.battle_delivery import Ranking
        from stronghold.report_data import record_calculation
        async def failed(*args):
            r=measured()
            self.assertFalse(Ranking(30,1,True).gap(r))
            record_calculation("run_battle_experiment",r)
            return record_answer_failure("模型最后一轮超时，排名已算完。")
        with patch("stronghold.qq._render_reply",side_effect=ValueError("test")):
            async with self.service(failed,render_images=True):
                await self.post('/ask 每个状态装备前30名')
                t=self.store.get(1)
                self.assertEqual(t.stage,'partial')
                body="".join(self.store.report(t)['manifest']['text'])
                self.assertEqual(body.count(" / 装备"),240)
                self.assertIn("续算",body)
                self.assertIn("状态7",body)

    async def test_text_send_stops_on_rejection_and_resumes_missing_pages(self):
        async def long_text(*a):
            self.calls.append(a)
            return "甲"*3000 + "乙"*3000 + "末尾"
        self.fail_send.add(3)
        async with self.service(long_text):
            await self.post('/ask 原题')
            self.assertEqual(self.store.get(1).stage,'rejected')
            self.assertIn('发送失败',self.last())
        async with self.service(long_text):
            await self.post('/resume -task T1')
            self.assertIn('末尾',self.last())
            self.assertEqual(sum('甲' in str(m) for m in self.sent),1)
            self.assertEqual(len(self.calls),1)

    async def test_saved_pages_resend_no_render_or_model(self):
        with patch("stronghold.qq._render_reply", return_value=_ReplyImages([b"one", b"two"])) as render:
            async with self.service(render_images=True):
                await self.post('/ask 原题')
                self.assertEqual([s['type'] for s in self.sent[-1]], ['image','image'])
                await self.post('/resend -task T1')
                self.assertEqual(self.sent[-1], self.sent[-2])
                self.assertEqual(len(self.calls),1)
                self.assertEqual(render.call_count,1)

    def pdf_bridge(self, outcomes):
        self.uploads = []
        self.history = []
        original = self.bridge

        def bridge(req):
            payload = json.loads(req.content)
            if req.url.path == "/upload_group_file":
                self.assertEqual(payload["group_id"], GROUP)
                self.assertTrue(payload["file"].startswith("base64://"))
                self.uploads.append((payload["name"], base64.b64decode(payload["file"][9:], validate=True)))
                if (outcome := outcomes.pop(0)) is None:
                    raise httpx.ReadTimeout("no response")
                return httpx.Response(200, json={"retcode":outcome, "data":{"file_id":"file-1"}})
            if req.url.path == "/get_group_msg_history":
                self.assertEqual(payload["group_id"], GROUP)
                return httpx.Response(200, json={"retcode":0, "data":{"messages":self.history}})
            return original(req)
        self.bridge = bridge

    @patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": ""})
    async def test_long_report_is_one_archived_pdf_reused_after_restart_and_rejection(self):
        self.pdf_bridge([1, 0, 0])
        data = b"%PDF-approved"
        with (patch("stronghold.qq.report_html_pages", return_value=["one", "two", "three"]),
              patch("stronghold.qq.render_report_pages") as screenshots,
              patch("stronghold.qq.render_report_pdf", return_value=data) as render):
            async with self.service(render_images=True):
                await self.post("/ask 不要写到文件名")
                self.assertEqual(self.store.get(1).stage, "rejected")
                self.assertIn("群文件上传权限", self.last())
                self.assertIn("pdf", self.store.report(self.store.get(1))["manifest"])
            async with self.service(render_images=True):
                await self.post("/resume -task T1")
                self.assertEqual(self.store.get(1).stage, "accepted")
                await self.post("/resend -task T1")
            self.assertEqual(len(self.calls), 1)
            screenshots.assert_not_called()
            render.assert_called_once()
            self.assertEqual([item[1] for item in self.uploads], [data]*3)
            self.assertEqual(self.uploads[0][0], self.uploads[1][0])
            self.assertNotEqual(self.uploads[0][0], self.uploads[2][0])
            self.assertNotIn("不要写到文件名", self.uploads[0][0])
            self.assertEqual(len(self.sent), 2)  # opening and rejection only

    @patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": ""})
    async def test_lost_pdf_response_only_rechecks_the_same_group_bot_file_on_resume(self):
        self.pdf_bridge([None])
        with patch("stronghold.qq._render_reply", return_value=_ReplyImages([], b"%PDF-in-flight")):
            async with self.service(render_images=True):
                await self.post("/ask 长报告")
                self.assertEqual(self.store.get(1).stage, "uncertain")
                name = self.uploads[0][0]
            def file_message(mid=52, group=GROUP, sender=BOT, filename=name, stamp=None):
                return {"group_id":group, "sender":{"user_id":sender}, "message_id":mid,
                        "time":time() if stamp is None else stamp,
                        "message":[{"type":"file", "data":{"file":filename}}]}
            self.history.extend([file_message(group=GROUP+1), file_message(sender=MEMBER),
                                 file_message(filename="other.pdf"), file_message(stamp=1)])
            async with self.service(render_images=True):
                await self.post("/resume -task T1")
                self.assertEqual(self.store.get(1).stage, "uncertain")
                self.history.append(file_message())
                await self.post("/resume -task T1")
                self.assertEqual(self.store.get(1).stage, "complete")
                await self.post("/status -task", quote=52)
                self.assertIn("已交付", self.last())
            self.assertEqual(len(self.uploads), 1)
            self.assertEqual(len(self.calls), 1)

    @patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": ""})
    async def test_rejected_images_reuse_saved_png_as_one_pdf(self):
        self.pdf_bridge([0])
        self.fail_send.add(2)
        png = BytesIO()
        Image.new("RGB", (60, 60), "white").save(png, "PNG")
        pages = [png.getvalue()]*2
        with patch("stronghold.qq._render_reply", return_value=_ReplyImages(pages)) as render:
            async with self.service(render_images=True):
                await self.post("/ask 双页")
            ticket = self.store.get(1)
            self.assertEqual(ticket.stage, "accepted")
            self.assertEqual(self.store.delivery(ticket, "images")["state"], "rejected")
            self.assertEqual(self.store.delivery(ticket, "pdf")["state"], "accepted")
            self.assertEqual(len(self.uploads), 1)
            self.assertTrue(self.uploads[0][1].startswith(b"%PDF-"))
            self.assertEqual(len(self.sent), 2)
            render.assert_called_once()

    async def test_resume_after_failure_uses_original_author(self):
        async def flaky(*a):
            self.calls.append(a)
            if len(self.calls)==1:
                return record_answer_failure("第二轮连接失败")
            return '已补齐'
        async with self.service(flaky,bot_admin_users=[str(MEMBER+1)]):
            await self.post('/ask 新问题')
            self.assertIn('/resume -task T1',self.last())
            self.assertEqual(self.store.get(1).stage,'partial')
            await self.post('/resume -task T1',user=MEMBER+1)
            self.assertIn("已补齐",self.last())
            self.assertEqual(self.calls[0],self.calls[1])
            self.assertEqual(self.store.get(1).attempt,2)

    async def test_resume_reuses_calculations_and_context_in_same_question(self):
        calls = []
        class Model:
            requires_tool_reasoning_replay = False
            supports_web_search = False
            async def request(self, instructions, history, tools, **kwargs):
                calls.append(list(history))
                if len(calls)==1:
                    return ModelTurn('', [ToolCall('compare_skill_timing','{"ammo_duration_s":40,"rounds":2}','a')],[])
                if len(calls)==2:
                    raise TimeoutError
                return ModelTurn("已核对两个方案的覆盖时间。", [], [])
            def tool_result(self,call_id,output):
                return dict(call_id=call_id,output=output)
        bot = Assistant(Model(), SampleStore(), group_memory=self.db)
        async with self.service(bot.answer,memory=bot):
            await self.post("/ask 卫戍协议里红蒂怎么对轴，弹药 40 秒")
            self.assertIn('续',self.last())
            self.assertEqual(self.store.get(1).stage,'partial')
            self.db.start_context(str(GROUP),str(MEMBER))
            await self.post("/resume -task T1")
            self.assertIn('已核对', self.last())
            self.assertEqual(len(calls),3)
            self.assertIn("同一任务恢复", str(calls[-1]))
            self.assertIn('compare_skill_timing',str(calls[-1]))
            self.assertEqual(self.db.context_number(str(GROUP)),2)
            self.assertEqual(self.store.get(1).context_number,1)
