"""Exercise two workers through one authenticated webhook without a live QQ or model."""
import asyncio
import json
import tempfile
import threading
from unittest.mock import patch
import unittest
from pathlib import Path

import httpx
from dotenv import dotenv_values

from stronghold.group_commands import command_scheme
from stronghold.group_help import help_text
from stronghold.group_memory import GroupMemory
from stronghold.group_policy import group_policies, selected_group
from stronghold.qq import create_app
from stronghold.runtime_config import RuntimeConfig
from stronghold.settings import save_config
from stronghold.tasks import TaskStore
from tests.test_qq import BOT, GROUP, MEMBER, SECRET, TOKEN, command_event, post_event
from tests.test_runtime_config import _Assistant

EXTRA = 54321234
CONTROLLER = 33334444
PREFIX = f"QQ_GROUP_{EXTRA}_"
BASE = {"QQ_GROUP_IDS": str(GROUP), PREFIX + "PRESET": "economy",
        PREFIX + "CONFIG_USER_ID": str(CONTROLLER)}
ACTIVE = {**BASE, "QQ_GROUP_IDS": f"{GROUP},{EXTRA}"}


class GroupPolicies(unittest.TestCase):
    def test_staged_not_admitted_and_no_implicit_admin(self):
        self.assertEqual([p.group for p in group_policies(BASE)], [str(GROUP)])
        for values in ({"QQ_GROUP_IDS": f"{GROUP},{EXTRA}"}, {**ACTIVE, PREFIX + "CONFIG_USER_ID": "1,2"},
                       {**ACTIVE, "QQ_GROUP_IDS": f"{GROUP},{GROUP}"}, {**ACTIVE, PREFIX + "PRESET": "abc"}):
            with self.assertRaises(ValueError):
                group_policies(values)
        with self.assertRaises(ValueError):
            selected_group(group_policies(ACTIVE), None)
        with self.assertRaises(ValueError):
            selected_group(group_policies(BASE), str(EXTRA))
        self.assertEqual(selected_group(group_policies(ACTIVE), str(EXTRA)), str(EXTRA))

    def test_astra_group_defaults_do_not_fall_back_to_sol(self):
        policy = group_policies({**ACTIVE, PREFIX + "PRESET":"astra"})[1]
        self.assertEqual(policy.defaults()["OPENAI_MODEL"], "gpt-6.3-astra")
        self.assertEqual(policy.defaults()["OPENAI_REASONING_EFFORT"], "high")

    def test_restricted_help(self):
        scheme = command_scheme("slash_mention")
        for topic in ("config", "all", "ask", "admin"):
            guide = help_text(scheme, topic=topic, restricted=True)
            self.assertIn("仅指定账号", guide)
            self.assertNotIn("群主、Bot 管理员及服务器授权账号可修改", guide)
        self.assertIn("全局别名", help_text(scheme, topic="alias", restricted=True))
        for topic in ("alias", "skill"):
            self.assertIn("仅指定账号", help_text(scheme, topic=topic, restricted=True))


class ParallelGroups(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / ".env"
        self.memory = GroupMemory(Path(directory.name) / "test.sqlite3")
        save_config(dict(ACTIVE, DEEPSEEK_API_KEY="sk-fake-deepseek-key-for-runtime-test", OPENAI_API_KEY="sk-fake-openai-key-for-runtime-test", OPENAI_MODEL="gpt-6.2-sol",
                         OPENAI_REASONING_EFFORT="high", STRONGHOLD_SIM_WORKERS="1",
                         QQ_COMMAND_SCHEME="slash_direct", OPENAI_SERVICE_TIER="default"), self.path)
        self.sends = []

    def runtime(self, index):
        policy = group_policies(ACTIVE)[index]
        runtime = RuntimeConfig(_Assistant, base_env={}, path=self.path,
                                group_prefix=policy.prefix, group_defaults=policy.defaults())
        self.addAsyncCleanup(runtime.aclose)
        return runtime

    def worker(self, group, answer, **kw):
        async def send(request):
            payload = json.loads(request.content)
            self.sends.append(payload)
            return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": {"message_id": 500+len(self.sends)}})
        return create_app(answer, allowed_groups=[str(group)], bot_qq=str(BOT), onebot_api_token=TOKEN,
                          onebot_post_secret=SECRET, transport=httpx.MockTransport(send),
                          service_store=self.memory, **kw)

    async def open(self, app):
        await self.enterAsyncContext(app.router.lifespan_context(app))
        return await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                                              base_url="http://test"))

    async def test_presets_persist_without_changes_leaking_in_either_direction(self):
        first, second = self.runtime(0), self.runtime(1)
        self.assertEqual(first.status()["model"], "gpt-6.2-sol")
        self.assertEqual(second.status()["model"], "deepseek-flash")
        self.assertEqual(second.status()["reasoning"], "high")
        self.assertEqual(second.status()["thinking"], "on")
        self.assertEqual(second.status()["mode"], "local")
        self.assertEqual(second.status()["jev"], "model")
        self.assertEqual(second.command_scheme.name, "slash_mention")
        await asyncio.gather(first.set("reasoning", "medium"), second.set("reasoning", "max"))
        self.assertEqual(self.runtime(0).status()["reasoning"], "medium")
        self.assertEqual(self.runtime(1).status()["reasoning"], "max")
        self.assertFalse(any("KEY" in k and k.startswith(PREFIX) for k in dotenv_values(self.path)))

    async def test_blocked_meter_does_not_block_peer_group(self):
        from stronghold.usage import provider_call
        started = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        original = TaskStore.meter

        def slow_meter(store, ticket, totals, **changes):
            if store.group == str(GROUP) and changes.get("inflight") == 1:
                loop.call_soon_threadsafe(started.set)
                release.wait(5)
            return original(store, ticket, totals, **changes)

        async def answer(question, group, user):
            async with provider_call() as usage:
                usage.record_response(model="fixture", input_tokens=1, output_tokens=2)
            return "答复"

        peer = self.worker(EXTRA, answer, task_memory=self.memory, config_user=str(CONTROLLER))
        app = self.worker(GROUP, answer, peer_apps=[peer], task_memory=self.memory)
        client = await self.open(app)
        with patch.object(TaskStore, "meter", slow_meter):
            try:
                await post_event(client, command_event("/ask 第一题"))
                await asyncio.wait_for(started.wait(), 2)
                await post_event(client, command_event("/ask 第二题", group_id=EXTRA))
                await asyncio.wait_for(peer.state.queue.join(), 2)
                self.assertEqual([s["group_id"] for s in self.sends], [EXTRA])
            finally:
                release.set()
            await asyncio.wait_for(app.state.queue.join(), 3)
        self.assertEqual([s["group_id"] for s in self.sends], [EXTRA, GROUP])

    async def test_independent_queues_and_message_ids(self):
        gate, started = asyncio.Event(), asyncio.Event()
        self.addCleanup(gate.set)
        calls = []

        async def answer(question, group, user):
            calls.append((question, group))
            if group == str(GROUP):
                started.set()
                await gate.wait()
            return "答复" + group

        peer = self.worker(EXTRA, answer, config_user=str(CONTROLLER))
        app = self.worker(GROUP, answer, peer_apps=[peer])
        client = await self.open(app)
        try:
            await post_event(client, command_event("/ask 第一题"))
            await asyncio.wait_for(started.wait(), 2)
            event = command_event("/ask 第二题", group_id=EXTRA)
            self.assertEqual((await post_event(client, event, **{"X-Signature": "bad"})).status_code, 403)
            await post_event(client, command_event("/ask 群外消息", group_id=99999999))
            await post_event(client, event)
            await post_event(client, event)
            await asyncio.wait_for(peer.state.queue.join(), 2)
            self.assertEqual(calls, [("第一题", str(GROUP)), ("第二题", str(EXTRA))])
            self.assertEqual([s["group_id"] for s in self.sends], [EXTRA])
        finally:
            gate.set()
        await app.state.queue.join()
        self.assertEqual([s["group_id"] for s in self.sends], [EXTRA, GROUP])
        self.memory.set_bot_service(str(EXTRA), False)
        for group in (EXTRA, GROUP):
            await post_event(client, command_event("/ask 复测", group_id=group, message_id=2))
        await app.state.queue.join()
        await peer.state.queue.join()
        self.assertEqual(calls[2:], [("复测", str(GROUP))])

    async def test_shared_skill_migration_and_delete_survive_restart(self):
        import sqlite3
        with sqlite3.connect(self.memory.path) as db:
            db.execute("DROP TABLE IF EXISTS shared_skill_preferences")
            db.execute("INSERT INTO group_skill_preferences VALUES ('a', '甲', '[1]')")
        first = GroupMemory(self.memory.path)
        self.assertEqual(first.skill_preferences("b"), {"甲": (1,)})
        first.save_skill_preference("b", "甲", (2, 3))
        self.assertEqual(self.memory.skill_preferences("a")["甲"], (2, 3))
        self.assertTrue(first.delete_skill_preference("c", "甲"))
        self.assertEqual(GroupMemory(self.memory.path).skill_preferences("a"), {})

    async def test_shared_alias_and_skill_writes_in_restricted_group(self):
        from stronghold.assistant import Assistant
        from stronghold.store import KnowledgeStore
        if not KnowledgeStore().skill_profiles("贝洛内", 1):
            self.skipTest("需要本地技能资料")
        bot = Assistant(object(), KnowledgeStore(), group_memory=self.memory, public_search=False)
        peer = self.worker(EXTRA, bot.answer, config_user=str(CONTROLLER), memory=bot)
        client = await self.open(self.worker(GROUP, bot.answer, memory=bot, peer_apps=[peer]))
        for user, role in [(MEMBER,"owner"), (CONTROLLER,"member")]:
            for cmd in ("/alias -set 新昵称 贝洛内", "/skill -set 新昵称 S1"):
                await post_event(client, command_event(cmd, group_id=EXTRA, user_id=user,
                    message_id=1000+len(self.sends), sender={"role":role}))
                await peer.state.queue.join()
            if user == MEMBER:
                self.assertFalse(self.memory.global_operator_aliases())
                self.assertFalse(self.memory.local_operator_aliases(str(EXTRA)))
                self.assertFalse(self.memory.skill_preferences(str(GROUP)))
        self.assertEqual(self.memory.global_operator_aliases()["新昵称"], "贝洛内")
        self.assertEqual(self.memory.skill_preferences(str(GROUP))["贝洛内"], (1,))

    async def test_role_cannot_change_model_or_bill_overrides(self):
        runtime = self.runtime(1)
        peer = self.worker(EXTRA, runtime.answer, configuration=runtime, config_user=str(CONTROLLER),
                           config_users=[str(MEMBER)], bot_admin_users=[str(MEMBER)],
                           task_memory=self.memory, command_scheme=runtime.command_scheme)
        client = await self.open(self.worker(GROUP, runtime.answer, peer_apps=[peer]))
        original = self.path.read_bytes()
        commands = ["/ask -model sol 问题", "/ask -reason high 问题", "/ask 问题 -preset sol",
                    "/ask -tier fast 问题", "/ask -provider deepseek 问题", "/ask -thinking on 问题",
                    '/config apply {"preset":"sol"}', "/config -reasoning high", "/config preset sol",
                    "/config model", "/config openai/gpt/6.2/sol/high"]
        mid = 0
        for role in ["member", "admin", "owner"]:
            for cmd in commands:
                mid += 1
                await post_event(client, command_event(cmd, group_id=EXTRA, message_id=mid, sender={"role": role}))
                await peer.state.queue.join()
                self.assertIn("仅限部署者", str(self.sends[-1]), cmd)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertIsNone(TaskStore(self.memory, str(BOT), str(EXTRA)).get(1))
        await post_event(client, command_event("/config -reasoning high", group_id=EXTRA,
                                               message_id=100, user_id=CONTROLLER, sender={"role": "member"}))
        await peer.state.queue.join()
        self.assertEqual(runtime.status()["reasoning"], "high")
        self.assertEqual(self.runtime(1).status()["reasoning"], "high")
        self.assertEqual(self.runtime(0).status()["model"], "gpt-6.2-sol")

    def test_cutover_archives_each_group_once_preserving_other_costs(self):
        from stronghold.usage import UsageTotals
        import sqlite3

        for group, amount in (("first", 8_000_000), ("second", 3_000_000)):
            self.memory.record_group_usage(group, UsageTotals(cost_nanos=amount,
                deepseek_cost_cny_nanos=120_000_000, jev_cost_nanos=70_000, calls=5, priced_calls=4))
        self.memory.archive_openai("previous")
        total = self.memory.record_group_usage("first", UsageTotals())
        self.assertEqual((total.cost_nanos, total.deepseek_cost_cny_nanos, total.jev_cost_nanos), (0,120_000_000,70_000))
        self.assertIn("OpenAI $0.0000", total.group_footer())
        self.memory.record_group_usage("first", UsageTotals(cost_nanos=1_000_000))
        self.memory.archive_openai("previous")
        self.assertEqual(self.memory.record_group_usage("first", UsageTotals()).cost_nanos, 1_000_000)
        self.assertEqual(self.memory.record_group_usage("second", UsageTotals()).cost_nanos, 0)
        with sqlite3.connect(self.memory.path) as db:
            self.assertEqual(dict(db.execute("SELECT group_id,cost_nanos FROM openai_usage_archive")),
                             {"first":8_000_000, "second":3_000_000})
