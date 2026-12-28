"""Exact placement ties, untouched rosters, and target-lane simulations."""
from contextlib import closing
from itertools import permutations
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from stronghold import board_codes as codes, board_transfer as bt, normal_defense as normal
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES, usage_for
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_match_selection as chat, test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import FIRST,OTHER,LEAD,TOKEN,text
from tests.test_metric_routing import call,reply
from tests.test_qq import MEMBER
from tests.test_route_paths import response


def map_reply(*args):
    return bt.map_command(["map",*args],lambda s:s)


def leave(stage,*allowed):
    return [r+str(c) for r,line in zip("ABCD",codes.TILES[stage]) for c,kind in enumerate(line,1)
            if kind!="-" and r+str(c) not in allowed]


class Positions(unittest.TestCase):
    def test_strictly_keep_unspecified_skills_and_all_non_position_fields(self):
        for original in (TOKEN,FIRST,LEAD,OTHER):
            _,old,layers=codes.read(original)
            for stage in codes.TILES:
                plan=bt.Layouts(original,stage,[])
                for n in range(1,plan.count+1):
                    row=plan.option(n)
                    target,unit,stacks=codes.read(row["code"])
                    self.assertEqual((target,stacks),(stage,layers))
                    self.assertEqual([dict(a,row=b["row"],col=b["col"]) for a,b in zip(old,unit,strict=True)],unit)
                    self.assertEqual(len(row["moves"]),plan.changed)
                    self.assertEqual(sum(abs(a[k]-b[k]) for a,b in zip(old,unit) for k in ("row","col")),plan.distance)
                    self.assertEqual(row["code"].split(".")[0],original.split(".")[0])
        self.assertEqual(map_reply("04",TOKEN).splitlines()[0],TOKEN)
        self.assertIn("原位",map_reply("04",TOKEN))

    def test_legal_occupant_must_move_to_high_tile_for_ground_unit(self):
        plan=bt.Layouts(OTHER,5,leave(5,"B4","C4","C3"))
        self.assertEqual((plan.changed,plan.distance,plan.count),(2,3,1))
        self.assertEqual(plan.option(1)["moves"],["烈夏 B3→B4","乌啾 B4→C3"])
        with self.assertRaisesRegex(ValueError,"地面"):
            bt.Layouts(OTHER,5,leave(5,"B3","B4","C3"))

    def test_exhaustive_permutations_on_crowded_maps(self):
        _,original,layers=codes.read(OTHER)
        for stage in codes.TILES:
            pool=leave(stage)[:4]+leave(stage)[-3:]
            free=leave(stage,*pool)
            plans={}
            for positions in permutations(pool,3):
                try:
                    units=codes.parse(stage,[u["name"] for u in original],positions)
                except ValueError:
                    continue
                score=(sum(codes.cell(a)!=codes.cell(b) for a,b in zip(original,units)),
                       sum(abs(a[k]-b[k]) for k in ("row","col") for a,b in zip(original,units)))
                plans.setdefault(score,set()).add(positions)
            result=bt.Layouts(OTHER,stage,free)
            self.assertEqual((result.changed,result.distance),min(plans))
            positions=[tuple(map(codes.cell,codes.read(result.option(i+1)["code"])[1])) for i in range(result.count)]
            self.assertEqual(len(positions),len(set(positions)))
            self.assertEqual(set(positions),plans[min(plans)])

    def test_numbered_ties_no_silent_truncation_or_partial_ranking(self):
        reserve=["D6","A5","D2","D4","B4"]
        args=dict(code=FIRST,target=12,reserve=reserve)
        with patch.object(normal,"simulate") as worker:
            r=bt.run(SimpleNamespace(commit="test"),args)
            self.assertEqual((r["count"],r["changed"],r["distance"],len(r["rows"]),r["best"]),(42,4,4,16,[]))
            self.assertIn("前 16 种",build_components(bt.NAME,r)[0]["note"])
            with self.assertRaisesRegex(ValueError,"42种"):
                bt.run(SimpleNamespace(commit="test"),dict(args,round_no=2))
            worker.assert_not_called()
        replies={map_reply("12",FIRST,*reserve,f"第{i}种").splitlines()[0] for i in range(1,43)}
        self.assertEqual(len(replies),42)
        self.assertTrue({x["code"] for x in r["rows"]}<=replies)

    def test_bad_locations_maps_numbers_and_ambiguous_sources(self):
        for p in [[],["1",FIRST],["05","unknown"],["05",FIRST,"A2"],["05",FIRST,"c4","C4"],
                  ["05",FIRST,"B4左"],["05",FIRST,"第0种"],["05",FIRST,"第6种"],["05",FIRST,"第1种","B5"]]:
            with self.subTest(p=p),self.assertRaises(ValueError):
                map_reply(*p)
        with patch.object(normal,"simulate") as worker:
            for extra in [dict(seed=1),dict(reserve="B5"),dict(reserve=[None]),dict(target=True),
                          dict(code=12),dict(round_no=14),dict(trials=13,round_no=1),dict(units=[])]:
                with self.subTest(extra=extra),self.assertRaises(ValueError):
                    bt.run(SimpleNamespace(commit="test"),dict(dict(target=5,code=FIRST),**extra))
            worker.assert_not_called()
        with self.assertRaisesRegex(ValueError,"只带一张"):
            bt.apply_question({},text(FIRST,"甲队")+"\n"+text(OTHER,"乙队"),{},None)
        with self.assertRaisesRegex(ValueError,"沿用"):
            bt.apply_question(dict(code=OTHER),text(FIRST),{},None)
        args=dict(target=5)
        bt.apply_question(args,text(FIRST),{},None)
        self.assertEqual(args,dict(target=5,code=FIRST))

    def test_cancel_before_simulation_and_check_full_cost_before_combat(self):
        args=dict(code=OTHER,target=6,round_no=4,trials=3)
        board=[dict(u,skill=u.get("skill",2),module=None) for u in codes.read(bt.Layouts(OTHER,6,[]).option(1)["code"])[1]]
        stub=dict(board=board,stage_id="act3autochess_m06",stage="目标",seconds=70,tiles=[],wave="w",enemy="e")
        with patch.object(normal,"simulate",return_value=stub) as worker, \
                patch.object(bt,"check_scale",side_effect=ValueError("超预算")) as guard,self.assertRaisesRegex(ValueError,"超预算"):
            bt.run(SimpleNamespace(commit="test"),args)
        self.assertEqual(worker.call_count,1)
        guard.assert_called_once_with(6,70)
        with patch.object(bt,"check_cancelled",side_effect=ValueError("已取消")), \
                patch.object(normal,"simulate") as worker,self.assertRaisesRegex(ValueError,"已取消"):
            bt.run(SimpleNamespace(commit="test"),args)
        worker.assert_not_called()
        sample=dict(move=None,runs=[dict(seed=s,leaks=0) for s in (1,2,3)])
        for change in (dict(wave="x"),dict(board=board[::-1]),dict(cases=[dict(sample,runs=sample["runs"][:-1])])):
            first=dict(stub,cases=[sample])
            with patch.object(normal,"simulate",side_effect=[stub,dict(first,**change)]),self.assertRaisesRegex(ValueError,"未采用"):
                bt.run(SimpleNamespace(commit="test"),args)


class TransferChat(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=chat.MatchSelection.asyncSetUp
    send=chat.MatchSelection.send

    async def test_map_command_scopes_and_help(self):
        await self.send("/team save 雪 角峰 锏")
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn(scheme.render("/team map 05 棋盘码"),usage_for("/team",scheme))
        cmd=f"/team map 05 {FIRST} c4 第2种"
        msg=await self.send(cmd,MEMBER+1)
        self.assertIn("图04 → 图05，留空C4",msg)
        self.assertIn("并列摆法 2/3",msg)
        self.assertIn("灵知 B2→B3",msg)
        self.assertIn(f"/ask -队 {FIRST}",msg)
        code=msg.splitlines()[0]
        self.assertIn("普通轮图05",await self.send("/team board "+code))
        self.assertIn("角峰、锏",await self.send("/team show 雪"))
        self.assertIn("图05可用",await self.send(f"/team map 05 {FIRST} A1"))
        self.assertFalse(self.asked)
        with closing(self.memory._connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM player_teams").fetchone()[0],1)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Match(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=BattleEngine.configured()

    def test_all_nearest_choices_share_the_same_wave_and_return_real_skills(self):
        args=dict(code=FIRST,target=5,reserve=["c4"],round_no=5,trials=3)
        r=run_local_tool(bt.NAME,args,battle_engine=self.engine)
        self.assertEqual((r["count"],r["simulations"],r["best"]),(3,9,[1,2]))
        self.assertEqual([v["leaks"] for v in r["rows"]],[[0,0,0],[0,0,0],[1,1,1]])
        self.assertEqual(len(bt.case_keys(r)),3)
        for row in r["rows"]:
            stage,units,layers=codes.read(row["code"])
            self.assertEqual((stage,layers),(5,{"谢拉格":190}))
            self.assertEqual([u["skill"] for u in units],[2,3,2,2,2])
            self.assertEqual(units[1]["items"],["金精准狙击镜","可靠怀表"])
            self.assertNotIn("C4",map(codes.cell,units))
        table,=build_components(bt.NAME,r)
        self.assertIn("留空 C4",table["note"])
        self.assertEqual(table["rows"][1][-1],"0（最少）")
        self.assertEqual(table["rows"][2][-1],"3")

    def test_no_map_change_reserving_a_square(self):
        args=dict(code=OTHER,target=10,reserve=["C4"],round_no=4)
        r=bt.run(self.engine,args)
        self.assertEqual([v["leaks"] for v in r["rows"]],[[11],[7],[6]])
        self.assertEqual(r["best"],[3])
        self.assertEqual(r["rows"][2]["moves"],["赫拉格 C4→D4"])
        self.assertEqual((r["changed"],r["distance"]),(1,1))

    def test_unspecified_skill_obeys_preferences_explicit_skill_respected(self):
        args=dict(code=FIRST,target=10,round_no=5)
        r=bt.run(self.engine,args,skill_preferences={"角峰":(1,),"锏":(2,)})
        self.assertEqual((r["count"],r["changed"],r["distance"]),(1,0,0))
        self.assertEqual([u["skill"] for u in codes.read(r["rows"][0]["code"])[1]][:2],[1,3])
        with self.assertRaisesRegex(ValueError,"技能"):
            bt.run(self.engine,args,player_skills={"锏":(1,)})


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class TransferDelivery(unittest.IsolatedAsyncioTestCase):
    setUp=durable.DurableQQTest.setUp
    service=durable.DurableQQTest.service
    post=durable.DurableQQTest.post
    bridge=durable.DurableQQTest.bridge
    last=durable.DurableQQTest.last

    async def test_real_board_selected_once_for_the_target_map(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([call(bt.NAME,round_no=4,target=6),reply("烈夏从B3挪到D3，只漏3只。同样两格，放在B5漏12只。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -队 {OTHER} 换到图06，尽量照原样摆，最近的摆法里第4轮哪种漏得少？")
            self.assertIn("D3",self.last())
        record=self.store.get(1)
        self.assertEqual(record.stage,"complete")
        self.assertNotIn("B2.",record.question)
        result=json.loads(next(row["output"] for row in provider.requests[-1]["history"]
                              if row.get("call_id")==bt.NAME and "output" in row))
        self.assertEqual((result["source"],result["target"],result["best"]),(10,6,[2]))
        self.assertEqual([r["leaks"] for r in result["rows"]],[[12],[3]])
