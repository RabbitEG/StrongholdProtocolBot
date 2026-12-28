import json
import unittest
from stronghold.assistant import Assistant
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.ban_pool import lookup_ban_pool
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
from tests.test_assistant import TracingProvider
from tests.test_pool_delivery import LocalPool, NAME


FIVE = ["云迹", "星源", "艾雅法拉", "锏", "逻各斯"]
BASE = "、".join(FIVE) + "不ban"
JOINT = BASE + "，且二本以下有两个不同奇迹干员，且有两个不同助力干员的概率多大"


class JointPoolTests(unittest.TestCase):
    def test_joint_counts(self):
        from stronghold.pool_brief import joint_query
        for text, count in [(JOINT,27951), (JOINT.replace("不ban", "不ban且谢不ban"),11956),
                            (JOINT.replace("且有两个不同助力", "且全阶有两个不同助力"),31536),
                            (BASE+"的概率多大",31626), (BASE+"且谢不ban的概率多大",14056)]:
            with self.subTest(text=text):
                query = joint_query(text, set(FIVE))
                event = next(iter(lookup_ban_pool(LocalPool(), query=query)["events"].values()))
                self.assertEqual((event["mass_numerator"],event["mass_denominator"]), (count,116424))

    def test_no_invented_conditions(self):
        from stronghold.pool_brief import joint_query
        for prefix in ("接上题，", "同样地，", "已知", "沿用上述条件，", "独立模拟下，"):
            self.assertIsNone(joint_query(prefix+JOINT, set(FIVE)))
        self.assertIsNone(joint_query("再加两个助力呢", set(FIVE)))
        self.assertIsNone(joint_query(JOINT.replace("且有","或有"), set(FIVE)))
        self.assertIsNone(joint_query(JOINT.replace("助力干员","助力干员且四人不重复"),set(FIVE)))

    def test_other_tiers_and_operators(self):
        from stronghold.pool_brief import joint_query
        q = "空弦、佩佩都留池，三阶以下至少2名精准干员且恰好1名迅捷干员的概率？"
        query = joint_query(q, {"佩佩","空弦"})
        first, second, third = next(iter(query["events"].values()))["all"]
        self.assertEqual(first["count"]["operators"]["names"], ["空弦","佩佩"])
        self.assertEqual(second["count"]["operators"]["tier"], [1,2,3])
        self.assertEqual(third["count"]["operators"]["tier"], [1,2,3])
        self.assertEqual(third["exactly"], 1)

    def test_distribution_display(self):
        result = lookup_ban_pool(LocalPool(),query={"metric":{"operators":{"names":FIVE}}})
        values = {r["count"]:r["percentage"] for r in result["metric"]["distribution"]}
        self.assertEqual(values[1], "0.79%")
        self.assertEqual(values[0], "0.02%")
        from stronghold.pool_brief import distribution_note
        self.assertIn("0.79%", distribution_note("留池1人概率7.94%", [(NAME,result)]))
        self.assertFalse(distribution_note("留池1人概率0.8%", [(NAME,result)]))

    def test_no_extra_review_for_correct_results(self):
        from stronghold.pool_brief import joint_note, joint_query
        query = joint_query(JOINT, set(FIVE))
        observations = [(NAME, lookup_ban_pool(LocalPool(), query=query))]
        notes = next(iter(observations[0][1]["events"].values()))["人数条件拆解"]
        self.assertEqual(set(notes[0]["指定留池者中可计入"]), {"云迹", "星源"})
        self.assertEqual(notes[1]["指定留池者中可计入"], ["星源"])
        self.assertEqual([row["至少还需其他干员数"] for row in notes], [0, 1])
        self.assertFalse(joint_note(LocalPool(), query, observations, "概率24.01%。"))
        self.assertFalse(joint_note(LocalPool(), query, observations, "27,951 / 116,424"))
        self.assertIn("24.01%", joint_note(LocalPool(), query, observations, "约12.02%"))


class MixedRouter:
    async def route(self,*args,**kwargs):
        return RouteResult(Topic.STRONGHOLD,AnalysisProfile.MECHANICS,
            AnalysisIntent(Work.LOOKUP,"L1",True,False,False,False,False,False,False,False,None,
                           (), (Work.LOOKUP, Work.POOL, Work.CALCULATION)))


class Roster(LocalPool):
    def operator_names(self):
        return FIVE


class MixedFlow(unittest.IsolatedAsyncioTestCase):
    async def test_complete_question_does_not_inherit_old_restriction(self):
        prior = BASE + "且谢不ban的概率多大"
        wrong = dict(given=dict(count=dict(operators=dict(names=FIVE)), relation="all"),
                     events={"助力":dict(count=dict(operators=dict(covenants=["助力"])),at_least=2)})
        provider = TracingProvider([
            ModelTurn("",[ToolCall(NAME,json.dumps({"query":wrong}),"a")],[]),
            ModelTurn(json.dumps({"completion":"answered","conclusion":"概率12.02%","answer":"概率12.02%"}),[],[]),
            ModelTurn("联合概率为24.01%，共27,951 / 116,424。",[],[])])
        app=Assistant(provider,Roster(),router=MixedRouter(),public_search=False,require_numeric_workflow=True)
        app._conversation(("g","a")).exchanges.append((Topic.STRONGHOLD,prior,"旧题专有条件"))
        with capture_answer_receipt():
            result=await app.answer(JOINT,"g","a")
        first=provider.requests[0]
        self.assertNotIn("旧题专有条件",str(first["history"]))
        self.assertIn("联合概率",first["instructions"])
        self.assertIn("24.01%",result)
        self.assertEqual(len(provider.requests),3)
