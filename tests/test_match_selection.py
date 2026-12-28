import asyncio
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx

from stronghold.ban_codes import current_bans
from stronghold.ban_upload import BanUploads
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command, usage_for
from stronghold.group_memory import GroupMemory
from stronghold.qq import create_app
from tests.test_qq import BOT, GROUP, MEMBER, SECRET, TOKEN, command_event, post_event


class MatchSelection(unittest.IsolatedAsyncioTestCase):
    def test_flag_and_help_all_schemes(self):
        for scheme in COMMAND_SCHEMES.values():
            def parse(text):
                return parse_group_command(scheme.prefix + text, scheme)
            self.assertIn(scheme.render("/ban use MATK"), usage_for("/ban", scheme))
            self.assertEqual(parse("ask -局 -new 四本？").context_mode, "fresh")
            self.assertEqual(parse("follow -局 T2 还有谁？").ban_code, "本局")
            self.assertEqual(parse("ask -局 还有谁？").argument, "还有谁？")
            self.assertEqual(parse("ask 看 -- -局").ban_code, "")
            for text in ("ask -局 -ban MATK 谁", "ask -ban MATK -局 谁", "ask -局 -局 谁", "ask -局", "ask -局=MATK 谁"):
                self.assertEqual(parse(text).name, "invalid")

    async def asyncSetUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.memory = GroupMemory(Path(folder) / "memory.db")
        self.sent, self.asked = [], []
        self.images = {}
        self.started, self.resume = asyncio.Event(), asyncio.Event()

        def bridge(request):
            if request.url.path == "/get_image":
                image = self.images[json.loads(request.content)["file"]]
                return httpx.Response(200, json={"retcode": 0, "data": {"file": str(image)}})
            self.assertEqual(request.url.path, "/send_group_msg")
            self.sent.append("".join(s["data"].get("text", "") for s in json.loads(request.content)["message"]))
            return httpx.Response(200, json={"retcode": 0, "data": {"message_id": 800 + len(self.sent)}})

        async def answer(question, group, user, *, context_mode="auto"):
            if question == "等待":
                self.started.set()
                await self.resume.wait()
            self.asked.append((question, context_mode, current_bans().code if current_bans() else ""))
            return "已核对"

        self.app = create_app(answer, bot_qq=str(BOT), onebot_api_token=TOKEN, onebot_post_secret=SECRET,
                              allowed_groups=[str(GROUP)], task_memory=self.memory, transport=httpx.MockTransport(bridge))
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"))
        self.number = 0

    async def send(self, text, user=MEMBER, reply=None, wait=True):
        self.number += 1
        event = command_event(text, message_id=self.number, user_id=user)
        if reply is not None:
            event["message"].insert(0, {"type": "reply", "data": {"id": str(reply)}})
        self.assertEqual((await post_event(self.client, event)).status_code, 204)
        if wait:
            await self.app.state.queue.join()
            return self.sent[-1]

    async def test_shared_report_private_selection_and_explicit_new_questions(self):
        self.assertIn("/ban use", await self.send("/ban MATK", MEMBER + 1))
        self.assertIn("还没选局", await self.send("/ask -局 还有谁？"))
        self.assertIn("MATK", await self.send("/ban use", reply=801))
        self.assertIn("还没选局", await self.send("/ban current", MEMBER + 1))
        self.assertIn("MNAV", await self.send("/ban use 耀寻", MEMBER + 1))
        self.assertIn("无效", await self.send("/ban use ZZZZ"))
        self.assertIn("请引用", await self.send("/ban use", reply=802))
        self.assertIn("请引用", await self.send("/ban use"))
        self.assertIn("MATK", await self.send("/ban current"))
        await self.send("/ask -局 -new 四本？")
        await self.send("/follow -ban 本局 五本？", MEMBER + 1)
        await self.send("/ask -ban GCSF 这局？")
        await self.send("/ask 新题")
        self.assertEqual(self.asked, [("四本？", "fresh", "MATK"), ("五本？", "follow", "MNAV"),
                                      ("这局？", "auto", "GCSF"), ("新题", "auto", "")])
        for account, group, expected in ((BOT, GROUP, "MATK"), (BOT + 1, GROUP, None), (BOT, GROUP + 1, None)):
            new = BanUploads(GroupMemory(self.memory.path), str(account), str(group))
            self.assertEqual(new._player(str(MEMBER)), expected)
            self.assertEqual(new.report_code("801"), expected)
        await self.send("/ban clear")
        self.assertIn("还没选局", await self.send("/ask -局 再问"))
        self.assertEqual(len(self.asked), 4)
        self.assertIn("MNAV", await self.send("/ban current", MEMBER + 1))

    async def test_queued_question_keeps_submitted_code_after_switch(self):
        await self.send("/ban use MATK")
        try:
            await self.send("/ask 等待", wait=False)
            await asyncio.wait_for(self.started.wait(), 3)
            await self.send("/ask -局 补谁", wait=False)
            await self.send("/ban use GCSF", wait=False)
            await self.send("/ban clear", wait=False)
            with closing(self.memory._connect()) as db:
                self.assertEqual(db.execute("SELECT ban_code FROM answer_tasks WHERE question='补谁'").fetchone()[0], "MATK")
        finally:
            self.resume.set()
        await self.app.state.queue.join()
        self.assertEqual(self.asked[-1], ("补谁", "auto", "MATK"))
