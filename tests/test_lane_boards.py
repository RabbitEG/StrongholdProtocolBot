"""Alternative teams, with no shared units, HP or wave-specific luck."""
import json
import os
import unittest
from itertools import combinations,product
from unittest.mock import patch

from stronghold import board_codes as codes, lane_boards as compare, lane_waves, normal_defense, methods
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import FIRST,OTHER,LEAD,MATE,text
from tests.test_metric_routing import call,reply
from tests.test_route_paths import response

WOLF = "B1.AQEBMGECBUMGKFIQAIEA"
BIRD = "B1.AQPRMGECBUMGKFIQ4BOQ"
SHIELD = "B1.ARERMCECBUMGKFIQQGEQ"
TYPE = "B1.ASHRMEECBUMGKFIQT66A"
KINDS = ["飞行","隐匿","复苏"]
QUESTION = "第5轮飞行、隐匿、复苏，照抄哪盘最稳？每场最多漏9只，至少存几张盘？"


def ask(**overrides):
    return dict(dict(boards=[BIRD,TYPE],round_no=5,kinds=KINDS,max_leaks=9),**overrides)


class Conditions(unittest.TestCase):
    def test_only_same_map_comparable_inputs_and_exact_total_limit(self):
        with patch.object(normal_defense,"simulate") as worker:
            for bad in (dict(round_no=14),dict(boards=[TYPE]),dict(boards=[BIRD,OTHER]),
                        dict(boards=[TYPE]*5),dict(boards=[TYPE,1]),dict(turn=[]),dict(turn=["锏","锏"]),
                        dict(turn=["初雪"]),dict(turn_one=1),dict(turn_one=False,turn=["锏"]),
                        dict(wave_seeds=[19,16]),dict(boards=[LEAD,MATE],turn_one=True,trials=3)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    compare.run(None,ask(**bad))
            worker.assert_not_called()
        setups,_,_,n=compare._settings(ask(boards=[LEAD,MATE],turn_one=True,trials=2),None,None)
        self.assertEqual((n,len(setups[1]["facing"])),(300,25))

    def test_single_known_wave_and_turn_whitelist(self):
        setups,select,_,n=compare._settings(ask(kinds=["飞行"],turn=["鸿雪"],trials=2),None,None)
        self.assertEqual((select["count"],n),(1,10))
        self.assertEqual([len(p["facing"]) for p in setups],[1,4])
        with self.assertRaises(ValueError):
            lane_waves._settings(dict(code=TYPE,round_no=5,kinds=["飞行"]),None,None)

    def test_ticket_never_reorders_or_omits_an_alternative(self):
        original = "\n".join([text(BIRD,"甲队"),text(TYPE,"乙队"),text(FIRST,"丙队")])
        args = {}
        skills = compare.apply_question(args,original,{},None)
        self.assertEqual(args,dict(boards=[BIRD,TYPE,FIRST]))
        self.assertIsInstance(skills,normal_defense.BoardSkills)
        for change in ([TYPE,BIRD,FIRST],[BIRD,TYPE],None):
            with self.subTest(change=change),self.assertRaises(ValueError):
                compare.apply_question(dict(boards=change),original,{},None)
        for context in (codes.PARTY_CONTEXT,codes.PAIRING_CONTEXT[3],codes.ASSAULT_CONTEXT[3],"丁队干员为锏、初雪。"):
            with self.assertRaises(ValueError):
                compare.apply_question({},original+"\n"+context,{},None)

    def test_board_skill_is_local_to_that_seat(self):
        stage,rows,layers=codes.read(BIRD)
        codes_by_skill=[]
        for i in (1,3):
            next(u for u in rows if u["name"]=="锏")["skill"]=i
            codes_by_skill.append(codes.encode(stage,rows,layers))
        question=text(codes_by_skill[0],"甲队")+"\n"+text(codes_by_skill[1],"乙队")
        args=ask(boards=codes_by_skill)
        skills=compare.apply_question(args,question,{"锏":(3,)},None)
        setups,_,_,_=compare._settings(args,None,skills)
        self.assertEqual([next(u["skill"] for u in p["units"] if u["name"]=="锏") for p in setups],[1,3])

    def test_two_orientations_of_one_board_count_as_two_saved_codes(self):
        variants=[dict(turn=None,leaks=[[0,1],[2,0]]),dict(turn={"name":"锏"},leaks=[[2,1],[1,0]])]
        self.assertIsNone(compare._cover(variants,2,0))
        cover=compare._cover(variants,2,1)
        self.assertEqual((cover["count"],cover["turns"],cover["use"]),(2,1,[1,2]))

    def test_independent_set_enumeration_for_three_waves_and_three_boards(self):
        for a,b,c in product(range(8),repeat=3):
            rows=[dict(turn=(None if i==0 else {"name":"锏"}),leaks=[[0 if v&(1<<j) else 1] for j in range(3)])
                  for i,v in enumerate([a,b,c])]
            expected=min(((len(ids),sum(i!=0 for i in ids),ids) for n in range(1,4)
                          for ids in combinations(range(3),n)
                          if all(any(rows[i]["leaks"][w]==[0] for i in ids) for w in range(3))),default=None)
            out=compare._cover(rows,3,0)
            self.assertEqual(expected and expected[:2],out and (out["count"],out["turns"]))
            if out:
                self.assertTrue(all(out["boards"][n-1]["leaks"][w]==[0] for w,n in enumerate(out["use"])))

    def test_reserve_budget_once_and_reject_different_spawns_before_ranking(self):
        def preview(engine,p,select):
            w=dict(wave_seed=19,seconds=100)
            if p["units"][0]["name"]=="鸿雪":
                w["seconds"]=101
            return 4,[w],dict(stage_id="act3autochess_m04",roster=w,moves=p["facing"])
        with patch.object(lane_waves,"_preview",side_effect=preview),patch.object(lane_waves,"_measure") as measure:
            with self.assertRaisesRegex(ValueError,"不一致"):
                compare.run(None,ask(kinds=["飞行"]))
            with patch.object(compare,"check_scale",side_effect=ValueError("限额")) as scale:
                with self.assertRaisesRegex(ValueError,"限额"):
                    compare.run(None,ask(boards=[WOLF,BIRD],kinds=["飞行"],turn_one=True,trials=2))
                scale.assert_called_once_with(40,100)
            measure.assert_not_called()

    def test_guidance(self):
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn(QUESTION,help_text(scheme,topic="ask"))
        version=dict(patch="1.0.1",season="卫戍协议·规程",sequence="Ⅰ")
        self.assertEqual([m.tool for m in methods.recommend(QUESTION,version,{compare.NAME})],[compare.NAME])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"),"未配置独立引擎")
class Match(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_minimum_saved_boards_is_not_the_adaptive_winner_list(self):
        r=run_local_tool(compare.NAME,ask(boards=[WOLF,BIRD,SHIELD,TYPE],trials=2),battle_engine=self.engine)
        self.assertEqual((r["count"],r["simulations"],len(compare.case_keys(r))),(4,24,12))
        self.assertEqual([w["wave_seed"] for w in r["waves"]],[19,16,1])
        self.assertEqual((r["best"]["seat"],r["best"]["worst"]),("丙",10))
        self.assertEqual([w["seat"] for w in r["waves"]],["丁","乙","甲"])
        self.assertEqual([p["seat"] for p in r["cover"]["boards"]],["乙","丁"])
        self.assertEqual(r["cover"]["use"],[2,1,1])
        table,summary=build_components(compare.NAME,r)
        self.assertIn("丙盘",table["title"])
        self.assertIn("至少备 2 张盘",summary["title"])
        self.assertIn("乙盘",summary["rows"][2][-1])

    def test_turn_can_change_the_winner_and_is_encoded(self):
        r=compare.run(self.engine,ask(boards=[WOLF,TYPE],turn_one=True,max_leaks=11))
        self.assertEqual((r["count"],r["simulations"]),(20,60))
        self.assertEqual((r["original"]["seat"],r["best"]["seat"]),("甲","乙"))
        self.assertEqual((r["original"]["total"],r["best"]["total"]),(27,26))
        self.assertEqual(r["best"]["turn"],dict(name="鸿雪",cell="C5",before="RIGHT",after="DOWN"))
        _,rows,_=codes.read(r["best"]["code"])
        self.assertEqual(next(u["dir"] for u in rows if u["name"]=="鸿雪"),"DOWN")
        self.assertEqual(r["cover"]["turns"],0)

    def test_cap_must_pass_each_seed(self):
        r=compare.run(self.engine,ask(boards=[BIRD,TYPE],kinds=["飞行"],trials=2,max_leaks=8))
        self.assertIsNone(r["cover"])
        self.assertEqual(r["missed"],[19])
        self.assertEqual(r["best"]["leaks"],[[9,9]])
        self.assertIn("19",build_components(compare.NAME,r)[1]["note"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"),"未配置独立引擎")
class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_task_supplies_both_unrelated_rosters(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([call(compare.NAME,round_no=5,kinds=["飞行","隐匿"],max_leaks=9),
            reply("需要两张盘。飞行选乙盘，漏9只。隐匿选甲盘，漏8只。只备一张最稳选甲盘，但飞行会漏11只。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -队 {BIRD} -对照 {TYPE} 第5轮飞行和隐匿，照抄哪盘最稳？每场最多漏9只，要存几张盘？")
            self.assertIn("需要两张盘",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first,last=provider.requests
        self.assertIn(compare.NAME,{tool["name"] for tool in first["tools"]})
        r=json.loads(next(v["output"] for v in last["history"] if v.get("call_id")==compare.NAME and "output" in v))
        self.assertEqual([p["board"][0]["name"] for p in r["sources"]],["夜莺","鸿雪"])
        self.assertEqual(r["cover"]["use"],[2,1])

