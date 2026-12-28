import asyncio
import base64
import hmac
import json
import socket
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import uvicorn
from openai import AsyncOpenAI
from PIL import Image

from stronghold.__main__ import webhook_config
from stronghold.answer_receipt import record_answer_exchange, record_answer_failure
from stronghold.assistant import Assistant
from stronghold.calculator import run_calculator
from stronghold.group_commands import command_scheme
from stronghold.group_memory import GroupMemory
from stronghold.progress import notify_progress
from stronghold.providers import ModelTurn, OpenAIProvider
from stronghold.qq import EVENT_PATH, _compact_text, _plain_reply, _ReplyImages, _render_documents, _render_reply, create_app
from stronghold.report_browser import ReportPageTooTall
from stronghold.report_data import record_calculation
from stronghold.report_layout import Report, record_components
from stronghold.routing import Topic, TopicRouter
from stronghold.store import KnowledgeStore
from stronghold.usage import UsageTotals, mark_jev_call, record_jev_usage, track_api_call

BOT = 12345678
GROUP = 87654321
MEMBER = 11223344
SECRET = "webhook-test-secret"
TOKEN = "bridge-test-token"
MENTION = {"type": "at", "data": {"qq": str(BOT)}}
TEXT = {"type": "text", "data": {"text": " /ask 红蒂带二还是三？ "}}
NOTICE = "收到了，正在处理。"
QUEUE_NOTICE_PREFIX = "动力层的基站故障了，"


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
        environment = patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": ""})
        environment.start()
        self.addCleanup(environment.stop)
        self.calls = []
        self.sends = []
        self.uploads = []
        self.sent = asyncio.Event()

    async def answer(self, question, group, user):
        self.calls.append((question, group, user))
        return "对比结果 [CQ:at,qq=all]"

    @asynccontextmanager
    async def service(self, answer=None, *, first_send_status=200, timeout_on_send=None,
                      readback_images=None, recall_status=200, **config):
        async def record_send(request):
            self.sends.append((request.url.path, request.headers["authorization"], json.loads(request.content)))
            if request.url.path == "/upload_group_file":
                file = self.sends[-1][2]["file"]
                self.uploads.append(base64.b64decode(file[9:]) if file.startswith("base64://") else Path(file).read_bytes())
            self.sent.set()
            if len(self.sends) == timeout_on_send:
                raise httpx.ReadTimeout("OneBot did not acknowledge the image batch")
            status = first_send_status if len(self.sends) == 1 else 200
            message_id = -44 - len(self.sends)
            data = {"message_id": message_id}
            if request.url.path == "/get_msg" and readback_images is not None:
                data.update(message_id=self.sends[-1][2]["message_id"], group_id=GROUP, sender={"user_id": BOT},
                            message=[{"type": "image"} for _ in range(readback_images)])
            elif request.url.path == "/delete_msg":
                status = recall_status
            return httpx.Response(status, json={"status": "ok", "retcode": 0, "data": data})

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
            self.queue = app.state.queue
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                yield client

    async def test_webhook_closes_idle_chat_connection_before_next_ask(self):
        # ASGITransport skips the HTTP server's connection headers.
        app = create_app(
            self.answer, bot_qq=str(BOT), onebot_api_token=TOKEN, onebot_post_secret=SECRET,
            allowed_groups=[str(GROUP)], transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"retcode": 0, "data": {"message_id": 42}})),
        )
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            config = webhook_config(app, port)
            config.timeout_keep_alive = 0.05
            server = uvicorn.Server(config)
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if serving.done():
                            await serving
                            self.fail("Webhook server stopped during startup")
                        await asyncio.sleep(0.01)
                    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                        chat = await post_event(client, group_event(message=[], message_id=-1))
                        self.assertEqual(chat.status_code, 204)
                        self.assertEqual(chat.headers.get("connection"), "close")
                        await asyncio.sleep(0.1)
                        for _ in range(2):
                            result = await post_event(client, command_event("/ask 测试", message_id=-2))
                            self.assertEqual(result.status_code, 204)
                            self.assertEqual(result.headers.get("connection"), "close")
                        await app.state.queue.join()
                        self.assertEqual([q for q, _, _ in self.calls], ["测试"])
            finally:
                server.should_exit = True
                await serving

    async def test_bot_service_switches_use_signed_admin_id_and_drop_old_queue_entries(self):
        bot_admin = 33445566
        started = asyncio.Event()
        finish = asyncio.Event()

        async def answer(question, group, user):
            if question == "正在跑":
                started.set()
                await finish.wait()
            return await self.answer(question, group, user)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "group.sqlite3"
            memory = GroupMemory(path)
            async with self.service(answer, service_store=memory, bot_admin_users=[str(bot_admin)]) as client:
                async def post(text, number, **changes):
                    response = await post_event(client, command_event(text, message_id=number, **changes))
                    self.assertEqual(response.status_code, 204)

                try:
                    await post("/ask 正在跑", 1)
                    await asyncio.wait_for(started.wait(), 1)
                    await post("/ask 已排队", 2)
                    await post("/bot -all off", 3, sender={"role": "owner"})
                    await post("/bot -all off", 4, user_id=bot_admin, group_id=GROUP + 1)
                    self.assertTrue(memory.bot_service_state(str(GROUP)).accepting)

                    await post("/bot -group off", 5, user_id=bot_admin)
                    await post("/ask 群暂停时", 6)
                    await post("/bot -all off", 7, user_id=bot_admin)
                    terminal = GroupMemory(path)
                    self.assertFalse(terminal.bot_service_state(str(GROUP)).bot_enabled)
                    terminal.set_bot_service(None, True)
                    self.assertFalse(memory.bot_service_state(str(GROUP)).accepting)
                    await post("/help", 8)
                    await post("/bot -group on", 9, user_id=bot_admin)
                    await post("/bot -status", 10, user_id=bot_admin)
                    self.assertTrue(terminal.bot_service_state(str(GROUP)).accepting)
                    await post("/ask 恢复后", 11)
                finally:
                    finish.set()

        self.assertEqual([call[0] for call in self.calls], ["正在跑", "恢复后"])
        self.assertEqual(sum("当前 · 暂停接收指令" in str(send[2]) for send in self.sends), 2)
        self.assertEqual(sum("当前 · 接收指令" in str(send[2]) for send in self.sends), 2)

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
        content, footer = segment["data"]["text"].split("\n处理记录 · ", 1)
        self.assertEqual(content, "对比结果 [CQ:at,qq=all]")
        self.assertIn("0 次", footer)

    async def test_group_alias_management_checks_permissions_and_stays_in_this_group(self):
        store = KnowledgeStore()
        if "霍尔海雅" not in store.operator_names():
            self.skipTest("需要本地干员资料")

        class NoModel:
            supports_web_search = False

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "group.sqlite3"
            assistant = Assistant(NoModel(), store, group_memory=GroupMemory(path), public_search=False)
            async with self.service(memory=assistant, render_images=True) as client:
                await post_event(client, command_event("/alias -set -group 群雅 艾雅法拉", message_id=71))
                await post_event(client, command_event("/alias -set -group 群雅 霍尔海雅", message_id=72, sender={"role": "admin"}))
                await post_event(client, command_event("/alias 群雅", message_id=73))
            reopened = GroupMemory(path)
            self.assertEqual(reopened.operator_aliases(str(GROUP)), {"群雅": "霍尔海雅"})
            self.assertEqual(reopened.operator_aliases("other"), {})
            async with self.service(memory=assistant) as client:
                await post_event(client, command_event("/alias -del -group 群雅", message_id=74, sender={"role": "owner"}))
            self.assertEqual(reopened.operator_aliases(str(GROUP)), {})
        texts = [body["message"][-1]["data"]["text"] for _, _, body in self.sends]
        replies = [text for text in texts if not text.startswith(QUEUE_NOTICE_PREFIX)]
        self.assertIn("可以维护", replies[0])
        self.assertIn("已保存", replies[1])
        self.assertIn("群雅 → 霍尔海雅（本群）", replies[2])
        self.assertIn("已删除", replies[3])
        self.assertTrue(all("处理记录" not in reply for reply in replies))

    async def test_alias_default_is_global_and_group_override_is_explicit(self):
        store = KnowledgeStore()

        class NoModel:
            supports_web_search = False

        admin = {"role": "admin"}
        with (
            patch.object(store, "operator_names", return_value=["霍尔海雅", "帕拉斯"]),
            tempfile.TemporaryDirectory() as directory,
        ):
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            assistant = Assistant(NoModel(), store, group_memory=memory, public_search=False)
            async with self.service(memory=assistant) as client:
                await post_event(client, command_event("/alias -set 小测试 霍尔海雅", message_id=720, sender=admin))
                await post_event(client, command_event("/alias -set -group 小测试 帕拉斯", message_id=721, sender=admin))
                await post_event(client, command_event("/alias -del -group 小测试", message_id=722, sender=admin))
            self.assertEqual(memory.global_operator_aliases(), {"小测试": "霍尔海雅"})
            self.assertEqual(memory.local_operator_aliases(str(GROUP)), {})
            self.assertEqual(assistant._operator_aliases("other").expand("小测试的技能"), "霍尔海雅的技能")
            self.assertEqual(assistant._operator_aliases(str(GROUP)).expand("小测试的技能"), "霍尔海雅的技能")

    def test_alias_migration_preserves_conflicts_and_group_specific_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            memory.save_operator_alias("a", "共享", "帕拉斯")
            memory.save_operator_alias("b", "共享", "帕拉斯")
            memory.save_operator_alias("a", "冲突", "维伊")
            memory.save_operator_alias("b", "冲突", "烈夏")
            migrated = memory.migrate_operator_aliases()
            self.assertEqual(migrated["promoted"], ["共享"])
            self.assertEqual(migrated["conflicts"]["冲突"], ["烈夏", "维伊"])
            self.assertEqual(memory.local_operator_aliases("a"), {"冲突": "维伊"})
            self.assertEqual(memory.operator_aliases("a")["共享"], "帕拉斯")
            self.assertEqual(memory.migrate_operator_aliases()["promoted"], [])
            memory.save_operator_alias("__global__", "共享", "霍尔海雅")
            self.assertNotIn("共享", memory.local_operator_aliases("a"))
            memory.save_operator_alias("a", "共享", "烈夏")
            self.assertEqual(memory.local_operator_aliases("a")["共享"], "烈夏")

    def test_pending_alias_confirmation_retains_requested_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            memory.stage_operator_alias("a", "author", "新称", ("维伊",), scope="global")
            self.assertEqual(memory.confirm_operator_alias("a", "author"), ("新称", "维伊", "global"))
            self.assertEqual(memory.global_operator_aliases(), {"新称": "维伊"})
            self.assertEqual(memory.local_operator_aliases("a"), {})
            memory.stage_operator_alias("a", "author", "新称", ("烈夏",), scope="group")
            self.assertEqual(memory.confirm_operator_alias("a", "author"), ("新称", "烈夏", "group"))
            self.assertEqual(memory.local_operator_aliases("a"), {"新称": "烈夏"})

    async def test_fuzzy_alias_proposal_waits_for_the_same_administrator(self):
        store = KnowledgeStore()
        if not {"帕拉斯", "引星棘刺", "维伊"} <= store.operator_names():
            self.skipTest("需要本地干员资料")

        class NoModel:
            supports_web_search = False

        admin = {"role": "admin"}
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            assistant = Assistant(NoModel(), store, group_memory=memory, public_search=False)
            memory.save_operator_alias(str(GROUP), "牛牛", "霍尔海雅")
            async with self.service(memory=assistant) as client:
                for message_id, target in enumerate(("拉斯", "帕", "帕拉"), 80):
                    await post_event(client, command_event(f"/alias -set -group 牛牛 {target}", message_id=message_id, sender=admin))
                await post_event(client, command_event("/yes", message_id=83, sender=admin, user_id=MEMBER + 1))
            self.assertEqual(memory.operator_aliases(str(GROUP))["牛牛"], "霍尔海雅")

            async with self.service(memory=assistant) as client:
                await post_event(client, command_event("/yes", message_id=84, sender=admin))
                await post_event(client, command_event("/alias -set -group 星棘 yxjc", message_id=85, sender=admin))
                await post_event(client, command_event("/yes 1", message_id=86, sender=admin))
                await post_event(client, command_event("/alias -set -group 测试 引星棘刺", message_id=87, sender=admin))
                await post_event(client, command_event("/alias -set -group ve wy", message_id=88, sender=admin))
                await post_event(client, command_event("/yes", message_id=89, sender=admin))
            self.assertEqual(memory.operator_aliases(str(GROUP)), {"牛牛": "帕拉斯", "星棘": "引星棘刺", "ve": "维伊"})
            self.assertEqual(assistant._operator_aliases(str(GROUP)).expand("yxjc带几技能"), "引星棘刺带几技能")

        replies = [body["message"][-1]["data"]["text"] for _, _, body in self.sends
                   if not body["message"][-1]["data"]["text"].startswith(QUEUE_NOTICE_PREFIX)]
        for reply in replies[:3]:
            self.assertIn("帕拉斯", reply)
            self.assertIn("/yes", reply)
        self.assertIn("没有待确认", replies[3])
        self.assertIn("已保存", replies[4])
        self.assertIn("引星棘刺", replies[5])
        self.assertIn("引星棘刺（干员）", replies[7])
        self.assertIn("出航时刻（策略，头像引星棘刺）", replies[7])
        self.assertIn("/yes 2", replies[7])
        self.assertIn("「wy」匹配到「维伊」", replies[8])
        self.assertIn("已保存", replies[9])

    async def test_ambiguous_covenant_target_supports_numbered_choice_and_cancellation(self):
        store = KnowledgeStore()
        if store.single_covenant_operators("乌萨斯") != ("烈夏", "维伊"):
            self.skipTest("需要当前版本的乌萨斯名册")

        class NoModel:
            supports_web_search = False

        admin = {"role": "admin"}
        alias = "你们真不走运啊"
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            assistant = Assistant(NoModel(), store, group_memory=memory, public_search=False)
            async with self.service(memory=assistant) as client:
                for message_id, command in enumerate((f"/alias -set -group {alias} 乌萨斯", "/yes", "/yes 4", "/no", "/yes 2"), 130):
                    await post_event(client, command_event(command, message_id=message_id, sender=admin))
            self.assertEqual(memory.operator_aliases(str(GROUP)), {})
            async with self.service(memory=assistant) as client:
                for message_id, command in enumerate((f"/alias -set -group {alias} 乌萨斯", "/yes 2"), 135):
                    await post_event(client, command_event(command, message_id=message_id, sender=admin))
            self.assertEqual(memory.operator_aliases(str(GROUP)), {alias: "烈夏"})
        replies = [body["message"][-1]["data"]["text"] for _, _, body in self.sends
                   if not body["message"][-1]["data"]["text"].startswith(QUEUE_NOTICE_PREFIX)]
        for line in ("1. 乌萨斯（盟约）", "2. 烈夏（干员）", "3. 维伊（干员）", "/yes 2", "/no"):
            self.assertIn(line, replies[0])
        self.assertIn("请选择候选编号", replies[1])
        self.assertIn("请选择候选编号", replies[2])
        self.assertIn("已取消", replies[3])
        self.assertIn("没有待确认", replies[4])
        self.assertIn("烈夏", replies[-1])

    async def test_strategy_alias_disambiguates_the_operator_with_the_same_name(self):
        store = KnowledgeStore()
        if store.game_term_names().get("策略·复奏") != "strategy":
            self.skipTest("需要本地策略资料")

        class NoModel:
            supports_web_search = False

        admin = {"role": "admin"}
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            assistant = Assistant(NoModel(), store, group_memory=memory, public_search=False)
            memory.save_operator_alias(str(GROUP), "申请", "复奏")
            async with self.service(memory=assistant) as client:
                await post_event(client, command_event("/alias -set -group 申请 复奏", message_id=150, sender=admin))
            self.assertEqual(memory.operator_aliases(str(GROUP)), {"申请": "复奏"})
            async with self.service(memory=assistant) as client:
                await post_event(client, command_event("/yes 2", message_id=151, sender=admin))
                await post_event(client, command_event("/alias -set -group 升精奖励 复奏策略", message_id=152, sender=admin))
            self.assertEqual(memory.operator_aliases(str(GROUP)), {"申请": "策略·复奏", "升精奖励": "策略·复奏"})
        choices = self.sends[0][2]["message"][-1]["data"]["text"]
        self.assertIn("1. 复奏（干员）", choices)
        self.assertIn("2. 二重奏（策略，头像复奏）", choices)

    async def test_skill_edit_permissions_and_alternate_command_scheme(self):
        store = KnowledgeStore()
        if not store.skill_profiles("浊心斯卡蒂", 3):
            self.skipTest("需要本地技能资料")

        class NoModel:
            supports_web_search = False

        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            assistant = Assistant(NoModel(), store, group_memory=memory, public_search=False)
            async with self.service(memory=assistant, command_scheme=command_scheme("hash_direct"), render_images=True) as client:
                await post_event(client, command_event("#skill -set 红蒂 S2", message_id=91))
                await post_event(client, command_event("#skill -set 红蒂 S3 S2", message_id=92, sender={"role": "admin"}))
                await post_event(client, command_event("#skill 红蒂", message_id=93))
            self.assertEqual(memory.skill_preferences(str(GROUP)), {"浊心斯卡蒂": (3, 2)})
            async with self.service(memory=assistant, command_scheme=command_scheme("hash_direct")) as client:
                await post_event(client, command_event("#skill -del 红蒂", message_id=94, sender={"role": "owner"}))
            self.assertFalse(memory.skill_preferences(str(GROUP)))
        replies = [text for _, _, body in self.sends if not
                   (text := body["message"][-1]["data"]["text"]).startswith(QUEUE_NOTICE_PREFIX)]
        for expected, reply in zip(("可以维护", "已保存", "默认 S3，备选 S2", "已清除"), replies, strict=True):
            self.assertIn(expected, reply)

    async def test_queue_receipt_replaces_opening_for_each_queued_question(self):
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
                for number, question, message_id in zip(
                    ("一", "两", "三"), ("第二条", "第三条", "第四条"), (-124, -125, -126), strict=True,
                ):
                    self.sent.clear()
                    queued_event = command_event(f"/ask {question}", message_id=message_id)
                    self.assertEqual((await post_event(client, queued_event)).status_code, 204)
                    await asyncio.wait_for(self.sent.wait(), timeout=1)
                    queued = self.sends[-1][2]["message"]
                    self.assertEqual(queued[0], {"type": "reply", "data": {"id": str(message_id)}})
                    self.assertEqual(queued[-1]["data"]["text"], (
                        "动力层的基站故障了，人事部有简历非要我当面看，后勤部要升级终端，"
                        f"华法琳找我也有事……等我把手头这{number}件事干完就来帮你。"
                    ))
                self.assertEqual(sends_at_answer_start, [1])
                first = self.sends[0][2]["message"]
                self.assertEqual(first[-1]["data"]["text"], NOTICE)
            finally:
                released.set()
        self.assertEqual(sends_at_answer_start, [1, 5, 6, 7])
        self.assertEqual([question for question, _, _ in self.calls], ["红蒂带二还是三？", "第二条", "第三条", "第四条"])
        self.assertEqual(len(self.sends), 8)
        for path, auth, body in self.sends:
            self.assertEqual((path, auth, body["group_id"]), ("/send_group_msg", f"Bearer {TOKEN}", GROUP))

    async def test_processing_notice_failure_does_not_skip_answer(self):
        async with self.service(processing_notice=NOTICE, first_send_status=503) as client:
            self.assertEqual((await post_event(client, group_event())).status_code, 204)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([body["message"][-1]["data"]["text"].split("\n处理记录 · ", 1)[0] for _, _, body in self.sends], [
            NOTICE, "对比结果 [CQ:at,qq=all]",
        ])

    async def test_ambiguous_opening_timeout_never_resends(self):
        async with self.service(processing_notice=NOTICE, timeout_on_send=1) as client:
            self.assertEqual((await post_event(client, group_event())).status_code, 204)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.sends), 2)
        self.assertEqual(self.sends[0][2]["message"][-1]["data"]["text"], NOTICE)

    def test_compact_group_text_preserves_code_and_indent(self):
        example = "## 标题\r\n\r\n　\n```python\n# 保留\n\n    x = 2\n```\n\n结论\n"
        self.assertEqual(_compact_text(example), "## 标题\n```python\n# 保留\n\n    x = 2\n```\n结论")
        self.assertEqual(_plain_reply(example, "\n耗时\n \n费用"), "标题\n# 保留\n\n    x = 2\n结论\n耗时\n费用")

    async def test_compact_processing_notice(self):
        async with self.service(processing_notice="开始\n\n　\n计算") as client:
            await post_event(client, group_event())
        self.assertEqual(self.sends[0][2]["message"][-1]["data"]["text"], "开始\n计算")

    async def test_formatting_in_answers_is_sent_as_readable_text(self):
        async def formatted_answer(*_):
            return "## 首开\n\n　\n精锐早 **14 秒**。" + r"\(31-17=\mathbf{14}\)" + "\n[`技能表`](https://prts.wiki/skill)"

        async with self.service(formatted_answer, show_citations=True) as client:
            self.assertEqual((await post_event(client, group_event())).status_code, 204)
        self.assertEqual(self.sends[0][2]["message"][0]["data"]["text"].split("\n处理记录 · ", 1)[0],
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

        pages = ["".join(call.args[0]) for call in render.call_args_list]
        [settings] = [page for page in pages if "citations" in page]
        [hidden, visible] = [page for page in pages if page != settings]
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
        # Test the transport rejection independently of the browser's PDF fallback.
        with patch("stronghold.qq.render_report_pages", return_value=[b"page"]):
            async with self.service(render_images=True, first_send_status=415) as client:
                self.assertEqual((await post_event(client, group_event())).status_code, 204)

        first, second = [body["message"][0] for _, _, body in self.sends]
        self.assertEqual(first["type"], "image")
        self.assertEqual(second["type"], "text")
        self.assertTrue(second["data"]["text"].endswith("$0.00（约 ¥0.00）"))

    async def test_ambiguous_image_delivery_does_not_repeat_the_answer_as_text(self):
        with patch("stronghold.qq.render_report_pages", return_value=[b"page"]):
            async with self.service(render_images=True, first_send_status=503) as client:
                await post_event(client, group_event())
        [(_, _, body), (_, _, notice)] = self.sends
        self.assertEqual(body["message"][0]["type"], "image")
        self.assertIn("未能确认", notice["message"][0]["data"]["text"])
        self.assertNotIn("对比结果", notice["message"][0]["data"]["text"])

    def test_render_documents_uses_pdf_for_long_or_oversized_reports(self):
        with (patch("stronghold.qq.render_report_pages", return_value=[b"one", b"two"]) as images,
              patch("stronghold.qq.render_report_pdf", return_value=b"%PDF-report") as pdf):
            short = _render_documents(["one", "two"], image_limit=2)
            self.assertEqual(short.pages, [b"one", b"two"])
            self.assertIsNone(short.pdf)
            images.assert_called_once()
            pdf.assert_not_called()
            long = _render_documents(["one", "two", "three"], image_limit=2)
            self.assertEqual(long.pages, [])
            self.assertEqual(long.pdf, b"%PDF-report")
            pdf.assert_called_once_with(["one", "two", "three"])
            # A long report is printed directly without first rasterizing all pages.
            images.assert_called_once()
        with (patch("stronghold.qq.render_report_pages", return_value=[b"a" * (2 * 1024 * 1024 + 1),
                                                                       b"b" * (2 * 1024 * 1024)]) as images,
              patch("stronghold.qq.render_report_pdf", return_value=b"%PDF-large") as pdf):
            large = _render_documents(["one", "two"], image_limit=2)
            self.assertEqual(large.pages, [])
            self.assertEqual(large.pdf, b"%PDF-large")
            images.assert_called_once()
            pdf.assert_called_once_with(["one", "two"])

    async def test_long_report_uploads_pdf_once_without_forward_or_extra_images(self):
        with patch("stronghold.qq._render_reply", return_value=_ReplyImages([], pdf=b"%PDF-report", title="克莱门莎装备排名")):
            async with self.service(render_images=True) as client:
                await post_event(client, group_event())
        self.assertEqual([path for path, _, _ in self.sends], ["/upload_group_file"])
        self.assertEqual(self.sends[0][2]["group_id"], GROUP)
        self.assertEqual(self.sends[0][2]["name"], "克莱门莎装备排名.pdf")
        self.assertEqual(self.uploads, [b"%PDF-report"])

    def test_long_pdf_keeps_all_sections_and_footer(self):
        sections = [{"kind": "table", "title": f"场景 {i}", "headers": ["目标", "数值"],
                     "rows": [[f"领袖 {j}", "200 万"] for j in range(30)]} for i in range(9)]
        with (patch("stronghold.qq.compose_report", return_value=("验证报告", "先看结论。", sections)),
              patch("stronghold.qq.render_report_pages") as images,
              patch("stronghold.qq.render_report_pdf", side_effect=lambda pages: "".join(pages).encode()) as pdf):
            rendered = _render_reply(Report(), "问题", "回答", [], "本次费用", image_limit=2)
        documents = pdf.call_args.args[0]
        self.assertGreater(len(documents), 2)
        self.assertEqual(rendered.pages, [])
        self.assertIn("先看结论。".encode(), rendered.pdf)
        self.assertEqual(rendered.title, "验证报告")
        self.assertIn("场景 8".encode(), rendered.pdf)
        self.assertTrue(all("本次费用" not in page for page in documents[:-1]))
        self.assertIn("本次费用", documents[-1])
        images.assert_not_called()

    def test_structure_survives_a_chromium_page_height_overflow(self):
        with (
            patch("stronghold.qq.report_html_pages", side_effect=[["原分页"], ["新分页1", "新分页2"]]) as paginate,
            patch("stronghold.qq.render_report_pages",
                  side_effect=[ReportPageTooTall("第 1 页太高"), [b"page-1", b"page-2"]]),
            patch("stronghold.qq.render_report") as fallback,
        ):
            rendered = _render_reply(Report(), "问题", "回答", [], "本次费用", image_limit=2)
        self.assertEqual(rendered.pages, [b"page-1", b"page-2"])
        self.assertIsNone(rendered.pdf)
        self.assertTrue(paginate.call_args.kwargs["compact"])
        self.assertEqual(paginate.call_args.args[3], "本次费用")
        fallback.assert_not_called()

    async def test_pdf_upload_timeout_is_reported_without_resending(self):
        with patch("stronghold.qq._render_reply", return_value=_ReplyImages([], pdf=b"%PDF-report")):
            async with self.service(render_images=True, timeout_on_send=1) as client:
                await post_event(client, group_event())
        self.assertEqual([path for path, _, _ in self.sends].count("/upload_group_file"), 1)
        self.assertEqual(self.uploads, [b"%PDF-report"])
        self.assertTrue(any("未能确认" in str(body) for path, _, body in self.sends if path == "/send_group_msg"))

    async def test_successful_image_is_associated_with_the_answer_instead_of_its_notices(self):
        bound = []

        class Memory:
            async def bind_answer_message(self, group, answer_id, message_id):
                bound.append((group, answer_id, message_id))

        async def answer(*_):
            await notify_progress("calculating")
            record_answer_exchange(11)
            return "输出结果。"

        with patch("stronghold.qq.render_report_pages", return_value=[b"answer"]) as render:
            async with self.service(answer, memory=Memory(), processing_notice=NOTICE, render_images=True) as client:
                await post_event(client, group_event())
        opening, final = [body["message"][0]["type"] for _, _, body in self.sends]
        self.assertEqual((opening, final), ("reply", "image"))
        self.assertEqual(bound, [(str(GROUP), 11, "-46")])
        self.assertIn("Response#11", render.call_args.args[0][0])

    async def test_two_report_pages_share_one_ordered_group_message(self):
        pages = [b"page-one", b"page-two"]
        with patch("stronghold.qq._render_reply", return_value=_ReplyImages(pages)):
            async with self.service(render_images=True, readback_images=2) as client:
                self.assertEqual((await post_event(client, group_event())).status_code, 204)
        [(sent, _, body), (read, _, lookup)] = self.sends
        self.assertEqual((sent, read, lookup["message_id"]), ("/send_group_msg", "/get_msg", -45))
        self.assertEqual(body["group_id"], GROUP)
        self.assertEqual([segment["type"] for segment in body["message"]], ["image", "image"])
        self.assertEqual([base64.b64decode(segment["data"]["file"][9:]) for segment in body["message"]], pages)

    async def test_incomplete_two_image_message_only_becomes_pdf_after_confirmed_recall(self):
        pages = [b"page-one", b"page-two"]
        for status in (200, 503):
            with self.subTest(recall_status=status):
                self.sends.clear()
                self.uploads.clear()
                with (patch("stronghold.qq._render_reply", return_value=_ReplyImages(pages)),
                      patch("stronghold.qq.images_to_pdf", return_value=b"%PDF-images") as convert):
                    async with self.service(render_images=True, readback_images=1, recall_status=status) as client:
                        await post_event(client, group_event())
                self.assertEqual([item[0] for item in self.sends[:3]], ["/send_group_msg", "/get_msg", "/delete_msg"])
                self.assertEqual(self.sends[2][2], {"message_id": -45})
                if status == 200:
                    convert.assert_called_once_with(pages)
                    self.assertEqual(self.sends[3][0], "/upload_group_file")
                    self.assertEqual(self.uploads, [b"%PDF-images"])
                else:
                    convert.assert_not_called()
                    self.assertEqual(self.uploads, [])
                    self.assertEqual(self.sends[3][0], "/send_group_msg")
                    self.assertIn("未能确认", str(self.sends[3][2]))

    async def test_two_image_rejection_converts_to_pdf_but_timeout_does_not_retry(self):
        pages = [b"page-one", b"page-two"]
        for options in ({"first_send_status": 413}, {"timeout_on_send": 1}):
            with self.subTest(options=options):
                self.sends.clear()
                self.uploads.clear()
                with (patch("stronghold.qq._render_reply", return_value=_ReplyImages(pages)),
                      patch("stronghold.qq.images_to_pdf", return_value=b"%PDF-images") as convert):
                    async with self.service(render_images=True, **options) as client:
                        await post_event(client, group_event())
                self.assertEqual(self.sends[0][0], "/send_group_msg")
                if "first_send_status" in options:
                    convert.assert_called_once_with(pages)
                    self.assertEqual(self.sends[1][0], "/upload_group_file")
                    self.assertEqual(self.uploads, [b"%PDF-images"])
                else:
                    convert.assert_not_called()
                    self.assertEqual(self.uploads, [])
                    self.assertIn("未能确认", str(self.sends[-1][2]))

    async def test_timeout_reply_still_shows_processing_details(self):
        calls = 0
        deadline = None

        class ControlledTimeouts:
            # Keep the real asyncio timeout and production exception path, but arm the
            # answer deadline only once the second HTTP request has actually started.
            def __getattr__(self, name):
                return getattr(asyncio, name)

            def timeout(self, delay):
                nonlocal deadline
                if delay == 60:
                    deadline = asyncio.timeout(None)
                    return deadline
                return asyncio.timeout(delay)

        async def model(request):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.assertIsNotNone(deadline)
                deadline.reschedule(asyncio.get_running_loop().time())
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

            with patch("stronghold.qq._render_reply") as renderer, patch("stronghold.qq.asyncio", ControlledTimeouts()):
                async with self.service(slow_answer, answer_timeout=60, render_images=True) as webhook:
                    self.assertEqual((await post_event(webhook, group_event())).status_code, 204)
            renderer.assert_not_called()
        self.assertEqual(calls, 2)
        text = self.sends[0][2]["message"][0]["data"]["text"]
        self.assertTrue(text.startswith("怎么超时了？！再试试……\n处理记录 · "))
        self.assertIn("API 2 次", text)
        self.assertIn("/ 500 out", text)
        self.assertIn("$0.01（约 ¥0.06） · 已计价 1/2", text)

    async def test_model_failure_and_cancelled_answer_skip_the_image_renderer(self):
        async def failed_answer(question, group, user):
            if question == "取消请求":
                record_answer_failure("第 3 轮模型调用被取消，本次处理已停止。")
                raise asyncio.CancelledError
            return record_answer_failure("第 3 轮模型调用连接中断，没有收到 API 响应。")

        with patch("stronghold.qq._render_reply") as renderer:
            async with self.service(failed_answer, processing_notice=NOTICE, render_images=True) as webhook:
                await post_event(webhook, command_event("/ask 正常识别的失败", message_id=61))
                await post_event(webhook, command_event("/ask 取消请求", message_id=62))
        renderer.assert_not_called()
        payloads = [body["message"] for _, _, body in self.sends]
        replies = [segments[0]["data"]["text"] for segments in payloads if segments[0]["type"] == "text"]
        self.assertEqual(len(replies), 2)
        self.assertIn("第 3 轮模型调用连接中断", replies[0])
        self.assertIn("第 3 轮模型调用被取消", replies[1])
        self.assertNotIn("别急，我把报告整理好了再给你。", "\n".join(replies))

    async def test_group_cost_carries_over_between_restarts_and_excludes_unknown_calls(self):
        async def measured_answer(question, group, user):
            with track_api_call() as meter:
                meter.record_openai({
                    "model": "gpt-6.2-sol", "served_tier": "default", "served_reasoning_effort": "max",
                    "input_tokens": 1000, "output_tokens": 300, "reasoning_tokens": 100,
                    "cached_input_tokens": 0, "cache_write_tokens": 0,
                })
            if question == "第一题":
                mark_jev_call()
                record_jev_usage({"model": "jev-1.14.0", "usage": {"input_tokens": 55_800, "output_tokens": 37}},
                                 provider="typesafe", requested_model="jev-1.14.0")
            if question == "第二题":
                mark_jev_call()
                with track_api_call() as meter:
                    meter.record_deepseek({
                        "model": "deepseek-flash", "effort": "high", "input_tokens": 400_000,
                        "output_tokens": 5_000, "reasoning_tokens": None, "cached_input_tokens": 300_000,
                        "uncached_input_tokens": 100_000,
                        "created_at": int(datetime(2026, 12, 10, 6, tzinfo=timezone.utc).timestamp()),
                    }, currency="CNY")
                with track_api_call():
                    raise httpx.ConnectError("synthetic failure")
            return "回答"

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            async with self.service(measured_answer, usage_store=GroupMemory(path)) as first:
                self.assertEqual((await post_event(first, command_event("/ask 第一题"))).status_code, 204)
            reopened = GroupMemory(path)
            async with self.service(measured_answer, usage_store=reopened) as second:
                self.assertEqual((await post_event(second, command_event("/ask 第二题", message_id=2))).status_code, 204)
                self.assertEqual((await post_event(second, command_event("/help", message_id=3))).status_code, 204)
            self.assertEqual(reopened.record_group_usage("different-group", UsageTotals()), UsageTotals())

        first, *remaining = (body["message"][0]["data"]["text"] for _, _, body in self.sends)
        [help_page] = [text for text in remaining if "快速入门" in text]
        [second] = [text for text in remaining if text != help_page]
        self.assertIn("Token 1,000+55,800 in / 300+37 out · $0.01（约 ¥0.05）", first)
        self.assertIn("本群累计 OpenAI $0.0050 · DeepSeek ￥0.00 · Jev $0.002344", first)
        self.assertIn("别急有点bug我要de一下。", second)
        self.assertEqual(second.splitlines()[-1], "本群累计 OpenAI $0.0100 · DeepSeek ￥0.25 · Jev $0.002344 · 本期待核 2 次")
        self.assertNotIn("本群累计", help_page)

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
                queue_full = (
                    "动力层的基站故障了，人事部有简历非要我当面看，后勤部要升级终端，华法琳找我也有事……"
                    "博士，能不能麻烦你把办公室灯光调暗点，我补五分钟觉再帮你……呜……"
                )
                self.assertTrue(overload["reply"].startswith(queue_full + "\n处理记录 · "))
                self.assertEqual(self.sends, [])
            finally:
                released.set()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.sends), 1)

    async def test_repeated_phases_send_only_receipt_and_final_image(self):
        async def show_progress(question, group, user):
            for number in range(1, 36):
                await notify_progress(f"round:{number}")
                await notify_progress("retrieving")
                await notify_progress("calculating")
                await notify_progress("tool_finished")
            return await self.answer(question, group, user)

        with patch("stronghold.qq.render_report_pages", return_value=[b"answer"]):
            async with self.service(show_progress, processing_notice=NOTICE, render_images=True) as client:
                await post_event(client, group_event())
        start, final = [body["message"] for _, _, body in self.sends]
        self.assertEqual(start[0], {"type": "reply", "data": {"id": "-123"}})
        self.assertEqual([segment["type"] for segment in final], ["image"])

    async def test_proxy_recovery_is_reported_once_in_final_reply_only(self):
        async def answer(question, group, user):
            await notify_progress("proxy_switch")
            await notify_progress("proxy_restored")
            return await self.answer(question, group, user)

        async with self.service(answer) as client:
            await post_event(client, group_event())
        reply, = [body["message"] for _, _, body in self.sends]
        self.assertIn("已通过备用代理继续处理", reply[-1]["data"]["text"])
        self.assertEqual(reply[-1]["data"]["text"].count("主线路重试"), 1)

    async def test_typesafe_routing_failure_is_reported_in_final_reply_only(self):
        router = TopicRouter("test-key", transport=httpx.MockTransport(lambda _: httpx.Response(451)))
        self.addAsyncCleanup(router.aclose)

        async def answer(*_):
            topic = await router.classify("精锐克莱门莎 S3")
            return f"本地分流结果 {topic.value}"

        async with self.service(answer) as client:
            await post_event(client, group_event())
        reply, = [body["message"] for _, _, body in self.sends]
        self.assertIn("TypeSafe 分流不可用", reply[0]["data"]["text"])
        self.assertIn(f"本地分流结果 {Topic.STRONGHOLD.value}", reply[0]["data"]["text"])

    async def test_direct_commands_stay_in_the_allowed_group_and_ignore_other_mentions(self):
        direct = [{"type": "text", "data": {"text": "/ask Ban 位怎么抽"}}]
        other_bot = {"type": "at", "data": {"qq": "76543210"}}
        async with self.service(command_scheme=command_scheme("slash_direct")) as client:
            await post_event(client, group_event(message=direct, group_id=11111, message_id=10))
            await post_event(client, group_event(message=[other_bot, *direct], message_id=11))
            await post_event(client, group_event(message=direct, message_id=12), **{"X-Signature": "sha1=invalid"})
            await post_event(client, group_event(message=[{"type": "text", "data": {"text": "朋友说 /ask 问题"}}], message_id=13))
            await post_event(client, group_event(message=direct, message_id=14))
            await post_event(client, command_event("/ask 仍然可以 @", message_id=15))
        self.assertEqual([question for question, *_ in self.calls], ["Ban 位怎么抽", "仍然可以 @"])
        final_replies = [body for _, _, body in self.sends if "对比结果" in body["message"][-1]["data"]["text"]]
        self.assertEqual(len(final_replies), 2)
        self.assertTrue(all(body["group_id"] == GROUP for _, _, body in self.sends))

    async def test_command_scheme_switches_prefix_mention_requirement_and_help(self):
        active = command_scheme("slash_direct")

        class Configuration:
            async def set(self, option, value):
                nonlocal active
                if option != "command_scheme":
                    raise ValueError("意外选项")
                active = command_scheme(value)
                return {"command_scheme": active.name}

        async with self.service(configuration=Configuration(), command_scheme=lambda: active) as client:
            await post_event(client, command_event("/config command_scheme hash_mention", sender={"role": "owner"}))
            await asyncio.wait_for(self.sent.wait(), timeout=2)
            await post_event(client, command_event("/ask 旧前缀", message_id=16))
            await post_event(client, group_event(message=[{"type": "text", "data": {"text": "#ask 缺少提及"}}], message_id=17))
            await post_event(client, command_event("#ask 新指令", message_id=18))
            await post_event(client, command_event("#help feedback", message_id=19))
            await post_event(client, command_event("#help admin", message_id=20))

        self.assertEqual([question for question, *_ in self.calls], ["新指令"])
        texts = [body["message"][-1]["data"]["text"] for _, _, body in self.sends]
        self.assertIn("@Bot #help", texts[0])
        self.assertTrue(any("@Bot #feedback -id 答复编号 评价内容" in text for text in texts))
        self.assertTrue(any("@Bot #config -command_scheme" in text for text in texts))

    async def test_default_help_is_a_single_branded_card_without_usage(self):
        with (
            patch("stronghold.qq.render_report_pages", return_value=[b"help-page"]) as render,
            patch("stronghold.qq.measure_usage", side_effect=AssertionError("Help must bypass usage recording")),
        ):
            async with self.service(render_images=True) as client:
                await post_event(client, command_event("/help"))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.sends[0][2]["message"][0]["type"], "image")
        [html] = render.call_args.args[0]
        for text in ("卫戍协议数值计算", "made by 光绫", "/ask", "/feedback", "/memory", "/status", "/cancel", "/help -task", "/help -alias", "/help -admin"):
            self.assertIn(text, html)
        for text in ("/config -reasoning", "/new", "处理记录", "API 0 次", "$0.00"):
            self.assertNotIn(text, html)

    async def test_cancel_help_variants_show_instructions_without_cancelling(self):
        started, finish = asyncio.Event(), asyncio.Event()

        async def answer(*args):
            started.set()
            await finish.wait()
            return "正常完成"

        async with self.service(answer, max_pending=1) as client:
            await post_event(client, command_event("/ask 测试"))
            await asyncio.wait_for(started.wait(), 2)
            try:
                for mid, text in enumerate(("/help cancel", "/help -cancel", "/help -task"), 1):
                    self.sent.clear()
                    await post_event(client, command_event(text, message_id=mid))
                    await asyncio.wait_for(self.sent.wait(), 2)
                    guide = self.sends[-1][2]["message"][0]["data"]["text"]
                    self.assertIn("任务与排队", guide)
                    self.assertIn("/cancel T82", guide)
                    self.assertNotIn("API ", guide)
            finally:
                finish.set()
        self.assertIn("正常完成", self.sends[-1][2]["message"][0]["data"]["text"])

    async def test_long_help_uploads_pdf_without_calling_model_or_usage(self):
        documents = ["help-1", "help-2", "help-3"]
        with (patch("stronghold.qq.help_html_pages", return_value=documents),
              patch("stronghold.qq.render_report_pdf", return_value=b"%PDF-help") as pdf,
              patch("stronghold.qq.render_report_pages") as images,
              patch("stronghold.qq.measure_usage", side_effect=AssertionError("Help must bypass usage recording"))):
            async with self.service(render_images=True) as client:
                await post_event(client, command_event("/help -all"))
        self.assertEqual(self.calls, [])
        pdf.assert_called_once_with(documents)
        images.assert_not_called()
        self.assertEqual([path for path, _, _ in self.sends], ["/upload_group_file"])
        self.assertEqual(self.uploads, [b"%PDF-help"])

    async def test_two_image_help_uses_pdf_after_explicit_rejection(self):
        pages = [b"help-one", b"help-two"]
        with (patch("stronghold.qq.help_html_pages", return_value=["help-1", "help-2"]),
              patch("stronghold.qq.render_report_pages", return_value=pages),
              patch("stronghold.qq.images_to_pdf", return_value=b"%PDF-help") as convert):
            async with self.service(render_images=True, first_send_status=413) as client:
                await post_event(client, command_event("/help -all"))
        convert.assert_called_once_with(pages)
        self.assertEqual([path for path, _, _ in self.sends], ["/send_group_msg", "/upload_group_file"])
        self.assertEqual(self.uploads, [b"%PDF-help"])

    async def test_help_pdf_upload_timeout_is_reported_without_resending(self):
        with (patch("stronghold.qq.help_html_pages", return_value=["help-1", "help-2", "help-3"]),
              patch("stronghold.qq.render_report_pdf", return_value=b"%PDF-help")):
            async with self.service(render_images=True, timeout_on_send=1) as client:
                await post_event(client, command_event("/help -all"))
        self.assertEqual([path for path, _, _ in self.sends].count("/upload_group_file"), 1)
        self.assertEqual(self.uploads, [b"%PDF-help"])
        self.assertTrue(any("未能确认" in str(body) for path, _, body in self.sends if path == "/send_group_msg"))

    async def test_help_topic_renders_plain_content_when_image_fails(self):
        with patch("stronghold.qq.render_report_pages", side_effect=RuntimeError("browser unavailable")):
            async with self.service(render_images=True) as client:
                await post_event(client, command_event("/help memory"))
        self.assertEqual(self.calls, [])
        [(_, _, reply)] = self.sends
        [segment] = reply["message"]
        self.assertEqual(segment["type"], "text")
        text = segment["data"]["text"]
        self.assertIn("/memory -list", text)
        self.assertIn("/memory -forget", text)
        self.assertNotIn("处理记录", text)

    async def test_invalid_help_topic_returns_deterministic_navigation_without_usage(self):
        with patch("stronghold.qq.render_report_pages") as render:
            async with self.service(render_images=True) as client:
                await post_event(client, command_event("/help unknown"))
        render.assert_not_called()
        self.assertEqual(self.calls, [])
        [(_, _, reply)] = self.sends
        text = reply["message"][0]["data"]["text"]
        self.assertIn("/help", text)
        self.assertIn("admin", text)
        self.assertNotIn("处理记录", text)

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

    async def test_model_menu_is_per_member_and_saves_only_after_preview(self):
        class Config:
            workers = "2"

            def status(self):
                return dict(provider="openai", model="gpt-6.1-terra", reasoning="low", workers=self.workers,
                            effective_workers="1")

            set_model = AsyncMock()
            set = AsyncMock()

        config = Config()
        other = MEMBER + 1
        scheme = command_scheme("slash_direct")
        async with self.service(configuration=config, command_scheme=scheme, config_users=[MEMBER, other]) as client:
            number = 600

            async def post(value, user=MEMBER, *, ignored=False):
                nonlocal number
                number += 1
                self.sent.clear()
                await post_event(client, group_event(
                    user_id=user, message_id=number, message=[{"type": "text", "data": {"text": value}}],
                ))
                await asyncio.wait_for(self.queue.join(), timeout=2)
                if ignored:
                    self.assertFalse(self.sent.is_set())
                    return
                self.assertTrue(self.sent.is_set())
                return self.sends[-1][2]["message"][-1]["data"]["text"]

            menu = await post("/config")
            self.assertIn("选择模型", menu)
            self.assertIn("实际 1", menu)
            self.assertIn("供应商", await post("1"))
            await post("1", other, ignored=True)
            await post("其他群聊内容", ignored=True)
            self.assertIn("gpt-6.2-sol", await post("openai"))
            self.assertIn("推理档位", await post("gpt6.2sol"))
            self.assertIn("请从当前选项", await post("99"))
            self.assertIn("gpt-6.1-terra", await post("返回"))
            self.assertIn("high", await post("1"))
            preview = await post("high")
            self.assertIn("OpenAI / GPT-6.2 Sol / High", preview)
            self.assertIn("供应商", await post("/config model", other))
            self.assertIn("DeepSeek V4.1 Flash", await post("2", other))
            self.assertIn("已取消", await post("取消", other))
            config.set_model.assert_not_awaited()
            self.assertIn("配置已保存", await post("保存"))
            config.set_model.assert_awaited_once_with("openai", "gpt-6.2-sol", "high")
            await post("保存", ignored=True)
            self.assertIn("确认以下设置", await post("/config openai/gpt/6.2/sol/high"))
            self.assertIn("已取消", await post("/config 取消"))
            self.assertIn("1–64", await post("/config -workers"))
            self.assertIn("2 → 16", await post("16"))
            await post("保存")
            config.set.assert_awaited_once_with("workers", "16")
            self.assertIn("确认以下设置", await post("/config openai/gpt/6.2/sol/high", other))
            config.workers = "16"
            self.assertIn("重新选择", await post("保存", other))
            self.assertEqual(config.set_model.await_count, 1)
        self.assertEqual(self.calls, [])

    async def test_mention_scheme_accepts_only_the_current_menu_quote_or_mention(self):
        class Config:
            def status(self):
                return dict(provider="openai", model="gpt-6.2-sol", reasoning="high")

        async with self.service(configuration=Config(), config_users=[MEMBER],
                                command_scheme=command_scheme("hash_mention")) as client:
            await post_event(client, command_event("#config model"))
            await asyncio.wait_for(self.queue.join(), 1)
            self.sent.clear()
            choice = {"type": "text", "data": {"text": "1"}}
            await post_event(client, group_event(message=[choice], message_id=1))
            await post_event(client, group_event(message=[{"type": "reply", "data": {"id": "-777"}}, choice], message_id=2))
            await post_event(client, group_event(message=[{"type": "reply", "data": {"id": "-45"}}, choice], message_id=3))
            await asyncio.wait_for(self.queue.join(), 1)
            await post_event(client, group_event(message=[{"type": "reply", "data": {"id": "-45"}}, choice], message_id=4))
        self.assertEqual(len(self.sends), 2)
        self.assertIn("GPT-6.2 Sol", self.sends[-1][2]["message"][-1]["data"]["text"])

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

    async def test_bot_admin_access_uses_signed_qq_id_in_the_allowed_group(self):
        bot_admin, config_only = 33445566, 44332211
        config_changes = []

        class Config:
            async def set(self, option, value):
                config_changes.append((option, value))
                return {option: value}

        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            note = memory.add_note(str(GROUP), str(MEMBER), "狙击镜实测条件", "狙击镜", "按中心距", organized=False)
            assistant = Assistant(None, None, public_search=False, group_memory=memory)
            async with self.service(
                memory=assistant, configuration=Config(), bot_admin_users=[str(bot_admin)], config_users=[str(config_only)],
            ) as client:
                admin_member = {"user_id": bot_admin, "sender": {"role": "member", "nickname": "测试账号"}}
                outsider = command_event("/new", message_id=-124, group_id=11111, **admin_member)
                self.assertEqual((await post_event(client, outsider)).status_code, 204)
                unsigned = command_event("/new", message_id=-125, **admin_member)
                self.assertEqual((await post_event(client, unsigned, **{"X-Signature": "invalid"})).status_code, 403)
                await post_event(client, command_event("/new", message_id=-126,
                                                       sender={"role": "member", "nickname": "测试账号"}))
                await post_event(client, command_event("/config workers 1", message_id=-127, user_id=config_only))
                await post_event(client, command_event("/new", message_id=-128, user_id=config_only))
                await post_event(client, command_event(f"/memory forget {note.id}", message_id=-129, user_id=config_only))
                await post_event(client, command_event("/new", message_id=-130, **admin_member))
                await post_event(client, command_event("/resume 1", message_id=-131, **admin_member))
                await post_event(client, command_event(f"/memory forget {note.id}", message_id=-132, **admin_member))
                await post_event(client, command_event("/config workers 32", message_id=-133, **admin_member))

            current, discussions = memory.list_contexts(str(GROUP))
            self.assertEqual(current, 1)
            self.assertEqual([discussion.number for discussion in discussions], [2, 1])
            self.assertEqual(memory.notes(str(GROUP)), [])

        self.assertEqual(self.calls, [])
        self.assertEqual(config_changes, [("workers", "1"), ("workers", "32")])
        replies = [body["message"][-1]["data"]["text"] for _, _, body in self.sends]
        self.assertTrue(any("由其他成员提交" in reply for reply in replies))
        self.assertTrue(any(f"已删除记忆 #{note.id}" in reply for reply in replies))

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
                await self.queue.join()
                await post_event(client, command_event("/new", sender={"role": "admin"}, message_id=-127))
                await self.queue.join()
                await post_event(client, command_event("/ask 卫戍协议里的攻速是什么意思？", message_id=-128))
                await self.queue.join()
                await post_event(client, command_event("/resume #1", sender={"role": "member"}, message_id=-129))
                await self.queue.join()
                await post_event(client, command_event("/sessions", user_id=99887766, message_id=-130))
                await post_event(client, command_event("/resume #1", sender={"role": "admin"}, message_id=-131))
                await self.queue.join()
                await post_event(client, command_event("/ask 那精准狙击镜是什么意思？", message_id=-132))
                await self.queue.join()
                await post_event(client, command_event("/resume 2", sender={"role": "admin"}, message_id=-133))
                await self.queue.join()
                await post_event(client, command_event("/ask 那攻速是什么意思？", message_id=-134))
                await self.queue.join()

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

    async def test_quoted_ask_can_follow_another_members_question_or_bot_reply(self):
        class LocalStore:
            def status(self):
                return {"available": True, "patch": "1.0.1"}

            def search(self, query, limit):
                return []

        class Model:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self):
                self.anchors = []

            async def request(self, instructions, history, tools, *, compact=False):
                payload = history[-1]["content"].split("：\n", 1)[1].split("\n当前提问：\n", 1)[0]
                self.anchors.append(json.loads(payload).get("本轮承接的问答"))
                return ModelTurn("已核对。", [], [])

        with tempfile.TemporaryDirectory() as directory:
            model = Model()
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            assistant = Assistant(model, LocalStore(), public_search=False, group_memory=memory)
            async with self.service(assistant.answer, memory=assistant, usage_store=memory) as client:
                await post_event(client, command_event("/ask 贝洛内的面板", message_id=-123, user_id=MEMBER + 1))
                await asyncio.wait_for(self.sent.wait(), timeout=2)
                await post_event(client, command_event("/ask 克莱门莎的面板", message_id=-124))
                for incoming_id, quoted_id in ((-125, -123), (-126, -45)):
                    await post_event(client, group_event(message_id=incoming_id, message=[
                        {"type": "reply", "data": {"id": str(quoted_id)}}, MENTION,
                        {"type": "text", "data": {"text": "/ask 防御换成500"}},
                    ]))
            first, second, quoted_question, quoted_answer = model.anchors
            self.assertIsNone(first)
            self.assertIsNone(second)
            self.assertEqual(quoted_question, quoted_answer)
            self.assertEqual(quoted_answer["问题"], "贝洛内的面板")
            self.assertEqual(quoted_answer["提问者"], "其他群成员")

    async def test_feedback_uses_the_delivered_answer_after_image_fallback(self):
        class LocalStore:
            def status(self):
                return {"available": True, "patch": "1.0.1"}

            def search(self, query, limit):
                return []

        class Model:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            async def request(self, instructions, history, tools, *, compact=False):
                self.calls += 1
                return ModelTurn("首轮伤害已算。", [], [])

            calls = 0

        def quoted_feedback(reply_id, text, incoming_id, **changes):
            return group_event(message=[
                {"type": "reply", "data": {"id": str(reply_id)}},
                MENTION,
                {"type": "text", "data": {"text": f"/feedback {text}"}},
            ], message_id=incoming_id, **changes)

        with tempfile.TemporaryDirectory() as directory:
            model = Model()
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            assistant = Assistant(model, LocalStore(), public_search=False, group_memory=memory)
            with patch("stronghold.qq.render_report_pages", return_value=[b"answer"]):
                async with self.service(assistant.answer, memory=assistant, render_images=True, first_send_status=415) as client:
                    await post_event(client, group_event())
                    await self.queue.join()  # Feedback refers to an already delivered message.
                    await post_event(client, quoted_feedback(-45, "图片发送失败", -124, user_id=99887766))
                    await post_event(client, quoted_feedback(-46, "请补上整场普攻", -125, user_id=99887766))
                    await post_event(client, command_event("/feedback 我也想看完整技能轴", message_id=-126))
                    await post_event(client, quoted_feedback("坏编号", "不该附到我的答复", -127))
                    await post_event(client, quoted_feedback(-46, "其他群的反馈", -128, group_id=GROUP + 1))
                memory.review_feedback(1, "resolved")
                async with self.service(assistant.answer, memory=assistant) as client:
                    await post_event(client, quoted_feedback("坏编号", "#1 请补上整场普攻", -129, user_id=99887766))
            self.assertEqual(model.calls, 1)

        segments = [body["message"][0] for _, _, body in self.sends]
        self.assertEqual(len(segments), 7, segments)
        [image, answer, unknown, quoted, unquoted, broken, resolved] = segments
        self.assertEqual(image["type"], "image")
        self.assertIn("Response#1", answer["data"]["text"])
        self.assertNotIn("已记录反馈", unknown["data"]["text"])
        self.assertEqual(quoted["data"]["text"], "已记录反馈 #1，对应答复 #1，待人工核验。")
        self.assertEqual(unquoted["data"]["text"], "已记录反馈 #2，对应答复 #1，待人工核验。")
        self.assertIn("无法识别引用", broken["data"]["text"])
        self.assertEqual(resolved["data"]["text"], "已记录反馈 #1，对应答复 #1，已人工处理。")
