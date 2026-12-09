import asyncio
import base64
import hmac
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import AsyncOpenAI
from PIL import Image

from stronghold.assistant import Assistant
from stronghold.calculator import run_calculator
from stronghold.group_memory import GroupMemory
from stronghold.progress import notify_progress
from stronghold.providers import ModelTurn, OpenAIProvider
from stronghold.qq import EVENT_PATH, create_app
from stronghold.report_data import record_calculation
from stronghold.report_layout import record_components

BOT = 12345678
GROUP = 87654321
MEMBER = 11223344
SECRET = "webhook-test-secret"
TOKEN = "bridge-test-token"
MENTION = {"type": "at", "data": {"qq": str(BOT)}}
TEXT = {"type": "text", "data": {"text": " /ask 红蒂带二还是三？ "}}
NOTICE = "收到了，正在处理。"


def group_event(**changes):
    return {
        "post_type": "message",
        "message_type": "group",
        "message_id": -123,
        "self_id": BOT,
        "user_id": MEMBER,
        "group_id": GROUP,
        "message": [MENTION, TEXT],
        **changes,
    }


def command_event(text, **changes):
    return group_event(message=[MENTION, {"type": "text", "data": {"text": text}}], **changes)


async def post_event(client, event, **header_changes):
    body = json.dumps(event, ensure_ascii=False).encode()
    signature = hmac.digest(SECRET.encode(), body, "sha1").hex()
    return await client.post(
        EVENT_PATH,
        content=body,
        headers={"X-Self-ID": str(BOT), "X-Signature": f"sha1={signature}", **header_changes},
    )


class OneBotTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.sends = []
        self.sent = asyncio.Event()

    async def answer(self, question, group, user):
        self.calls.append((question, group, user))
        return "对比结果 [CQ:at,qq=all]"

    @asynccontextmanager
    async def service(self, answer=None, *, first_send_status=200, **config):
        async def record_send(request):
            self.sends.append((request.url.path, request.headers["authorization"], json.loads(request.content)))
            self.sent.set()
            status = first_send_status if len(self.sends) == 1 else 200
            return httpx.Response(status, json={"status": "ok", "retcode": 0, "data": {"message_id": 45}})

        app = create_app(
            answer or self.answer,
            bot_qq=str(BOT),
            onebot_api_token=TOKEN,
            onebot_post_secret=SECRET,
            allowed_groups=config.pop("allowed_groups", [str(GROUP)]),
            transport=httpx.MockTransport(record_send),
            **config,
        )
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                yield client

    async def test_signed_group_mention_sends_one_literal_text_reply(self):
        async with self.service() as client:
            event = group_event()
            first, second = await asyncio.gather(post_event(client, event), post_event(client, event))
            self.assertEqual((first.status_code, second.status_code), (204, 204))
            self.assertEqual(first.content, b"")
        self.assertEqual(self.calls, [("红蒂带二还是三？", str(GROUP), str(MEMBER))])
        [(path, auth, body)] = self.sends
        self.assertEqual((path, auth, body["group_id"]), ("/send_group_msg", f"Bearer {TOKEN}", GROUP))
        [segment] = body["message"]
        self.assertEqual(segment["type"], "text")
        content, footer = segment["data"]["text"].split("\n\n本次处理｜", 1)
        self.assertEqual(content, "对比结果 [CQ:at,qq=all]")
        self.assertIn("0 次", footer)

    async def test_processing_notice_precedes_answer_for_new_mentions_even_while_queued(self):
        started = asyncio.Event()
        released = asyncio.Event()
        sends_at_answer_start = []

        async def wait_then_answer(question, group, user):
            sends_at_answer_start.append(len(self.sends))
            started.set()
            await released.wait()
            return await self.answer(question, group, user)

        async with self.service(wait_then_answer, processing_notice=NOTICE) as client:
            try:
                event = group_event()
                self.assertEqual((await post_event(client, event)).status_code, 204)
                await asyncio.wait_for(started.wait(), timeout=1)
                self.assertEqual((await post_event(client, event)).status_code, 204)
                self.sent.clear()
                self.assertEqual((await post_event(client, command_event("/ask 第二条", message_id=-124))).status_code, 204)
                await asyncio.wait_for(self.sent.wait(), timeout=1)
                self.assertEqual(sends_at_answer_start, [1])
                first, queued = [body["message"] for _, _, body in self.sends]
                self.assertEqual(first[-1]["data"]["text"], NOTICE)
                self.assertEqual(queued[0], {"type": "reply", "data": {"id": "-124"}})
                self.assertIn("前面还有 1 条", queued[-1]["data"]["text"])
            finally:
                released.set()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(sends_at_answer_start, [1, 4])
        self.assertEqual([question for question, _, _ in self.calls], ["红蒂带二还是三？", "第二条"])
        self.assertEqual(len(self.sends), 5)
        for path, auth, body in self.sends:
            self.assertEqual((path, auth, body["group_id"]), ("/send_group_msg", f"Bearer {TOKEN}", GROUP))

    async def test_processing_notice_failure_does_not_skip_answer(self):
        async with self.service(processing_notice=NOTICE, first_send_status=503) as client:
            self.assertEqual((await post_event(client, group_event())).status_code, 204)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([body["message"][-1]["data"]["text"].split("\n\n", 1)[0] for _, _, body in self.sends], [
            NOTICE, "对比结果 [CQ:at,qq=all]",
        ])

    async def test_formatting_in_answers_is_sent_as_readable_text(self):
        async def formatted_answer(*_):
            return "## 首开\n精锐早 **14 秒**。" + r"\(31-17=\mathbf{14}\)" + "\n[`技能表`](https://prts.wiki/skill)"

        async with self.service(formatted_answer, show_citations=True) as client:
            self.assertEqual((await post_event(client, group_event())).status_code, 204)
        self.assertEqual(self.sends[0][2]["message"][0]["data"]["text"].split("\n\n", 1)[0],
                         "首开\n精锐早 14 秒。31-17=14\n技能表 https://prts.wiki/skill")

    async def test_text_answers_hide_citations_by_default(self):
        async def cited_answer(*_):
            return "精锐早 14 秒。详见[技能表](https://prts.wiki/w/%E6%8A%80)。\n\n来源\nhttps://prts.wiki/skill"

        async with self.service(cited_answer) as client:
            await post_event(client, group_event())
        payload = self.sends[0][2]["message"][0]["data"]["text"]
        self.assertIn("精锐早 14 秒", payload)
        self.assertNotIn("prts.wiki", payload)
        self.assertNotIn("来源", payload)

    async def test_queued_citation_setting_changes_the_next_rendered_answer(self):
        url = "https://prts.wiki/w/%E5%85%8B%E8%8E%B1%E9%97%A8%E8%8E%8E"

        class Config:
            enabled = False

            def status(self):
                return {"citations": "on" if self.enabled else "off"}

            async def set(self, option, value):
                self.enabled = option == "citations" and value == "on"
                return self.status()

        config = Config()
        components = [
            {"id": "sources", "kind": "sources", "title": "数值资料",
             "items": [{"label": "克莱门莎", "url": url}]},
        ]

        async def cited_answer(*_):
            record_components("scenario", {})
            return f"累计 45 万。[技能表]({url})"

        with (
            patch("stronghold.report_layout.build_components", return_value=components),
            patch("stronghold.qq.render_report_pages", return_value=[b"image"]) as render,
        ):
            async with self.service(cited_answer, render_images=True,
                                    show_citations=lambda: config.enabled, configuration=config) as client:
                await post_event(client, command_event("/ask 先算一组"))
                await post_event(client, command_event("/config citations on", sender={"role": "owner"}, message_id=-124))
                await post_event(client, command_event("/ask 再算一组", message_id=-125))

        [hidden, settings, visible] = ["".join(call.args[0]) for call in render.call_args_list]
        self.assertNotIn('class="sources"', hidden)
        self.assertNotIn("prts.wiki", hidden)
        self.assertIn("45 万", hidden)
        self.assertIn("citations", settings)
        self.assertIn('class="sources"', visible)
        self.assertIn(url, visible)

    async def test_visual_reply_sends_one_png_to_the_allowed_group(self):
        async def calculated_answer(*_):
            name = "simulate_clementia_s3"
            result = run_calculator(name, {
                "base_attack": 954, "swallowed_attack": 4700, "defense": 800, "aegir_layers": 300,
                "start_time_s": 17, "battle_checkpoints_s": [0, 60], "trials": 12,
            })
            record_calculation(name, result)
            damage = result["first_s3_timeline"][1]["mean_cumulative_damage"] / 10_000
            return f"## 首轮伤害\n精锐克在 60 秒时累计 {damage:.2f} 万伤害。"

        async with self.service(calculated_answer, render_images=True) as client:
            self.assertEqual((await post_event(client, group_event())).status_code, 204)

        [(_, _, body)] = self.sends
        self.assertEqual(body["group_id"], GROUP)
        [segment] = body["message"]
        self.assertEqual(segment["type"], "image")
        self.assertTrue(segment["data"]["file"].startswith("base64://"))
        png = base64.b64decode(segment["data"]["file"][9:], validate=True)
        with Image.open(BytesIO(png)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertGreater(image.height, 350)
            image.verify()

    async def test_rejected_image_falls_back_to_text_with_its_footer(self):
        async with self.service(render_images=True, first_send_status=415) as client:
            self.assertEqual((await post_event(client, group_event())).status_code, 204)

        first, second = [body["message"][0] for _, _, body in self.sends]
        self.assertEqual(first["type"], "image")
        self.assertEqual(second["type"], "text")
        self.assertTrue(second["data"]["text"].endswith("费用 US$0"))

    async def test_report_pages_are_delivered_in_one_ordered_group_message(self):
        with patch("stronghold.qq.render_report_pages", return_value=[b"page-one", b"page-two"]):
            async with self.service(render_images=True) as client:
                self.assertEqual((await post_event(client, group_event())).status_code, 204)

        [(_, _, body)] = self.sends
        self.assertEqual(body["group_id"], GROUP)
        self.assertEqual([segment["type"] for segment in body["message"]], ["image", "image"])
        self.assertEqual([base64.b64decode(segment["data"]["file"][9:]) for segment in body["message"]],
                         [b"page-one", b"page-two"])

    async def test_timeout_reply_still_shows_processing_details(self):
        calls = 0

        async def model(request):
            nonlocal calls
            calls += 1
            if calls == 2:
                await asyncio.Event().wait()
            return httpx.Response(200, json={
                "id": "resp_test", "object": "response", "status": "completed",
                "model": "gpt-6.2-sol", "service_tier": "default", "output": [],
                "reasoning": {"effort": "max"},
                "usage": {
                    "input_tokens": 2000, "input_tokens_details": {"cached_tokens": 400, "cache_write_tokens": 600},
                    "output_tokens": 500, "output_tokens_details": {"reasoning_tokens": 300}, "total_tokens": 2500,
                },
            })

        async with AsyncOpenAI(api_key="sample", base_url="https://api.example.test/v1",
                               http_client=httpx.AsyncClient(transport=httpx.MockTransport(model))) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")

            async def slow_answer(*_):
                await provider.request("提示", [], [])
                await provider.request("提示", [], [])

            async with self.service(slow_answer, answer_timeout=1) as webhook:
                self.assertEqual((await post_event(webhook, group_event())).status_code, 204)
        text = self.sends[0][2]["message"][0]["data"]["text"]
        self.assertTrue(text.startswith("这次计算超时了，请再问一次。\n\n本次处理｜"))
        self.assertIn("模型 API 2 次", text)
        self.assertIn("输出 500（含推理 300）", text)
        self.assertIn("US$0.0085（仅计 1/2 次）", text)

    async def test_other_events_and_fake_mentions_are_ignored(self):
        fake_mention = {"type": "text", "data": {"text": f"[CQ:at,qq={BOT}] 应该怎么算"}}
        other_account = {"type": "at", "data": {"qq": "99900000"}}
        cases = [
            group_event(message=[fake_mention], raw_message=f"[CQ:at,qq={BOT}]"),
            group_event(message=[other_account, TEXT]),
            group_event(message=[MENTION]),
            command_event("随便 @ 一下，红蒂带二还是三"),
            command_event("帮我 /ask 测试"),
            command_event("/asking 测试"),
            group_event(message=[TEXT]),
            group_event(message_type="private"),
            group_event(post_type="message_sent"),
            group_event(group_id=123456),
            group_event(user_id=BOT),
            group_event(self_id=123456),
        ]
        async with self.service(processing_notice=NOTICE) as client:
            for event in cases:
                self.assertEqual((await post_event(client, event)).status_code, 204)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.sends, [])

    async def test_no_configured_group_keeps_the_service_healthy_and_silent(self):
        async with self.service(allowed_groups=[], processing_notice=NOTICE) as client:
            self.assertEqual((await client.get("/healthz")).status_code, 204)
            response = await post_event(client, group_event())
            self.assertEqual(response.status_code, 204)
            self.assertEqual(response.content, b"")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.sends, [])

    def test_configuration_rejects_multiple_or_invalid_group_ids(self):
        for groups in ([str(GROUP), "123456"], ["测试群"]):
            with self.subTest(groups=groups), self.assertRaisesRegex(ValueError, "QQ_GROUP_IDS"):
                create_app(
                    self.answer, bot_qq=str(BOT), onebot_api_token=TOKEN,
                    onebot_post_secret=SECRET, allowed_groups=groups,
                )

    async def test_webhook_verifies_account_and_message_signature(self):
        async with self.service(processing_notice=NOTICE) as client:
            for header in ({"X-Signature": "sha1=invalid"}, {"X-Self-ID": "999888"}):
                result = await post_event(client, group_event(), **header)
                self.assertEqual(result.status_code, 403)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.sends, [])

    async def test_event_ack_does_not_wait_for_answer_and_queue_limits_in_flight(self):
        released = asyncio.Event()

        async def wait_then_answer(question, group, user):
            await released.wait()
            return await self.answer(question, group, user)

        async with self.service(wait_then_answer, max_pending=1) as client:
            try:
                first = await asyncio.wait_for(post_event(client, group_event()), timeout=1)
                duplicate = await post_event(client, group_event(message_id="-123"))
                rejected = await post_event(client, group_event(group_id=123456, message_id=321))
                self.assertEqual(rejected.status_code, 204)
                self.assertEqual(rejected.content, b"")
                full = await post_event(client, group_event(message_id=321))
                full_duplicate = await post_event(client, group_event(message_id=321))
                self.assertEqual((first.status_code, duplicate.status_code, full_duplicate.status_code), (204, 204, 204))
                self.assertEqual(full.status_code, 200)
                overload = full.json()
                self.assertEqual({k: v for k, v in overload.items() if k != "reply"},
                                 {"auto_escape": True, "at_sender": False})
                self.assertTrue(overload["reply"].startswith("当前待算的问题较多，请稍后再问。\n\n本次处理｜"))
                self.assertEqual(self.sends, [])
            finally:
                released.set()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.sends), 1)

    async def test_calculation_stage_is_reported_once_and_is_tied_to_the_request(self):
        async def show_progress(question, group, user):
            await notify_progress("calculating")
            await notify_progress("calculating")
            return await self.answer(question, group, user)

        async with self.service(show_progress, processing_notice=NOTICE) as client:
            await post_event(client, group_event())
        [start, computing, final] = [body["message"] for _, _, body in self.sends]
        self.assertEqual(start[0], computing[0])
        self.assertIn("正在运行数值计算", computing[-1]["data"]["text"])
        self.assertIn("对比结果", final[-1]["data"]["text"])

    async def test_help_renders_branded_html_and_never_calls_the_model(self):
        with patch("stronghold.qq.render_report_pages", return_value=[b"help-page"]) as render:
            async with self.service(render_images=True) as client:
                await post_event(client, command_event("/help"))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.sends[0][2]["message"][0]["type"], "image")
        html = render.call_args.args[0][0]
        for text in ("卫戍协议数值计算bot", "made by 光绫", "/ask", "/memory", "/new", "/config", "/status", "/help"):
            self.assertIn(text, html)

    async def test_status_displays_current_routing_without_calling_the_model(self):
        async with self.service(processing_notice=lambda: "正在处理｜本地分流（Jev 暂不可用）") as client:
            await post_event(client, command_event("/status"))
        self.assertEqual(self.calls, [])
        [(_, _, reply)] = self.sends
        text = reply["message"][0]["data"]["text"]
        self.assertIn("后面还有 0 条请求", text)
        self.assertIn("Jev 暂不可用", text)

    async def test_runtime_config_authorizes_owner_and_selected_users_and_applies_in_queue_order(self):
        calls = []
        delegated = 44332211

        class Config:
            def __init__(self):
                self.settings = {"workers": "2", "mode": "local"}

            def status(self):
                return dict(self.settings)

            async def set(self, option, value):
                calls.append((option, value))
                self.settings[option] = value
                return self.status()

        config = Config()

        async def answer(question, group, user):
            return f"这条用 {config.settings['workers']} 个进程。"

        async with self.service(answer, configuration=config, config_users=[str(delegated)]) as client:
            await post_event(client, command_event("/config"))
            await post_event(client, command_event("/config workers 16", sender={"role": "admin"}, message_id=-124))
            await post_event(client, command_event("/config workers 20", group_id=11111,
                                                  sender={"role": "owner"}, message_id=-125))
            await post_event(client, command_event("/config workers 32", sender={"role": "owner"}, message_id=-126))
            await post_event(client, command_event("/ask 跑一下", message_id=-127))
            await post_event(client, command_event("/config workers 1", user_id=delegated, message_id=-128))
            await post_event(client, command_event("/ask 再跑一轮", message_id=-129))

        self.assertEqual(calls, [("workers", "32"), ("workers", "1")])
        output = [part["data"]["text"] for _, _, body in self.sends for part in body["message"] if part["type"] == "text"]
        self.assertTrue(any("当前配置" in text and "workers  2" in text for text in output))
        self.assertTrue(any("授权的账号可以更改配置" in text for text in output))
        self.assertTrue(any("这条用 32 个进程" in text for text in output))
        self.assertTrue(any("这条用 1 个进程" in text for text in output))

    async def test_shared_context_controls_require_admin_and_keep_signed_group_scope(self):
        calls = []

        class Memory:
            async def start_group_context(self, group, user):
                calls.append(("new", group, user))
                return 2

            async def forget_memory(self, group, user, note, *, admin):
                calls.append(("forget", group, user, note, admin))
                return "deleted" if admin else "forbidden"

        async with self.service(memory=Memory()) as client:
            await post_event(client, command_event("/new", sender={"role": "member"}))
            await post_event(client, command_event("/new", group_id=11111, message_id=-124, sender={"role": "owner"}))
            await post_event(client, command_event("/new", message_id=-125, sender={"role": "admin"}))
            await post_event(client, command_event("/memory forget 42", message_id=-126, sender={"role": "member"}))
            await post_event(client, command_event("/memory forget 42", message_id=-127, sender={"role": "owner"}))

        self.assertEqual(calls, [
            ("new", str(GROUP), str(MEMBER)),
            ("forget", str(GROUP), str(MEMBER), 42, False),
            ("forget", str(GROUP), str(MEMBER), 42, True),
        ])
        texts = [body["message"][-1]["data"]["text"] for _, _, body in self.sends]
        for expected in ("请由群主或管理员", "已开启第 2 段", "由其他成员提交", "已删除记忆 #42"):
            self.assertTrue(any(expected in text for text in texts))

    async def test_memory_and_ask_commands_share_persisted_group_context_after_restart(self):
        class LocalStore:
            def status(self):
                return {"available": True, "patch": "1.0.1"}

            def search(self, query, limit):
                return []

        class Model:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self, *outputs):
                self.outputs = iter(outputs)
                self.inputs = []

            async def request(self, instructions, history, tools, *, compact=False):
                self.inputs.append(history[-1]["content"])
                return ModelTurn(next(self.outputs), [], [])

        memory_text = "精准狙击镜来源 https://prts.wiki/w/卫戍协议"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "group.sqlite3"
            first_model = Model('{"title":"狙击镜记录","body":"按照中心距判定。"}', "先按靶场记录的站位。")
            first = Assistant(first_model, LocalStore(), public_search=False, group_memory=GroupMemory(path))
            async with self.service(first.answer, memory=first) as client:
                await post_event(client, command_event(f"/memory {memory_text}"))
                await post_event(client, command_event("/ask 卫戍协议精准狙击镜条件是什么？", message_id=-124))

            second_model = Model("接着之前的站位讨论。", "这是第二段独立的测试。", "又接上了第一段。", "继续第二段。")
            second = Assistant(second_model, LocalStore(), public_search=False, group_memory=GroupMemory(path))
            async with self.service(second.answer, memory=second) as client:
                await post_event(client, command_event("/memory list #1", user_id=99887766, message_id=-125))
                await post_event(client, command_event("/ask 那精准狙击镜先前的说法是什么意思？", user_id=99887766, message_id=-126))
                await post_event(client, command_event("/new", sender={"role": "admin"}, message_id=-127))
                await post_event(client, command_event("/ask 卫戍协议里的攻速是什么意思？", message_id=-128))
                await post_event(client, command_event("/resume #1", sender={"role": "member"}, message_id=-129))
                await post_event(client, command_event("/sessions", user_id=99887766, message_id=-130))
                await post_event(client, command_event("/resume #1", sender={"role": "admin"}, message_id=-131))
                await post_event(client, command_event("/ask 那精准狙击镜是什么意思？", message_id=-132))
                await post_event(client, command_event("/resume 2", sender={"role": "admin"}, message_id=-133))
                await post_event(client, command_event("/ask 那攻速是什么意思？", message_id=-134))

        history, fresh, restored, second_restored = second_model.inputs
        self.assertIn("先按靶场记录的站位", history)
        self.assertIn("狙击镜记录", history)
        self.assertIn("待核验", history)
        self.assertNotIn(str(MEMBER), history)
        self.assertNotIn("先按靶场记录的站位", fresh)
        self.assertIn("先按靶场记录的站位", restored)
        self.assertNotIn("第二段独立的测试", restored)
        self.assertIn("第二段独立的测试", second_restored)
        messages = [part["data"]["text"] for _, _, body in self.sends for part in body["message"] if part["type"] == "text"]
        self.assertTrue(any("已保存群知识 #1" in message for message in messages))
        self.assertTrue(any("#1 狙击镜记录" in message and memory_text in message for message in messages))
        self.assertTrue(any("接着之前的站位讨论" in message for message in messages))
        self.assertTrue(any("请由群主或管理员切换" in message for message in messages))
        self.assertTrue(any("当前讨论 #2" in message and "卫戍协议精准狙击镜条件是什么" in message for message in messages))
        self.assertTrue(any("本群已切到第 1 段" in message for message in messages))
