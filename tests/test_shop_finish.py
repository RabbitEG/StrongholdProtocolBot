"""Decision after reveal, compared to ordered slots and every purchase subset."""
from collections import Counter
from fractions import Fraction
from functools import cache
from itertools import combinations, product
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.lineup_search import plan_lineup
from stronghold.match_pool import match_pool
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.shop_budget import Window, plan_shop_budget
from stronghold.shop_finish import NAME, _policy, plan_shop_finish
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


TEAM = "角峰 锏 耶拉 灵知 野鬃".split()
BOARD = dict(owned=TEAM, targets={"谢拉格":6, "卡西米尔":3}, slots=2, level=6, budget=10)
CHOICES = [["魔王","妮芙"], ["真理","折桠"]]


def exhaustive(stock, routes, prices, slots, offers, cash, free):
    goals = [frozenset(r) for r in routes]
    names = set().union(*goals)

    @cache
    def reveal(pool, have, money, coupons):
        if any(goal <= have for goal in goals):
            return Fraction(1)
        if not pool or money <= 0 or len(have) >= 2:
            return Fraction()
        return sum(choose(pool, have, money-int(not coupons), max(0, coupons-1), frozenset(row))
                   for row in product(pool, repeat=slots)) / len(pool)**slots

    @cache
    def choose(pool, have, money, coupons, row):
        best = Fraction()
        for size in range(3-len(have)):
            for selected in combinations((row & names) - have, size):
                cost = sum(prices[n] for n in selected)
                if cost > money:
                    continue
                remaining = list(pool)
                for n in selected:
                    if n in remaining:
                        remaining.remove(n)
                best = max(best, reveal(tuple(remaining), have.union(selected), money-cost, coupons))
        return best

    return choose(tuple(stock), frozenset(), cash, free, frozenset(offers))


class Finish(unittest.TestCase):
    def test_overlaps_alternatives_and_repeated_slots_against_exact_tree(self):
        prices = dict(A=1, B=2, C=3, D=1, E=2)
        for stock, routes, shown in [
                ("AABCDZ", ["AB","CD","AC"], "B"), ("ABBCE", ["AB","BC","E"], ""),
                ("AACD", ["AB","CD"], "BB"), ("BDDDZ", ["AB","BC","CD"], "AC"),
                ("AABB", ["AB"], "AA"), ("", ["AB"], "AB"), ("D", ["AB","CD"], "C")]:
            groups = [tuple(r) for r in routes]
            details = {n:dict(price=p,copies=stock.count(n)) for n,p in prices.items()}
            for free, slots in [(0,2),(1,2),(2,1)]:
                window = Window(len(stock), Counter(), slots, 1, free)
                for cash in [2, 4, 6]:
                    with self.subTest(stock=stock, free=free, cash=cash):
                        value = _policy(window, details, groups, shown, cash)
                        expected = exhaustive(stock, routes, prices, slots, shown, cash, free)
                        self.assertAlmostEqual(value["best"]["probability"], float(expected), places=13)
                        self.assertLessEqual(value["one_less"]["probability"], float(expected)+1e-14)
                        self.assertGreaterEqual(value["one_more"]["probability"]+1e-14, float(expected))

    def test_last_one_recovers_the_single_target_window_at_all_prices(self):
        names = ["真理","折桠","蓝毒","魔王"]
        for money in (0,1,2,3,4,7,15,60):
            common = dict(level=6, budget=money, ban_code="GCSF", taken={"魔王":7,"真理":3}, free_refreshes=1)
            r = plan_shop_finish(**common, routes=[[n] for n in names])
            previous = plan_shop_budget(**common, alternatives=names)
            self.assertAlmostEqual(r["probability"], previous["current"]["buy_probability"], places=13)
            self.assertEqual([r["details"][n]["price"] for n in names], [1,2,3,4])

    def test_rare_goal_in_hand_is_worse_than_skipping_it(self):
        args = dict(ban_code="GCSF", level=6, budget=10, routes=CHOICES, offers=["魔王"])
        r = plan_shop_finish(**args)
        self.assertEqual(r["best"]["buy"], [])
        self.assertAlmostEqual(r["probability"], .12557111934)
        self.assertAlmostEqual(r["options"][1]["probability"], .04729474766)
        self.assertEqual(r["options"][1]["needs"], ["妮芙"])
        self.assertEqual(plan_shop_finish(**args,reserve=1)["best"], r["one_less"])
        self.assertEqual(plan_shop_finish(**dict(args,budget=11))["best"], r["one_more"])
        table, = build_components(NAME, r)
        self.assertEqual([row[-1] for row in table["rows"][:2]], ["12.56%", "4.73%"])

    def test_full_board_search_includes_options_beyond_the_five_examples(self):
        with match_scope("MATK"):
            r = run_local_tool(NAME, dict(BOARD,offers=["魔王"]))
            self.assertEqual(len(r["routes"]), 6)
            expected = plan_lineup(owned=TEAM+["魔王"], targets=BOARD["targets"], slots=1)
            self.assertCountEqual(r["best"]["needs"], expected["last_card_choices"])
            self.assertEqual(r["taken"], dict.fromkeys(TEAM,1))
            next_row = plan_shop_budget(level=6, budget=6, alternatives=r["best"]["needs"],
                                        taken=dict.fromkeys(TEAM+["魔王"],1))
            self.assertAlmostEqual(r["probability"],next_row["current"]["buy_probability"])
            all_unknown = plan_shop_finish(**BOARD)
            self.assertEqual(r["skip_probability"],all_unknown["probability"])
            self.assertAlmostEqual(all_unknown["next_alone"]["buy"]["魔王"],r["one_less"]["probability"])
            self.assertLess(plan_shop_finish(**BOARD,offers=["魔王"],taken={"初雪":2})["probability"],r["probability"])
            _, decisions = build_components(NAME,all_unknown)
            self.assertEqual(decisions["rows"][0],["魔王","4","50.16%","先买"])

    def test_unseen_covenants_same_gap_different_cost(self):
        a = dict(ban_code="GCSF",level=6,budget=10,owned="安哲拉 斯卡蒂 深巡 水月 烈夏 真理".split(),
                 targets={"阿戈尔":6,"乌萨斯":3},offers=["幽灵鲨","浊心斯卡蒂"])
        r = plan_shop_finish(**a)
        self.assertEqual(r["best"]["buy"],["幽灵鲨"])
        self.assertAlmostEqual(r["probability"], .092609082388)
        self.assertEqual(r["best"]["needs"],["魔王"])
        for x in r["options"][1:]:
            self.assertAlmostEqual(x["probability"], 1 - (1-10/(r["eligible_copies"]-1))**(5*(x["left"]-4)))
        self.assertEqual(plan_shop_finish(**a, candidates=["浊心斯卡蒂","魔王"])["best"]["buy"],["浊心斯卡蒂"])

    def test_same_row_overdraw_and_zero_stock(self):
        args = dict(ban_code="MATK", level=6, budget=7, routes=[["魔王","初雪"],["初雪","魔王"]], taken={"魔王":10})
        empty = plan_shop_finish(**args)
        self.assertEqual(empty["unavailable"], {"魔王":"库存已空"})
        self.assertEqual(empty["probability"],0)
        immediate = plan_shop_finish(**args, offers=["初雪","魔王","魔王"])
        self.assertEqual(immediate["routes"],[["初雪","魔王"]])
        self.assertTrue(immediate["best"]["complete"])
        self.assertEqual(immediate["best"]["left"],0)
        self.assertEqual(immediate["one_less"]["probability"],0)
        delayed = plan_shop_finish(**args, offers=["魔王"],free_refreshes=1)
        self.assertAlmostEqual(delayed["probability"], 1-(1-36/delayed["eligible_copies"])**5)
        self.assertEqual(delayed["best"]["left"],3)

    def test_personal_pick_held_out_of_pool_and_minimal_solutions(self):
        r = plan_shop_finish(ban_code="MATK",level=5,budget=4,picks=[dict(name="重岳")],
                             owned=["黍","余","酒神"],targets={"炎":3},candidates=["重岳"],offers=["重岳"])
        self.assertEqual(r["probability"],1)
        self.assertNotIn("酒神", r["taken"])
        done = plan_shop_finish(**dict(BOARD,targets={"谢拉格":2}),ban_code="MATK")
        self.assertEqual(done["probability"],1)
        self.assertTrue(done["already_met"])
        cut = plan_shop_finish(**dict(BOARD,slots=1),ban_code="MATK")
        self.assertEqual(cut["probability"],0)
        self.assertIn("空位",cut["reason"])

    def test_ordinary_price_overrides_at_both_tiers(self):
        for code, level, name in [("GCSF",2,"真理"),("MATK",3,"至简")]:
            common = dict(ban_code=code,level=level,budget=1)
            self.assertEqual(plan_shop_finish(**common,routes=[[name]],offers=[name])["best"]["pay"],1)
            self.assertGreater(plan_shop_budget(**common,alternatives=[name],free_refreshes=1)["current"]["buy_probability"],0)
            r = plan_shop_finish(**common,routes=[[name]])
            self.assertEqual(r["probability"],0)
            self.assertGreater(r["one_more"]["probability"],0)

    def test_ordinary_traits_apply_to_lineup_promotion_and_sale(self):
        from stronghold.pair_promotion import plan_pair_promotion
        from stronghold.reward_chain import plan_reward_chain
        from stronghold.sale_plan import plan_sale
        for name, code, level, bond, target in [("真理","GCSF",2,"乌萨斯","斯卡蒂"),("至简","MATK",3,"萨尔贡","余")]:
            self.assertEqual(plan_pair_promotion(operator=name, budget=1, shown=True)["safe_board_now"], ["买第三张"])
            r = plan_reward_chain(level=level, budget=1, ban_code=code, targets=[target],buy=name)
            self.assertEqual(r["best"]["pay_now"],1)
            self.assertTrue(plan_sale(owned=[], hand=[], offer=name, budget=1)["best"]["feasible"])
            r = plan_lineup(ban_code=code,owned=[],slots=1,level=level,targets={bond:1},candidates=[name])
            self.assertEqual(r["plans"][0]["cost"],1)

    def test_override_elite_stock_with_gifts_and_team_totals(self):
        with match_scope("MATK"):
            r = plan_shop_finish(**BOARD, elite=["锏","野鬃"], taken={"锏":0,"耶拉":5})
            self.assertEqual(r["taken"], {"角峰":1,"锏":0,"耶拉":5,"灵知":1,"野鬃":3})
            self.assertEqual(r["eligible_copies"],2138)
            with self.assertRaisesRegex(ValueError,"精锐"):
                plan_shop_finish(**BOARD,elite=["魔王"])
            final = plan_shop_finish(owned=TEAM+["魔王","初雪"],targets=BOARD["targets"],budget=3,level=6)
            self.assertTrue(final["already_met"])

    def test_bad_inputs_including_unavailable_display_and_duplicate_names(self):
        arg = dict(ban_code="GCSF", level=6, budget=10, routes=CHOICES)
        for change in [dict(routes=[]),dict(routes=None),dict(routes=[[]]),dict(routes=[["魔王"]*2]),
                       dict(routes=[["折桠","魔王","真理"]]),dict(slots=2),dict(offers=["至简"]),dict(offers="魔王"),
                       dict(offers=["魔王"]*6),dict(offers=["魔王"],level=5),dict(owned=TEAM),
                       dict(free_refreshes=-1),dict(free_refreshes=11),dict(reserve=11),dict(reserve=False),
                       dict(budget=-1),dict(budget=61),dict(budget=True),dict(taken={"魔王":False}),dict(taken=[])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan_shop_finish(**dict(arg,**change))
        for change in [dict(slots=True),dict(targets={"独行":2}),dict(targets={"谢拉格":0}),dict(slots=3),
                       dict(owned=TEAM*2),dict(owned=TEAM+["初雪","魔王"])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan_shop_finish(**dict(BOARD,**change),ban_code="MATK")
        with match_scope("MATK"), self.assertRaisesRegex(ValueError, "冲突"):
            plan_shop_finish(**arg)
        pool = match_pool(None,"GCSF",None,6,None)
        with self.assertRaisesRegex(ValueError,"候选"):
            plan_shop_finish(**dict(arg,routes=[[r["name"]] for r in pool.rows if not pool.blocked(r)][:25]))


class FinishChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_board_inherits_the_elite_only_for_present_members(self):
        from tests.test_board_codes import TOKEN
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["shop"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        model = TracingProvider([call(NAME,**BOARD,offers=["魔王"]),
                                 reply("先买魔王再找六个替补中的一个，约66.23%。锏按精锐扣三份。")])
        bot = Assistant(model,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ban use MATK")
            await self.post("/ask -局 -队 "+TOKEN+" 六本十块还差两格开六谢三卡，魔王要先拿还是跳过？")
            self.assertIn("66.23%",self.last())
        r = json.loads(next(t["output"] for t in model.requests[-1]["history"]
                            if t.get("call_id")==NAME and "output" in t))
        self.assertEqual(r["elite"],["锏"])
        self.assertEqual(r["eligible_copies"],2141)
        self.assertEqual(f'{r["probability"]:.2%}',"66.23%")

    async def test_signed_match_and_roster_then_explicit_pairs(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["shop","pool"],compare=True),response(paths=["shop"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        model = TracingProvider([
            call(NAME,**BOARD,offers=["初雪"]),
            reply("先买初雪，再找魔王。按社区引擎估算，十块本轮买齐约6.78%，刷掉约4.13%。"),
            call(NAME,level=6,budget=10,routes=CHOICES,offers=["魔王"]),
            reply("直接刷新约12.56%，先买魔王再找妮芙约4.73%。这排建议刷掉。")])
        bot = Assistant(model,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 雪队 "+" ".join(TEAM))
            await self.post("/ban use MATK")
            await self.post("/ask -局 -队 雪队 六本十块，差两格开六谢三卡，这排有初雪，先买还是刷掉？")
            self.assertIn("6.78%",self.last())
            await self.post("/ban use GCSF")
            await self.post("/ask -局 -new 六本十块，魔王配妮芙或真理配折桠，买齐一组就行。现在有魔王，先买还是刷掉？")
            self.assertIn("12.56%",self.last())
        self.assertEqual(len(model.requests),4)
        for i, code, chance in [(0,"MATK","6.78%"),(1,"GCSF","12.56%")]:
            task = self.store.get(1+i)
            self.assertEqual((task.stage, task.ban_code),("complete",code))
            self.assertIn(NAME,{t["name"] for t in model.requests[2*i]["tools"]})
            r = json.loads(next(t["output"] for t in model.requests[2*i+1]["history"]
                                if t.get("call_id")==NAME and "output" in t))
            self.assertEqual(f'{r["probability"]:.2%}',chance)
            self.assertEqual(r.get("owned"),None if i else TEAM)
