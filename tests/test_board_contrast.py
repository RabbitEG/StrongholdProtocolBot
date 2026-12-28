"""Two portable boards, controls for each subset of differences, no writes to personal teams."""
from contextlib import closing
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes as codes, board_contrast as contrast, normal_defense
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES, usage_for
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_match_selection as chat, test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import FIRST,SECOND,OTHER,text
from tests.test_metric_routing import call,reply
from tests.test_qq import MEMBER
from tests.test_route_paths import response


BOTH = "B2.AQCXEFQAAAAIEDA4EQJWKHAAAAAFCCQAAAAH6GAAAAAAZPV6WU"
HIGH = "B2.BIBVECYGAAAHOFIAK4JQGDATAAAB2LCW7U"


def command(a,b,*parts):
    return contrast.diff_command(["diff",a,b,*parts],lambda s:s)


class Inputs(unittest.TestCase):
    def test_diff_and_import_by_name_even_if_the_order_changes(self):
        stage,right,layers=codes.read(BOTH)
        reversed_code=codes.encode(stage,right[::-1],layers)
        report=command(FIRST,reversed_code)
        self.assertIn("3 类变化",report)
        self.assertIn("锏 左→右",report)
        self.assertIn("名单顺序",report)
        self.assertEqual(command(FIRST,reversed_code,"装备").splitlines()[0],SECOND)
        self.assertEqual(command(FIRST,reversed_code,"装备","朝向").splitlines()[0],BOTH)
        self.assertEqual(command(FIRST,reversed_code,"装备","朝向","名单顺序").splitlines()[0],reversed_code)
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn(scheme.render("/team diff 甲棋盘码 乙棋盘码"),usage_for("/team",scheme))
        for bad in (["装备","装备"],["站位"],["重复"]):
            with self.assertRaises(ValueError):
                command(FIRST,BOTH,*bad)

    def test_skill_promotion_position_and_layers_use_complete_categories(self):
        stage,units,layers=codes.read(FIRST)
        units[0]["row"],units[0]["col"]=units[1]["row"],units[1]["col"]
        units[1].update(row=10,col=6)
        units[0].update(skill=1,elite=True)
        units[1].pop("skill")
        other=codes.encode(stage,units,{})
        report=command(FIRST,other)
        self.assertIn("角峰 C5→B4",report)
        self.assertIn("锏 S3→随设置",report)
        self.assertIn("谢拉格 190→0",report)
        self.assertIn("角峰 初始→精锐",report)
        self.assertEqual(command(FIRST,other,"技能","层数","精锐","站位").splitlines()[0],other)
        self.assertIn("条件相同",command(other,other))

    def test_incompatible_conditions_blocked_before_simulation(self):
        stage,units,layers=codes.read(FIRST)
        short=codes.encode(stage,units[:-1],layers)
        with patch.object(normal_defense,"simulate") as worker:
            for bad in (dict(b=OTHER),dict(b=short),dict(b=BOTH[:-1]),dict(a=None),dict(round_no=14),
                        dict(max_leaks=True),dict(max_leaks=-1),dict(trials=13),dict(stage=4),dict(move=[])):
                with self.subTest(bad=bad),self.assertRaises(ValueError):
                    contrast.run(None,dict(dict(round_no=5,a=FIRST,b=BOTH),**bad))
            worker.assert_not_called()
        for other in (short,OTHER,BOTH[:-1]):
            with self.assertRaises(ValueError):
                command(FIRST,other)

    def test_ticket_preserves_the_actual_two_sources(self):
        q=text(FIRST,"甲队")+"\n"+text(BOTH,"乙队")
        args={}
        skills=contrast.apply_question(args,q,{},None)
        self.assertEqual(args,{"a":FIRST,"b":BOTH})
        self.assertEqual(contrast._settings(dict(args,round_no=5),{"锏":(1,)},skills)[1]["units"][1]["skill"],3)
        for question in (text(FIRST),q+"\n"+codes.PARTY_CONTEXT,q+"\n"+text(FIRST,"丙队")):
            with self.assertRaises(ValueError):
                contrast.apply_question({},question,{},None)
        with self.assertRaises(ValueError):
            contrast.apply_question({"a":SECOND},q,{},None)

    def test_per_seed_threshold_and_tied_minima(self):
        rows=[dict(take=t,leaks=l) for t,l in
              [([],[1,8]),(["朝向"],[3,3]),(["装备"],[3,3]),(["朝向","装备"],[2,4])]]
        self.assertEqual(contrast._rank(rows,None)["minimum"],[3])
        self.assertEqual(contrast._rank(rows,3)["minimum"],[1,2])
        self.assertEqual(contrast._rank(rows,3)["best"],[1,2])
        self.assertEqual(contrast._rank(rows,2)["minimum"],[])
        self.assertEqual(contrast._rank(rows,8)["minimum"],[0])
        self.assertEqual(rows[1]["fewer"],[-2,5])

    def test_one_budget_charge_and_no_results_after_drift(self):
        def layout(token):
            stage,board,layers=codes.read(token)
            return dict(board=[dict(u,skill=u.get("skill",2),module=None) for u in board],tiles=[],wave="w",
                        stage_id="04",stage="图04",enemy="样例",seconds=110)
        left,right=layout(FIRST),layout(BOTH)
        args=dict(a=FIRST,b=BOTH,round_no=5,trials=3)
        with patch.object(normal_defense,"simulate",side_effect=[left,right]), \
                patch.object(contrast,"check_scale",side_effect=ValueError("预算")) as guard,self.assertRaisesRegex(ValueError,"预算"):
            contrast.run(None,args)
        guard.assert_called_once_with(12,110)
        with patch.object(normal_defense,"simulate",side_effect=[left,dict(right,wave="x")]),self.assertRaisesRegex(ValueError,"波次"):
            contrast.run(None,args)
        bad=dict(left,cases=[dict(move=None,runs=[dict(seed=1,leaks=1)])])
        with patch.object(normal_defense,"simulate",side_effect=[left,right,bad]),self.assertRaisesRegex(ValueError,"种子"):
            contrast.run(None,args)
        many=deepcopy(right)
        many["board"].reverse()
        many["board"][0].update(skill=1,elite=True,row=12)
        with patch.object(normal_defense,"simulate",side_effect=[left,many]),self.assertRaisesRegex(ValueError,"四类"):
            contrast.run(None,args)


class DiffChat(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=chat.MatchSelection.asyncSetUp
    send=chat.MatchSelection.send

    async def test_local_diff_and_copy_do_not_open_a_ticket_or_change_a_roster(self):
        await self.send("/team save 雪 角峰 锏")
        cmd=f"/team diff {FIRST} {BOTH}"
        self.assertIn("锏 左→右",await self.send(cmd,MEMBER+1))
        self.assertEqual((await self.send(cmd+" 装备",MEMBER+1)).splitlines()[0],SECOND)
        self.assertIn("类别",await self.send(cmd+" 技能"))
        self.assertIn("棋盘码",await self.send(cmd[:-1]))
        self.assertIn("同图",await self.send(f"/team diff {FIRST} {OTHER}"))
        self.assertIn("角峰、锏",await self.send("/team show 雪"))
        self.assertFalse(self.asked)
        with closing(self.memory._connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM player_teams").fetchone()[0],1)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class CrossMatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=BattleEngine.configured()

    def test_gear_alone_beats_the_whole_alternative(self):
        args=dict(a=FIRST,b=BOTH,round_no=5,trials=3)
        r=run_local_tool(contrast.NAME,args,battle_engine=self.engine)
        self.assertEqual(list(r["changes"]),["朝向","装备"])
        self.assertEqual([v["leaks"] for v in r["rows"]],[[8,13,12],[15,8,13],[8,6,8],[11,10,9]])
        self.assertEqual((r["simulations"],r["minimum"],r["best"]),(12,[2],[2]))
        self.assertEqual(len(contrast.case_keys(r)),4)
        stage,units,layers=codes.read(r["rows"][2]["code"])
        self.assertEqual((stage,layers),(4,{"谢拉格":190}))
        self.assertEqual([p["skill"] for p in units],[2,3,2,2,2])
        self.assertEqual((units[1]["dir"],units[1]["items"]),("LEFT",["炎国短刀","可靠怀表"]))
        diff,rows=build_components(contrast.NAME,r)
        self.assertEqual(rows["rows"][2],["装备","8、6、8","22","达标","最少改动、漏得最少"])
        self.assertEqual(diff["rows"][0],["朝向","锏 左→右"])

    def test_default_module_follows_elite_form_across_both_directions(self):
        stage,units,layers=codes.read(FIRST)
        units[0]["elite"]=True
        units[1]["dir"]="RIGHT"
        target=codes.encode(stage,units,layers)
        r=contrast.run(self.engine,dict(a=FIRST,b=target,round_no=5,max_leaks=2))
        self.assertEqual([row["leaks"] for row in r["rows"]],[[8],[15],[5],[2]])
        self.assertEqual(r["minimum"],[3])
        self.assertIn("默认模组",build_components(contrast.NAME,r)[0]["note"])

    def test_no_differences_one_case_and_no_false_improvement(self):
        r=contrast.run(self.engine,dict(a=FIRST,b=FIRST,round_no=5))
        self.assertEqual((r["changes"],r["simulations"],r["minimum"],r["best"]),({},1,[0],[0]))
        only,=build_components(contrast.NAME,r)
        self.assertIn("条件相同",only["note"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class CrossChat(unittest.IsolatedAsyncioTestCase):
    setUp=durable.DurableQQTest.setUp
    service=durable.DurableQQTest.service
    post=durable.DurableQQTest.post
    bridge=durable.DurableQQTest.bridge
    last=durable.DurableQQTest.last

    async def test_two_boards_through_real_tool_and_delivery(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([call(contrast.NAME,round_no=4,max_leaks=9),reply("只把赫拉格转向右就能从漏11只降到9只，两项都改少到4只。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -队 {OTHER} -对照 {HIGH} 第4轮种子1，想最多漏9只，只抄哪项就够？")
            self.assertIn("赫拉格转向右",self.last())
        row=self.store.get(1)
        self.assertEqual(row.stage,"complete")
        self.assertNotIn("B2.",row.question)
        data=json.loads(next(row["output"] for row in provider.requests[-1]["history"]
                             if row.get("call_id")==contrast.NAME and "output" in row))
        self.assertEqual(data["changes"],{"朝向":["赫拉格 左→右"],"层数":["乌萨斯 30→300"]})
        self.assertEqual((data["minimum"],data["best"]),([1],[3]))
        self.assertEqual([r["leaks"] for r in data["rows"]],[[11],[9],[11],[4]])
