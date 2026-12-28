import json
import os
import tempfile
import unittest
from pathlib import Path

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BattleEngine, BATTLE_NAME
from stronghold.group_memory import GroupMemory
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import AnalysisIntent, AnalysisProfile, RoutingMode, RouteResult, Topic, Work
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore


class ModelRouter:
    mode = RoutingMode.MODEL

    async def route(self, question, **kwargs):
        return RouteResult(Topic.STRONGHOLD, AnalysisProfile.MECHANICS,
            AnalysisIntent(Work.LOOKUP, "L1", question.endswith("呢"), False, False, False, False,
                           True, False, False, None, ("battle_damage",),
                           (Work.LOOKUP, Work.CALCULATION, Work.BATTLE)))


class Planner:
    supports_web_search = requires_tool_reasoning_replay = False

    def __init__(self):
        self.prompts = []

    def tool_result(self, call_id, output):
        return dict(call_id=call_id, output=output)

    async def request(self, instructions, history, tools, **kwargs):
        self.prompts.append(instructions + str(history))
        if len(self.prompts) == 1:
            plans = []
            for main, extra in [(False, ["灵知", "极光", "雪猎", "锏"]),
                                (True, ["复奏", "伺夜", "奥斯塔", "极光"])]:
                units = [dict(name="贝洛内", skill=2, items=["变形同构体", "进阶谢拉格不融冰"])]
                units.extend(dict(name=n) for n in ["初雪", "忍冬", "拉普兰德"] + extra)
                plans.append(dict(label="乙" if main else "甲", units=units, focus=["贝洛内"],
                                  layers={"叙拉古": 888, "谢拉格": 321, "迅捷": 999}))
            args = dict(plans=plans, target=dict(kind="round15_profile"), time_s=45, trials=1)
            return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(args), "duo")], [])
        if len(self.prompts) == 2:
            return ModelTurn("八人只能6谢拉格＋3叙拉古。", [], [])
        return ModelTurn("六叙三谢可行，贝洛内 S1，按各领袖实际伤害除以45战斗秒。", [], [])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class LineupPreferences(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        load_config()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory = GroupMemory(Path(tmp.name) / "m.db")
        self.provider = Planner()
        self.bot = Assistant(self.provider, KnowledgeStore(), router=ModelRouter(), public_search=False,
                             require_numeric_workflow=True, group_memory=self.memory,
                             battle_engine=BattleEngine.configured(), allow_python=True)

    async def test_empty_group_and_two_real_boards(self):
        self.memory.save_skill_preference("other", "贝洛内", (1,))
        with capture_answer_receipt() as receipt:
            answer = await self.bot.answer("321谢拉格 888叙拉古 满迅捷的谢拉格转贝洛内DPS是多少", "g", "a")
        event = next(e for e in receipt.trace if e.get("tool") == BATTLE_NAME)
        self.assertTrue(event.get("comparison_accepted"), str(event)[:300])
        with self.subTest("默认技能"):
            self.assertEqual(event["skills"]["贝洛内"], [1])
        with self.subTest("主盟约"):
            self.assertIn("6叙拉古", self.provider.prompts[0])
        with self.subTest("已实测的组合不能说不可行"):
            self.assertIn("六叙三谢可行", answer)
        self.assertEqual(self.memory.skill_preferences("g")["贝洛内"], (1,))

    def test_preference_yields_to_explicit_counts_and_ambiguous_scenarios(self):
        from stronghold.lineup_defaults import carry_lineup
        def read(q, actor="贝洛内", current=None):
            return carry_lineup(q, {actor}, self.bot.battle_engine.root, current or q)
        q = "432谢拉格999叙拉古满迅捷的谢拉格转贝洛内"
        base = read(q)
        self.assertEqual(base.label, "6叙拉古＋3谢拉格")
        self.assertEqual(len(base.witness), 8)
        self.assertEqual(base.fixed_layers(q), {"谢拉格": (432, None), "叙拉古": (999, None)})
        reverse = read(q + "六谢三叙呢", current="六谢三叙呢")
        self.assertEqual(reverse.label, "6谢拉格＋3叙拉古")
        self.assertEqual(reverse.fixed_layers(q)["叙拉古"], (999, 3))
        self.assertEqual(read("荒芜拉普兰德转维", "荒芜拉普兰德").label, "6叙拉古＋3维多利亚")
        self.assertIsNone(read("贝洛内转谢还是转维"))
        self.assertIsNone(read("锏转叙", "锏"))
        self.assertIsNone(read("贝洛内不转谢"))
        self.assertEqual(base.fixed_layers("贝洛内转谢 300/500叙拉古"), {})

    async def test_short_group_followup(self):
        self.memory.add_exchange("g", 1, "a", "stronghold", "700叙229迅捷的贝洛内和火陈谁强", "贝洛内S2")
        ref = self.memory.add_exchange("g", 1, "b", "stronghold", "321谢拉格 888叙拉古 满迅捷的谢拉格转贝洛内DPS是多少", "6谢3叙")
        with capture_answer_receipt() as receipt:
            await self.bot.answer("六叙三谢呢", "g", "a")
        self.assertIn(ref, [e.get("exchange_id") for e in receipt.trace if e["stage"] == "followup_reference"])
        self.assertIn("888叙拉古", self.provider.prompts[0])


class SupportDefaults(unittest.TestCase):
    def test_player_conditions_and_followups(self):
        from stronghold.lineup_defaults import chongyue_support
        from stronghold.operator_aliases import OperatorAliases
        from stronghold.skill_selection import player_skill_choices
        aliases = OperatorAliases(("重岳", "冻河"))
        prefs = {"重岳": (1,), "冻河": (3, 2)}

        def paired(question, *history):
            return chongyue_support({"重岳"}, player_skill_choices(question, aliases, previous_questions=history),
                                    prefs, tuple(map(aliases.expand, history)), aliases.expand(question))

        self.assertTrue(paired("重岳输出怎么样"))
        self.assertFalse(paired("重岳S3输出怎么样"))
        self.assertFalse(paired("重岳没有冻合"))
        self.assertFalse(paired("那400层呢", "重岳不带冻河"))
        self.assertTrue(paired("加上冻河", "重岳不带冻河"))
        self.assertFalse(paired("重岳配冻合3"))
        self.assertFalse(paired("重岳不带辅助"))
        self.assertFalse(chongyue_support({"火陈"}, {}, prefs, (), "火陈"))
        self.assertEqual(player_skill_choices("重岳配冻合2", aliases), {"冻河": (2,)})
        self.assertEqual(player_skill_choices("冻合200迅捷", aliases), {})


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class SupportFlow(unittest.IsolatedAsyncioTestCase):
    async def test_request_scoped_support_in_real_battle(self):
        load_config()

        class Team(Planner):
            async def request(self, instructions, history, tools, **kwargs):
                self.prompts.append(instructions + str(history))
                if len(self.prompts) == 1:
                    units = [{"name": "重岳", "skill": 1}, {"name": "冻河", "skill": 2}, {"name": "陨星"}]
                    args = dict(plans=[dict(label="主队", units=units, focus=["重岳"], layers={"迅捷": 230})],
                                target=dict(kind="round15_profile"), time_s=45, trials=1)
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(args), "pair")], [])
                return ModelTurn("重岳与冻河同队，见实算面板。", [], [])

        with tempfile.TemporaryDirectory() as tmp:
            memory = GroupMemory(Path(tmp) / "m.db")
            memory.save_skill_preference("other", "冻河", (3, 2))
            memory.save_skill_preference("other", "重岳", (1,))
            provider = Team()
            bot = Assistant(provider, KnowledgeStore(), router=ModelRouter(), public_search=False,
                            require_numeric_workflow=True, group_memory=memory,
                            battle_engine=BattleEngine.configured(), allow_python=True)
            with capture_answer_receipt() as receipt:
                await bot.answer("230迅捷重岳伤害怎么样", "g", "a")
            self.assertTrue("默认将冻河 S2 编入同队" in provider.prompts[0])
            event = next(e for e in receipt.trace if e.get("tool") == BATTLE_NAME)
            self.assertEqual(event["skills"]["冻河"], [2])
            self.assertTrue(any("冻河 S2 已触发重岳" in prompt for prompt in provider.prompts[1:]))
            self.assertEqual(memory.skill_preferences("g")["冻河"], (3, 2))
