"""Resolve cooperative fields using the pinned Match in an isolated worker."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes, normal_defense as defense, team_codes
from stronghold.assistant import Assistant, run_local_tool, _computed_cases
from stronghold.battle_engine import BattleEngine
from stronghold.operator_aliases import OperatorAliases
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_normal_defense import team, scenario
from tests.test_route_paths import response


def four(**overrides):
    p = scenario(1)["plans"][0]
    p.update(label="原队", c=team("角峰"), d=deepcopy(p["b"]))
    extra = dict(p, label="补折桠", d=p["d"]+team("折桠"))
    return dict(dict(round_no=5, stage=4, life=dict(c=2, b=20, d=6, a=2), plans=[p,extra]), **overrides)


class PartyChecks(unittest.TestCase):
    def test_limits_gaps_wrong_life_and_inconsistent_sizes(self):
        p,q = four()["plans"]
        r = {k:v for k,v in q.items() if k!="d"}
        with patch("stronghold.normal_defense.simulate") as worker:
            for bad in [dict(life={"a":1,"b":1}),dict(life=dict(a=1,b=2,c=True,d=4)), dict(trials=8),
                        dict(plans=[p,r]), dict(plans=[{k:v for k,v in p.items() if k!="c"}]),
                        dict(plans=[dict(p,d=[])]),dict(plans=[dict(p,c=team("重岳"))]), dict(plans=[None])]:
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    defense.run(None,four(**bad))
            worker.assert_not_called()
        with patch("stronghold.normal_defense.check_scale", side_effect=ValueError("预算")) as check:
            with self.assertRaisesRegex(ValueError,"预算"):
                defense.run(None,four(trials=7))
            check.assert_called_once_with(70,230)
        args = dict(round_no=3,plans=[r])
        self.assertEqual(defense._payload(args,None,None)["life"],dict.fromkeys("abc",20))

    def test_independent_skills_and_board_fill(self):
        lines = []
        for seat,cell in zip("甲乙丙丁",["B3左S1","C4上*S2","C2下S3","B2右"]):
            units = board_codes.parse(4,["锏"],[cell])
            lines.append(board_codes.context(4,units,seat+"队"))
        args = dict(round_no=4,plans=[dict(label="四路",**{k:team("锏") for k in "abcd"})])
        sides = defense.apply_boards(args,board_codes.supplied("\n".join(lines)),{"锏":(1,2,3)})
        payload = defense._payload(args,{"锏":(2,)},sides)
        p = payload["plans"][0]
        self.assertEqual(payload["stage"],4)
        self.assertEqual([p[k][0]["skill"] for k in "abcd"],[1,2,3,2])
        self.assertEqual([p[k][0]["dir"] for k in "abcd"],["LEFT","UP","DOWN","RIGHT"])
        self.assertTrue(p["b"][0]["elite"])

    def test_explicit_seat_choices_without_codes_and_no_dropped_seat(self):
        args = dict(round_no=4,plans=[dict(label="四路",**{k:team("锏") for k in "abcd"})])
        q = "第4轮，乙的锏一技能，丙队锏二技能。\n" + board_codes.PARTY_CONTEXT
        q += "".join(f"\n{k}队干员为锏。" for k in "甲乙丙丁")
        sides = defense.apply_boards(args,{},{"锏":(2,)},question=q,aliases=OperatorAliases(["锏"]))
        p = defense._payload(args,{},sides)["plans"][0]
        self.assertEqual([p[k][0].get("skill") for k in "abcd"],[None,1,2,None])
        del args["plans"][0]["d"]
        with self.assertRaisesRegex(ValueError,"4路"):
            defense.apply_boards(args,{},None,question=q)

    def test_attribution_and_two_different_tie_breaks(self):
        life = dict.fromkeys("abcd",3)
        row = dict(by_source={"a":13},through=13,helpers=["c","b"],
                   candidates={k:dict(units=5,active=True,standing=standing,layers=layers)
                               for k,standing,layers in [("b",5,0),("c",4,4),("d",3,10)]},
                   a=dict(leaks=15,loss=10,perfect=False),**{k:dict(leaks=0,loss=0,perfect=True) for k in "bcd"})
        defense._multi_sample(row,10,life)
        self.assertEqual(row["a"]["remaining"],0)
        for changes in (dict(helpers=["b","c"]),dict(helpers=["d","c"]),dict(by_source={"b":13}),
                        dict(through=10),dict(through=16,by_source={"a":16}),dict(by_source=None),
                        dict(candidates={}),dict(a=dict(leaks=15,loss=3,perfect=False))):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                defense._multi_sample(dict(row,**changes),10,life)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class PartyEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_different_leakers_can_die_and_one_addition_keeps_both_alive(self):
        result = run_local_tool(defense.NAME,four(trials=2),battle_engine=self.engine)
        self.assertEqual(list(result["life"]),list("abcd"))
        base,added = result["plans"]
        self.assertEqual([g["by_source"] for g in base["samples"]],[{"a":1,"c":2},{"a":2,"c":1}])
        self.assertEqual([g["by_source"] for g in added["samples"]],[{"a":0,"c":0},{"a":0,"c":1}])
        self.assertEqual(base["samples"][0]["helpers"],["b","d"])
        self.assertEqual(added["samples"][0]["helpers"],["d","b"])
        self.assertEqual((base["all_alive"],added["all_alive"],added["no_loss"]),(0,2,1))
        self.assertEqual(base["survived"],dict(a=1,b=2,c=1,d=2))
        self.assertEqual(added["helped"],dict(a=0,b=2,c=0,d=2))
        self.assertFalse(added["samples"][0]["c"]["streak"])
        self.assertEqual(len(_computed_cases(defense.NAME,"",result,timeline_required=False,window_required=False)[1]),2)
        table, detail = build_components(defense.NAME,result)
        self.assertEqual(table["rows"][1],["补折桠","2","1","1","2"])
        self.assertEqual(detail["rows"][2],["原队","丙","2","0","1.50","1"])

    def test_three_perfect_boards_order_and_layers(self):
        args = four(round_no=3)
        p = args["plans"][0]
        p["a"] = team("角峰")
        p["c"] = p["b"][:2]+team("烈夏","赫拉格","折桠")
        args["plans"][1] = dict(p,label="丙全精锐",c=[dict(u,elite=True) for u in p["c"]])
        result = defense.run(self.engine,args)
        x,y = (plan["samples"][0] for plan in result["plans"])
        self.assertEqual((x["helpers"],y["helpers"]),(["b","d"],["c","b"]))
        self.assertEqual([(g["candidates"]["c"]["standing"],g["candidates"]["c"]["layers"])
                          for g in (x,y)],[(2,4),(3,8)])
        self.assertEqual(len(x["candidates"]["c"]["down"]),3)
        table,detail = build_components(defense.NAME,result)
        self.assertEqual(table["rows"][0],["原队","甲","7","队友帮守","0","0","2 → 2"])
        self.assertEqual(detail["rows"][1][-1],"未入选")
        self.assertEqual(detail["rows"][4][-1],"右侧先接")

    def test_three_seats_no_rescue_or_one_helper(self):
        p = four()["plans"][0]
        leak,ok = p["a"],p["b"]
        plans = [dict(label="全守住",a=ok,b=ok,c=ok),dict(label="全漏",a=leak,b=leak,c=leak),
                 dict(label="只有丙帮守",a=leak,b=leak,c=ok)]
        result = defense.run(self.engine,dict(round_no=5,stage=4,plans=plans))
        x,y,z = [plan["samples"][0] for plan in result["plans"]]
        self.assertEqual([x["helpers"],y["helpers"],z["helpers"]],[[],[],["c"]])
        self.assertEqual((x["through"],y["by_source"],y["c"]["loss"]),(None,None,10))
        self.assertEqual(set(z["by_source"]),{"a","b"})
        self.assertEqual(z["through"],sum(z["by_source"].values()))
        self.assertEqual(build_components(defense.NAME,result)[0]["rows"][-1][3],"独守")


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class PartyChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_mix_names_codes_and_fourth_board_into_real_match(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        args = four()
        del args["stage"]
        args["plans"] = args["plans"][:1]
        plan = args["plans"][0]
        names = [u["name"] for u in plan["d"]]
        token = board_codes.encode(4,board_codes.parse(4,names,"C5S1 B5S2 C4S3 B4S3 D3S3".split()))
        plan["d"] = team(*names)
        provider = TracingProvider([call(defense.NAME,**args),
                                    reply("乙先接，丁接应。联防后甲扣1血，丙扣2血出局。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 雪 角峰 耶拉 初雪")
            await self.post("/team save 火 "+" ".join(names))
            await self.post(f"/ask -联防 雪,火,{team_codes.encode(['角峰'])},{token} 第5轮种子1，甲乙丙丁各2、20、2、6血。"
                            "乙的锏一技能，空装初始，没给位置的自动站位。谁出局？")
            self.assertIn("丙扣2血出局",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        self.assertIn("丁队普通轮战场04",self.store.get(1).question)
        data = json.loads(next(row["output"] for row in provider.requests[-1]["history"]
                               if row.get("call_id")==defense.NAME and "output" in row))
        self.assertFalse(data["auto_stage"])
        plan = data["plans"][0]
        self.assertEqual(plan["samples"][0]["by_source"],{"a":1,"c":2})
        self.assertFalse(any(u["auto"] for u in plan["boards"]["d"]))
        self.assertEqual(plan["boards"]["d"][0]["skill"],1)
