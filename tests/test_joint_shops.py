"""Check sequential stock changes against every ordered display of tiny shops."""
from collections import Counter
from fractions import Fraction
from itertools import permutations, product
import unittest

from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.joint_shops import Buyer, _order, plan_joint_shops
from stronghold.report_components import build_components
from stronghold.shop_budget import Window, plan_shop_budget


def brute(stock, names, prices, slots, funds, free):
    """Enumerate each slot, with every physical copy represented separately."""
    done = Counter()
    pending = Fraction(1)
    while stock and (free or funds):
        if free:
            free -= 1
        else:
            funds -= 1
        row_mass = pending / (len(stock)**slots)
        pending = 0
        for displayed in product(stock, repeat=slots):
            for n in names:
                if n in displayed and prices[n] <= funds:
                    done[n] += row_mass
                    break
            else:
                pending += row_mass
    return done


def small(stock, prices, names, funds, free, slots=2):
    detail = {n: dict(tier=1, price=prices[n], copies=stock.count(n)) for n in names}
    return Buyer(1, funds, Window(len(stock), Counter(prices[n] for n in stock if n in names), slots, 1, free), detail)


def customer(names, budget=10, level=6, **kwargs):
    return dict(alternatives=names.split(), budget=budget, level=level, **kwargs)


A = customer("初雪 哈洛德")
B = customer("初雪")


class JointShops(unittest.TestCase):
    def test_exhaustive_both_orders_ties_copies_and_prices(self):
        stock = list("XXYZW")
        prices = dict(X=2, Y=3, Z=4, W=2)
        for one, two in [("XYZ","XW"), ("XW","XYZ"), ("YZX","ZXW")]:
            first = small(stock, prices, one, 4, 1)
            second = small(stock, prices, two, 5, 0)
            expected = {}
            for key in permutations(one):
                p = brute(stock, key, prices, 2, 4, 1)
                joint = 0
                for name, mass in p.items():
                    remaining = stock.copy()
                    remaining.remove(name)
                    joint += mass * sum(brute(remaining, two, prices, 2, 5, 0).values())
                expected[key] = joint
            answer = _order(first, second)
            self.assertAlmostEqual(answer["both_given_priority"], float(expected[tuple(one)]))
            self.assertAlmostEqual(answer["both_buy"], float(max(expected.values())))
            self.assertAlmostEqual(answer["both_buy"], float(expected[tuple(answer["same_row_priority"])]))
            self.assertAlmostEqual(sum(answer[k] for k in ("first_only","second_only","both_buy","neither")), 1)
            self.assertAlmostEqual(answer["first_buys"], sum(first.purchases(one).values()))
            self.assertAlmostEqual(answer["second_buys"], answer["both_buy"]+answer["second_only"])

    def test_single_copy_overlap_and_two_available_copies(self):
        both = customer("魔王")
        for n in (9,10,11):
            r = plan_joint_shops(a=both, b=both, ban_code="MATK", taken={"魔王":n})
            self.assertEqual(r["prefer_first"], "tie")
            self.assertEqual(r["first"]["a"]["both_buy"], 0)
            self.assertEqual(r["first"]["a"]["first_buys"] > 0, n==9)
        r = plan_joint_shops(a=both, b=both, ban_code="MATK", taken={"魔王":8})
        p1,p2 = [plan_shop_budget(**both, ban_code="MATK", taken={"魔王":n})["current"]["buy_probability"] for n in (8,9)]
        self.assertAlmostEqual(r["first"]["a"]["both_buy"], p1*p2)

    def test_two_buyers_use_actual_post_purchase_stock(self):
        with match_scope("MATK"):
            r = run_local_tool("plan_joint_shops", dict(a=A,b=B))
            self.assertEqual(r["prefer_first"], "b")
            self.assertAlmostEqual(r["gap_pp"], .06614723552224588)
            row = r["first"]["a"]
            self.assertGreater(row["both_buy"], row["both_given_priority"])
            self.assertEqual(row["same_row_priority"], ["哈洛德","初雪"])
            for n in ("初雪","哈洛德"):
                fresh = plan_shop_budget(**B, taken={n:1})["current"]["buy_probability"]
                self.assertEqual(row["by_purchase"][n]["second_if_taken"], fresh)
            self.assertAlmostEqual(r["first"]["b"]["both_buy"], (1-(2112/2148)**35)*(1-(2084/2147)**35))
        table, = build_components("plan_joint_shops", r)
        self.assertEqual([x[-1] for x in table["rows"]], ["28.84%","28.91%"])
        self.assertEqual(table["rows"][1][2], "44.65%")

    def test_mixed_shop_levels_do_not_lose_ineligible_copies(self):
        a, b = customer("魔王"), customer("野鬃 角峰", 5, 1)
        r = plan_joint_shops(a=a,b=b,ban_code="MATK")
        self.assertEqual(r["first"]["a"]["by_purchase"]["魔王"]["second_if_taken"],r["b"]["alone"])
        self.assertGreater(r["first"]["b"]["by_purchase"]["角峰"]["second_if_taken"],r["a"]["alone"])
        flipped = plan_joint_shops(a=b,b=a,ban_code="MATK")
        self.assertEqual(flipped["first"]["a"],r["first"]["b"])

    def test_exhausted_banned_and_unaffordable_players(self):
        r = plan_joint_shops(a=customer("初雪 魔王 酒神", 3, free_refreshes=1), b=B, ban_code="MATK")
        self.assertEqual(r["first"]["a"]["same_row_priority"], ["初雪"])
        self.assertEqual(r["a"]["alternatives"]["酒神"]["reason"], "本局出池")
        r = plan_joint_shops(a=customer("魔王", 4),b=B,ban_code="MATK")
        self.assertEqual(r["first"]["a"]["both_buy"], 0)
        self.assertEqual(r["first"]["a"]["second_buys"],r["b"]["alone"])
        self.assertEqual(r["first"]["a"]["same_row_priority"], [])
        self.assertEqual(r["prefer_first"],"tie")

    def test_missing_conditions_and_invalid_cards_rejected(self):
        for bad in (None, {}, dict(A, picks=[]), dict(A, budget=None), dict(A, free_refreshes=-1),
                    dict(A, level=True), dict(A, alternatives=["初雪","初雪"]), dict(A, budget=-1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan_joint_shops(a=bad,b=B,ban_code="MATK")
        with self.assertRaises(ValueError):
            plan_joint_shops(a=A,b=B)
        with match_scope("GCSF"), self.assertRaises(ValueError):
            plan_joint_shops(a=A,b=B,ban_code="MATK")
