"""Same-battle time, HP removal and lock observations must remain distinct."""
import copy
import json
import os
import unittest

from stronghold import inspiration, skill_axis
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_archive import battle_rows
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.decision_context import compact_tool_result
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_components import build_components
from stronghold.report_layout import capture_report
from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider


QUESTION = ("精锐克莱门莎S3、魔王S2、浊心斯卡蒂S3三人空装，无盟约，三人站在一起，普通固定靶0防0抗，"
            "120战斗秒，种子42。克莱门莎开技后两名辅助至少一人覆盖多少秒，实际吃鼓舞几秒？"
            "锁了几发，炮击实际扣血按锁定时的鼓舞来源分开。")


def request():
    roster = [dict(name=name, slot=slot, skill=skill, elite=True)
              for slot, name, skill in [('r', '浊心斯卡蒂', 3), ('c', '克莱门莎', 3), ('m', '魔王', 2)]]
    return dict(plans=[dict(label="三人", units=roster, focus=["c"])],
                target=dict(kind="fixed", hp=10**9, defense=0, resistance=0, leader_threshold=False),
                skill_axis=["c","r","m"], time_s=120, boss_round=False, seed=42, trials=1, model="L1")


def fight(result):
    return result["plans"][0]["points"][0]["fights"][0]


class SignalTests(unittest.TestCase):
    def test_do_not_replace_unrelated_event_counts(self):
        results = [{"_partial_verified": True, "rules": {"skill_axis": ["C","S"]},
                    "plans": [{"points": [{"fights": [{"skill_axis": {"inspiration": {"bomb": True}}}]}]}]}]
        self.assertEqual(inspiration.derived(QUESTION, results), {"skill_time", "event_count"})
        self.assertNotIn("event_count", inspiration.derived(QUESTION+"还触发几次侵蚀？", results))
        self.assertNotIn("skill_time", inspiration.derived(QUESTION+"列出每次开关时间", results))
        self.assertFalse(inspiration.derived("两人各触发几次天赋", results))
        self.assertTrue(inspiration.in_range("主力在辅助范围内，问实际鼓舞"))
        self.assertFalse(inspiration.in_range("比较在辅助范围内和范围外的两种情况"))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class CoverageTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        cls.result = cls.engine.run(BATTLE_NAME, dict(request(), disable_bonds=True, support_range=True))
        cls.result.update(battle_result_id=1, show_inspiration=True)

    def test_snapshot_matches_first_seed_and_aggregate(self):
        r = self.result
        self.assertTrue(r.get('complete'), r.get("error"))
        self.assertFalse(skill_axis.gap(r,QUESTION))
        f = fight(r)
        shots = f["units"]["c"]["bombardments_first_seed"]
        rows = f["skill_axis"]["inspiration"]["by_source"]
        self.assertEqual({x["source"] for x in rows}, {None, "r", "m"})
        self.assertEqual(len(shots),10)
        for row in rows:
            locks = [s for s in shots if s["source"] == row["source"]]
            self.assertEqual(row["locks"], len(locks))
            self.assertEqual(row["pulses"], sum(len(s["blasts_s"]) for s in locks))
            self.assertEqual(row["leader_hit_pulses"], sum(len(s["leader_hits_s"]) for s in locks))
            self.assertAlmostEqual(row["leader_bomb_damage"], sum(s["leader_damage"] for s in locks), delta=.001)
        self.assertTrue(any(s["hits_s"][-1] > f["skill_axis"]["first_seed"]["rounds"][0]["end_s"] for s in shots))
        self.assertAlmostEqual(sum(x["damage"] for x in rows),f["units"]["c"]["damage"],delta=.002)
        self.assertAlmostEqual(sum(x["active_s"] for x in rows),f["skill_axis"]["all"]["active_s"],delta=.002)
        self.assertEqual(next(battle_rows([r]))["skill_axis"],f["skill_axis"])
        view = compact_tool_result(BATTLE_NAME,r)["skill_axis"]
        self.assertTrue(view["rows"][0][16]["bomb"])
        self.assertEqual(len(view["rows"][0]),len(view["columns"]))
        tables = build_components(BATTLE_NAME,r)
        for prefix in ("inspired-", "locks-"):
            [table] = [t for t in tables if t["id"].startswith(prefix)]
            self.assertIn("克莱门莎", table["title"])
            self.assertTrue(all(len(x) == len(table["headers"]) for x in table["rows"]))

    def test_prevent_bad_data_and_legacy_credit(self):
        for field in ("locks", "damage", "active_s", "leader_hit_pulses"):
            result = copy.deepcopy(self.result)
            fight(result)["skill_axis"]["inspiration"]["by_source"][0][field] += 2
            self.assertTrue(skill_axis.gap(result, QUESTION), field)
        result = copy.deepcopy(self.result)
        del fight(result)["skill_axis"]["inspiration"]
        self.assertFalse(skill_axis.gap(result))
        self.assertIn("鼓舞",skill_axis.gap(result,QUESTION))

    def test_overlap_is_not_inspiration(self):
        args = request()
        args["plans"][0]["units"] = [
            dict(name="仇白", slot="c", skill=3, row=9, col=8, dir="RIGHT"),
            dict(name="浊心斯卡蒂", slot="r", skill=3, row=10, col=6, dir="RIGHT")]
        args.update(disable_bonds=True, skill_axis=["c","r"], time_s=90, trials=2)
        out = self.engine.run(BATTLE_NAME, args)
        self.assertFalse(skill_axis.gap(out))
        time = fight(out)["skill_axis"]["all"]
        self.assertGreater(time["covered_s"], 10)
        self.assertEqual(time["inspired_s"], 0)
        invalid = self.engine.run(BATTLE_NAME, dict(args,support_range=True))
        self.assertIn("初始攻击范围",invalid["error"])
        for u in args["plans"][0]["units"]:
            for k in ("row","col","dir"):
                del u[k]
        nearby = self.engine.run(BATTLE_NAME, dict(args,support_range=True))
        self.assertFalse(skill_axis.gap(nearby))
        active = fight(nearby)["skill_axis"]["all"]
        self.assertEqual(time["covered_s"],active["covered_s"])
        self.assertGreater(active["inspired_s"],10)

    async def test_joint_metrics_verify_without_asking_python_to_recompute(self):
        class Router:
            async def route(self,*a,**k):
                intent=AnalysisIntent(Work.BATTLE,"L1",False,False,False,False,False,False,False,False,None,
                                      ("battle_damage","event_count","overlap","skill_time","union"))
                return RouteResult(Topic.STRONGHOLD,AnalysisProfile.MECHANICS,intent)
        model=TracingProvider([
            ModelTurn("",[ToolCall(BATTLE_NAME,json.dumps(request()),"axis")],[]),
            ModelTurn("技能并集和实际鼓舞均为65.3秒。10发锁定见实测分组。",[],[])])
        app=Assistant(model, KnowledgeStore(), router=Router(), battle_engine=self.engine,
                      public_search=False, require_numeric_workflow=True, allow_python=True)
        with capture_answer_receipt() as receipt, capture_report(True) as report:
            await app.answer(QUESTION,"test","tester")
        self.assertTrue(any(x["stage"]=="verified_answer" for x in receipt.trace),receipt.failure)
        self.assertTrue(any(k.startswith("locks-") for k in report.components))
        self.assertIn("禁用所有盟约",next(x["note"] for x in report.components.values() if x["id"].startswith("axis-")))
