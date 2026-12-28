"""Switch levels on a reveal, with exact checks against all ordered rows."""
from functools import cache
from fractions import Fraction
from itertools import combinations, product
import json
import unittest
from unittest.mock import patch

from stronghold import shop_climb
from stronghold.assistant import Assistant, run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.group_commands import COMMAND_SCHEMES, usage_for
from stronghold.match_pool import match_pool
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.shop_finish import NAME, plan_shop_finish
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response
from tests.test_shop_finish import BOARD


MIXED = dict(level=5, budget=12, free_refreshes=1, upgrade_price=1, routes=[["凛御银灰","锏"], ["黍","棘刺"]])
EARLY = dict(level=3, budget=12, free_refreshes=1, upgrade_price=3, routes=[["初雪","灵知"]])


def exact(tier, prices, routes, opening, free, money, quote):
    # Tiny real pools with one available copy per distinct name.
    @cache
    def value(level, owned, row, cash, coupons):
        if any(goal <= owned for goal in routes):
            return Fraction(1)
        if len(owned) >= 2:
            return Fraction()
        choices = [Fraction()]
        if level == 1 and cash >= quote:
            choices.append(value(2, owned, row, cash - quote, coupons))
        for n in range(1, min(2-len(owned),len(row))+1):
            for pack in combinations(row, n):
                left = cash - sum(prices[name] for name in pack)
                if left >= 0:
                    choices.append(value(level, owned.union(pack), row.difference(pack), left, coupons))
        left = cash - int(coupons == 0)
        if left >= min(prices.values()):
            pool = [n for n in tier if n not in owned and tier[n] <= level]
            if pool:
                possible = list(product(pool,repeat=3 if level == 1 else 4))
                choices.append(sum(value(level, owned, frozenset(r), left, max(0,coupons-1))
                                   for r in possible) / len(possible))
        return max(choices)
    return value(1, frozenset(), frozenset(opening), money, free)


class BuyAndLevel(unittest.TestCase):
    def test_ordered_rows_empty_or_repeated_offers_and_single_copies(self):
        tier = {"野鬃":1,"烈夏":1,"真理":2,"蓝毒":2}
        prices = {"野鬃":2,"烈夏":2,"真理":1,"蓝毒":3}
        p = match_pool(None,"ABCD",None,2,None)
        config = p.data["ultimate_shop"]
        taken = {u["name"]:config["pool_copies"][str(u["tier"])]-int(u["name"] in tier)
                 for u in p.rows if not p.blocked(u)}
        routes = [["野鬃","真理"],["烈夏","蓝毒"]]
        for offers, free, cash, quote in [([],1,5,1),([],0,6,0),(["野鬃"]*2,0,7,2),(["烈夏"],1,6,2)]:
            args = dict(level=1, budget=cash, routes=routes, taken=taken, offers=offers, free_refreshes=free,
                        ban_code="ABCD", upgrade_price=quote, max_level=2)
            ref = exact(tier, prices, list(map(set,routes)), offers, free, cash, quote)
            result = plan_shop_finish(**args)
            self.assertAlmostEqual(result["probability"],float(ref),places=13)
            self.assertEqual([r["copies"] for r in result["fixed"]],[2,4])
            changed = {"烈夏": 1, "真理": 2}
            adjusted = plan_shop_finish(**args, purchase_prices=changed)
            expected = exact(tier, {**prices, **changed}, list(map(set, routes)), offers, free, cash, quote)
            self.assertAlmostEqual(adjusted["probability"], float(expected), places=13)
            self.assertEqual([r["copies"] for r in adjusted["fixed"]], [2, 4])
            self.assertEqual(adjusted["details"]["真理"]["base_price"], 1)
            self.assertTrue(all("真理 2 块" in t["note"] for t in build_components(NAME, adjusted)))

    def test_purchase_quote_covers_fixed_level_shortfall_and_shown_card(self):
        args = dict(ban_code="ABCD", level=1, routes=[["烈夏"]], budget=3)
        full = plan_shop_finish(**args, purchase_prices={"烈夏": 3})
        self.assertEqual(full["probability"], 0.)
        gifted = plan_shop_finish(**args, purchase_prices={"烈夏": 3}, free_refreshes=1)
        self.assertGreater(gifted["probability"], 0.)
        self.assertEqual(gifted["details"]["烈夏"]["price"], 3)
        self.assertIn("烈夏 3 块", build_components(NAME, gifted)[0]["note"])
        shown = plan_shop_finish(**args, purchase_prices={"烈夏": 3}, offers=["烈夏"])
        self.assertEqual((shown["best"]["pay"], shown["best"]["left"]), (3, 0))
        self.assertEqual(plan_shop_finish(**args)["details"]["烈夏"]["price"], 2)
        zero = plan_shop_finish(**dict(args, budget=0), free_refreshes=1, purchase_prices={"烈夏": 0})
        self.assertAlmostEqual(zero["probability"], gifted["probability"])
        for invalid in (3, {"野鬃": 2}, {"烈夏": True}, {"烈夏": 3.2}, {"烈夏": -1}, {"烈夏": 61}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                plan_shop_finish(**args, purchase_prices=invalid)

    def test_see_cards_before_deciding_and_free_refresh_is_used_first(self):
        r = run_local_tool(NAME, dict(MIXED,ban_code="MATK"))
        self.assertEqual((r["best"]["action"],r["best"]["pay"]),("刷新",0))
        self.assertAlmostEqual(r["probability"],.03511265665383509)
        self.assertGreater(r["probability"],max(f["probability"] for f in r["fixed"]))
        self.assertEqual([f"{f['probability']:.2%}" for f in r["fixed"]],["3.18%","2.82%"])
        after = r["after_roll"]
        self.assertEqual((after["balance"],after["free_refreshes"]),(12,0))
        lines = {v["only"]:v["best"] for v in after["singles"]}
        self.assertEqual(lines["凛御银灰"]["next_buy"],["凛御银灰"])
        self.assertEqual(lines["黍"]["next"],"刷新")
        self.assertEqual(lines["棘刺"]["next"],"刷新")
        self.assertEqual(after["blank"]["action"],"刷新")
        first, fixed, next_row = build_components(NAME,r)
        self.assertEqual(first["rows"][0],["刷新","0","12","3.51%"])
        self.assertEqual(fixed["rows"][1][1],"1")
        self.assertEqual(next_row["rows"][0][2],"升本后买凛御银灰")

    def test_upgrade_opens_empty_slot_before_first_free_roll(self):
        with match_scope("MATK"):
            r = plan_shop_finish(**EARLY)
        self.assertEqual([row["slots"] for row in r["fixed"]],[4,5])
        self.assertEqual([row["copies"] for row in r["fixed"]],[1288,1736])
        self.assertEqual(r["best"]["action"],"升本")
        self.assertEqual([f"{v['probability']:.2%}" for v in r["options"]],["10.28%","8.18%"])
        self.assertEqual(r["fixed"][0]["probability"],0.)
        self.assertEqual(plan_shop_finish(**dict(EARLY,free_refreshes=0,budget=9),ban_code="MATK")["probability"],0.)
        self.assertGreater(plan_shop_finish(**dict(EARLY,budget=9),ban_code="MATK")["probability"],0.)

    def test_multiple_upgrades_use_the_next_base_price(self):
        args = dict(ban_code="ABCD",level=1,budget=15,upgrade_price=1,routes=[["乌啾"]],free_refreshes=1)
        result = plan_shop_finish(**args)
        self.assertEqual([f["cost"] for f in result["fixed"]],[0,1,9])
        self.assertEqual((result["best"]["action"],result["best"]["next"]),("升本","升本"))
        self.assertAlmostEqual(result["probability"],1-(1-36/1236)**16,places=13)
        old = plan_shop_finish(ban_code="ABCD",level=3,budget=6,routes=[["乌啾"]],free_refreshes=1)
        self.assertAlmostEqual(result["probability"],old["probability"])
        capped = plan_shop_finish(**args,max_level=2)
        self.assertEqual(capped["probability"],0.)
        self.assertIn("超过2本",capped["unavailable"]["乌啾"])

    def test_kept_offer_can_be_bought_after_pool_exhaustion(self):
        args = dict(EARLY,ban_code="MATK",budget=14,taken={"初雪":36},offers=["初雪"],reserve=2,free_refreshes=0)
        r = plan_shop_finish(**args)
        opt = {v["action"]:v for v in r["options"]}
        self.assertEqual(opt["刷新"]["probability"],0.)
        self.assertEqual(opt["买一张"]["probability"],opt["升本"]["probability"])
        self.assertEqual(opt["买一张"]["next"],"升本")
        self.assertEqual(opt["升本"]["next_buy"],["初雪"])
        self.assertEqual(opt["买一张"]["left"],9)
        self.assertAlmostEqual(r["probability"],1-(1-32/1700)**15)

    def test_no_more_than_two_purchases_and_staying_can_win(self):
        r = plan_shop_finish(level=2,budget=12,ban_code="GCSF",max_level=3,free_refreshes=1,upgrade_price=1,
                             routes=[["烈夏","真理"],["乌啾","空弦"]])
        self.assertAlmostEqual(r["probability"],.6214936800140967)
        self.assertAlmostEqual(r["fixed"][0]["probability"],r["probability"])
        self.assertAlmostEqual(r["fixed"][1]["probability"],.3964355462330336)
        self.assertEqual(r["details"]["真理"]["price"],1)

    def test_unavailable_unaffordable_invalid_and_cancelled(self):
        base = dict(EARLY,ban_code="MATK")
        for changes in (dict(upgrade_price=True),dict(upgrade_price=12),dict(level=6),
                        dict(upgrade_price=-1),dict(max_level=3),dict(max_level=7),dict(max_level=False),
                        dict(max_level=4,upgrade_price=None),dict(offers=["灵知"])):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                plan_shop_finish(**dict(base,**changes))
        with patch.object(shop_climb,"check_cancelled",side_effect=ValueError("取消")),self.assertRaisesRegex(ValueError,"取消"):
            plan_shop_finish(**base)
        self.assertIn("reason",plan_shop_finish(**dict(base,budget=2)))
        self.assertNotIn("fixed",plan_shop_finish(**dict(base,upgrade_price=None)))

    def test_held_team_counts_even_if_upgrade_is_needed_to_finish_it(self):
        args = dict(BOARD,level=5,upgrade_price=2,budget=13,ban_code="MATK",offers=["初雪"])
        r = plan_shop_finish(**args)
        self.assertEqual(r["fixed"][0]["probability"],0.)
        self.assertEqual(r["details"]["魔王"]["tier"],6)
        self.assertEqual(len(r["routes"]),6)
        self.assertEqual(f"{r['probability']:.2%}","8.93%")
        self.assertEqual(r["options"][0]["probability"],r["options"][1]["probability"])
        self.assertEqual(r["taken"],dict.fromkeys(BOARD["owned"],1))

    def test_extremely_likely_is_not_a_guarantee(self):
        p = match_pool(None,"MATK",None,1,None)
        names = [r["name"] for r in p.rows if not p.blocked(r)]
        args = dict(level=1,budget=60,ban_code="MATK",upgrade_price=5,max_level=2,free_refreshes=10)
        self.assertLess(plan_shop_finish(**args,routes=[[n] for n in names[:-1]])["probability"],1.)
        self.assertEqual(plan_shop_finish(**args,routes=[[n] for n in names])["probability"],1.)

    def test_empty_lower_pool_still_permits_later_upgrade(self):
        p = match_pool(None,"MATK",None,1,None)
        snapshot = {r["name"]:24 for r in p.rows if not p.blocked(r)}
        r = plan_shop_finish(ban_code="MATK",level=1,max_level=2,upgrade_price=2,budget=8,free_refreshes=1,
                             taken=snapshot,routes=[["哈洛德"]])
        self.assertEqual(r["fixed"][0]["copies"],0)
        self.assertEqual(r["fixed"][0]["probability"],0.)
        self.assertEqual(r["best"]["action"],"升本")
        self.assertGreater(next(v["probability"] for v in r["options"] if v["action"]=="刷新"),0.)


class ClimbChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_signed_ban_and_decisions_after_a_reveal(self):
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn("要买齐初雪和灵知",usage_for("/ask",scheme))
        router = TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["shop"],compare=True),response(paths=["shop","pool"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        model = TracingProvider([
            call(NAME,**MIXED),reply("先用免费刷再看牌，买齐约3.51%。一直五本约3.18%，马上升六约2.82%。"),
            call(NAME,**EARLY),reply("先升四本再免费刷，买齐约10.28%。先刷约8.18%。")])
        bot = Assistant(model,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ban use MATK")
            await self.post("/ask -局 五本12块升本1块，免费刷一次。凛御银灰加锏，或黍加棘刺，买齐一组。先刷还是先升？")
            self.assertIn("3.51%",self.last())
            await self.post("/ask -局 -new 三本12块，升本3块，还有一次免费刷。要买齐初雪和灵知，先升还是先刷？")
            self.assertIn("10.28%",self.last())
        self.assertEqual(len(model.requests),4)
        for i, action in enumerate(("刷新","升本")):
            task = self.store.get(i+1)
            self.assertEqual((task.stage, task.ban_code),("complete","MATK"))
            data = json.loads(next(t["output"] for t in model.requests[2*i+1]["history"]
                                   if t.get("call_id")==NAME and "output" in t))
            self.assertEqual(data["best"]["action"],action)
