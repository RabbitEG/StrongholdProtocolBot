"""Verify observable-based planning, evidence checks and bounded route corrections."""
import json
from pathlib import Path
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import TopicRouter
from tests.test_assistant import SampleStore, TracingProvider
from tests.test_damage_goal import route


def call(name, **kwargs):
    return ModelTurn("", [ToolCall(name, json.dumps(kwargs), name)], [])


def reply(text="已核对各项结果。"):
    return ModelTurn(text, [], [])


class MetricRouting(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, question, decision, *turns, engine=False):
        self.classifier = TracingProvider(decision if isinstance(decision, list) else [decision])
        self.provider = TracingProvider([*turns, reply(), reply(), reply()])
        router = TopicRouter(mode="model", model_primary=self.classifier)
        self.addAsyncCleanup(router.aclose)
        app = Assistant(self.provider, SampleStore(), router=router, public_search=False,
                        require_numeric_workflow=True, allow_python=True,
                        battle_engine=BattleEngine(Path("."), Path("node")) if engine else None)
        with capture_answer_receipt() as receipt:
            self.result = await app.answer(question, "g", "u")
        self.trace = receipt.trace
        self.plans = [e for e in self.trace if e["stage"] == "plan"]
        self.toolsets = [{t["name"] for t in req["tools"]} for req in self.provider.requests]
        self.verified = any(e["stage"] == "verified_answer" for e in self.trace)

    async def test_timing_comparison_misclassified_as_battle(self):
        q = "对魔王、浊心斯卡蒂和克莱门莎三人的技能轴，比较25秒和40秒弹药窗，哪个组合在技能时间内覆盖更久？"
        calls = [ToolCall("compare_skill_timing", '{"ammo_duration_s":%d,"rounds":2}' % w, str(w))
                 for w in (25, 40)]
        await self.run_case(q, route("battle", profile="decision", compare=True),
                            ModelTurn("", calls, []), reply("25秒窗口中，红蒂覆盖19秒，魔王17秒。"), engine=True)
        self.assertEqual(sum(e.get("success", False) for e in self.trace if e.get("tool")=="compare_skill_timing"), 2)
        self.assertTrue(self.verified, self.plans)
        self.assertFalse(self.plans[0]["all_leaders"])

    async def test_union_requires_a_measured_union_and_reuses_the_same_round(self):
        q = "两位辅助轮流开，有一位在场就算，能管多少秒？"
        d = route("battle", objectives=["union"])
        wrong = call("calculate_python", code="result={'cases':[dict(conditions={'a':1},metric='overlap',value=8,unit='秒')]}")
        good = call("calculate_python", code="""windows=[(0,5),(4,8)]
seconds=sum(any(a<=x<b for a,b in windows) for x in range(10))
result={'cases':[{'conditions':{'windows':windows},'value':seconds,'metric':'union','unit':'秒','active_s':10,'sources':['甲','乙']}]}""")
        await self.run_case(q,d,wrong,good,reply("10 秒内至少一人覆盖 8 秒。"))
        self.assertIn("待补指标",str(self.provider.requests[1]["history"]))
        self.assertIn("8 秒",self.result)
        self.assertTrue(self.verified, self.trace)
        self.assertFalse(any(BATTLE_NAME in items for items in self.toolsets))
        await self.run_case(q,d,wrong)
        self.assertFalse(self.verified)
        self.assertEqual(self.result,"已核对各项结果。")

    async def test_mixed_goal_never_verified_from_timing_only(self):
        await self.run_case("技能重叠多久，整场总伤多少？",route("timing",objectives=["overlap","battle_damage"]),
                            call("compare_skill_timing",ammo_duration_s=40),engine=True)
        self.assertEqual(self.plans[0]["goal"],"battle")
        self.assertFalse(self.verified)

    async def test_python_with_engine_keeps_metric_state(self):
        await self.run_case("两人技能重叠多久？",route("timing",objectives=["overlap"]),
                            call("calculate_python",code="result={'cases':[{'conditions':{'start':3},'metric':'overlap','value':8-3,'unit':'秒'}]}"),
                            reply("重叠 5 秒。"),engine=True)
        self.assertTrue(self.verified,self.result)

    async def test_event_count_requires_counts_not_seconds(self):
        q="还要几次有效事件？"
        decision=route("events",objectives=["event_count"])
        await self.run_case(q,decision,call("calculate_sp_readiness",recovery_type="natural",required_sp=6,current_sp=2))
        self.assertFalse(self.verified)
        await self.run_case(q,decision,call("calculate_sp_readiness",recovery_type="on_attack",required_sp=6,current_sp=2))
        self.assertTrue(self.verified,self.trace)

    async def test_review_uses_original_question_preserves_reads_and_cannot_repeat(self):
        await self.run_case("空弦还差4点，攻回要打几次？",
                            [route("lookup"), route("events",objectives=["event_count"])],
                            call("search_reference",query="攻击回复"),
                            call("review_goal",work="events",reason="问次数，需要按规则推导"),
                            call("calculate_sp_readiness",recovery_type="on_attack",required_sp=6,current_sp=2),
                            reply("还需要4次。"))
        self.assertEqual([p["goal"] for p in self.plans],["lookup","events"])
        self.assertTrue(self.verified,self.trace)
        self.assertIn("review_goal",self.toolsets[0])
        self.assertNotIn("review_goal",self.toolsets[-1])
        self.assertIn("还差4点",json.loads(self.classifier.requests[1]["history"][0]["content"])["current_question"])
        self.assertIn("38 技力", str(self.provider.requests[2]["history"]))
        self.assertEqual(len(self.classifier.requests),2)

    async def test_rejected_review_cannot_waive_battle_results(self):
        await self.run_case("全场总伤多少？",[route("battle"),route("battle")],
                            call("review_goal",work="timing",reason="只给技能时间"),
                            call("calculate_sp_readiness",recovery_type="natural",required_sp=6,current_sp=2),engine=True)
        self.assertEqual(len(self.plans),1)
        self.assertFalse(self.verified)
