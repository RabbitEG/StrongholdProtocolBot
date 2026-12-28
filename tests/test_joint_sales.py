"""Shared pool with two independent balances. Only purchases and sales move stock."""
from fractions import Fraction
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.group_commands import COMMAND_SCHEMES, usage_for
from stronghold.joint_shops import NAME, plan_joint_shops
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_joint_shops import customer
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def pair(goal, spare, **kwargs):
    return customer(goal, 4, 1, one_away=[goal], spare=dict(name=spare, **kwargs))


def duel(**kw):
    return dict(dict(a=pair("角峰","野鬃"), b=pair("野鬃","角峰")), **kw)


def hit(n, count, slots):
    return 1 - Fraction(n-count,n)**slots


class JointSales(unittest.TestCase):
    def test_both_have_pairs_and_only_sell_when_it_helps(self):
        with match_scope("MATK"):
            r = run_local_tool(NAME,duel())
        self.assertEqual(r["taken"], {"角峰":3,"野鬃":3})
        self.assertEqual(r["prefer_first"], "tie")
        self.assertEqual(r["a"]["eligible_copies"],258)
        # At one coin per roll the two players have two paid rolls, or three with a sale.
        row = r["first"]["a"]
        self.assertAlmostEqual(row["hold"], float(hit(258,21,6)*hit(257,21,6)))
        self.assertAlmostEqual(row["upfront"], float(hit(260,22,9)*hit(259,22,9)))
        self.assertAlmostEqual(row["between"], float(hit(258,21,6)*hit(259,22,9)))
        self.assertAlmostEqual(row["both_buy"], float(hit(259,22,9)**2))
        start, end = row["steps"]
        self.assertEqual((start["first"],start["last"],start["sell_before"]), (1,2,"b"))
        self.assertFalse(start["take"][0]["sell_to_buy"])
        self.assertTrue(end["take"][0]["sell_to_buy"])
        self.assertEqual((end["first"],end["last"],end["sell_before"]), (3,3,""))
        self.assertEqual([(v["sold"],v["steps"][0]["sell_before"]) for v in row["following"]], [("b","a"),("ab","")])
        table,steps,follow = build_components(NAME,r)
        self.assertEqual(follow["rows"],[["1–2 角峰","1–3","甲卖野鬃","野鬃"],["3 角峰","1–3","—","野鬃"]])
        self.assertEqual(table["rows"][0], ["甲先刷","15.98%","30.19%","21.96%","30.27%"])
        self.assertEqual(steps["rows"], [["1–2","乙卖角峰","角峰"],["3","—","角峰*"]])

    def test_buying_second_copy_tops_up_to_three_and_can_overdraw(self):
        a = customer("星极",6,2,one_away=["星极"])
        b = customer("星极",6,2)
        r = plan_joint_shops(a=a,b=b,taken={"星极":26},ban_code="MATK")
        self.assertEqual(r["one_away"]["a"], {"星极":1})
        self.assertEqual(r["first"]["a"]["both_buy"], 0)
        self.assertGreater(r["first"]["b"]["both_buy"],0)
        self.assertEqual(r["prefer_first"],"b")
        r = plan_joint_shops(a=customer("角峰",4,1,spare=dict(name="星极",elite=True)),
                             b=b,ban_code="MATK")
        self.assertEqual(r["taken"],{"星极":3})

    def test_copy_debt_paid_first_no_transfer_and_elite_returns_three(self):
        a = customer("锏",6,6,spare=dict(name="魔王"))
        b = customer("魔王",5,6,spare=dict(name="锏"))
        def solve():
            return plan_joint_shops(a=a,b=b,taken={"锏":11,"魔王":9},ban_code="MATK")
        r = solve()
        self.assertFalse(r["first"]["a"]["both_buy"])
        self.assertFalse(r["first"]["b"]["steps"])
        self.assertEqual(len(build_components(NAME,r)),1)
        b["spare"]["elite"] = True
        r = solve()
        self.assertEqual(r["spare"]["b"]["copies"],3)
        self.assertGreater(r["first"]["a"]["both_buy"],0)
        self.assertEqual(r["first"]["a"]["steps"][0]["sell_before"],"b")
        self.assertEqual(r["first"]["a"]["hold"],0)

    def test_sell_after_free_draw_or_to_fund_next_refresh(self):
        a = customer("角峰",1,1,spare=dict(name="温蒂"),free_refreshes=1)
        b = customer("野鬃",5,1)
        r = plan_joint_shops(a=a,b=b,ban_code="MATK")
        self.assertEqual(r["spare"]["a"]["gain"],3)
        a1,a2 = r["first"]["a"]["steps"]
        self.assertTrue(a1["take"][0]["sell_to_buy"])
        self.assertEqual((a1["sell_before"],a2["first"],a2["sell_before"]), ("",3,"a"))
        self.assertEqual(r["first"]["a"]["hold"],0)
        b["budget"] = 2
        self.assertEqual(plan_joint_shops(a=a,b=b,ban_code="MATK")["first"]["b"]["both_buy"],0)

    def test_alternative_with_last_copy_can_be_skipped(self):
        a = customer("烈夏 霜叶",5,1,spare=dict(name="卡达",elite=True))
        b = customer("霜叶",5,1)
        r = plan_joint_shops(a=a,b=b,taken={"霜叶":23},ban_code="ABCD")
        self.assertTrue(r["first"]["a"]["both_buy"])
        for step in r["first"]["a"]["steps"]:
            self.assertEqual([c["name"] for c in step["take"]],["烈夏"])

    def test_price_limits_unavailable_and_spares_not_double_counted(self):
        r = plan_joint_shops(**duel(taken={"角峰":6}),ban_code="MATK")
        self.assertEqual(r["taken"],{"角峰":6,"野鬃":3})
        a = customer("初雪",4,3,spare=dict(name="海沫",elite=True,sell_price=7))
        r = plan_joint_shops(a=a,b=customer("角峰",5,1),ban_code="MATK")
        self.assertEqual(r["spare"]["a"]["gain"],7)
        for spare in (None, {}, {"name":"角峰"}, {"name":"酒神"}, {"name":"伊桑"}, {"name":"吉星"},
                      {"name":"海沫"}, {"name":"宴","sell_price":4}, {"name":"锏","elite":1},
                      {"name":"锏","copies":3}, {"name":"锏","sell_price":False}):
            with self.subTest(spare=spare), self.assertRaises(ValueError):
                plan_joint_shops(**duel(a=customer("角峰",4,1,spare=spare)),ban_code="MATK")
        for change in (dict(taken={"角峰":2}),dict(a=customer("角峰",121)),dict(a=customer("角峰",one_away=[])),
                       dict(a=customer("角峰",one_away=["野鬃"])),dict(a=customer("角峰 野鬃 锏 余 魔王"))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                plan_joint_shops(**duel(**change),ban_code="MATK")

    def test_larger_limit_same_cost_cards_can_be_dominated(self):
        a = customer("角峰 初雪 灵知 蓝毒",119,6,spare=dict(name="野鬃"))
        b = customer("野鬃 极光 黍 魔王",119,6,spare=dict(name="角峰"))
        for row in plan_joint_shops(a=a,b=b,ban_code="MATK")["first"].values():
            self.assertLessEqual(row["both_buy"],1.)
            self.assertGreaterEqual(row["both_buy"]+1e-12,max(row[k] for k in ("hold","upfront","between")))


class JointChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_one_prompt_inherits_match_and_both_sides(self):
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn("互相卡牌",usage_for("/ask",scheme))
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["shop","pool"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        model = TracingProvider([call(NAME,**duel()),
            reply("甲先刷时乙先卖角峰，甲见到角峰再卖野鬃。两人都升精约30.27%，一开始都卖约30.19%。")])
        bot = Assistant(model,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ban use MATK")
            await self.post("/ask -局 双方一本4块，我有角峰对子和一张野鬃，队友反过来。互相卡牌，什么时候卖才容易都升精？")
            self.assertIn("30.27%",self.last())
        task = self.store.get(1)
        self.assertEqual((task.stage,task.ban_code),("complete","MATK"))
        data = json.loads(next(row["output"] for row in model.requests[-1]["history"]
                               if row.get("call_id")==NAME and "output" in row))
        self.assertEqual(data["taken"],{"角峰":3,"野鬃":3})
        self.assertIn("spare",data)
