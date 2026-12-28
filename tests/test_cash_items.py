"""Conditional purchases, delayed cash and two-turn timing in actual QQ task dispatch."""
from fractions import Fraction
from itertools import product
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool, _computed_cases
from stronghold.cash_items import NAME, plan_cash_items as plan
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response

BANK="驮兽储蓄罐"
ONCE="见钱眼开玩偶"
EVERY="精打细算玩偶"
COIN="盟约之币"


def opening(**changes):
    return dict(dict(round_no=6,budget=0,items=[BANK],second_price=3,spend=5),**changes)


class CashItems(unittest.TestCase):
    def test_payout_and_tail_are_distinct_and_do_not_require_fake_spending(self):
        args = {"payout_only": True}
        r = run_local_tool(NAME, args)
        self.assertEqual(r["means"], {"split": 7, "merged": 7})
        self.assertNotIn("round_no", r)
        self.assertIn("没有证明官服", r["scope"])
        self.assertEqual([x["amount"] for x in r["rows"]], list(range(2,13)))
        self.assertEqual([x["minimum"] for x in r["thresholds"] if x["split_minus_merged"] > 0], list(range(3,8)))
        self.assertEqual([x["minimum"] for x in r["thresholds"] if x["split_minus_merged"] < 0], list(range(8,13)))
        for x in r["rows"]:
            n = x["amount"]
            self.assertEqual(Fraction(x["split"]["exact"]["fraction"]), Fraction(6-abs(n-7),36))
            self.assertEqual(Fraction(x["merged"]["exact"]["fraction"]), Fraction(1,11))
            paid = plan(**opening(spend=n, second_price=0))
            for key, route in zip(("split","merged"), paid["compare"][1:]):
                self.assertEqual(x[key]["at_least"], route["both"])
        block, = build_components(NAME,r)
        self.assertNotIn("本轮", str(block))
        self.assertIn("未扣", block["note"])
        self.assertEqual(len(block["rows"]), 10)
        self.assertIn("至少出 2 块", block["note"])
        self.assertEqual(block["rows"][-1], ["12", "2.78%", "9.09%"])
        _, cases = _computed_cases(NAME,json.dumps(args),r,timeline_required=False,window_required=False)
        self.assertEqual(len(cases), 2)

    def test_missing_payment_fields_and_mixed_intents_fail_explicitly(self):
        for args in ({}, {"payout_only":1}, {"round_no":3, "budget":0},
                     {"payout_only":True, "spend":0}, {"payout_only":True, "second_price":0},
                     {"payout_only":True, "passbooks":[3]}, {"payout_only":True, "occupied":5}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                plan(**args)

    def test_reveal_payout_then_choose_to_buy(self):
        args = opening()
        r = run_local_tool(NAME,args)
        best = r["best"]
        self.assertEqual((best["first"],best["both"]["fraction"],best["take_second"]["fraction"]),
                         ("用"+BANK,"17/36","1/3"))
        self.assertEqual([p["both"]["fraction"] for p in r["compare"]],["1/3","7/18","0"])
        self.assertIn("付不起",r["compare"][2]["unavailable"])
        self.assertEqual([(p["min"],p["max"],p["both"]["fraction"]) for p in best["outcomes"]],
                         [(1,2,"0"),(3,3,"1/3"),(4,4,"1/2"),(5,6,"1")])
        first, second = build_components(NAME,r)
        self.assertEqual(first["rows"][0][1],"47.22%")
        self.assertEqual(first["rows"][-1][1],"拿不到")
        self.assertIn("拿第二只",second["rows"][1][1])
        _,cases = _computed_cases(NAME,json.dumps(args),r,timeline_required=False,window_required=False)
        self.assertGreater(len(cases),1)

    def test_two_ordinary_independent_rolls_and_gold_single_roll(self):
        for need in range(1,14):
            r=plan(**opening(second_price=0,spend=need))
            separate=Fraction(sum(a+b>=need for a,b in product(range(1,7),repeat=2)),36)
            gold=Fraction(sum(a>=need for a in range(2,13)),11)
            self.assertEqual([Fraction(p["both"]["fraction"]) for p in r["compare"][1:]],[separate,gold])
            self.assertEqual(Fraction(r["best"]["both"]["fraction"]),max(separate,gold))
            if 3<=need<=12:
                self.assertEqual(r["best"]["first"]=="拿第二只合金",need>=8)

    def test_passbook_waits_to_grow_and_doll_is_only_paid_next_round(self):
        args = dict(round_no=6,budget=0,spend=3,items=[BANK,ONCE],passbooks=[2],next_spend=15)
        r = plan(**args)
        self.assertEqual((r["next_income"],r["best"]["both"]["fraction"],r["best"]["now"]["fraction"]),(10,"2/3","1"))
        low, high = r["best"]["outcomes"]
        self.assertEqual(low["max"],2)
        self.assertIn("用定期存折（2块）",low["steps"])
        self.assertIn("下轮用定期存折（3块）",high["steps"])
        self.assertIn("用"+ONCE,high["steps"])
        self.assertEqual(r["first_options"][0]["both"]["fraction"],"0")
        self.assertEqual(build_components(NAME,r)[1]["rows"][1][0],"3至6")

    def test_interest_keeps_the_coins_that_ordinary_economy_would_lose(self):
        opts=dict(round_no=7,budget=4,spend=0,next_spend=17,items=[COIN])
        normal=plan(**opts)
        carry=plan(**opts,economy="利滚利")
        self.assertEqual((normal["best"]["both"]["fraction"],carry["best"]["both"]["fraction"]),("0","1"))
        self.assertEqual(carry["best"]["first"],"用盟约之币")
        self.assertEqual(carry["first_options"][0]["both"]["fraction"],"0")
        delayed=plan(round_no=6,budget=0,spend=0,next_spend=15,items=[BANK])
        self.assertEqual(delayed["best"]["opened"],"下轮用"+BANK)
        self.assertEqual(delayed["best"]["both"]["fraction"],"1/3")

    def test_consumables_do_not_pay_twice(self):
        for item,payout in [(EVERY,1),("金"+EVERY,2),(ONCE,2),("金"+ONCE,4)]:
            opts=dict(round_no=6,budget=0,items=[item])
            self.assertEqual(plan(**opts,spend=1)["best"]["both"]["fraction"],"0")
            self.assertEqual(plan(**opts,spend=0,next_spend=10+payout)["best"]["both"]["fraction"],"1")
            self.assertEqual(plan(**opts,spend=0,next_spend=11+payout)["best"]["both"]["fraction"],"0")
        held=plan(round_no=14,budget=1,spend=1,passbooks=[3,4],next_spend=21,next_extra=1)
        self.assertEqual(held["best"]["both"]["fraction"],"1")
        self.assertIn("进入隐藏",build_components(NAME,held)[0]["note"])

    def test_full_equipment_hand_blocks_purchase_even_when_it_would_merge(self):
        opts=opening(budget=3,second_price=3,spend=11)
        r=plan(**opts,occupied=4)
        self.assertIn("腾一格",r["compare"][2]["unavailable"])
        self.assertNotIn("拿第二只合金",[c["first"] for c in r["first_options"]])
        self.assertEqual(r["best"]["both"]["fraction"],"1/12")
        self.assertIn("装备区已满",build_components(NAME,r)[0]["note"])
        for other in (ONCE,COIN):
            freed=plan(**dict(opts,items=[BANK,other],occupied=3))
            self.assertEqual(freed["best"]["steps"][:2],["用"+other,"拿第二只合金"])
            self.assertNotIn("unavailable",freed["compare"][2])
        for occupied in (True,5,-1,3.5):
            with self.assertRaises(ValueError):
                plan(**opts,occupied=occupied)

    def test_no_free_second_bank_or_implicit_duplicates(self):
        for change in (dict(round_no=15,next_spend=0),dict(round_no=True),dict(budget=-1),dict(spend=2.5),
                       dict(items=[BANK,BANK]),dict(items=[COIN]),dict(items=[BANK,EVERY,EVERY]),
                       dict(items=[BANK,"定期存折"]),dict(items=[BANK,"随身身份牌"]),dict(items=[BANK,None]),
                       dict(passbooks=[True]),dict(passbooks=[0]),dict(passbooks=[16]),dict(passbooks=[1]*5),
                       dict(next_extra=2),dict(next_spend=-1),dict(second_price=False),dict(economy="未知")):
            with self.subTest(change=change),self.assertRaises(ValueError):
                plan(**opening(**change))
        now=plan(round_no=15,budget=0,spend=1,items=[BANK])
        self.assertEqual(now["compare"],[])
        self.assertEqual(now["best"]["both"]["fraction"],"1")

    def test_interest_or_reset_with_one_paid_offer_across_turns(self):
        for carry, cash, cost, goal in product((False,True),(0,5),(1,3),(11,14,18)):
            def success(balance, saved):
                return balance>=3 and 10+saved+((balance-3+int(balance>=8)) if carry else 0)>=goal
            gold = Fraction(sum(cash>=cost and success(cash-cost+g,0) for g in range(2,13)),11)
            wait = Fraction(sum(success(cash,g) for g in range(1,7)),6)
            merged_late = Fraction(sum(cash>=cost and success(cash-cost,g) for g in range(2,13)),11)
            adaptive = 0
            for k in range(1,7):
                after=cash+k-cost
                adaptive += max(6*success(cash+k,0),
                                sum(success(after,g) for g in range(1,7)),
                                sum(after>=0 and success(after+g,0) for g in range(1,7)))
            optimal=max(gold,wait,merged_late,Fraction(adaptive,36))
            r=plan(**opening(budget=cash,spend=3,second_price=cost,next_spend=goal,
                             economy="利滚利" if carry else "普通"))
            self.assertEqual(Fraction(r["best"]["both"]["fraction"]),optimal)


class CashItemsChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_paying_for_an_offer_and_follow_up_if_free(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["shop"], compare=True), response(paths=["calculation"], followup=True, compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(NAME, **opening()),
            reply("先开手里这只。出3或4块才买第二只，出5块以上就够付。总共47.22%能付齐，直接合金连买罐的钱都没有。"),
            call(NAME, **opening(second_price=0,spend=11)),
            reply("先拿第二只合金。开出11或12块就够，机会18.18%，分开用只有8.33%。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 终极第6轮有0块，手里一只普通驮兽储蓄罐，店里第二只3块。还要付5块，开出多少再买？")
            self.assertIn("47.22%", self.last())
            await self.post("/follow 改成第二只免费，这轮要付11块，分开开还是合金？")
            self.assertIn("18.18%", self.last())
        for i in range(2):
            self.assertEqual(self.store.get(i+1).stage, "complete")
            first, last = provider.requests[2*i:2*i+2]
            self.assertIn(NAME, {tool["name"] for tool in first["tools"]})
            data = json.loads(next(row["output"] for row in reversed(last["history"])
                                   if row.get("call_id") == NAME and "output" in row))
            self.assertEqual(data["best"]["both"]["fraction"], ["17/36","2/11"][i])
