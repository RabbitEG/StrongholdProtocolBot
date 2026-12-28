"""One isolated Match from the last ordinary defense to Final Assault."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from stronghold import normal_defense as defense
from stronghold.assistant import Assistant, run_local_tool, _computed_cases
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES, usage_for
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import LEAD, MATE
from tests.test_coop_assault import board, example, three
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def chain(args, **overrides):
    args = dict(args)
    args.update(round_no=13, continue_to=args.pop("boss"))
    return dict(args, **overrides)


class DefenseInputs(unittest.TestCase):
    def test_help_and_limits_before_launch(self):
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn("守完原盘接着打矩兽", usage_for("/ask", scheme))
        args = chain(example())
        with patch.object(defense, "simulate") as worker:
            for changes in (dict(round_no=12), dict(continue_to=True), dict(continue_to=""),
                            dict(pairs=["aa"]), dict(pairs=["a", "b"]), dict(pairs=[]),
                            dict(pairs=[["a","b"]]), dict(trials=7), dict(life=dict(a=280,b=1))):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    defense.run(None, dict(args, **changes))
            del args["continue_to"]
            with self.assertRaisesRegex(ValueError, "配对"):
                defense.run(None, args)
            worker.assert_not_called()

    def test_reserve_both_clocks_before_play(self):
        with patch.object(defense, "check_scale", side_effect=ValueError("预算")) as quota, \
                patch.object(defense, "simulate") as worker, self.assertRaisesRegex(ValueError, "预算"):
            defense.run(None, chain(three(), trials=2))
        quota.assert_called_once_with(12, 234)
        worker.assert_not_called()

    def test_preserve_complete_pairs_then_repair_orphans(self):
        self.assertEqual(defense._surviving_pairs(["da","cb"], "abc"), ["cb","a"])
        self.assertEqual(defense._surviving_pairs(["da","cb"], "bd"), ["db"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class DefenseToBoss(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_same_life_different_layer_gains_and_hidden_result(self):
        args = chain(example())
        result = run_local_tool(defense.NAME, args, battle_engine=self.engine)
        a,b = result["plans"]
        self.assertEqual([(p["reached"],p["wins"],p["unlocks"]) for p in (a,b)], [(1,1,1),(1,1,0)])
        g,h = [p["samples"][0]["assault"] for p in (a,b)]
        self.assertEqual((g["settled"]["b"]["炎"], g["start"]["b"]["炎"]), (652,658))
        self.assertEqual((g["eligible_layers"],h["eligible_layers"],g["inactive"]["a"]), (1291,1269,{"炎":900}))
        self.assertEqual((g["sample"]["ticks"],h["sample"]["ticks"]), (983,2325))
        self.assertEqual((g["team_lp"],g["sample"]["life"],h["sample"]["life"]), (2,2,1))
        table = build_components(defense.NAME,result)[-1]
        self.assertEqual(table["rows"][0],["S2","甲乙","2→2","1291","进隐藏"])
        self.assertEqual(table["rows"][1][4], "击杀")
        keys = _computed_cases(defense.NAME,"",result,timeline_required=False,window_required=False)[1]
        self.assertEqual(len(keys),2)
        opts = defense._payload(args,None,None)
        for field,value in (("stage_id","wrong"),("team_lp",3),("pairs",["ba"]),("life",{"a":2}),
                            ("eligible_layers",1289),("boss","胄"),("start",{})):
            bad = deepcopy(result)
            bad["plans"][0]["samples"][0]["assault"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                defense._audit_assault(bad,opts)

    def test_rescued_leaks_and_reduced_life_use_matching_seed(self):
        p = example()["plans"][0]
        args = chain(example(), life=dict(a=2,b=2), trials=2, plans=[dict(p,a=board("角峰"))])
        del args["layers"]["a"]
        args.pop("pairs")
        result = defense.run(self.engine,args)
        p, = result["plans"]
        s,t = p["samples"]
        self.assertEqual((s["through"], t["through"]), (0,2))
        self.assertEqual((s["assault"]["team_lp"], t["assault"]["team_lp"]), (4,2))
        self.assertEqual((s["assault"]["pairs"],t["assault"]["pairs"]), (["ab"],["b"]))
        self.assertEqual(t["assault"]["sample"]["personal"].keys(), {"b"})
        self.assertEqual(build_components(defense.NAME,result)[-1]["rows"][1][1], "乙")

    def test_out_of_order_survivors_repair_pair_and_boss_hp(self):
        args = chain(three(),life=dict(a=2,b=1,c=11),pairs=["ba","c"],continue_to="萨米的意志")
        s = defense.run(self.engine,args)["plans"][0]["samples"][0]
        g = s["assault"]
        self.assertEqual((s["b"]["remaining"],g["life"],g["pairs"]), (0,dict(a=1,c=1),["ac"]))
        self.assertEqual((g["max_hp"],g["eligible_layers"],g["sample"]["overtime"]), (13332000,604,2))
        self.assertEqual(g["sample"]["real_s"], 122)

    def test_all_out_stops_at_normal_settlement_and_still_checks_target(self):
        args = chain(example(),plans=[dict(label="试",a=board("余"),b=board("角峰"))],layers={})
        r = defense.run(self.engine, args)
        p, = r["plans"]
        self.assertIsNone(p["samples"][0]["assault"])
        self.assertEqual((p["reached"],p["wins"],p["unlocks"]), (0,0,0))
        self.assertEqual(build_components(defense.NAME,r)[-1]["rows"][0][4],"未开战")
        with self.assertRaisesRegex(ValueError, "领袖"):
            defense.run(self.engine,dict(args,continue_to="全部"))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class DefenseChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_two_board_codes_keep_gear_and_layers_without_retyping(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        original = example()["plans"][0]
        plan = dict(label="原盘", **{k:[dict(name=u["name"]) for u in original[k]] for k in "ab"})
        args = dict(round_no=13,life=dict(a=1,b=1),pairs=["ab"],continue_to="矩兽",plans=[plan])
        provider = TracingProvider([call(defense.NAME,**args),reply("两队都守住了，击杀矩兽后剩2血，能进隐藏。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -联防 {LEAD},{MATE} 第13轮各剩1血，守完原盘接着打矩兽。甲左乙右，能进隐藏吗？种子1。")
            self.assertIn("能进隐藏", self.last())
        self.assertEqual(self.store.get(1).stage, "complete")
        data = json.loads(next(row["output"] for row in provider.requests[-1]["history"]
                               if row.get("call_id")==defense.NAME and "output" in row))
        self.assertEqual(data["stage_id"], "act3autochess_m04")
        p, = data["plans"]
        self.assertEqual(p["boards"]["a"][0]["items"], ["金奥术法阵","金精准狙击镜"])
        self.assertFalse(p["boards"]["b"][0]["auto"])
        self.assertEqual((data["layers"]["a"]["乌萨斯"],p["unlocks"]), (421,1))
