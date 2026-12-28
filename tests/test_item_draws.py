import unittest
from itertools import permutations
from math import prod, comb

from stronghold.ban_pool import lookup_ban_pool
from stronghold.store import KnowledgeStore


def calc(item, target="云迹", carrier="星极", level=2, *, active=("叙拉古", "奇迹"), banned=(), **options):
    spec = dict(item=item, target=target, **options)
    if carrier:
        spec["carrier"] = carrier
    if level:
        spec["level"] = level
    query = dict(item_draw=spec, known_active=list(active), known_banned=list(banned))
    return lookup_ban_pool(KnowledgeStore("/nonexistent/item-draw-test.db"), query=query)["item_draw"]


class ItemDrawTests(unittest.TestCase):
    def test_same_four_candidates_different_effects(self):
        self.assertAlmostEqual(calc("电话")["hit"], 1 / 3)
        self.assertEqual(calc("简易通讯机", "星极")["hit"], 0)
        self.assertAlmostEqual(calc("简易通讯机", advanced=True)["hit"], 1 - comb(56, 2) / comb(84, 2))
        self.assertEqual(calc("人事部记录")["hit"], 1)
        # Independent ordered draw over distinct names. The carrier already owns a copy.
        w = [27, 28, 28, 28]
        miss = sum(prod(w[i] / (sum(w)-sum(w[j] for j in order[:k])) for k,i in enumerate(order))
                   for order in permutations(range(3)))
        self.assertAlmostEqual(calc("寻呼模块")["hit"], 1-miss)

    def test_banned_first_bond_no_carrier_leak(self):
        self.assertEqual(calc("电话", carrier="华法琳",active=["聚合","奇迹"], banned=["灵巧","精准","迅捷","奥术"])["hit"],1)
        self.assertEqual(calc("电话", "霜叶", "霜叶", 1, taken={"卡达":24,"陨星":24}, active=["灵巧"])["hit"],1)

    def test_sold_slots_and_exhausted_copies(self):
        for advanced, p in [(False, .5), (True, 5/6)]:
            result = calc("紧急调度券", carrier=None, level=None, advanced=advanced,
                          row=["云迹","云迹","星极","星源"])
            self.assertAlmostEqual(result["hit"], p)
        self.assertEqual(calc("紧急调度券", carrier=None, level=None, row=["云迹","星极"],taken={"云迹":28})["hit"],0)

    # One legal complete Ban list lets us verify denominators without averaging.
    fixed = ("炎","萨尔贡","乌萨斯","卡西米尔","伊比利亚","精准","迅捷","远见","聚合","突袭")

    def pool(self):
        from stronghold.pool_state import snapshot
        data = snapshot()
        core = {b for b, big, _ in data["bonds"] if big}
        return {r["name"]: r for r in data["operators"] if not r["special"]
                and ((set(r["covenants"]) & core or set(r["covenants"])) - set(self.fixed))}

    def test_miracle_replaces_last_does_not_add_one(self):
        pool = self.pool()
        total = 28*sum(r["tier"] == 2 for r in pool.values()) - 1
        normal = calc("寻呼模块", banned=self.fixed)["hit"]
        result = calc("人事部记录", banned=self.fixed, miracle_100=True)
        self.assertEqual(result["states"], 1)
        self.assertAlmostEqual(result["hit"], normal + (1-normal)*28/total)
        # The last slot can now show a non-miracle operator.
        self.assertAlmostEqual(calc("人事部记录", "锡人", banned=self.fixed, miracle_100=True)["hit"], 28/total)
        self.assertEqual(calc("人事部记录", "锡人", banned=self.fixed)["hit"], 0)
        self.assertEqual(calc("人事部记录", "星源", banned=self.fixed, taken={"星源":28}, miracle_100=True)["hit"], 0)

    def test_special_refresh_fills_only_leftover_slots(self):
        # Three distinct Miracle operators now remain. The fourth slot is ordinary.
        pool = self.pool()
        total = sum({1:24, 2:28}[r["tier"]] for r in pool.values()
                    if r["tier"] <= 2 and "奇迹" not in r["covenants"])
        result = calc("人事部记录", "锡人", banned=self.fixed, taken={"星源":28})
        self.assertAlmostEqual(result["hit"], 28/total)
        self.assertEqual(calc("寻呼模块","锡人",banned=self.fixed,taken={"星源":28})["hit"], 0)

    def test_mimic_and_beacon_use_tier_not_first_bond_or_shop(self):
        count = sum(r["tier"] == 2 for r in self.pool().values())
        self.assertEqual(calc("拟态物质","星极",owned=2,banned=self.fixed)["hit"], 1)
        self.assertEqual(calc("拟态物质",owned=2,banned=self.fixed)["hit"], 0)
        self.assertAlmostEqual(calc("拟态物质",owned=1,banned=self.fixed,taken={"云迹":28})["hit"], 1/count)
        self.assertAlmostEqual(calc("信标",level=1,banned=self.fixed)["hit"], 2/count)
        self.assertEqual(calc("信标",taken={"云迹":28},banned=self.fixed)["hit"], 0)
        empty = {name:28 for name,r in self.pool().items() if r["tier"]==2}
        self.assertAlmostEqual(calc("信标","霜叶",taken=empty,banned=self.fixed)["hit"],
                               1/sum(r["tier"] == 1 for r in self.pool().values()))

    def test_probability_conditional_on_carrier_not_target(self):
        result = calc("寻呼模块","复奏",active=())
        self.assertAlmostEqual(result["retained"], 7/9)
        self.assertAlmostEqual(result["hit"], result["hit_if_retained"] * 7/9)
        self.assertEqual(result["guaranteed"], 0)
        result = calc("寻呼模块","复奏",active=(),banned=("叙拉古","莱塔尼亚"))
        self.assertEqual(result["hit"], 0)
        self.assertIsNone(result["hit_if_retained"])

    def test_stock_consumption_and_phone_fallback(self):
        r = calc("电话",advanced=True,taken={"云迹":27,"星源":26,"复奏":28})
        self.assertEqual(r["twice"], 0)
        self.assertAlmostEqual(r["hit"], 2/3)
        self.assertEqual(calc("电话","星极",advanced=True,taken={"云迹":27,"星源":28,"复奏":28})["hit"],1)
        self.assertEqual(calc("电话","云迹",carrier="星源")["hit"], 0)
        self.assertEqual(calc("电话","云迹",carrier="星极",level=1)["hit"], 0)

    def test_alias_and_route_safety(self):
        from stronghold.ban_questions import ban_arguments, shop_acquisition_request
        from stronghold.operator_aliases import OperatorAliases
        from stronghold.pool_delivery import review
        a = OperatorAliases(["星极","云迹"])
        self.assertEqual(a.expand("电话和人事录"),"简易通讯机和人事部记录")
        q = "给星极人事部记录，二本刷到云迹的概率是多少"
        self.assertIsNone(shop_acquisition_request(q, a))
        self.assertIsNone(ban_arguments(q))
        wrong = lookup_ban_pool(query={"metric":{"operators":{"names":["云迹"]}}})
        self.assertIn("item_draw", review(q, {"云迹"}, [("lookup_ban_pool",wrong)]).missing)

    def test_invalid_parameters_do_not_return_ordinary_odds(self):
        for kwargs in ({"advanced":True}, {"taken":{"星极":0}}, {"taken":{"云迹":29}},
                       {"active":(),"banned":["奇迹"]}, {"miracle_100":True}, {"level":7}):
            with self.assertRaises(ValueError):
                calc("寻呼模块",**kwargs)
        for item in ("紧急调度券","拟态物质"):
            with self.assertRaises(ValueError):
                calc(item)
        with self.assertRaises(ValueError):
            calc("人事部记录",carrier="霜叶",miracle_100=True,active=(),banned=["奇迹"])

    def test_weighted_distinct_matches_ordered_independent_enumeration(self):
        from stronghold.item_draws import distinct_hit
        from collections import Counter
        from fractions import Fraction
        for w in ([1,2,2], [36,24,28,9,2], [10,16,10,32,10,24,27]):
            for draws in range(1,6):
                miss = sum(prod(Fraction(w[i], sum(w) - sum(w[j] for j in order[:k]))
                                for k,i in enumerate(order)) for order in permutations(range(1,len(w)),draws))
                self.assertAlmostEqual(distinct_hit(w[0],tuple(sorted(Counter(w[1:]).items())),draws), 1-float(miss))

    def test_gold_phone_disputed_repeat_rule_is_visible(self):
        gold = calc("电话", advanced=True)
        self.assertAlmostEqual(gold["若进阶电话两名必须不同名"]["hit"], 2/3)
        self.assertAlmostEqual(gold["twice"], comb(28,2)/comb(84,2))
        self.assertAlmostEqual(gold["expected"], 2/3)
        self.assertNotIn("若进阶电话两名必须不同名", calc("电话"))

    def test_direct_draw_conserves_probability_across_targets(self):
        for equipment, total in [("电话",1),("寻呼模块",3),("人事部记录",4)]:
            values = [calc(equipment, name, banned=self.fixed, taken={"云迹":10,"星源":7})["hit"]
                      for name in ("星极","复奏","星源","云迹")]
            self.assertAlmostEqual(sum(values), total)

    def test_pager_and_single_carrier_agree_on_guaranteed_fraction(self):
        from stronghold.pool_query import query_pool
        result = query_pool(KnowledgeStore("/nonexistent/item-draw-test.sqlite3"), {
            "given": {"count":{"operators":{"names":["霜叶"]}}, "relation":"all"},
            "events":{"confirm":{"pager":{"target":"承曦格雷伊","shop_level":2,
                                          "carriers":{"names":["霜叶"]}}}},
            "item_draw":{"item":"寻呼模块","level":2,"carrier":"霜叶","target":"承曦格雷伊"}})
        self.assertEqual(result["item_draw"]["guaranteed"], result["events"]["confirm"]["probability"])
        self.assertGreater(result["item_draw"]["hit"],result["item_draw"]["guaranteed"])
