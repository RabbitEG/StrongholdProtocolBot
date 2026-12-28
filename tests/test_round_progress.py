"""Ordinary round preparation, combat, end rewards and next prep. No online calls."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold.assistant import Assistant, run_local_tool, _computed_cases
from stronghold.battle_engine import BattleEngine
from stronghold.report_components import build_components
from stronghold.round_progress import NAME, _summarize, run
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_normal_defense import team
from tests.test_route_paths import response


def plan(*names):
    return dict(label=names[-1], units=team(*names))


def example(**overrides):
    return dict(dict(round_no=3, stage=4, seed=1, layers={"乌萨斯": 30}, target=37, bond="乌萨斯",
                     plans=[plan("烈夏", "赫拉格", n) for n in ("折桠", "乌啾")]), **overrides)


class ProgressInput(unittest.TestCase):
    def test_reject_wrong_scope_and_limits(self):
        with patch("stronghold.normal_defense.simulate") as worker:
            for changes in [
                dict(target=True), dict(target=0), dict(layers={"乌萨斯": 1000}), dict(layers=3),
                dict(bond=""), dict(life=0), dict(round_no=14), dict(max_leaks=-1), dict(stage=7),
                dict(plans=[]), dict(plans=[plan("重岳")]), dict(plans=[plan("角峰"), plan("角峰")]),
                dict(plans=[dict(label="锏", units=[dict(name="锏", items=["茶"])])]),
                dict(plans=[plan(x) for x in ("初雪","耶拉","灵知","角峰","锏")], trials=10),
                dict(progress=False), dict(lane=True), dict(layers={"乌萨斯": False}),
            ]:
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    run(None, example(**changes))
            with patch("stronghold.round_progress.check_scale", side_effect=ValueError("限额")) as reserve:
                with self.assertRaisesRegex(ValueError, "限额"):
                    run(None, example(trials=3))
                reserve.assert_called_once_with(6, 230)
            worker.assert_not_called()
        with self.assertRaisesRegex(ValueError, "引擎"):
            run_local_tool(NAME, example())

    def test_joint_goal_uses_same_trial_and_disallows_post_elimination_layers(self):
        options = example(trials=2, max_leaks=0)
        row = dict(initial=30, ready=30, battle=3, settled=33, temporary=8, round_start=33, life=10)
        p = dict(samples=[dict(row, seed=1, next=35, leaks=0), dict(row, seed=2, next=37, leaks=1)])
        _summarize(p, options)
        self.assertEqual((p["held"], p["reached"], p["both"]), (1, 1, 0))
        for bad in [dict(life=0), dict(seed=3), dict(next=31), dict(settled=30)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _summarize(dict(samples=[p["samples"][0], dict(p["samples"][1], **bad)]), options)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class ProgressReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_same_temporary_balance_different_conversion_and_defense(self):
        data = run_local_tool(NAME, example(trials=3), battle_engine=self.engine)
        a,b = data["plans"]
        self.assertEqual((a["both"], b["both"]), (0, 3))
        for p, expected in [(a,(1,2,36)), (b,(0,3,37))]:
            g = p["samples"][0]
            self.assertEqual([g[k] for k in ("ready","battle","settled","temporary")], [30,4,34,18])
            self.assertEqual((g["leaks"],g["opening_gain"],g["next"]), expected)
        tables = build_components(NAME, data)
        self.assertEqual(tables[0]["rows"][1][-1], "3")
        self.assertEqual(tables[1]["rows"][0][1:], ["30","+4","34","18","36"])
        data["plans"].append(dict(a, label="重复"))
        self.assertEqual(len(_computed_cases(NAME, "", data, timeline_required=False, window_required=False)[1]), 2)

    def test_setup_and_settlement_are_counted_once(self):
        p = plan("深靛", "流明", "棘刺")
        data = run(self.engine, example(plans=[p], bond="伊比利亚", layers={"伊比利亚":30}, max_leaks=3))
        s = data["plans"][0]["samples"][0]
        self.assertEqual([s[k] for k in ("prep_gain","battle","settlement_gain","next","leaks")], [6,0,1,37,3])
        self.assertEqual(data["plans"][0]["both"], 1)
        self.assertIn("达标", build_components(NAME, data)[0]["rows"][0][-1])

    def test_early_elimination_and_inactive_bond(self):
        args = example(life=1,plans=[plan("烈夏","赫拉格","真理"),dict(plan("烈夏","真理"), label="两人未激活")])
        data = run(self.engine, args)
        a,b = data["plans"]
        self.assertFalse(b["samples"][0]["active"])
        self.assertIsNone(a["samples"][0]["next"])
        self.assertEqual((a["both"],a["alive"],a["mean_next"]), (0,0,None))
        self.assertIn("出局", build_components(NAME, data)[0]["rows"][0])

    def test_999_cap_last_regular_round_and_no_stack(self):
        data = run(self.engine, example(target=999,layers={"乌萨斯":997},round_no=13))
        for p in data["plans"]:
            self.assertEqual(p["samples"][0]["next"], 999)
        with self.assertRaisesRegex(ValueError, "可叠层"):
            run(self.engine,example(bond="调和"))
        with self.assertRaisesRegex(ValueError, "可叠层"):
            run(self.engine,example(layers={"未知盟约":2}))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class ProgressChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_from_two_saved_teams_through_the_one_lane_tool(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["calculation"],compare=True),response(paths=["calculation"],followup=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(NAME,**example()),reply("第3轮战场04样例，选乌啾。她这路没漏，休整时37层。折桠漏1只、下轮36层。"),
            call(NAME,**example(life=1)),reply("按本路没有联防算，折桠出局，没有下轮。乌啾留1血，仍有37层。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 甲 烈夏 赫拉格 折桠")
            await self.post("/team save 乙 烈夏 赫拉格 乌啾")
            await self.post("/ask -队 甲 -对照 乙 第3轮战场04，乌萨斯已有30层，这一路上哪队能零漏并在下次休整到37层？"
                            "种子1，普通空装自动站位，无联防。")
            self.assertIn("选乌啾", self.last())
            await self.post("/follow 如果只剩1血，两套下轮分别能留几层？")
            self.assertIn("折桠出局", self.last())
        for i, expected in enumerate((36,None)):
            self.assertEqual(self.store.get(i+1).stage,"complete")
            first,final=provider.requests[2*i:2*i+2]
            self.assertIn(NAME,{t["name"] for t in first["tools"]})
            data=json.loads(next(e["output"] for e in reversed(final["history"])
                                 if e.get("call_id")==NAME and "output" in e))
            self.assertEqual(data["plans"][0]["samples"][0]["next"],expected)
