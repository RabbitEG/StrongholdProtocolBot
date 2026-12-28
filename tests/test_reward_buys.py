"""A visible promotion pick and an existing shop, with one shared operator hand."""
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.reward_buys import NAME, plan_reward_buys as plan
from stronghold import methods
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response

A,B,C = "锏","逻各斯","魔王"
QUESTION = "晋升三选一锏、逻各斯、夕，店里锏、真理、魔王。真理对子，手牌空1格，6块留1块，锏和魔王都要，先领还是先买？"


def case(**changes):
    return dict(dict(shop=[A,"真理",C],reward=[A,B,"夕"],free_slots=1,budget=6,reserve=1,
                     held=["真理","真理"],targets=[A,C]),**changes)


class Timing(unittest.TestCase):
    def test_wait_then_claim_a_visible_reward_and_keep_the_cash(self):
        r = run_local_tool(NAME,case())
        p = r["best"]
        self.assertEqual((p["cost"],p["balance"],p["pending"]),(5,1,1))
        self.assertEqual([(s["action"],s["name"],s["free"]) for s in p["steps"]],
                         [("买入","真理",2),("领取",A,1),("买入",C,0)])
        self.assertEqual(p["elite"],["真理"])
        self.assertEqual([(s["action"],s["name"]) for s in r["first"] if s["possible"]],[("买入","真理")])
        self.assertEqual(r["first"][0]["min_slots"],2)
        self.assertEqual(r["picks"][0],dict(name=A,possible=True,cost=5,first="买入真理"))
        alternative, = r["alternatives"]
        self.assertEqual((alternative["extra_slots"],alternative["plan"]["cost"]),(1,4))
        route,picks = build_components(NAME,r)
        self.assertIn("过期",route["note"])
        self.assertIn("满",route["note"])
        self.assertEqual(picks["rows"][0],[A,"行不通","5 块","买入真理"])

    def test_pick_a_pair_instead_of_one_of_the_goals(self):
        r = plan(**case(held=[B,B],budget=9))
        self.assertEqual((r["best"]["reward"],r["best"]["cost"]),(B,8))
        self.assertEqual(r["best"]["steps"][0]["free"],2)
        self.assertEqual(r["picks"][1]["first"],"领取"+B)
        self.assertIsNone(r["picks"][0]["cost"])

    def test_room_must_exist_before_the_last_copy(self):
        r = plan(**case(free_slots=0))
        self.assertIsNone(r["best"])
        self.assertTrue(all(not s["possible"] for s in r["first"]))
        self.assertEqual([(a["extra_slots"],a["plan"]["cost"]) for a in r["alternatives"]],[(1,5),(2,4)])
        r = plan(**case(held=[A],targets=[],promote=[A]))
        self.assertIsNone(r["best"])
        self.assertEqual(r["alternatives"][0]["extra_slots"],1)
        r = plan(**case(held=[A],targets=[],promote=[A],free_slots=2))
        self.assertEqual(r["need"],{A:2})
        self.assertEqual([(s["name"],s["free"]) for s in r["best"]["steps"]],[(A,1),(A,2)])

    def test_leave_a_slot_for_the_next_queued_pick(self):
        r = plan(**case(held=[B,B,"真理","真理"],budget=10,keep_slots=1))
        self.assertEqual((r["best"]["pending"],r["best"]["free"],r["best"]["cost"]),(2,1,9))
        self.assertEqual(set(r["best"]["elite"]),{B,"真理"})
        self.assertIsNone(plan(**case(keep_slots=1))["best"])

    def test_repeat_shop_slot_and_card_identity(self):
        r = plan(**case(held=[C],shop=[C,C],promote=[C],targets=[A],budget=9,free_slots=2))
        self.assertEqual([s["slot"] for s in r["best"]["steps"] if s["action"]=="买入"],[1,2])
        self.assertEqual(r["best"]["cost"],8)
        r = plan(**case(held=[C],shop=[C],promote=[C],targets=[A],budget=9,free_slots=3))
        self.assertIsNone(r["best"])
        self.assertIn("还缺魔王",r["reasons"][0])
        r = plan(**case(shop=[C,C],prices=[4,1],free_slots=2,held=[]))
        self.assertEqual([(s["name"],s["slot"]) for s in r["best"]["steps"] if s["action"]=="买入"],[(C,2)])

    def test_two_copy_recipe_and_unrelated_extra_equipment(self):
        p = plan(**case(held=["星极"],shop=["星极"],promote=["星极"],targets=[A]))["best"]
        self.assertEqual((p["cost"],p["steps"][0]["free"]),(3,1))
        p = plan(**case(held=["耶拉"]*2,shop=["耶拉",C],budget=8))["best"]
        self.assertEqual(p["gifts"],["耶拉"])

    def test_budget_and_space_are_distinct_constraints(self):
        r = plan(**case(budget=5))
        self.assertIsNone(r["best"])
        self.assertEqual([(a["extra_slots"],a["extra_money"]) for a in r["alternatives"]],[(0,1),(1,0)])
        self.assertIn("补 1 块",build_components(NAME,r)[0]["title"])
        args = case()
        del args["budget"]
        self.assertIsNone(plan(**args)["best"]["balance"])

    def test_cannot_count_two_rewards_or_hidden_options(self):
        r = plan(**case(targets=[B,"夕"],free_slots=3,budget=10))
        self.assertIsNone(r["best"])
        self.assertFalse(r["alternatives"])
        self.assertIn("只能拿一个",r["reasons"][0])
        self.assertEqual(build_components(NAME,r)[0]["rows"][0],[B,"1","0","有"])
        r = plan(**case(targets=["真理"],free_slots=1))
        self.assertIsNone(r["best"]["reward"])
        self.assertEqual(r["best"]["pending"],2)

    def test_default_prices_and_both_ways_to_complete(self):
        r = plan(**case(reward=["初雪","至简","极光"],shop=["初雪","至简"],targets=["初雪","至简"],
                        held=[],budget=2,free_slots=2,level=3))
        self.assertEqual(r["prices"],[3,1])
        self.assertEqual((r["best"]["cost"],r["best"]["reward"]),(1,"初雪"))
        self.assertEqual([s["cost"] for s in r["picks"]],[1,3,None])

    def test_invalid_inputs_do_not_silently_widen_the_scope(self):
        for options in [dict(held=["星极","星极"]),dict(shop=[]),dict(shop=[A]*6),dict(level=5),
                        dict(held=["真理"]*3),dict(reward=[A,A,C]),dict(reward=[A,B]),dict(targets=[]),
                        dict(targets=[1]),dict(promote=[A,A]),dict(shop=["假名"]),dict(prices=[1]),
                        dict(prices=[0,True,4]),dict(prices=[1,-1,4]),dict(free_slots=True),dict(free_slots=10),
                        dict(keep_slots=11),dict(budget=0),dict(level=2.0),dict(reserve=-1),dict(untested=True)]:
            with self.subTest(options=options),self.assertRaises(ValueError):
                plan(**case(**options))

    def test_help_in_all_schemes_and_method_card(self):
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn(QUESTION,help_text(scheme,topic="ask"))
        cards=methods.recommend(QUESTION,dict(patch="1.0.1",season="卫戍协议·规程",sequence="Ⅰ"),{NAME})
        self.assertEqual([m.tool for m in cards],[NAME])


class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_visible_rows_without_ban_and_one_more_slot(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["calculation"],compare=True),response(paths=["shop"],followup=True,compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(NAME,**case()),
            reply("先花1块买真理合成精锐，手牌空两格。免费领锏，再花4块买魔王，正好留1块。先领锏会卡手。"),
            call(NAME,**case(free_slots=2)),
            reply("空两格就先领锏，再买魔王，只花4块，剩2块。")])
        bot = Assistant(provider, KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ask "+QUESTION)
            self.assertIn("先花1块买真理",self.last())
            await self.post("/follow 这次手牌有两个空格，还是要锏和魔王，先领还是先买？")
            self.assertIn("只花4块",self.last())
        for i,expected in enumerate([5,4]):
            self.assertEqual(self.store.get(i+1).stage,"complete")
            first,last = provider.requests[i*2:i*2+2]
            self.assertIn(NAME,{tool["name"] for tool in first["tools"]})
            output=json.loads(next(row["output"] for row in reversed(last["history"])
                                if row.get("call_id")==NAME and "output" in row))
            self.assertEqual(output["best"]["cost"],expected)
            self.assertEqual(output["held"],{"真理":2})

