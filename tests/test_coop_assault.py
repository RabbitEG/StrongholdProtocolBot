"""Leader HP, paired fields and the co-op hidden-round gate in a real isolated match."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes, coop_assault as coop, normal_defense, team_codes
from stronghold.assistant import Assistant, run_local_tool, _computed_cases
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command, usage_for
from stronghold.operator_aliases import OperatorAliases
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def board(s):
    return [dict(name=n, elite=True) for n in s.split()]


def example(layers=421):
    a = board("塔露拉 冻河 维伊 怒潮凛冬 奥尔佳 赫拉格 逻各斯 荒芜拉普兰德")
    b = board("烛煌 夕 黍 余 仇白 截云 空弦 初雪")
    a[0].update(items=["金奥术法阵", "金精准狙击镜"])
    b[0].update(items=["金炎国短刀", "金灵巧涡轮手套"])
    plans = [dict(label=f"S{i}", a=[dict(a[0], skill=i), *a[1:]], b=b) for i in (2, 3)]
    return dict(round_no=14, stage=4, life=dict(a=1, b=1), pairs=["ab"], plans=plans, boss="矩兽",
                layers=dict(a={"乌萨斯": layers, "奥术": 80, "炎": 900}, b={"炎": 620, "迅捷": 80}))


def three():
    a = board("角峰 锏 耶拉 灵知 野鬃 初雪 极光 砾")
    b = board("锏 克莱门莎 逻各斯 荒芜拉普兰德 余 烈夏 赫拉格 折桠")
    return dict(round_no=14, stage=4, life=dict(a=12, b=18, c=10), pairs=["ab", "c"],
                plans=[dict(label="试打", a=a, b=b, c=board("余"))], boss="矩兽",
                layers=dict(a={"谢拉格": 500}, b={"乌萨斯": 130}))


class AssaultChecks(unittest.TestCase):
    def test_pairs_teams_life_gear_and_layer_limits(self):
        args = three()
        plan = args["plans"][0]
        with patch("stronghold.normal_defense.simulate") as worker:
            for changes in [dict(round_no=13),dict(stage=1),dict(round_no=15),dict(boss=None),
                            dict(life={"a":2,"b":4}),dict(life={"a":0,"b":1,"c":2}),
                            dict(team_lp=10),dict(pairs=["ab","a"]),dict(pairs=["c","ab"]),
                            dict(pairs=["ab","cd"]),dict(pairs=["abc"]),dict(pairs=[["a","b"],"c"]),
                            dict(layers={"d":{}}),dict(layers={"a":{"炎":1000}}),dict(layers={"a":{"炎":True}}),
                            dict(plans=[dict(plan,d=[])]),dict(plans=[plan,plan]),
                            dict(plans=[dict(plan,c=[dict(name="余",items=["博士投影"])])]),
                            dict(plans=[dict(plan,c=[dict(name="余",items=["坚守盾牌"]*3)])]),
                            dict(plans=[dict(plan,c=[dict(name="余",diy=True)])]),dict(trials=9)]:
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    coop.run(None,dict(args,**changes))
            with self.assertRaises(ValueError):
                coop.run(None,{k:v for k,v in args.items() if k!="boss"})
            worker.assert_not_called()
        with patch("stronghold.coop_assault.check_scale",side_effect=ValueError("预算")) as quota:
            with self.assertRaisesRegex(ValueError,"预算"):
                coop.run(None,dict(args,trials=2))
            quota.assert_called_once_with(4,240)
        with self.assertRaisesRegex(ValueError,"24"):
            coop.run(None,dict(args,trials=7,plans=[plan,dict(plan,label="重复")]))
        bare = dict(round_no=15,plans=[plan],team_lp=1)
        p = coop._payload(bare,None,None)
        self.assertEqual((p["team_lp"],p["count"],p["targets"]),(1,12,list("胄铳管械茧鳍")))
        with self.assertRaises(ValueError):
            coop.run(None,dict(bare,round_no=14,boss="矩兽"))
        self.assertEqual(coop._payload(dict(round_no=15,plans=[plan]),None,None)["team_lp"],40)

    def test_all_command_schemes(self):
        for scheme in COMMAND_SCHEMES.values():
            def parse(s):
                return parse_group_command(scheme.prefix+s,scheme)
            self.assertIn("-合战", usage_for("/ask",scheme))
            for group,second,n in [("雪，火","火",2),("雪、火／雷","火,雷",3),("雪,火/雷,风","火,雷,风",4)]:
                cmd = parse("follow T7 -合战="+group+" -局 -换 锏=初雪 还差几血？")
                self.assertEqual((cmd.team,cmd.second_team,cmd.swap,cmd.ban_code),("雪",second,"锏=初雪","本局"))
                self.assertEqual(cmd.argument,"T7 还差几血？\n"+board_codes.ASSAULT_CONTEXT[n])
            for bad in ("雪","雪/火","雪,,火","雪,火,雷","雪,火/雷/风","雪,火/","雪,火/雷,风,土",
                        "雪,火 -队 盾","雪,火 -对照 雷","雪,火 -联防 雪,火","雪,火 -合战 雪,火"):
                self.assertEqual(parse("ask -合战 "+bad+" 能过吗").name,"invalid")
            self.assertEqual(parse("ask 原文 -- -合战 雪,火").team,"")

    def test_seat_order_and_direct_skill_override(self):
        question = "甲的锏一技能。\n"+board_codes.ASSAULT_CONTEXT[3]
        for seat in "甲乙丙":
            question += "\n"+board_codes.context(4,board_codes.parse(4,["锏"],["B4左*S3"]),seat+"队")
        args = dict(round_no=14,boss="矩兽",plans=[dict(label="试打",**{k:[dict(name="锏")] for k in "abc"})])
        aliases = OperatorAliases(["锏"])
        coop.apply_question(args,question,aliases)
        self.assertEqual(args["pairs"],["ab","c"])
        sides = normal_defense.apply_boards(args,board_codes.supplied(question),{"锏":(1,3)},question=question,aliases=aliases)
        got = coop._payload(args,None,sides)["plans"][0]
        self.assertEqual([got[k][0]["skill"] for k in "abc"],[1,3,3])
        self.assertTrue(all(got[k][0]["dir"]=="LEFT" for k in "abc"))
        with self.assertRaisesRegex(ValueError,"3队"):
            coop.apply_question(dict(args,pairs=["ac","b"]),question,aliases)
        del args["plans"][0]["c"]
        with self.assertRaisesRegex(ValueError,"3队"):
            coop.apply_question(args,question,aliases)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class AssaultEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_faster_kill_can_lose_hidden_and_both_thresholds_are_strict(self):
        for layers in (420,421):
            args = example(layers)
            r = run_local_tool(coop.NAME,args,battle_engine=self.engine)
            scene, = r["encounters"]
            self.assertEqual(scene["max_hp"],4972500)
            slow,fast = scene["plans"]
            self.assertEqual(slow["eligible_layers"],layers+780)
            self.assertEqual(slow["inactive"]["a"],{"炎":900})
            self.assertEqual(slow["boards"]["a"][0]["items"],["金奥术法阵","金精准狙击镜"])
            self.assertEqual(slow["boards"]["b"][0]["field"],dict(row=3,col=14,dir="LEFT"))
            self.assertEqual([p["wins"] for p in (slow,fast)],[1,1])
            self.assertEqual([p["unlocks"] for p in (slow,fast)],[int(layers==421),0])
            self.assertEqual([p["samples"][0]["life"] for p in (slow,fast)],[2,1])
            self.assertLess(fast["samples"][0]["kill_real_s"],slow["samples"][0]["kill_real_s"])
            self.assertEqual(len(_computed_cases(coop.NAME,"",r,timeline_required=False,window_required=False)[1]),2)
            out,ledger,gate = build_components(coop.NAME,r)
            self.assertEqual(gate["rows"][0][1:3],[str(layers+780),str(421-layers)])
            self.assertEqual(ledger["rows"][-1],["S3","1","0","1"])
            self.assertEqual(out["rows"][0][1],"进隐藏" if layers==421 else "击杀")

    def test_two_fields_one_clock_and_uncredited_damage(self):
        args = three()
        r = coop.run(self.engine,args)
        scene, = r["encounters"]
        p, = scene["plans"]
        s, = p["samples"]
        self.assertEqual(scene["max_hp"],7458750)
        self.assertEqual((s["ticks"],s["real_s"],s["overtime"]),(4170,139,19))
        self.assertEqual(s["countdown"]["life"],19)
        self.assertEqual([(f["players"],f["loss"]) for f in s["fields"]],[("ab",1),("c",20)])
        self.assertAlmostEqual(s["unassigned"],17912.3)
        self.assertAlmostEqual(s["hp"],7227921.0867245,places=4)
        self.assertEqual(build_components(coop.NAME,r)[1]["rows"][0],["试打","1","20","19","0"])
        for change in [dict(unassigned=1),dict(overtime=0),dict(hidden=True),dict(ticks=4139),dict(life=1),
                       dict(fields=list(reversed(s["fields"]))),dict(hp=s["hp"]+1)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                coop._audit(scene,dict(p,samples=[dict(s,**change)]),coop._payload(args,None,None))

    def test_kill_precedes_shared_settlement_by_one_frame(self):
        args = example(500)
        p = args["plans"][0]
        q = args["plans"][1]
        args.update(life=dict(a=20,b=15,c=1,d=4),pairs=["db","ca"],
                    plans=[dict(p,c=q["a"],d=q["b"])])
        args["layers"].update(c={"乌萨斯":620,"奥术":80},d=args["layers"]["b"])
        r = coop.run(self.engine,args)
        scene, = r["encounters"]
        g, = scene["plans"][0]["samples"]
        self.assertEqual((g["kill_tick"],g["ticks"],g["life"]),(4081,4082,19))
        self.assertEqual((g["combat_loss"],g["overtime"]),(5,16))
        self.assertTrue(g["hidden"])
        damage = build_components(coop.NAME,r)[2]
        self.assertEqual(damage["headers"][1:3],["丁乙场","丙甲场"])
        self.assertEqual(damage["rows"][0][3:5],["9,945,000","23,854"])

    def test_four_seats_hidden_one_life_six_distinct_pools_and_auto_draw(self):
        plan = dict(label="试打",**{k:board(w) for k,w in zip("abcd",["余","夕","折桠","锏"])})
        args = dict(round_no=15,plans=[plan],team_lp=1,wave_seed=37)
        r = coop.run(self.engine,args)
        self.assertTrue(r["auto_pairs"] and r["auto_stage"])
        self.assertEqual([e["max_hp"] for e in r["encounters"]],[4*x for x in
                         (10773000,8073000,14079000,8229375,10644750,8196875)])
        for e in r["encounters"]:
            self.assertEqual(sorted("".join(e["pairs"])),list("abcd"))
            self.assertNotIn("required",e)
            g, = e["plans"][0]["samples"]
            self.assertEqual(g["life"],0)
            self.assertNotIn("hidden",g)
        brief = coop.model_view(r)
        self.assertNotIn("boards",brief["encounters"][-1]["plans"][0])
        self.assertIn("boards",r["encounters"][-1]["plans"][0])
        self.assertEqual(len(build_components(coop.NAME,r)[0]["rows"]),6)

    def test_invalid_boss_equipment_layers_map(self):
        plan = dict(label="按原位",a=board("余"),b=board("夕"))
        for kw,word in [(dict(boss="矩兽"),"本轮领袖"), (dict(layers={"b":{"不存在":300}}),"无法叠层"),
                        (dict(plans=[dict(plan,a=[dict(name="余",items=["坚守盾牌"]*2)])]),"合成"),
                        (dict(plans=[dict(plan,b=[dict(name="夕",row=12,col=2)])]),"落位")]:
            with self.subTest(kw=kw), self.assertRaisesRegex(ValueError,word):
                coop.run(self.engine,dict(dict(round_no=15,boss="胄",stage=4,plans=[plan]),**kw))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class AssaultChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_named_team_swap_teammate_code_and_solo_board(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        args = three()
        del args["stage"],args["pairs"]
        p, = args["plans"]
        token = board_codes.encode(4,board_codes.parse(4,["余"],["C5右*"]))
        p["c"] = [dict(name="余")]
        provider = TracingProvider([call(coop.NAME,**args),reply("双人场扣1血，丙扣20血，加时扣19血，没打过。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 雪 角峰 锏 耶拉 灵知 野鬃 初雪 极光 拜松")
            other = team_codes.encode([u["name"] for u in p["b"]])
            await self.post(f"/ask -合战 雪,{other}/{token} -换 拜松=砾 第14轮矩兽。全精锐空装，没给位置的自动摆。"
                            "甲乙丙各12、18、10血，甲谢拉格500，乙乌萨斯130层，种子1。每场各扣几血？")
            self.assertIn("丙扣20血",self.last())
        task = self.store.get(1)
        self.assertEqual(task.stage,"complete")
        self.assertIn("极光、砾。",task.question)
        self.assertIn("丙队普通轮战场04",task.question)
        data = json.loads(next(row["output"] for row in provider.requests[-1]["history"]
                               if row.get("call_id")==coop.NAME and "output" in row))
        self.assertFalse(data["auto_pairs"] or data["auto_stage"])
        scene, = data["encounters"]
        self.assertEqual(scene["pairs"],["ab","c"])
        sample, = scene["plans"][0]["samples"]
        self.assertEqual([f["loss"] for f in sample["fields"]],[1,20])
        self.assertEqual(sample["overtime"],19)
