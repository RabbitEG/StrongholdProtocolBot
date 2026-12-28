import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import httpx

from stronghold.group_memory import GroupMemory
from stronghold.qq import create_app
from stronghold.release import Release, after_start, announce, bump, history, snapshot, status

BOT, HOME, OTHER = "12345678", "87654321", "87654322"
RELEASE = Release("0.9.8", "2026-01-02", "优化装备排名")


class VersionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "CHANGELOG.md"
        self.path.write_text("# 卫戍协议 Bot 更新记录\n\n" + RELEASE.entry() + "\n", encoding="utf8")

    def test_bump_preserves_history(self):
        for level, note, expected in (("patch", "修复排名", "0.9.9"), ("minor", "增加对照", "0.10.0"),
                                      ("major", "升级指令", "1.0.0")):
            self.assertEqual(bump(level, note, self.path).version, expected)
        self.assertEqual([v.version for v in history(self.path)], ["1.0.0", "0.10.0", "0.9.9", "0.9.8"])
        self.assertEqual(history(self.path)[-1], RELEASE)

    def test_invalid_bump_does_not_modify_history(self):
        for invalid in ["", "A\nB", "[CQ:at,qq=all]", "123456789", "X" * 121, RELEASE.summary]:
            with self.assertRaises(ValueError):
                bump("patch", invalid, self.path)
        self.assertEqual(history(self.path), [RELEASE])

    def test_snapshot_excludes_private_data_and_preserves_first_build(self):
        root = self.path.parent
        (root / ".env").write_text("secret")
        (root / "stronghold").mkdir()
        source = root / "stronghold" / "worker.py"
        source.write_text("initial")
        (root / "stronghold" / "report_theme.css").write_text("body {}")
        self.assertIn("一致", snapshot(RELEASE, root, create=True))
        source.write_text("changed")
        self.assertIn("升版", snapshot(RELEASE, root, create=True))
        with ZipFile(root / "private/releases/v0.9.8/source.zip") as archive:
            self.assertEqual(set(archive.namelist()), {"stronghold/worker.py", "stronghold/report_theme.css", "CHANGELOG.md"})
            self.assertEqual(archive.read("stronghold/worker.py"), b"initial")


class NotificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory = GroupMemory(Path(tmp.name) / "group.db")
        self.sent = []
        self.user = BOT
        self.recipient = HOME
        self.result = True

    async def request(self, action, body, **kwargs):
        await asyncio.sleep(0)
        if action == "get_login_info":
            return True, {"user_id": self.user}
        if action == "get_stranger_info":
            return True, {"user_id": self.recipient}
        if action == "send_private_msg":
            self.sent.append(body)
            return self.result, {"message_id": -47}
        self.assertEqual(action, "get_msg")
        return True, {"message_type": "private", "message_id": -47, "target_id": self.recipient,
                      "sender": {"user_id": BOT}, "raw_message": self.sent[-1]["message"][0]["data"]["text"]}

    async def run_notice(self, recipient=HOME, admins=(HOME,), version=RELEASE):
        return await announce(self.memory, version, BOT, recipient, admins, self.request)

    async def test_no_default_recipient_no_fallback_and_no_other_user(self):
        await self.run_notice(recipient="")
        await self.run_notice(admins=(OTHER,))
        await self.run_notice(admins=())
        self.recipient = OTHER
        await self.run_notice()
        self.recipient = HOME
        self.user = OTHER
        await self.run_notice()
        self.assertEqual(self.sent, [])

    async def test_disabled_or_paused(self):
        self.memory.set_bot_service(None, False)
        await self.run_notice()
        self.assertFalse(self.sent)
        self.memory.set_bot_service(None, True)
        self.memory.set_bot_service(HOME, False)
        await self.run_notice()
        self.assertEqual(len(self.sent), 1)

    async def test_race_restart_and_rollback(self):
        await asyncio.gather(*(self.run_notice(admins=(OTHER, HOME)) for _ in range(3)))
        self.memory = GroupMemory(self.memory.path)
        self.assertEqual(await self.run_notice(), "已回读确认")
        await self.run_notice(version=Release("0.9.8", RELEASE.day, "另一个标题"))
        await self.run_notice(version=Release("0.8.0", RELEASE.day, "旧版"))
        self.recipient = OTHER
        await self.run_notice(OTHER, (OTHER,), Release("0.9.9", RELEASE.day, "新版"))
        self.assertEqual(self.sent, [{"user_id": int(HOME), "message": [
            {"type": "text", "data": {"text": RELEASE.message}}]}])
        self.recipient = HOME
        await self.run_notice(version=Release("0.10.0", RELEASE.day, "新增功能"))
        self.assertEqual(len(self.sent), 2)

    async def test_group_history_is_not_replayed_and_cannot_redirect(self):
        from contextlib import closing
        with closing(self.memory._connect()) as db, db:
            db.execute("INSERT INTO bot_releases(version,account,group_id,entry,state) VALUES(?,?,?,?,?)",
                       (RELEASE.version,BOT,OTHER,RELEASE.entry(),"rejected"))
        self.assertIn("不补发", await self.run_notice())
        await self.run_notice(recipient=BOT, admins=(BOT,))
        self.assertFalse(self.sent)
        newer = Release("0.9.9", RELEASE.day, "只发私信")
        self.assertEqual(await self.run_notice(version=newer), "已回读确认")
        self.assertNotIn("group_id", self.sent[0])
        with closing(self.memory._connect()) as db:
            self.assertEqual(db.execute("SELECT state FROM bot_releases").fetchone()[0], "rejected")
            self.assertEqual(db.execute("SELECT user_id FROM bot_private_releases").fetchone()[0], HOME)

    async def test_readback_requires_correct_private_peer(self):
        async def wrong_peer(action, payload, **kw):
            ok, result = await self.request(action, payload, **kw)
            if action == "get_msg":
                result["target_id"] = OTHER
            return ok, result
        self.assertEqual(await announce(self.memory, RELEASE, BOT, HOME, [HOME], wrong_peer), "QQ 已受理")
        await self.run_notice()
        self.assertEqual(len(self.sent), 1)

    async def test_sender_only_receipt_checks_specific_private_conversation(self):
        async def sender_only(action, payload, **kw):
            if action == "get_friend_msg_history":
                self.assertEqual(payload["user_id"], int(HOME))
                return True, {"messages": [self.outgoing]}
            ok, result = await self.request(action, payload, **kw)
            if action == "get_msg":
                result.pop("target_id")
                result["user_id"] = BOT
                self.outgoing = result
            return ok, result
        self.assertEqual(await announce(self.memory, RELEASE, BOT, HOME, [HOME], sender_only), "已回读确认")

    async def test_timeout_does_not_resend(self):
        self.result = None
        await self.run_notice()
        await self.run_notice()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(status(self.memory, RELEASE, BOT, HOME), "发送结果待核实")

    async def test_only_explicit_rejection_can_retry(self):
        self.result = False
        self.assertEqual(await self.run_notice(), "QQ 拒绝发送")
        self.result = True
        self.assertEqual(await self.run_notice(), "已回读确认")

    async def test_no_post_before_server_start(self):
        notify = AsyncMock()
        server = SimpleNamespace(started=False, should_exit=False)
        task = asyncio.create_task(after_start(server, SimpleNamespace(state=SimpleNamespace(announce_release=notify)),
                                               RELEASE, HOME))
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        notify.assert_not_called()

    async def test_onebot_lifespan(self):
        async def bridge(req):
            success, data = await self.request(req.url.path[1:], json.loads(req.content))
            return httpx.Response(200, json={"retcode": 0 if success else 1, "data": data})

        answer = AsyncMock()
        for group in [OTHER, HOME, HOME]:
            app = create_app(answer, bot_qq=BOT, onebot_api_token="test", onebot_post_secret="secret",
                             allowed_groups=(group,), bot_admin_users=(HOME,), transport=httpx.MockTransport(bridge), service_store=self.memory)
            async with app.router.lifespan_context(app):
                await after_start(SimpleNamespace(started=True, should_exit=False), app, RELEASE, HOME)
        answer.assert_not_called()
        self.assertEqual([item["user_id"] for item in self.sent], [int(HOME)])
