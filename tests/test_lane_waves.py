"""Compare real enemy rosters. All chat events and stores are temporary."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes as codes, lane_defense, lane_waves as waves, normal_defense as normal
from stronghold.assistant import Assistant, run_local_tool
from stronghold import methods
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import FIRST, TOKEN, text
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


KINDS = ["飞行","隐匿","复苏"]


def ask(**kw):
    return dict(dict(code=TOKEN, round_no=5, move=["耶拉"], trials=2), **kw)


class Conditions(unittest.TestCase):
    def test_reject_ambiguous_or_impossible_requests_before_search(self):
        with patch.object(normal,"simulate") as worker:
            for bad in (dict(round_no=14), dict(kinds=["飞行"]),dict(kinds=["飞行","飞行"]),dict(kinds=["持续",[]]),
                        dict(kinds=["持续","特殊"]),dict(wave_count=7),dict(wave_count=True),dict(wave_seed=12),
                        dict(wave_seeds=[1,1]),dict(wave_seeds=[1,False]),dict(wave_seeds=[0,1]),
                        dict(wave_seeds=[1,2],kinds=KINDS),dict(wave_count=3,kinds=KINDS),dict(kinds=None),
                        dict(move=["耶拉","耶拉"]),dict(move=["山"]),dict(move=None),dict(max_leaks=-1),
                        dict(stage=4),dict(units=[]),dict(layers={}),dict(trials=13)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    waves.run(None,ask(**bad))
            worker.assert_not_called()

    def test_board_prompt_and_all_help_schemes(self):
        args = dict(round_no=5, kinds=KINDS)
        choices = waves.apply_question(args,text(FIRST),{},None)
        payload, select, target = waves._settings(args,None,choices)
        self.assertEqual((target,select),(0,dict(kinds=KINDS,count=3)))
        self.assertEqual(payload["move"],["角峰","锏","耶拉","灵知","野鬃"])
        self.assertEqual(payload["layers"],{"谢拉格":190})
        self.assertEqual(payload["units"][1]["items"],["金精准狙击镜","可靠怀表"])
        for query in ("第5轮飞行、隐匿、复苏各试2场，只动耶拉，哪格最稳？","几种来怪提前只挪一个人能守吗？"):
            cards = methods.recommend(query,dict(patch="1.0.1",season="卫戍协议·规程",sequence="Ⅰ"),{waves.NAME})
            self.assertEqual([m.tool for m in cards],[waves.NAME])
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme,topic="ask")
            self.assertIn("第5轮飞行、隐匿、复苏",guide)
            self.assertIn("看清来敌再挪",guide)

    def test_worst_first_and_no_mixing_the_winners(self):
        stage, board, layers = codes.read(TOKEN)
        moves = [None,dict(name="耶拉",row=10,col=3),dict(name="耶拉",row=10,col=4)]
        foes = [dict(wave_seed=1),dict(wave_seed=2)]
        # The original has the fewest leaks in total but one bad sample.
        groups = [[[0,0],[2,2],[1,1]],[[0,5],[2,2],[1,3]]]
        r = waves._rank(stage,board,layers,moves,foes,groups,1)
        self.assertEqual(r["best"]["cell"],"C2")
        self.assertFalse(r["adaptive_pass"])
        self.assertEqual(r["hardest"],[1,2])
        r = waves._rank(stage,board,layers,moves,foes,[[[0],[2],[4]],[[5],[2],[1]]],1)
        self.assertEqual((r["passed"],r["adaptive_pass"]),(0,True))
        self.assertEqual([w["gap"] for w in r["waves"]],[2,1])
        self.assertEqual(r["waves"][1]["best"]["cell"],"C3")
        r = waves._rank(stage,board,layers,moves,foes,[[[0],[0],[0]],[[1],[1],[1]]],1)
        self.assertEqual((r["tied"],r["passed"],r["best"]["name"]),(3,3,None))

    def test_mismatched_rosters_seeds_moves_and_boards(self):
        wave = dict(wave_seed=1,template="T",seconds=100,kind="飞行",featured="甲",foes=[dict(key="A",name="甲",count=2)])
        scene = dict(wave="T",roster=wave,seconds=100,board=[],moves=[None],stage_id="act3autochess_m04",tiles=[])
        with patch.object(normal,"simulate",return_value=dict(stage=4,waves=[wave,dict(wave,wave_seed=2)])), \
                self.assertRaisesRegex(ValueError,"来敌"):
            waves._preview(None,{},{"count":2})
        for bad in (dict(roster=dict(wave,wave_seed=2)),dict(board=[{}]),dict(moves=[]),
                    dict(cases=[dict(move=None,runs=[dict(seed=2,leaks=0)])]),
                    dict(cases=[dict(move=None,runs=[dict(seed=1,leaks=-1)])])):
            with patch.object(normal,"simulate",return_value=dict(traces=[dict(scene,**bad)])), self.assertRaises(ValueError):
                waves._measure(None,{},scene,[wave],[1])

    def test_batch_can_end_inside_a_wave_without_moving_any_seed(self):
        moves = [None]+[dict(name="耶拉",row=10,col=col) for col in range(2,8)]
        layout = dict(moves=moves,stage_id="act3autochess_m04",board=[],tiles=[])
        scenes = [dict(wave_seed=seed,seconds=120,template="T") for seed in [21,6,19]]
        seeds = list(range(2,10))
        batches = []

        def simulate(engine, payload):
            traces = []
            n = 0
            for part in payload["cross_batch"]:
                scene = next(w for w in scenes if part["wave_seed"] == w["wave_seed"])
                cases = []
                for i in range(part["first"],part["last"]):
                    runs = [dict(seed=s,leaks=scene["wave_seed"]+i+s) for s in seeds]
                    cases.append(dict(move=moves[i],runs=runs))
                    n += len(runs)
                traces.append(dict(layout,roster=scene,cases=cases,wave="T",seconds=120))
            batches.append(n)
            return dict(traces=traces)

        with patch.object(normal,"simulate",side_effect=simulate):
            rows = waves._measure(None,{},layout,scenes,seeds)
        self.assertEqual(batches,[72,72,24])
        self.assertEqual(rows,[[[k+i+s for s in seeds] for i in range(7)] for k in [21,6,19]])

    def test_full_comparison_is_reserved_before_fighting(self):
        layout = dict(board=[],moves=[None]+[dict(name="耶拉",row=10,col=c) for c in range(2,11)],
                      stage_id="act3autochess_m04",roster=dict(wave_seed=1,seconds=120))
        preview = [dict(wave_seed=i,seconds=120) for i in range(1,5)]
        with patch.object(waves,"_preview",return_value=(4,preview,layout)), patch.object(normal,"simulate") as sim:
            with self.assertRaisesRegex(ValueError,"360"):
                waves.run(None,ask(wave_count=4,trials=10))
            with patch.object(waves,"check_scale",side_effect=ValueError("限额")) as guard, self.assertRaisesRegex(ValueError,"限额"):
                waves.run(None,ask(wave_count=4,trials=9))
            guard.assert_called_once_with(360,120)
            sim.assert_not_called()


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Match(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_same_position_in_every_wave_and_replayable_code(self):
        r = run_local_tool(waves.NAME,ask(kinds=KINDS,max_leaks=9),battle_engine=self.engine)
        self.assertEqual((r["count"],r["simulations"],len(waves.case_keys(r))),(12,72,36))
        self.assertEqual([w["wave_seed"] for w in r["waves"]],[19,16,1])
        self.assertEqual(r["original"]["leaks"],[0,0,12,12,10,8])
        self.assertEqual((r["best"]["origin"],r["best"]["cell"],r["best"]["leaks"]),("D2","C2",[0,0,9,8,9,9]))
        self.assertTrue(r["best"]["passed"])
        self.assertEqual((r["waves"][2]["best"]["cell"],r["waves"][2]["gap"]),("C3",2))
        stage,units,layers = codes.read(r["best"]["code"])
        replay = lane_defense.run(self.engine,dict(stage=stage,units=units,layers=layers,round_no=5,trials=2,wave_seed=16))
        self.assertEqual(replay["original"]["leaks"],r["waves"][1]["fixed"])
        table, = build_components(waves.NAME,r)
        self.assertIn("耶拉 D2→C2",table["title"])
        self.assertIn("扶桥老手",table["rows"][1][0])
        self.assertIn("能全部达标",table["note"])

    def test_only_actual_enemies_and_distinct_compositions(self):
        r = waves.run(self.engine,ask(round_no=1,move=[],trials=1))
        self.assertEqual([w["wave_seed"] for w in r["waves"]],[1,3,4])
        self.assertTrue(all(w["kind"] is None and w["featured"] is None for w in r["waves"]))
        self.assertIn("源石虫",build_components(waves.NAME,r)[0]["rows"][0][1])
        self.assertEqual((r["count"],r["passed"],r["best"]["name"]),(1,1,None))
        with self.assertRaisesRegex(ValueError,"种类和数量相同"):
            waves.run(self.engine,ask(round_no=1,wave_seeds=[1,2]))
        with self.assertRaisesRegex(ValueError,"没找到实际出场"):
            waves.run(self.engine,ask(round_no=2,kinds=KINDS))

    def test_fixed_map_without_code_and_stationary_comparison(self):
        r = waves.run(self.engine,dict(units=[dict(name="锏")],move=[],round_no=5,seed=7,wave_seeds=[19,16]))
        self.assertTrue(r["auto_stage"] and r["board"][0]["auto"])
        self.assertEqual((r["stage_id"],r["seeds"],r["count"]),("act3autochess_m05",[7],1))
        self.assertEqual([w["kind"] for w in r["waves"]],KINDS[:2])
        self.assertEqual(r["original"],r["best"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_question_brings_original_board_to_each_wave(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(waves.NAME,round_no=5,kinds=KINDS,move=["耶拉"],trials=2,max_leaks=9),
            reply("耶拉从D2移到C2，三波各试两场，飞行都不漏，隐匿漏9和8只，复苏都漏9只。确定来复苏时放C3，两场各漏7只。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        battle_engine=BattleEngine.configured(), allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -队 {TOKEN} 第5轮飞行、隐匿、复苏各试2场，只动耶拉，哪格最稳？每场最多漏9只。")
            self.assertIn("耶拉从D2移到C2",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first,last = provider.requests
        self.assertIn(waves.NAME,{t["name"] for t in first["tools"]})
        data = json.loads(next(row["output"] for row in last["history"] if row.get("call_id")==waves.NAME and "output" in row))
        self.assertEqual((data["count"],data["best"]["cell"]),(12,"C2"))
        self.assertEqual(data["hardest"],[16,1])
        self.assertEqual(data["waves"][-1]["best"]["leaks"],[7,7])
