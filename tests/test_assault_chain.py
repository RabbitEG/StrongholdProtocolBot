"""In one match the two bosses share real life, pieces and layer progression."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from stronghold import coop_assault as coop, normal_defense, team_codes
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_card
from stronghold.help_html import help_html_pages
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_coop_assault import board, example
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def two(hp=3):
    args = example(500)
    del args["life"]
    return dict(args, team_lp=hp, continue_to="胄")


class ChainInputs(unittest.TestCase):
    def test_help_supports_known_opening_and_continuation(self):
        for scheme in COMMAND_SCHEMES.values():
            text = "".join(help_html_pages(*help_card(scheme,topic="ask"),topic="ask"))
            self.assertIn("两轮都过",text)
            self.assertIn("要连打两轮",text)

    def test_invalid_scope_or_scale_does_not_launch(self):
        args = two()
        with patch.object(normal_defense,"simulate") as worker:
            for kw in [dict(round_no=15),dict(continue_to=None),dict(continue_to=42),dict(continue_to=""),
                       dict(continue_to=["胄"]),dict(continue_to="全部",trials=2),dict(trials=7),
                       dict(next_lp=40),dict(next_skill=3),dict(next_pairs=["ab"])]:
                with self.subTest(kw=kw),self.assertRaises(ValueError):
                    coop.run(None,dict(args,**kw))
            del args["pairs"]
            with self.assertRaisesRegex(ValueError,"首轮固定"):
                coop.run(None,dict(args,all_pairings=True))
            worker.assert_not_called()

    def test_reserve_all_rounds_even_if_first_might_fail(self):
        for kw,count in [(dict(continue_to="全部"),24),(dict(trials=3),12),(dict(),4)]:
            with patch.object(coop,"check_scale",side_effect=RuntimeError("stop")) as guard, \
                    patch.object(normal_defense,"simulate") as worker, self.assertRaisesRegex(RuntimeError,"stop"):
                coop.run(None,dict(two(),**kw))
            guard.assert_called_once_with(count,185)
            worker.assert_not_called()


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class ChainMatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_same_team_eligibility_different_completion_and_layer_progress(self):
        args = two()
        result = run_local_tool(coop.NAME,args,battle_engine=self.engine)
        self.assertEqual(result["chain"]["targets"],["胄"])
        scene, = result["encounters"]
        slow,fast = scene["plans"]
        self.assertEqual([p["unlocks"] for p in (slow,fast)],[1,1])
        self.assertEqual([p["clears"]["胄"] for p in (slow,fast)],[1,0])
        self.assertEqual(len(coop.case_keys(result)),4)
        a,b = [p["samples"][0] for p in (slow,fast)]
        self.assertEqual([a["life"],b["life"]],[3,2])
        self.assertEqual((a["settled"]["a"]["乌萨斯"],a["settled"]["b"]["炎"]),(514,660))
        next_a,next_b = [g["followups"][0] for g in (a,b)]
        self.assertEqual((next_a["pairs"],next_a["start"]["b"]["炎"],next_a["active"]["b"]["炎"]),(["ba"],666,666))
        self.assertEqual((next_a["team_lp"],next_a["sample"]["life"]),(3,3))
        self.assertEqual((next_b["team_lp"],next_b["sample"]["life"]),(2,0))
        self.assertAlmostEqual(next_b["sample"]["hp"],230446.44647,places=4)
        summary,second = build_components(coop.NAME,result)
        self.assertEqual(summary["rows"][1],["S3","1280","进隐藏","2","0"])
        self.assertEqual(second["rows"][1],["S3","胄","乙甲","2→0","230,446"])
        raw=deepcopy(scene)
        raw["future"] = {key:next_a[key] for key in ("boss","boss_id")}
        for p in raw["plans"]:
            g = p["samples"][0]
            g["followup"], = g.pop("followups")
        for key,bad in [("cleared",False),("pairs",["aa"]),("team_lp",14),("stage_id","wrong")]:
            changed=deepcopy(raw)
            changed["plans"][0]["samples"][0]["followup"][key]=bad
            with patch.object(normal_defense,"simulate",return_value=dict(encounters=[changed])),self.assertRaises(ValueError):
                coop.run(None,args)

    def test_winning_on_one_life_and_missing_one_layer_both_stop(self):
        args = two(2)
        result = coop.run(self.engine,args)
        s,t = result["encounters"][0]["plans"]
        self.assertEqual((s["unlocks"],s["clears"]["胄"]),(1,1))
        self.assertEqual(t["samples"][0]["followups"],[])
        self.assertEqual(len(coop.case_keys(result)),3)
        summary,second = build_components(coop.NAME,result)
        self.assertEqual(summary["rows"][1][2],"余血不足")
        self.assertEqual(len(second["rows"]),1)
        args = example(420)
        args.update(continue_to="胄",plans=args["plans"][:1])
        result = coop.run(self.engine,args)
        p, = result["encounters"][0]["plans"]
        self.assertEqual((p["wins"],p["unlocks"],p["clears"]),(1,0,{"胄":0}))
        only, = build_components(coop.NAME,result)
        self.assertEqual(only["rows"][0][2],"差1层")
        self.assertEqual(len(coop.case_keys(result)),1)

    def test_every_target_uses_the_same_opening_and_skipped_rounds_do_not_count(self):
        args = two(2)
        args.update(continue_to="全部",plans=args["plans"][1:])
        options = coop._payload(args,None,None)
        base = normal_defense.simulate(self.engine,dict(options,continue_to="胄",count=2))
        def variants():
            for n,name in enumerate("胄铳管械茧鳍"):
                current = deepcopy(base)
                current["encounters"][0]["future"] = {"boss":"假想敌："+name,"boss_id":str(n)}
                yield current
        with patch.object(normal_defense,"simulate",side_effect=variants()) as worker:
            result=coop.run(self.engine,args)
        self.assertEqual(worker.call_count,6)
        self.assertEqual(len(coop.case_keys(result)),1)
        plan, = result["encounters"][0]["plans"]
        self.assertEqual(plan["clears"],dict.fromkeys("胄铳管械茧鳍",0))
        self.assertEqual(plan["samples"][0]["followups"],[])
        changed=list(variants())
        changed[1]["encounters"][0]["plans"][0]["samples"][0]["ticks"]+=1
        with patch.object(normal_defense,"simulate",side_effect=changed),self.assertRaisesRegex(ValueError,"未合并"):
            coop.run(self.engine,args)
        with patch.object(normal_defense,"simulate",side_effect=[deepcopy(base),deepcopy(base)]), \
                self.assertRaisesRegex(ValueError,"重复"):
            coop.run(self.engine,args)

    def test_two_seeds_pair_real_successor_samples(self):
        args = two()
        args.update(plans=args["plans"][1:],trials=2,seed=2,wave_seed=1)
        result=coop.run(self.engine,args)
        plan, = result["encounters"][0]["plans"]
        self.assertEqual(plan["unlocks"],2)
        self.assertEqual(plan["clears"],{"胄":0})
        self.assertEqual([(g["seed"],g["followups"][0]["sample"]["seed"],g["followups"][0]["pairs"])
                          for g in plan["samples"]],[(2,2,["ba"]),(3,3,["ab"])])
        self.assertEqual(len(coop.case_keys(result)),2)
        self.assertEqual([r[0] for r in build_components(coop.NAME,result)[1]["rows"]],["S3 #2","S3 #3"])

    def test_no_combat_after_failure_or_invalid_target(self):
        args = dict(round_no=14,boss="矩兽",team_lp=2,stage=4,continue_to="胄",
                    plans=[dict(label="首战",a=board("夕"),b=board("余"))])
        with self.assertRaisesRegex(ValueError,"隐秘核心"):
            coop.run(self.engine,dict(args,continue_to="矩兽"))
        result = coop.run(self.engine,args)
        g, = result["encounters"][0]["plans"][0]["samples"]
        self.assertEqual((g["won"],g["hidden"],g["followups"]),(False,False,[]))
        self.assertEqual(build_components(coop.NAME,result)[0]["rows"][0][2],"未击杀")


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class ChainChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_one_prompt_two_rounds_with_saved_team_and_team_code(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        args = two()
        del args["pairs"]
        args["plans"]=args["plans"][:1]
        first=args["plans"][0]
        provider = TracingProvider([call(coop.NAME,**args),reply("两个领袖都打过了，胄打完还剩3血。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 乌 "+" ".join(u["name"] for u in first["a"]))
            code=team_codes.encode([u["name"] for u in first["b"]])
            await self.post(f"/ask -合战 乌,{code} 图04第14轮矩兽接胄，共3血，塔露拉二技能能不能两轮都过？"
                            "全精锐，甲乌萨斯500层奥术80层炎900层，塔露拉金奥术法阵和金精准狙击镜。"
                            "乙炎620层迅捷80层，烛煌金炎国短刀和金灵巧涡轮手套。其他空装零层，自动摆，种子1。")
            self.assertIn("胄打完还剩3血",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        data = json.loads(next(row["output"] for row in provider.requests[-1]["history"]
                               if row.get("call_id")==coop.NAME and "output" in row))
        first, = data["encounters"]
        self.assertEqual(first["pairs"],["ab"])
        plan, = first["plans"]
        self.assertEqual(plan["clears"],{"胄":1})
        last, = plan["samples"][0]["followups"]
        self.assertEqual((last["pairs"],last["sample"]["life"]),(["ba"],3))
