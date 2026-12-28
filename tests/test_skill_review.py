"""Avoid forcing skill text through damage calculators. Check actual battle assumptions."""
import json
import os
import unittest
from stronghold.assistant import Assistant
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider


class Calculation:
    async def route(self,*args,**kwargs):
        return RouteResult(Topic.STRONGHOLD, AnalysisProfile.MECHANICS,
                           AnalysisIntent(Work.CALCULATION,"L1",True,False,False,False,False,False,False,False,None))


class SkillLookup(unittest.IsolatedAsyncioTestCase):
    async def test_calculation_route_accepts_verified_skill_text(self):
        store = KnowledgeStore()
        if not store.status().get("available"):
            self.skipTest("需本地资料")
        for name,number,q in [("克莱门莎",3,"克莱门莎三技能加多少攻击力"),("雪猎",2,"雪猎S2倍率是多少"),
                              ("乌尔比安",3,"乌尔比安三技能加多少攻击力")]:
            result = store.skill_profiles(name,number)[0]["rank_7"]["description"]
            args = json.dumps(dict(name=name,skill_number=number))
            model = TracingProvider([ModelTurn("",[ToolCall("lookup_operator",args,"op")],[]),
                                     ModelTurn(result,[],[]), ModelTurn(result,[],[])])
            a=Assistant(model,store,router=Calculation(),public_search=False,require_numeric_workflow=True)
            with capture_answer_receipt() as receipt:
                reply = await a.answer(q,"g","a")
            self.assertIn(result,reply)
            self.assertFalse(receipt.failure)
            self.assertEqual(len(model.requests),2)
            self.assertIn("verified_answer",[e["stage"] for e in receipt.trace])
            self.assertEqual(next(e["required_calculators"] for e in receipt.trace if e["stage"]=="plan"),[])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"),"需本地战斗引擎")
class BattleFacts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()

    def test_rounding_and_actual_chain(self):
        units = [dict(name=n,row=r,col=c,dir=d,skill=k) for n,r,c,d,k in [
            ("克莱门莎",10,7,"RIGHT",3),("乌尔比安",10,8,"UP",3),("斯卡蒂",11,8,"LEFT",3),
            ("深巡",11,7,"LEFT",1),("归溟幽灵鲨",11,6,"DOWN",1),("浊心斯卡蒂",10,6,"LEFT",3)]]
        args = dict(time_s=10,trials=1,target={"kind":"round15_profile","boss_ids":["boss_10"]},
                    plans=[dict(label="吞噬",focus=["克莱门莎"],units=units,layers={"阿戈尔":821})])
        r=BattleEngine.configured().run(BATTLE_NAME,args)
        self.assertTrue(r.get("complete"),r.get("error",r.get("warnings")))
        panel=r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["克莱门莎"]
        self.assertEqual(panel.get("effective_sp_cost"),32)
        self.assertEqual(len(panel["devour_targets"]),5)
        self.assertEqual(sum(t["attack"] for t in panel["devour_targets"]),panel["devour"]["atkFinal"])
        self.assertIn("乌尔比安", [t["name"] for t in panel["devour_targets"]])
        from stronghold.combat_review import CombatReview
        from copy import deepcopy

        review = CombatReview("821阿的克莱门莎", "L1")
        short = deepcopy(r)
        for fight in short["plans"][0]["points"][0]["fights"]:
            del fight["panels_first_seed"]["克莱门莎"]["devour_targets"][2:]
        review.observe(short)
        self.assertIn("吞五人", review.gap())
        review.observe(r)
        self.assertFalse(review.gap())

    def test_refund_chain_requires_same_conditions(self):
        from stronghold.combat_review import CombatReview
        from stronghold.report_components import _battle_targets

        engine = BattleEngine.configured()
        units = [dict(name=n, skill=k, row=r, col=c) for n, k, r, c in [
            ("陨星", 1, 9, 5), ("青枳", 1, 9, 6), ("冻河", 2, 11, 6), ("雪猎", 2, 10, 6)]]
        args = dict(plans=[dict(label="连发", units=units, focus=["雪猎"], layers={"迅捷": 229})],
                    target=dict(kind="fixed", row=10, col=8, defense=800), time_s=45, trials=1)
        review = CombatReview("迅捷下的输出", "L1")
        normal = engine.run(BATTLE_NAME, args)
        review.observe(normal)
        self.assertIn("操作冷却", review.gap())
        self.assertIn("假设冻河", str(_battle_targets(normal)))
        control = engine.run(BATTLE_NAME, dict(args, tocka_respects_cooldown=True))
        self.assertTrue(control.get("complete"), control.get("error"))
        stats = control["plans"][0]["points"][0]["fights"][0]["units"]["雪猎"]["skill_stats"]
        self.assertGreater(stats["casts"], 0)
        self.assertEqual(stats["tocka_s2_casts_during_cooldown"], 0)
        self.assertIn("冷却限制", str(_battle_targets(control)))
        review.observe(dict(control, window_s=30))
        self.assertTrue(review.gap())
        review.observe(control)
        self.assertFalse(review.gap())


class Boundaries(unittest.TestCase):
    def test_avoid_shortcut_for_calculations(self):
        from stronghold.operator_aliases import OperatorAliases
        from stronghold.skill_selection import single_skill_fact, player_skill_choices

        aliases = OperatorAliases(["克莱门莎", "雪猎"])
        for question in ["克莱门莎S3攻击力加多少能追平雪猎", "克莱门莎三技能打管伤害多少",
                         "克莱门莎二三技能攻击力加多少", "克莱门莎S3在821阿时攻击力加多少",
                         "克莱门莎S3比S2多多少攻击力", "三技能攻击力加多少", "克莱门莎S3每秒多少伤害"]:
            self.assertFalse(single_skill_fact(question, aliases), question)
        self.assertEqual(player_skill_choices("克莱门莎二三技能攻击力加多少", aliases), {"克莱门莎": (2, 3)})
        self.assertEqual(single_skill_fact("克莱门沙三技能面板攻击力加多少", aliases), {"克莱门莎": (3,)})

    def test_devour_defaults_yield_to_specified_team(self):
        from stronghold.combat_review import default_devour
        self.assertTrue(default_devour("六阿戈尔克莱门莎输出"))
        self.assertTrue(default_devour("821阿201灵的克莱门莎打管"))
        for q in ["三阿的克莱门莎", "克莱门莎六阿只吞两人", "阿戈尔克莱门莎没有乌尔比安",
                  "克莱门莎不吃鱼821阿", "阿戈尔红蒂加攻", "克莱门莎单独打管"]:
            self.assertFalse(default_devour(q), q)
