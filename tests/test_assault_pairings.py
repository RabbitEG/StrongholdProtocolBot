"""Unknown co-op boss pairs. Every comparison keeps the same boards and wave."""
from copy import deepcopy
from itertools import permutations
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes, coop_assault as coop, hidden_swaps, normal_defense
from stronghold.assistant import Assistant, run_local_tool, _computed_cases
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command, usage_for
from stronghold.operator_aliases import OperatorAliases
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_coop_assault import board, example
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def party(n=3):
    args = example(500)
    del args["pairs"], args["life"]
    args.update(team_lp=24, plans=args["plans"][:1], all_pairings=True)
    if n >= 3:
        args["plans"][0]["c"] = board("锏 角峰 耶拉 灵知 野鬃 初雪 极光 砾")
        args["layers"]["c"] = {"谢拉格":335}
    if n == 4:
        args["plans"][0]["d"] = board("余")
    return args


class PairingChecks(unittest.TestCase):
    def test_all_command_schemes(self):
        for scheme in COMMAND_SCHEMES.values():
            def parse(s):
                return parse_group_command(scheme.prefix+s, scheme)
            self.assertIn("-配对", usage_for("/ask",scheme))
            for group,second,n in [("雪，火","火",2),("雪、火、雷","火,雷",3),("雪,火,雷,风","火,雷,风",4)]:
                cmd = parse("follow T7 -配对="+group+" -局 -换 锏=初雪 谁落单最差？")
                self.assertEqual((cmd.team,cmd.second_team,cmd.swap,cmd.ban_code),("雪",second,"锏=初雪","本局"))
                self.assertEqual(cmd.argument,"T7 谁落单最差？\n"+board_codes.PAIRING_CONTEXT[n])
            for bad in ("雪","雪/火","雪,,火","雪,火/雷","雪,火／雷","雪,火,雷,风,土",
                        "雪,火 -队 盾","雪,火 -对照 雷","雪,火 -联防 雪,火","雪,火 -合战 雪,火","雪,火 -配对 雪,火"):
                self.assertEqual(parse("ask -配对 "+bad+" 能过吗").name,"invalid")
            self.assertEqual(parse("ask 原文 -- -配对 雪,火").team,"")

    def test_unknown_seats_may_not_be_replaced_by_a_fixed_draw(self):
        aliases = OperatorAliases(["锏"])
        args = party()
        del args["all_pairings"]
        question = board_codes.PAIRING_CONTEXT[3]
        coop.apply_question(args,question,aliases)
        self.assertIs(args["all_pairings"],True)
        self.assertNotIn("pairs",args)
        for bad in (dict(args,pairs=["ab","c"]),dict(args,all_pairings=False),party(2),party(4)):
            with self.assertRaisesRegex(ValueError,"3队"):
                coop.apply_question(bad,question,aliases)
        with self.assertRaisesRegex(ValueError,"3队"):
            coop.apply_question(args,board_codes.ASSAULT_CONTEXT[3],aliases)
        with self.assertRaisesRegex(ValueError,"座次"):
            hidden_swaps.apply_question(dict(boards={"a":[],"b":[]}),question,aliases,None)

    def test_full_order_counts_and_budget_before_any_combat(self):
        for n,count in [(2,2),(3,12),(4,48)]:
            args = party(n)
            options = coop._payload(args,None,None)
            actual = options["pairings"]
            self.assertEqual({"".join(p) for p in actual},{"".join(p) for p in permutations("abcd"[:n])})
            self.assertEqual(sum(map(len,actual)),count)
            self.assertEqual(options["count"],count)
            with patch.object(coop,"check_scale",side_effect=RuntimeError("stop")) as guard, \
                    patch.object(normal_defense,"simulate") as sim, self.assertRaisesRegex(RuntimeError,"stop"):
                coop.run(None,args)
            guard.assert_called_once_with(count,216)
            sim.assert_not_called()

    def test_reject_ambiguous_or_over_budget_requests(self):
        no_target = dict(party(3),round_no=15)
        del no_target["boss"]
        with patch.object(normal_defense,"simulate") as sim:
            for args in [no_target,dict(party(),all_pairings=1),dict(party(),pairs=["ab","c"]),
                         dict(party(),trials=3),dict(party(4),trials=2),
                         dict(party(2),plans=example()["plans"],trials=7)]:
                with self.assertRaises(ValueError):
                    coop.run(None,args)
            sim.assert_not_called()

    def test_missing_draw_aborts_and_cancellation_between_chunks(self):
        with patch.object(normal_defense,"simulate",return_value={"encounters":[]}), self.assertRaisesRegex(ValueError,"分场"):
            coop.run(None,party(4))
        def fake(engine,options):
            self.assertEqual((options["count"],len(options["pairings"])),(12,6))
            return dict(encounters=[dict(pairs=p) for p in options["pairings"]])
        with patch.object(normal_defense,"simulate",side_effect=fake) as sim, \
                patch.object(coop,"check_cancelled",side_effect=[None,None,RuntimeError("cancel")]), \
                self.assertRaisesRegex(RuntimeError,"cancel"):
            coop.run(None,party(4))
        self.assertEqual(sim.call_count,2)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class PairingEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_three_boards_only_one_order_unlocks_hidden(self):
        args = party()
        result = run_local_tool(coop.NAME,args,battle_engine=self.engine)
        self.assertFalse(result["auto_pairs"])
        self.assertEqual(len(result["encounters"]),6)
        plan, = result["pair_review"]["plans"]
        self.assertEqual((plan["wins"],plan["unlocks"],plan["life"]),(1,1,[0,6]))
        self.assertEqual([(k,g["wins"],g["total"]) for k,g in plan["groups"].items()],
                         [("a",0,2),("b",0,2),("c",1,2)])
        success, = [g for g in plan["games"] if g["won"]]
        self.assertEqual(success["pairs"],["ba","c"])
        self.assertEqual(round(plan["groups"]["c"]["max_hp_left"]),640919)
        self.assertEqual(len(_computed_cases(coop.NAME,"",result,timeline_required=False,window_required=False)[1]),6)
        reduced = coop.model_view(result)
        self.assertEqual(len(reduced["encounters"]),1)
        self.assertEqual(reduced["pair_review"],result["pair_review"])
        summary,details = build_components(coop.NAME,result)
        self.assertEqual(summary["rows"][2],["S2","丙","1/2","1/2","0–6","640,919"])
        self.assertEqual(details["rows"][2][:2],["乙甲 / 丙","进隐藏"])
        self.assertEqual(build_components(coop.NAME,reduced)[0]["rows"],summary["rows"])
        options = coop._payload(args,None,None)
        for field in ("mirror","layer","board","order","wave"):
            scenes = deepcopy(result["encounters"])
            p = scenes[-1]["plans"][0]
            if field=="mirror":
                p["boards"]["b"][0]["field"]["col"] += 1
            elif field=="layer":
                p["inactive"]["a"] = {}
            elif field=="board":
                p["boards"]["a"][0]["skill"] = 3
            elif field=="order":
                scenes.reverse()
            else:
                scenes[-1]["waves"] = []
            with self.subTest(field=field), self.assertRaises(ValueError):
                coop._review(scenes,options)

    def test_both_sides_share_seeds_and_keep_separate_gate_counts(self):
        args = dict(party(2),trials=2,team_lp=2,seed=1,wave_seed=1)
        args["plans"].append(example(500)["plans"][1])
        result = coop.run(self.engine,args)
        self.assertEqual(len(coop.case_keys(result)),4)
        for i,plan in enumerate(result["pair_review"]["plans"]):
            self.assertEqual((plan["total"],plan["groups"]["ab"]["total"]),(4,2))
            self.assertEqual([(g["pairs"][0],g["seed"]) for g in plan["games"]],
                             [("ab",1),("ab",2),("ba",1),("ba",2)])
            self.assertEqual(plan["games"][0]["hidden"],i==0)
        self.assertIn("种子",build_components(coop.NAME,result)[1]["headers"])

    def test_hidden_redraw_four_players_tracks_field_order(self):
        plan = dict(label="四队",**{k:board(w) for k,w in zip("abcd",["余","夕","折桠","锏"])})
        args = dict(round_no=15,boss="胄",stage=4,plans=[plan],team_lp=1,all_pairings=True)
        result = coop.run(self.engine,args)
        info, = result["pair_review"]["plans"]
        self.assertEqual((info["total"],info["wins"]),(24,0))
        self.assertNotIn("unlocks",info)
        self.assertTrue(all("hidden" not in g for g in info["games"]))
        self.assertEqual({k:v["total"] for k,v in info["groups"].items()},dict(b=8,c=8,d=8))
        self.assertEqual(len(coop.case_keys(result)),24)
        summary,a,b = build_components(coop.NAME,result)
        self.assertNotIn("进隐藏",summary["headers"])
        self.assertEqual(summary["headers"][1],"甲的搭档")
        self.assertEqual([len(c["rows"]) for c in (a,b)],[12,12])
        self.assertIn(["cd","ab"],[g["pairs"] for g in info["games"]])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class PairingChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_saved_team_swap_and_teammate_board(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        args = dict(round_no=15,boss="胄",team_lp=1,plans=[dict(label="两队",a=board("夕"),b=[dict(name="余")])])
        token = board_codes.encode(4,board_codes.parse(4,["余"],["C5左*"]))
        provider = TracingProvider([call(coop.NAME,**args),reply("两种左右排法都没打过。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 雪 角峰")
            await self.post(f"/ask -配对 雪,{token} -换 角峰=夕 第15轮胄，两人共1血。全精锐空装，甲自动摆，种子1。换边能过吗？")
            self.assertIn("两种左右排法",self.last())
        task = self.store.get(1)
        self.assertEqual(task.stage,"complete")
        self.assertIn(board_codes.PAIRING_CONTEXT[2],task.question)
        self.assertIn("乙队普通轮战场04",task.question)
        data = json.loads(next(row["output"] for row in provider.requests[-1]["history"]
                               if row.get("call_id")==coop.NAME and "output" in row))
        self.assertFalse(data["auto_pairs"] or data["auto_stage"])
        scene, = data["encounters"]
        self.assertEqual(scene["plans"][0]["boards"]["a"][0]["name"],"夕")
        self.assertEqual(scene["plans"][0]["boards"]["b"][0]["field"]["dir"],"RIGHT")
        plan, = data["pair_review"]["plans"]
        self.assertEqual([g["pairs"] for g in plan["games"]],[["ab"],["ba"]])
        self.assertEqual(plan["wins"],0)
