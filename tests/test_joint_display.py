"""Two public shop rows, the last shared copy, and payment during the other player's rolls."""
from fractions import Fraction
from itertools import product
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.joint_display import _policy, _timing
from stronghold.joint_shops import NAME, plan_joint_shops
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_joint_shops import customer, small
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def last_copy(**kw):
    return dict(dict(a=customer("魔王",4,offers=["魔王"]), b=customer("魔王",10), taken={"魔王":9}),**kw)


def plan(**kw):
    return plan_joint_shops(ban_code="MATK",**last_copy(**kw))


class Display(unittest.TestCase):
    def test_keep_the_last_copy_through_six_refreshes(self):
        with match_scope("MATK"):
            r = run_local_tool(NAME,last_copy())
        self.assertEqual((r["prefer_first"], r["a"]["eligible_copies"]),("tie",2139))
        choice = r["first"]["a"]
        timing = choice["by_purchase"]["魔王"]
        self.assertEqual((choice["pick"],timing["wait_rows"],timing["now"],choice["refresh"]),("魔王",6,0,0))
        self.assertAlmostEqual(timing["wait"],float(1-Fraction(2138,2139)**30))
        self.assertAlmostEqual(choice["both_buy"],timing["wait"])
        self.assertEqual(r["first"]["b"]["steps"],[dict(first=1,last=6,take=["魔王"])])
        first,second = build_components(NAME,r)
        self.assertIn("等 6 刷",first["rows"][0])
        self.assertIn("甲先选",second["rows"][0])
        old = plan(a=customer("魔王",10))
        self.assertEqual(old["first"]["b"]["both_buy"],0.)
        self.assertNotIn("offers",old["a"])

    def test_both_shown_with_zero_stock_and_one_player_short(self):
        for n in (9,10,11):
            r = plan(b=customer("魔王",4,offers=["魔王"]),taken={"魔王":n})
            for row in r["first"].values():
                self.assertEqual((row["both_buy"], row["by_purchase"]["魔王"]["wait_rows"]),(1.,0))
            if n>=10:
                self.assertEqual(plan(taken={"魔王":n})["first"]["a"]["both_buy"],0.)
        r = plan(b=customer("魔王",3,offers=["魔王"]))
        self.assertFalse(r["b"]["available"])
        self.assertTrue(all(x["both_buy"]==0 for x in r["first"].values()))
        self.assertIn("钱不够",build_components(NAME,r)[0]["rows"][1])

    def test_when_teammate_can_no_longer_afford_the_shared_target(self):
        r = plan(a=customer("初雪",3,offers=["初雪"]),b=customer("初雪 角峰",6,3),taken={"初雪":35})
        t = r["first"]["a"]["by_purchase"]["初雪"]
        self.assertEqual((r["b"]["eligible_copies"],t["wait_rows"]),(1253,3))
        self.assertAlmostEqual(t["best"],float(1-Fraction(1228,1253)**12*Fraction(1228,1252)**4))
        self.assertGreater(t["best"],t["wait"])
        self.assertGreater(t["wait"],t["now"])
        self.assertEqual(r["first"]["b"]["steps"][-1]["take"],["角峰"])

    def test_take_alternative_or_wait_and_compare_the_other_seat(self):
        r = plan_joint_shops(ban_code="ABCD",a=customer("烈夏",8,1),
                             b=customer("烈夏 霜叶",3,1,offers=["烈夏","霜叶"]),taken={"烈夏":20})
        row = r["first"]["b"]
        self.assertEqual((r["prefer_first"],row["pick"]),("b","霜叶"))
        self.assertAlmostEqual(row["both_buy"],float(1-Fraction(287,291)**18))
        self.assertAlmostEqual(row["by_purchase"]["烈夏"]["now"],float(1-Fraction(288,291)**18))
        self.assertAlmostEqual(row["by_purchase"]["烈夏"]["wait"],float(1-Fraction(288,292)**18))
        self.assertAlmostEqual(r["first"]["a"]["both_buy"],row["by_purchase"]["烈夏"]["wait"])

    def test_promotion_and_stock_debt_are_kept_separate(self):
        a = customer("星极",3,2,offers=["星极"],one_away=["星极"])
        b = customer("星极",8,2)
        r = plan(a=a,b=b,taken={"星极":26})
        row = r["first"]["a"]["by_purchase"]["星极"]
        self.assertEqual((row["added"],row["left"],row["wait_rows"],row["now"]),(2,0,5,0))
        self.assertAlmostEqual(row["wait"],float(1-Fraction(684,686)**20))
        self.assertEqual(plan(a=a,b=b,taken={})["taken"],{"星极":1})
        with self.assertRaises(ValueError):
            plan(a=a,b=b,taken={"星极":0})

    def test_free_rolls_duplicates_current_price_and_more_expensive_backup(self):
        r = plan_joint_shops(ban_code="ABCD",a=customer("真理",1,2,offers=["真理","真理"]),
                             b=customer("真理",1,2,free_refreshes=2),taken={"真理":27})
        row = r["first"]["a"]["by_purchase"]["真理"]
        self.assertEqual((row["price"],row["wait_rows"],r["a"]["available"]),(1,2,["真理"]))
        self.assertAlmostEqual(row["best"],float(1-Fraction(704,705)**8))
        self.assertEqual(len(build_components(NAME,r)[0]["rows"]),1)
        r = plan(a=customer("魔王 角峰",3,offers=["魔王"]),b=customer("野鬃",5,1),taken={})
        self.assertEqual(r["first"]["a"]["steps"],[dict(first=1,last=1,take=["角峰"])])
        self.assertIsNone(r["first"]["a"]["pick"])

    def test_invalid_level_bans_limits_and_sales(self):
        for offers in (None,"魔王",["烈夏"],["魔王"]*6,["不存在的卡"],[False]):
            with self.subTest(offers=offers), self.assertRaises(ValueError):
                plan(a=customer("魔王",4,offers=offers))
        for bad in (customer("魔王",6,1,offers=["魔王"]),customer("角峰",3,1,offers=["角峰"]*4),
                    customer("角峰",3,1,offers=[],spare={"name":"野鬃"}),customer("角峰",120,1,free_refreshes=1),
                    customer("初雪 角峰 野鬃 哈洛德 魔王")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(b=bad)
        with match_scope("ABCD"),self.assertRaises(ValueError):
            plan()

    def test_remaining_counts_are_exact_and_aliases_are_not_deducted_twice(self):
        r = plan(taken={"锏":3},remaining={"魔王":1})
        self.assertEqual(r["taken"],{"锏":3,"魔王":9})
        self.assertEqual(r["first"],plan(taken={"锏":3,"魔王":9})["first"])
        r = plan(remaining={"魔王":0},taken=None,b=customer("魔王",4,offers=["魔王"]))
        self.assertEqual(r["first"]["a"]["both_buy"],1.)
        self.assertIn("至少占满",r["scope"])
        for remaining in ({"魔王":-1},{"魔王":True},{"魔王":11},{"烈夏":0},[],{"无":1}):
            with self.subTest(remaining=remaining), self.assertRaises(ValueError):
                plan(taken=None,remaining=remaining)
        with self.assertRaisesRegex(ValueError,"只填"):
            plan(remaining={"魔王":1})
        with self.assertRaisesRegex(ValueError,"超额"):
            plan(a=customer("角峰",3,spare={"name":"魔王"}),taken=None,remaining={"魔王":0})

    def test_high_probability_with_misses_is_not_a_guarantee(self):
        a = customer("野鬃 角峰 拜松 灰喉",120,1,offers=[])
        b = customer("深靛 卡达 摆渡人 拜松",120,1)
        r = plan(a=a,b=b,taken={})
        for seat in "ab":
            self.assertLess(r["first"][seat]["both_buy"],1.)
            self.assertLess(r[seat]["alone"],1.)
        self.assertIn(">99.99%",build_components(NAME,r)[0]["rows"][0])

    def test_exhaustive_rows_against_every_payment_time(self):
        prices = dict(X=2,Y=1,Z=3)
        for stock,targets,free in product(("XXY","XYZ","XZ","Y"),("X","YZ","XY"),(0,1)):
            first = small(stock,prices,"XY",4,free)
            second = small(stock,prices,targets,4,free)
            budgets = [4]*free+[3,2,1,0]
            values = {}
            for name in "XY":
                reduced = stock.replace(name,"",1)
                odds = []
                for cut in range(len(budgets)+1):
                    miss = Fraction(1)
                    for i,budget in enumerate(budgets):
                        pool = stock if i < cut else reduced
                        if pool:
                            fails = sum(not any(n in targets and prices[n]<=budget for n in row)
                                        for row in product(pool,repeat=2))
                            miss *= Fraction(fails,len(pool)**2)
                    odds.append(1-miss)
                rule = _timing(second,small(reduced,prices,targets,4,free),False)
                self.assertEqual(odds[rule["wait_rows"]],max(odds))
                self.assertAlmostEqual(rule["best"],float(max(odds)))
                values[name] = dict(best=rule["best"])
            later = 0.
            for budget in reversed(budgets):
                later = sum(max([later]+[values[n]["best"] for n in row if n in values and prices[n]<=budget])
                            for row in product(stock,repeat=2))/len(stock)**2
            choice = _policy(first,values,["X"])
            self.assertAlmostEqual(choice["refresh"],later)
            self.assertAlmostEqual(choice["both_buy"],max(later,values["X"]["best"]))


class OpenShopChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_observed_offer_keeps_the_bound_match(self):
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn("要等队友先刷吗",help_text(scheme,topic="ask"))
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["shop","pool"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        model = TracingProvider([call(NAME,a=customer("魔王",4,offers=["魔王"]),b=customer("魔王",10),remaining={"魔王":1}),
            reply("先留住这排和4块钱，等队友刷。队友最多刷6次，两人都买到约1.39%。你现在买，他之后就刷不到魔王了。")])
        bot = Assistant(model,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ban use MATK")
            await self.post("/ask -局 双方六本，魔王只剩1份，我有4块店里亮了，队友10块没见到，要等队友先刷吗？")
            self.assertIn("队友最多刷6次",self.last())
        task = self.store.get(1)
        self.assertEqual((task.stage,task.ban_code),("complete","MATK"))
        row = next(x for x in model.requests[-1]["history"] if x.get("call_id")==NAME and "output" in x)
        r = json.loads(row["output"])
        self.assertEqual(r["a"]["offers"],["魔王"])
        self.assertEqual((r["reported_remaining"],r["taken"]),({"魔王":1},{"魔王":9}))
        self.assertEqual(r["first"]["a"]["by_purchase"]["魔王"]["wait_rows"],6)
