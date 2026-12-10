"""Regression checks for versioned covenant mechanics evidence."""

import json
import tempfile
import unittest
from pathlib import Path

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.covenant_mechanics import asks_about_devour_after_raid
from stronghold.group_memory import GroupMemory
from stronghold.providers import ModelTurn
from stronghold.store import KnowledgeStore


class CovenantMechanicsTests(unittest.IsolatedAsyncioTestCase):
    async def test_eat_fish_understands_egir_devour_without_inventing_victim(self):
        store = KnowledgeStore()
        if not store.operator_names():
            self.skipTest("需要当前版本的干员名册")

        class ProbeModel:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self):
                self.requests = []

            async def request(self, instructions, history, tools, **kwargs):
                self.requests.append((instructions, history[-1]["content"]))
                return ModelTurn("理解为幽灵鲨吞噬其他阿戈尔干员，被吞噬者还没有指定。", [], [])

        model = ProbeModel()
        app = Assistant(model, store, public_search=False, require_numeric_workflow=True)
        with capture_answer_receipt() as receipt:
            reply = await app.answer("幽灵鲨吃鱼", "fish-test", "member")
        self.assertIn("幽灵鲨吞噬其他阿戈尔干员", reply)
        self.assertIsNone(receipt.failure)
        [instructions, prompt] = model.requests[0]
        payload = json.loads(prompt.split("\n", 1)[1].rsplit("\n当前提问：\n", 1)[0])
        interpretation = payload["玩家用语解释"]
        self.assertEqual(interpretation["吞噬者候选"], ["幽灵鲨"])
        self.assertIn("未指明", interpretation["被吞噬者"])
        self.assertIn("前面的干员吞噬其他阿戈尔干员", interpretation["吃鱼"])
        self.assertIn("保留原话指代的干员", instructions)

    async def test_eat_fish_with_group_covenant_alias(self):
        store = KnowledgeStore()
        if not store.operator_names():
            self.skipTest("需要当前版本的干员名册")

        class ProbeModel:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self):
                self.prompts = []

            async def request(self, instructions, history, tools, **kwargs):
                self.prompts.append(history[-1]["content"])
                return ModelTurn("幽灵鲨吞噬其他阿戈尔干员。", [], [])

        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            memory.save_operator_alias("123", "鱼", "阿戈尔")
            model = ProbeModel()
            app = Assistant(model, store, group_memory=memory, public_search=False, require_numeric_workflow=True)
            self.assertEqual(app._operator_aliases("123").exact("鱼"), ("阿戈尔",))
            with capture_answer_receipt() as receipt:
                reply = await app.answer("幽灵鲨吃鱼", "123", "member")
            self.assertIsNone(receipt.failure)
            self.assertIn("幽灵鲨吞噬其他阿戈尔干员", reply)
            payload = json.loads(model.prompts[0].split("\n", 1)[1].rsplit("\n当前提问：\n", 1)[0])
            interpretation = payload["玩家用语解释"]
            self.assertEqual(interpretation["吞噬者候选"], ["幽灵鲨"])
            self.assertIn("其他阿戈尔干员", interpretation["吃鱼"])
            self.assertIn("未指明", interpretation["被吞噬者"])

    async def test_eat_fish_soup_does_not_receive_devour_interpretation(self):
        store = KnowledgeStore()
        class ProbeModel:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self):
                self.prompts = []

            async def request(self, instructions, history, tools, **kwargs):
                self.prompts.append(history[-1]["content"])
                return ModelTurn("这句话说的是鱼汤。", [], [])

        model = ProbeModel()
        app = Assistant(model, store, public_search=False)
        await app.answer("幽灵鲨吃鱼汤", "soup-test", "member")
        if model.prompts:
            self.assertNotIn("玩家用语解释", model.prompts[0])

    def test_retention_question_does_not_take_over_damage_comparisons(self):
        self.assertTrue(asks_about_devour_after_raid("突袭跳过去后还能吃到开战吞噬的加攻吗？"))
        self.assertFalse(asks_about_devour_after_raid("按真实站位仿真突袭后保留吞噬时，斯卡蒂的 DPS"))
        self.assertFalse(asks_about_devour_after_raid("序列Ⅱ中突袭还会保留阿戈尔吞噬吗？"))
        self.assertFalse(asks_about_devour_after_raid("规程 1.0.2 中突袭还会保留阿戈尔吞噬吗？"))

    async def test_raid_retains_the_opening_devour(self):
        store = KnowledgeStore()
        if store.status().get("patch") != "1.0.1":
            self.skipTest("需要规程 1.0.1 资料快照")

        class ProbeModel:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self):
                self.requests = []

            async def request(self, instructions, history, tools, **kwargs):
                self.requests.append((instructions, history[-1]["content"], tools))
                return ModelTurn("突袭后能保留开战吞噬给的最终加算攻击力和阻挡数。吞噬不会重算。", [], [])

        model = ProbeModel()
        app = Assistant(model, store, public_search=False, require_numeric_workflow=True)
        question = "阿戈尔干员如果因为突袭从原位离开的话，能不能吃到战斗开始前吃的其它阿戈尔干员的加成"
        with capture_answer_receipt() as receipt:
            reply = await app.answer(question, "test", "member")
        self.assertIn("保留开战吞噬", reply)
        self.assertIn("最终加算", reply)
        self.assertIn("阻挡数", reply)
        self.assertIn("吞噬不会重算", reply)
        self.assertIsNone(receipt.failure)
        [plan] = [event for event in receipt.trace if event["stage"] == "plan"]
        self.assertEqual(plan["required_calculators"], [])
        [(instructions, prompt, tools)] = model.requests
        self.assertNotIn("run_battle_experiment", {tool["name"] for tool in tools})
        self.assertIn("根据已核对的盟约机制", instructions)
        self.assertTrue(prompt.endswith(question))
        payload = json.loads(prompt.split("\n", 1)[1].rsplit("\n当前提问：\n", 1)[0])
        mechanics = payload["已核对的盟约机制"]
        self.assertEqual(mechanics["patch"], "1.0.1")
        self.assertTrue(mechanics["interaction"]["保留开战吞噬攻击力"])
        self.assertFalse(mechanics["interaction"]["按落点重算吞噬"])
        self.assertEqual(mechanics["verification"]["位移前后吞噬阻挡增量"], [2, 2])
