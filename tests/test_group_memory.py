import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

from stronghold.assistant import Assistant
from stronghold.group_memory import ContextSummary, GroupMemory
from stronghold.progress import capture_progress
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import Topic, TopicRouter
from stronghold.usage import UsageTotals


class ReferenceStore:
    def operator_names(self):
        return {"克莱门莎", "贝洛内", "水月", "浊心斯卡蒂"}

    def status(self):
        return {"available": True, "patch": "1.0.1"}

    def search(self, query, limit):
        return [{"title": "样例 PRTS", "text": "已核实资料", "revision": 1}]


class RecordingProvider:
    supports_web_search = False
    supports_public_search = False
    requires_tool_reasoning_replay = False

    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    async def request(self, instructions, history, tools, *, compact=False):
        self.requests.append((instructions, history, tools, compact))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        if asyncio.iscoroutine(response):
            response = await response
        if isinstance(response, ModelTurn):
            return response
        return ModelTurn(response, [], [])

    def tool_result(self, call_id, output):
        return {"type": "function_call_output", "call_id": call_id, "output": output}

    def main_payload(self, request_index=-1):
        _, messages, _, _ = self.requests[request_index]
        evidence = messages[-1]["content"].split("：\n", 1)[1].split("\n当前提问：\n", 1)[0]
        return json.loads(evidence)


class GroupMemoryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "memory.sqlite3"
        self.memory = GroupMemory(self.path)

    def assistant(self, provider, memory=None):
        return Assistant(provider, ReferenceStore(), public_search=False, group_memory=memory or self.memory)

    async def test_explicit_context_modes_and_group_boundaries(self):
        old = self.memory.add_exchange("1", 1, "101", "stronghold", "水月只打大体型", "四个目标")
        other = self.memory.add_exchange("1", 1, "102", "stronghold", "贝洛内打一只敌人", "另一个目标")
        self.memory.bind_reply("1", other, "765")
        provider = RecordingProvider("继续", "继续他人的问题", "单算")
        assistant = self.assistant(provider)
        self.assertIn("找不到", await assistant.answer("那换成300呢", "2", "101",context_mode="follow"))
        self.assertIn("找不到", await assistant.answer("那换成300呢", "1", "103",context_mode="follow"))
        self.assertFalse(provider.requests)
        await assistant.answer("那换成300呢", "1", "101", context_mode="follow")
        self.assertIn("水月", str(provider.main_payload()["本轮承接的问答"]))
        await assistant.answer("那换成400呢", "1", "101", context_mode="follow", reply_message_id="765")
        self.assertIn("贝洛内", str(provider.main_payload()["本轮承接的问答"]))
        await assistant.answer("克莱门莎伤害", "1", "101", context_mode="fresh", reply_message_id="765")
        self.assertNotIn("本轮承接的问答", provider.main_payload())
        self.assertFalse(provider.main_payload()["当前群最近问答"])
        parent_ids = [self.memory.direct_parent("1",1,x.id) for x in self.memory.recent_exchanges("1",1,limit=3)]
        self.assertEqual([x.id if x else None for x in parent_ids], [old, other, None])

    async def test_model_standalone_drops_unrelated_history_after_routing(self):
        self.memory.add_exchange("1",1,"101","stronghold","火陈只打大体型","上题用500炎")
        route = RecordingProvider(json.dumps(dict(topic="stronghold", profile="mechanics", paths=["lookup"],
            followup=False, reference_id=None, damage_model="L1", compare=False, compare_targets=False,
            sweep=False, equal_damage=False, all_leaders=False, aggregate_leaders=False, review_conditions=False)))
        main = RecordingProvider("雪猎的答复")
        assistant = self.assistant(main)
        assistant.router = TopicRouter(mode="model", model_primary=route)
        await assistant.answer("雪猎400谢400精准会限伤吗", "1","101")
        self.assertIn("大体型", str(route.requests[0][1]))
        self.assertNotIn("大体型", str(main.requests[-1][1]))
        self.assertNotIn("500炎", str(main.requests[-1][1]))

    def test_resume_migrates_existing_contexts_and_keeps_new_numbers_monotonic(self):
        self.memory.add_exchange("1", 1, "101", Topic.STRONGHOLD.value, "第一段的问题", "第一段的答案")
        self.memory.start_context("1", "101")
        self.memory.add_exchange("1", 2, "101", Topic.STRONGHOLD.value, "第二段的问题", "第二段的答案")
        with closing(sqlite3.connect(self.path)) as legacy, legacy:
            legacy.execute("DROP TABLE active_contexts")

        migrated = GroupMemory(self.path)
        self.assertEqual(migrated.list_contexts("1"), (
            2, [ContextSummary(2, "第二段的问题"), ContextSummary(1, "第一段的问题")],
        ))
        self.assertTrue(migrated.resume_context("1", 1))
        reopened = GroupMemory(self.path)
        self.assertEqual(reopened.context_number("1"), 1)
        self.assertEqual(reopened.recent_exchanges("1", 1)[0].answer, "第一段的答案")
        self.assertEqual(reopened.start_context("1", "102"), 3)
        self.assertTrue(reopened.resume_context("1", 2))
        self.assertEqual(reopened.recent_exchanges("1", 2)[0].answer, "第二段的答案")
        self.assertEqual(reopened.list_contexts("1", limit=2), (
            2, [ContextSummary(3, None), ContextSummary(2, "第二段的问题")],
        ))
        self.assertEqual(reopened.list_contexts("1", before=2, limit=2), (2, [ContextSummary(1, "第一段的问题")]))

    def test_other_groups_cannot_see_or_activate_contexts_they_do_not_have(self):
        self.memory.start_context("1", "101")
        self.memory.add_exchange("1", 2, "101", Topic.STRONGHOLD.value, "其他群内容", "其它答案")
        self.assertFalse(self.memory.resume_context("2", 2))
        self.assertEqual(self.memory.list_contexts("2"), (1, [ContextSummary(1, None)]))
        self.assertEqual(self.memory.context_number("1"), 2)

    def test_migrates_existing_group_cost_without_pricing_historical_jev_calls(self):
        with closing(sqlite3.connect(self.path)) as legacy, legacy:
            legacy.execute("DROP TABLE group_model_usage")
            legacy.execute("""
                CREATE TABLE group_model_usage (
                    group_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, cost_nanos INTEGER NOT NULL,
                    calls INTEGER NOT NULL, priced_calls INTEGER NOT NULL, jev_calls INTEGER NOT NULL,
                    cache_details_missing INTEGER NOT NULL
                )
            """)
            legacy.execute("INSERT INTO group_model_usage VALUES ('1', '2026-12-09T00:00:00+00:00', 5000000, 3, 2, 1, 0)")

        migrated = GroupMemory(self.path)
        total = migrated.record_group_usage("1", UsageTotals(jev_calls=1, jev_cost_nanos=23_436, jev_priced_calls=1))
        self.assertEqual((total.cost_nanos, total.calls, total.priced_calls), (5_000_000, 3, 2))
        self.assertEqual((total.jev_cost_nanos, total.jev_calls, total.jev_priced_calls), (23_436, 2, 1))
        self.assertEqual(total.group_footer(), "本群累计 OpenAI $0.0050 · DeepSeek ￥0.00 · Jev $0.000023 · 本期待核 2 次")

    async def test_cross_member_reply_resumes_after_restart_and_reset_only_archives_dialogue(self):
        first = self.assistant(RecordingProvider(
            "旧讨论条件为阿戈尔 300 层。", '{"title":"克莱门莎选牌记录","body":"终极模拟实测记录。"}',
        ))
        await first.answer("克莱门莎带灵巧怎么打？", "1", "101")
        note = await first.remember("克莱门莎选牌实测 https://prts.wiki/w/克莱门莎", "1", "101")
        new_store = GroupMemory(self.path)
        routing_provider = RecordingProvider("延续该条件。", "继续新讨论。", "独立的另一个群。")
        restarted = self.assistant(routing_provider, new_store)

        self.assertEqual(await restarted.answer("克莱门莎的情况呢？", "1", "102"), "延续该条件。")
        payload = routing_provider.main_payload()
        self.assertIn("阿戈尔 300 层", str(payload["当前群最近问答"]))
        self.assertEqual(payload["当前群最近问答"][0]["提问者"], "其他群成员")
        self.assertNotIn("本轮承接的问答", payload)
        self.assertIn("群友投稿，未核验", str(payload["相关群友投稿（待核验）"]))
        self.assertNotIn("101", str(payload["相关群友投稿（待核验）"]))

        self.assertEqual(await restarted.start_group_context("1", "102"), 2)
        await restarted.answer("克莱门莎的情况呢？", "1", "102")
        payload = routing_provider.main_payload()
        self.assertEqual(payload["当前群最近问答"], [])
        self.assertEqual(payload["当前群相关旧问答"], [])
        self.assertEqual(payload["相关群友投稿（待核验）"][0]["记录"], note.id)
        self.assertEqual(len(new_store.recent_exchanges("1", 1)), 2)
        self.assertEqual(new_store.recent_exchanges("1", 2)[0].answer, "继续新讨论。")

        await restarted.answer("克莱门莎的情况呢？", "2", "102")
        self.assertEqual(routing_provider.main_payload()["相关群友投稿（待核验）"], [])
        self.assertEqual(routing_provider.main_payload()["当前群最近问答"], [])

    async def test_retrieves_relevant_archived_turns_within_active_context(self):
        self.memory.add_exchange("1", 1, "11", Topic.STRONGHOLD.value, "克莱门莎的精准狙击镜", "上一次试验的数据")
        self.memory.add_exchange("1", 1, "11", Topic.ARKNIGHTS_NUMERIC.value, "精准狙击镜", "普通关卡记录")
        self.memory.add_exchange("2", 1, "12", Topic.STRONGHOLD.value, "精准狙击镜", "不同群保密记录")
        for index in range(8):
            self.memory.add_exchange("1", 1, "13", Topic.STRONGHOLD.value, f"部署波次{index}", "当前波次")

        provider = RecordingProvider("找到旧记录。")
        await self.assistant(provider).answer("精准狙击镜是什么？", "1", "14")
        payload = provider.main_payload()
        self.assertEqual(len(payload["当前群最近问答"]), 3)
        earlier = payload["当前群相关旧问答"]
        self.assertEqual([row["当时回复"] for row in earlier], ["上一次试验的数据"])
        self.assertEqual(len(GroupMemory(self.path).recent_exchanges("1", 1, 20)), 11)

    async def test_interleaved_followup_uses_own_history_for_jev_retrieval_and_main_model(self):
        first_author = "100000001"
        other_author = "100000002"
        original = "卫戍协议克莱门莎的攻击是多少？"
        answer_id = self.memory.add_exchange("1", 1, first_author, Topic.STRONGHOLD.value, original, "原先的条件。")
        for question in ("贝洛内的攻击是多少？", "水月的生命值是多少？", "红蒂的攻击是多少？"):
            self.memory.add_exchange("1", 1, other_author, Topic.STRONGHOLD.value, question, "别人的条件。")

        jev_states = []

        def classify(request):
            jev_states.append(json.loads(request.content)["state"])
            return httpx.Response(200, json={"answers": {"topic": {
                "type": "choice", "choice": "stronghold", "confidence": 0.99,
                "probabilities": {topic.value: (1 if topic is Topic.STRONGHOLD else 0) for topic in Topic},
            }}})

        router = TopicRouter("test-key", transport=httpx.MockTransport(classify))
        self.addAsyncCleanup(router.aclose)
        provider = RecordingProvider("已按自己的条件计算。", "请补充计算对象。", "已按贝洛内的条件计算。")
        store = ReferenceStore()
        assistant = Assistant(provider, store, public_search=False, router=router, group_memory=self.memory)
        followup = "那换防御500呢？"
        with patch.object(store, "search", wraps=store.search) as search:
            self.assertEqual(await assistant.answer(followup, "1", first_author), "已按自己的条件计算。")
            self.assertEqual(search.call_args.args[0], f"{followup} {original}")
            self.assertEqual(await assistant.answer(followup, "1", "100000003"), "请补充计算对象。")
            self.assertEqual(search.call_args.args[0], followup)
            named_followup = "我说的是 B 刚才贝洛内那题，改成500防御。"
            self.assertEqual(await assistant.answer(named_followup, "1", first_author), "已按贝洛内的条件计算。")
            self.assertEqual(search.call_args.args[0], named_followup + " 贝洛内的攻击是多少？")

        self.assertEqual(jev_states[0]["previous_question"], original.replace("？", "?"))
        self.assertNotIn("previous_question", jev_states[1])
        payload = provider.main_payload(0)
        anchor = payload["本轮承接的问答"]
        self.assertEqual((anchor["答复编号"], anchor["提问者"], anchor["问题"]), (answer_id, "当前提问者", original))
        self.assertEqual({row["提问者"] for row in payload["当前群最近问答"]}, {"其他群成员"})
        self.assertNotIn("本轮承接的问答", provider.main_payload(1))
        self.assertEqual(jev_states[2]["previous_question"], "贝洛内的攻击是多少?")
        self.assertTrue(jev_states[2]["explicit_reference"])
        self.assertEqual(provider.main_payload(2)["本轮承接的问答"]["提问者"], "其他群成员")
        for author in (first_author, other_author):
            self.assertNotIn(author, str(payload))
            self.assertNotIn(author, str(jev_states))

        clarification = await assistant.answer("我说的是 B 刚才那个问题。", "1", first_author)
        self.assertIn("哪条问答", clarification)
        self.assertEqual(len(provider.requests), 3)

    async def test_explicit_answer_number_is_limited_to_the_active_discussion(self):
        reference = self.memory.add_exchange("1", 1, "102", Topic.STRONGHOLD.value, "贝洛内的防御是多少？", "原先的条件。")
        provider = RecordingProvider("接着已选的答复。")
        assistant = self.assistant(provider)
        followup = f"按 Response#{reference}，敌人防御换成500。"
        self.assertEqual(await assistant.answer(followup, "1", "101"), "接着已选的答复。")
        self.assertEqual(provider.main_payload()["本轮承接的问答"]["答复编号"], reference)
        self.assertIn("找不到", await assistant.answer(followup, "2", "101"))
        await assistant.start_group_context("1", "101")
        self.assertIn("找不到", await assistant.answer(followup, "1", "101"))
        self.assertEqual(len(provider.requests), 1)

    async def test_note_fallback_preserves_source_and_can_be_removed_only_by_author_or_admin(self):
        provider = RecordingProvider(TimeoutError(), '{"title":"副题","body":"整理后的正文。"}')
        assistant = self.assistant(provider)
        original = "精准狙击镜中心距严格大于三格。观察记录见 https://prts.wiki/index.php?oldid=458387"
        local = await assistant.remember(original, "1", "100")
        self.assertEqual(local.source_urls, ("https://prts.wiki/index.php?oldid=458387",))
        self.assertEqual(local.original_text, original)
        self.assertFalse(local.organized)
        self.assertEqual(local.body, original)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        repeated = await assistant.remember(original, "1", "101")
        self.assertEqual(repeated.id, local.id)
        self.assertEqual(repeated.author_id, "100")
        self.assertEqual(len(provider.requests), 1)
        self.assertTrue(all(not call[2] and call[3] for call in provider.requests))
        self.assertEqual(await assistant.forget_memory("2", "100", local.id, admin=True), "missing")
        self.assertEqual(await assistant.forget_memory("1", "101", local.id), "forbidden")
        self.assertEqual(await assistant.forget_memory("1", "101", local.id, admin=True), "deleted")
        self.assertEqual(await assistant.memory_notes("1", "精准狙击镜"), [])

    async def test_direct_concurrent_members_wait_for_same_group_answer_to_commit(self):
        first_started = asyncio.Event()
        release_first = asyncio.Event()

        async def delayed():
            first_started.set()
            await release_first.wait()
            return "第一条回帖。"

        provider = RecordingProvider(delayed(), "第二条回帖。")
        assistant = self.assistant(provider)
        first = asyncio.create_task(assistant.answer("克莱门莎带灵巧怎么打？", "1", "101"))
        await first_started.wait()
        second = asyncio.create_task(assistant.answer("克莱门莎的情况呢？", "1", "102"))
        await asyncio.sleep(0)
        self.assertEqual(len(provider.requests), 1)
        release_first.set()
        self.assertEqual(await asyncio.gather(first, second), ["第一条回帖。", "第二条回帖。"])
        self.assertIn("第一条回帖。", str(provider.main_payload()["当前群最近问答"]))

    async def test_emits_retrieval_and_real_calculation_progress(self):
        stages = []

        async def record(stage):
            stages.append(stage)

        provider = RecordingProvider(
            ModelTurn("", [ToolCall("compare_skill_timing", '{"ammo_duration_s":40,"rounds":2}', "timing")], []),
            "已完成对轴计算。",
        )
        with capture_progress(record):
            reply = await self.assistant(provider).answer("卫戍协议里红蒂怎么对轴，弹药 40 秒？", "1", "101")
        self.assertEqual(reply, "已完成对轴计算。")
        self.assertEqual(stages, ["retrieving", "round:1", "calculating", "tool_finished", "round:2"])
