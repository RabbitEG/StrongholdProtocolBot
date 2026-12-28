"""Same-field skill windows, independent rank axes and answer verification."""
import json
import os
import unittest

from stronghold import skill_axis
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_archive import battle_rows
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.decision_context import compact_tool_result, battle_detail
from stronghold.experiment_matrix import expand
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_components import build_components
from stronghold.routing import Topic, RouteResult, AnalysisIntent, Work, AnalysisProfile
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider


NAMES = ["克莱门莎","魔王","浊心斯卡蒂"]


def args():
    units = [dict(name=name, skill=skill, row=row, col=6, dir="RIGHT")
             for name, skill, row in zip(NAMES,[3,2,3],[10,9,11])]
    return dict(plans=[dict(label="受测",units=units,focus=NAMES[:1])], target=dict(kind="fixed"),
                skill_axis=NAMES, matrix=dict(elite_slots=NAMES[1:]), time_s=60, trials=2)


class MatrixTest(unittest.TestCase):
    def test_axis_focus_preserves_explicit_selection(self):
        plans = [{}, {"focus": ["other"]}]
        skill_axis.default_focus({"plans": plans})
        self.assertEqual(plans[0], {})
        skill_axis.default_focus({"skill_axis": ["main", "buff"], "plans": plans})
        self.assertEqual(plans, [{"focus": ["main"]}, {"focus": ["other"]}])

    def test_independent_axes(self):
        a = args()
        plans, matrix = expand(None, dict(input=a))
        self.assertEqual(matrix, a["matrix"])
        self.assertEqual([p["label"] for p in plans], ["受测 普普","受测 普精","受测 精普","受测 精精"])
        self.assertEqual([u.get("elite") for u in plans[1]["units"]], [None,False,True])
        self.assertNotIn("elite", a["plans"][0]["units"][1])
        for slots in ([], ["不存在"], [NAMES[0]]*2):
            with self.assertRaises(ValueError):
                expand(None, dict(input=dict(a, matrix=dict(elite_slots=slots))))

    def test_scope(self):
        self.assertTrue(skill_axis.requested("三个干员怎么对轴才能让主力技能时间至少一个辅助覆盖？"))
        self.assertFalse(skill_axis.requested("技能扩大攻击范围可以覆盖几格？"))
        self.assertFalse(skill_axis.requested("灵巧覆盖后技能轴有什么变化？"))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class AxisTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    def test_union_clipping_and_data_paths(self):
        r = self.engine.run(BATTLE_NAME, args())
        self.assertTrue(r.get("complete"),r.get("error"))
        self.assertFalse(skill_axis.gap(r))
        r["battle_result_id"] = 1
        self.assertEqual(r["simulations"],8)
        self.assertEqual(compact_tool_result(BATTLE_NAME,r)["skill_axis"]["count"],4)
        self.assertIn("至少一人",build_components(BATTLE_NAME,r)[0]["title"])
        for row in battle_rows([r]):
            axis = row["skill_axis"]
            detail = battle_detail(r,row["plan"],"fixed")
            self.assertEqual(axis, detail["skill_axis"])
            sample = axis["first_seed"]["rounds"][0]
            self.assertEqual(sample["end_s"],60)
            self.assertGreater(sample["multi_s"],0)
            self.assertAlmostEqual(sample["covered_s"],sum(sample["by_support_s"])-sample["multi_s"])
            self.assertAlmostEqual(sample["active_s"]-sample["covered_s"],sum(b-a for a,b in sample["gaps_s"]))
            self.assertEqual(axis["all"]["observed"],2)
        self.assertIn("已测技能轴", skill_axis.partial(r))

    def test_zero_and_invalid(self):
        a = args()
        del a["matrix"]
        a["target"]["col"] = 7
        r = self.engine.run(BATTLE_NAME, dict(a, time_s=10))
        self.assertTrue(r.get("complete"),r.get("error"))
        self.assertIn("没有观测",skill_axis.gap(r))
        self.assertIsNone(next(battle_rows([dict(r,battle_result_id=1)]))["skill_axis"]["all"]["coverage_pct"])
        for slots in (["克莱门莎","克莱门莎"],["克莱门莎","不存在"]):
            self.assertIn("error",self.engine.run(BATTLE_NAME,dict(a,skill_axis=slots)))

    async def test_combined_coverage_does_not_require_unrelated_boss_damage(self):
        class Router:
            async def route(self,*a,**k):
                intent=AnalysisIntent(Work.BATTLE,"L1",False,True,False,False,False,True,False,False,None)
                return RouteResult(Topic.STRONGHOLD,AnalysisProfile.DECISION,intent)
        request = args()
        del request["plans"][0]["focus"]  # Non-attacking supports still have skill windows.
        provider = TracingProvider([
            ModelTurn("",[ToolCall(BATTLE_NAME,json.dumps(request),"axis")],[]),
            ModelTurn("已按同一场战斗中的技能并集计算覆盖。",[],[])])
        app = Assistant(provider, KnowledgeStore(), router=Router(), battle_engine=self.engine,
                        public_search=False, require_numeric_workflow=True, allow_python=True)
        with capture_answer_receipt() as receipt:
            reply = await app.answer("魔王和红蒂对克莱门莎的技能轴，比较普通和精锐的组合，至少一个辅助覆盖多久？","test","tester")
        self.assertIn("技能并集",reply)
        self.assertTrue(any(x["stage"]=="verified_answer" for x in receipt.trace))
        self.assertFalse(next(x for x in receipt.trace if x["stage"]=="plan")["all_leaders"])
        self.assertNotIn("compare_skill_timing", [t["name"] for t in provider.requests[0]["tools"]])
