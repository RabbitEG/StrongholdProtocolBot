"""Cross-round purchasing power checked by forward simulation of all upgrade dates."""
from itertools import combinations_with_replacement
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.level_route import NAME, opening_reference, plan_level_route as plan
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def scenario(**changes):
    return dict(dict(level=4, round_no=6, budget=10, upgrade_price=7, deadline=9,
                     commitments=[dict(round_no=9, spend=4)]), **changes)


class LevelRoute(unittest.TestCase):
    def test_level_alone_is_not_a_purchase_and_tier_is_not_the_price(self):
        from stronghold.level_route import ordinary_access
        info = opening_reference()
        self.assertEqual(info["按干员阶数查常规买价"]["1"], 2)
        self.assertEqual(info["晋升时按当前商店本数查奖励优先阶"], {1:2, 2:3, 3:4, 4:5, 5:6, 6:6})
        self.assertEqual(info["例外干员及其阶数和买价"], {"真理": [2, 1], "至简": [3, 1]})
        self.assertEqual(ordinary_access("真理", 2)["当轮手刷见到后买下还差"], 1)
        self.assertEqual(ordinary_access("雪猎", 2)["当轮手刷见到后买下还差"], 3)
        self.assertEqual(ordinary_access("蛇屠箱", 1)["能买下的最早条件轮次"], 1)

    def test_opening_uses_the_first_price_and_separate_wallets(self):
        trace = opening_reference()["逐轮"]
        self.assertEqual([r["自然开店本数"] for r in trace[:4]], [1, 1, 2, 2])
        self.assertEqual([r["首次升本价"] for r in trace[:4]], [5, 4, 7, 6])
        self.assertEqual([r["扣升本后余额"] for r in trace[:4]], [4, 1, 6, 1])
        for target in range(2, 7):
            fastest = plan(round_no=1, budget=4, level=1, upgrade_price=5, target=target)
            self.assertEqual(next(r["轮"] for r in trace if r["升后本数"] >= target), fastest["earliest"])

    def test_buy_on_ninth_and_free_row(self):
        r = run_local_tool(NAME, scenario(by_opening=True))
        self.assertEqual((r["minimum"], r["paid_refreshes"], r["spend_now"]), (7, 3, 3))
        self.assertEqual([(s["after"], s["quote"], s["opening"], s["closing"]) for s in r["plan"]],
                         [(5, 7, 10, 0), (5, 12, 10, 10), (6, 11, 11, 0), (6, 0, 11, 7)])
        self.assertEqual(r["choices"][0]["minimum"], None)
        self.assertEqual(r["choices"][2]["shortfall"], 10)
        self.assertFalse(plan(**scenario())["choices"][0]["feasible"])
        self.assertEqual(build_components(NAME, r)[0]["rows"][0], ["6", "10", "4→5", "7", "0"])
        late = plan(**scenario(commitments=[]))
        self.assertEqual((late["reach"], late["spend_now"], late["earliest"], late["rush_spend_now"]),
                         (9, 10, 8, 3))
        self.assertEqual(len(build_components(NAME, late)), 2)

    def test_retained_funds_and_actual_price_reset(self):
        r = plan(**scenario(economy="利滚利", by_opening=True))
        self.assertEqual((r["spend_now"], r["reach"]), (10, 8))
        self.assertEqual([(s["after"], s["upgrade_cost"], s["keep"]) for s in r["plan"]],
                         [(4, 0, 0), (5, 6, 1), (6, 12, 0), (6, 0, 0)])

    def test_waiting_for_interest_can_be_faster(self):
        r = plan(level=4, round_no=7, budget=7, upgrade_price=7, deadline=10, economy="利滚利")
        self.assertEqual((r["earliest"], r["reach"]), (8, 9))
        self.assertEqual((r["rush_spend_now"], r["spend_now"]), (0, 7))
        self.assertEqual(r["rush"][0]["interest"], 1)
        self.assertEqual((r["rush"][1]["opening"], r["rush"][1]["upgrade_cost"]), (19, 19))
        self.assertEqual((r["rush"][1]["before"], r["rush"][1]["after"]), (4, 6))
        early = plan(level=4, round_no=7, budget=7, upgrade_price=7, deadline=8, economy="利滚利")
        self.assertFalse(early["choices"][1]["feasible"])
        self.assertEqual(early["choices"][1]["shortfall"], 1)

    def test_explicit_price_unknown_price_and_open_shop(self):
        prices = plan(**scenario(upgrade_price=None))
        self.assertNotIn("plan", prices)
        self.assertEqual(prices["max_price"], 10)
        self.assertEqual(prices["prices"][7]["spend_now"], 3)
        self.assertIn("当前升本价", build_components(NAME, prices)[0]["headers"])
        same = dict(round_no=8, level=5, upgrade_price=10, deadline=8, budget=10)
        self.assertTrue(plan(**same)["feasible"])
        self.assertIn("已开店", plan(**same, by_opening=True)["reason"])
        self.assertEqual(plan(**dict(same, budget=6))["shortfall"], 4)
        done = plan(round_no=15, level=4, target=4, budget=10, by_opening=True)
        self.assertEqual(done["spend_now"], 10)
        self.assertIsNone(done["plan"][0]["quote"])

    def test_future_fixed_shortfall_and_threshold(self):
        args = dict(level=5, budget=12, target=5, round_no=8, deadline=9)
        for amount, floor in [(15, 4), (16, 5), (17, 5), (18, 6), (22, 10)]:
            r = plan(**args, economy="利滚利", commitments=[dict(round_no=9, spend=amount)])
            self.assertEqual((r["keep"], r["spend_now"]), (floor, 12-floor))
        a = plan(**args, commitments=[dict(round_no=9, spend=13)])
        self.assertFalse(a["feasible"])
        self.assertIsNone(a["minimum"])
        b = plan(**args, commitments=[dict(round_no=9, spend=13, extra=2)])
        self.assertTrue(b["feasible"])

    def test_forward_search_all_dates(self):
        for carry in (True, False):
            for opening in (True, False):
                for price in (0, 5, 11):
                    for cash in (4, 5, 9, 14, 28):
                        plans = []
                        for first, second in combinations_with_replacement(range(6, 10-int(opening)), 2):
                            for free in range(cash + 1):
                                money = cash - free
                                for rnd in range(6, 10):
                                    if rnd > 6:
                                        money = min(11, rnd + 3) + (money + (money >= 5) if carry else 0)
                                    if rnd == 7:
                                        money -= 4
                                    if rnd == first:
                                        money -= max(0, price - first + 6)
                                    if rnd == second:
                                        money -= 13 - (second - first)
                                    if money < 0:
                                        break
                                else:
                                    plans.append((free, second))
                        r = plan(**scenario(economy="利滚利" if carry else "普通", by_opening=opening,
                                            budget=cash, upgrade_price=price, commitments=[dict(round_no=7, spend=4)]))
                        self.assertEqual(r["feasible"], bool(plans))
                        if plans:
                            self.assertEqual((r["spend_now"], -r["reach"]), max((f, -s) for f, s in plans))
                            self.assertEqual((r["earliest"], -r["rush_spend_now"]), min((s, -f) for f, s in plans))

    def test_validation_and_boundary_rounds(self):
        for bad in (dict(round_no=0), dict(level=7), dict(target=3), dict(budget=True), dict(upgrade_price=13),
                    dict(deadline=5), dict(economy="坎诺特"), dict(by_opening=1), dict(commitments=[dict(round_no=6, extra=1)]),
                    dict(commitments=[dict(round_no=7)]*2), dict(commitments=[dict(round_no=10, spend=4)])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(**scenario(**bad))
        for econ, rnd in (("普通", 10), ("利滚利", 7)):
            r = plan(level=1, budget=4, round_no=1, upgrade_price=5, economy=econ)
            self.assertEqual(r["earliest"], rnd)


class LevelChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_shop_without_ban_and_switch_economy(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["shop"], compare=True), response(paths=["calculation"], followup=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(NAME, **scenario(by_opening=True)),
            reply("现在花7块升五本，另能刷3次。第8轮花11块升六本，第9轮开店有11块，够买四费。拖一轮赶不上。"),
            call(NAME, **scenario(by_opening=True, economy="利滚利")),
            reply("利滚利持续生效时，本轮最多刷10次。第7轮花6块上五本，剩4块带过去，第8轮能付12块升六本。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 终极普通经济，第6轮四本有10块，升本7块。想第9轮开店已六本再买4费。这轮还能刷几次，能拖一轮吗？")
            self.assertIn("刷3次", self.last())
            await self.post("/follow 那改成一直有利滚利，这轮最多刷几次？")
            self.assertIn("刷10次", self.last())
        for i in range(2):
            self.assertEqual(self.store.get(i+1).stage, "complete")
            first, last = provider.requests[2*i:2*i+2]
            self.assertIn(NAME, {tool["name"] for tool in first["tools"]})
            data = json.loads(next(row["output"] for row in reversed(last["history"])
                                   if row.get("call_id") == NAME and "output" in row))
            self.assertEqual(data["paid_refreshes"], [3, 10][i])
