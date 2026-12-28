"""Different people measured simultaneously, versus different treatments."""
import json
import os
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BattleEngine, BATTLE_NAME
from stronghold.battle_scope import BattleScope
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_layout import capture_report
from stronghold.routing import AnalysisIntent, AnalysisProfile, RoutingMode, RouteResult, Topic, Work
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore


class Router:
    mode = RoutingMode.MODEL

    async def route(self, question, **kwargs):
        return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION,
            AnalysisIntent(Work.BATTLE, "L1", False, True, False, False, False,
                           True, False, False, None, ("battle_damage",),
                           (Work.BATTLE, Work.CALCULATION, Work.LOOKUP)))


class Provider:
    supports_web_search = requires_tool_reasoning_replay = False

    def __init__(self, args):
        self.args = args
        self.count = 0

    def tool_result(self, call_id, output):
        return dict(call_id=call_id, output=output)

    async def request(self, instructions, history, tools, **kwargs):
        self.count += 1
        if self.count == 1:
            return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(self.args), "test")], [])
        return ModelTurn("按同场每位干员对领袖的累计伤害分别统计，见表。", [], [])


class PerActorTests(unittest.TestCase):
    def test_complete_requires_each_subject_in_each_state(self):
        scope = BattleScope({}, individuals=("甲","乙"))
        roster = [dict(name="甲", uid="a"), dict(name="乙", uid="b")]
        fights = [dict(target=k, units={u:dict(first_deploy_s=0, leader_damage=10) for u in ("a","b")})
                  for k in ("one","two")]
        plan = dict(focus=["a","b"], roster=roster, points=[dict(complete=True,fights=fights)])
        data = dict(metric="leader_damage", targets={"one":{},"two":{}}, plans=[plan], complete=True)
        self.assertTrue(scope.measured_together(data))
        fights[-1]["units"]["b"]["first_deploy_s"] = None
        self.assertFalse(scope.measured_together(data))
        fights[-1]["units"]["b"]["first_deploy_s"] = 0
        plan["focus"].pop()
        self.assertFalse(scope.measured_together(data))
        plan["focus"].append("b")
        fights.pop()
        self.assertFalse(scope.measured_together(data))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class PersonalDamageFlow(unittest.IsolatedAsyncioTestCase):
    async def test_three_actors_one_plan(self):
        load_config()
        people = ["荒芜拉普兰德","贝洛内","斥罪"]
        units = [dict(name=name, slot=str(i)) for i,name in enumerate(people)]
        plan = dict(label="同场", units=units, focus=["0","1","2"], layers={"叙拉古":350})
        provider = Provider(dict(plans=[plan], target=dict(kind="round15_profile"), time_s=45, trials=1))
        bot = Assistant(provider, KnowledgeStore(), router=Router(), public_search=False,
                        require_numeric_workflow=True, battle_engine=BattleEngine.configured(), allow_python=True)
        with capture_answer_receipt() as receipt, capture_report(True) as report:
            await bot.answer("350叙下，荒芜拉普兰德、贝洛内、斥罪伤害都怎么样", "g", "a")
        event = next(e for e in receipt.trace if e.get("tool") == BATTLE_NAME)
        self.assertTrue(event.get("comparison_accepted"), str(event)[:400])
        self.assertFalse(receipt.failure)
        self.assertTrue(any(e["stage"] == "verified_answer" for e in receipt.trace))
        table = next(c for c in report.components.values() if c.get("kind") == "table"
                     and all(any(n in h for h in c["headers"]) for n in people))
        self.assertEqual(len(table["rows"]), 15)
        self.assertEqual(len(table["headers"]), 4)


class DeliveryDecisions(unittest.IsolatedAsyncioTestCase):
    async def deliver(self, *turns):
        from tests.test_assistant import TracingProvider, SampleStore
        provider = TracingProvider(turns)
        bot = Assistant(provider, SampleStore(), router=Router(), public_search=False,
                        require_numeric_workflow=True, allow_python=True)
        with capture_answer_receipt() as receipt, capture_report(True) as report:
            answer = await bot.answer("甲命中两次和乙命中三次，单次都为50，各多少？", "g", "u")
        self.assertNotIn("未完成工具核验", answer)
        return answer, receipt, report, provider.requests

    @staticmethod
    def calculated():
        code = "result = {'甲':2*50, '乙':3*50}"
        return ModelTurn("", [ToolCall("calculate_python", json.dumps({"code":code}), "a")], [])

    @staticmethod
    def report(completion):
        fields = dict(title="命中对照", conclusion="甲合计100，乙合计150。", blocks=[], completion=completion)
        return ModelTurn(json.dumps(fields), [], [])

    async def test_model_answers_with_different_tool_despite_battle_route(self):
        answer, receipt, report, calls = await self.deliver(self.calculated(), self.report("answered"))
        self.assertEqual(len(calls), 2)
        self.assertTrue(any(e.get("tool")=="calculate_python" and e["success"] for e in receipt.trace))
        self.assertIsNone(receipt.failure)
        self.assertEqual(report.conclusion, "甲合计100，乙合计150。")
        self.assertEqual(answer, report.conclusion)
        self.assertEqual(receipt.trace[-1]["stage"], "model_answer")
        self.assertGreater(receipt.trace[-1]["advisory_count"], 0)

    async def test_model_can_explicitly_leave_answer_open(self):
        answer, receipt, report, calls = await self.deliver(self.calculated(), self.report("partial"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(receipt.failure, answer)
        self.assertEqual(receipt.trace[-1]["stage"], "partial_answer")
        self.assertIn("乙合计150", answer)

    async def test_free_text_can_stand_after_advice(self):
        draft = ModelTurn("甲100，乙150。题设已给每次伤害。", [], [])
        answer, receipt, report, calls = await self.deliver(self.calculated(), draft, draft)
        self.assertEqual(len(calls), 3)
        self.assertIn("自行判断", calls[-1]["instructions"])
        self.assertEqual(answer, draft.text)
        self.assertIsNone(receipt.failure)
        self.assertEqual(receipt.trace[-1]["stage"], "model_answer")

    async def test_timeout_in_optional_review_keeps_first_draft(self):
        draft = ModelTurn("甲为100，乙为150。", [], [])
        answer, receipt, _, calls = await self.deliver(self.calculated(), draft, TimeoutError())
        self.assertEqual(len(calls), 3)
        self.assertEqual(answer, draft.text)
        self.assertIsNone(receipt.failure)
        self.assertIn("review_unavailable", {e["stage"] for e in receipt.trace})

    async def test_repeated_execution_claim_cannot_create_a_tool_receipt(self):
        draft = ModelTurn("本次已用真实引擎完成六领袖仿真。", [], [])
        answer, receipt, _, calls = await self.deliver(draft, draft)
        self.assertEqual(len(calls), 2)
        self.assertIn("本次没有成功的战斗引擎实测", answer)
        self.assertFalse(any(e.get("tool")==BATTLE_NAME and e.get("success") for e in receipt.trace))
        self.assertNotIn("verified_answer", {e["stage"] for e in receipt.trace})
