import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from stronghold.assistant import Assistant
from stronghold.clementia_analysis import prepare_round15_tradeoff
from stronghold.group_memory import ContextSummary, GroupMemory
from stronghold.progress import capture_progress
from stronghold.providers import ModelTurn
from stronghold.routing import Topic


class ReferenceStore:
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
        return ModelTurn(response, [], [])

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

        provider = RecordingProvider("已完成伤害计算。")
        with capture_progress(record), patch(
            "stronghold.assistant.prepare_round15_tradeoff", side_effect=lambda layers: prepare_round15_tradeoff(layers, trials=3),
        ):
            reply = await self.assistant(provider).answer("玩阿戈尔找40灵巧还是找进阶克莱门莎？", "1", "101")
        self.assertEqual(reply, "已完成伤害计算。")
        self.assertEqual(stages, ["retrieving", "calculating", "reasoning"])
