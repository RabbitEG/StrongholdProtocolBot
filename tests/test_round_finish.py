"""Cross-round ordinary shop decisions checked against explicit ordered slots."""
from collections import Counter
from fractions import Fraction
from functools import cache
from itertools import combinations, product
import json
from unittest import TestCase

from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.report_components import build_components
from stronghold.round_budget import Plan
from stronghold.round_finish import _policy
from stronghold.round_hunt import NAME, plan_round_hunt as hunt
from stronghold.shop_finish import plan_shop_finish


def exhaustive(stock, prices, goals, initial, cash, income, rolls, coupons, freeze, limit, source, family):
    """Two rounds, two slots. Enumerate all ordered draws and purchase subsets."""
    goals = [frozenset(route) for route in goals]

    @cache
    def reveal(left, owned, money, cap, free, shop, pending, last):
        if not left:
            return act(left, owned, money, cap, free, shop, False, last)
        outcomes = Counter()
        for row in product(left, repeat=2-len(shop)):
            kept = tuple(shop)+row
            pool = [c for c in left if c in family]
            if pending and row and pool and not family.intersection(kept):
                for repl in pool:
                    outcomes[tuple(sorted((*kept[:-1], repl)))] += Fraction(1, len(pool))
            else:
                outcomes[tuple(sorted(kept))] += 1
        return sum(prob * act(left, owned, money, cap, free, row, False, last)
                   for row, prob in outcomes.items()) / Fraction(sum(outcomes.values()))

    @cache
    def act(left, owned, money, cap, free, row, pending, last):
        choices = [Fraction()]
        for size in range(min(len(row), limit-len(owned))+1):
            for group in combinations((set(row) & prices.keys())-owned, size):
                funds = money - sum(prices[n] for n in group)
                if funds < 0:
                    continue
                have = owned.union(group)
                if any(goal <= have for goal in goals):
                    return Fraction(1)
                rest = list(left)
                visible = list(row)
                for n in group:
                    visible.remove(n)
                    if n in rest:
                        rest.remove(n)
                due = pending or source in group
                if cap and (free or funds):
                    choices.append(reveal(tuple(rest), have, funds-int(not free), cap-1,
                                          max(0, free-1), (), due, last))
                if not last:
                    for kept in ((), tuple(visible)) if freeze else ((),):
                        choices.append(reveal(tuple(rest), have, income, rolls, free, kept, due, True))
        return max(choices)
    return act(tuple(stock), frozenset(), cash, rolls, coupons, tuple(initial), False, False)


def pair(**change):
    return dict(dict(round_no=6, deadline=7, level=4, budget=4, initial_free=1, ban_code="MATK",
                     caps=2, routes=[["初雪","灵知"]],
                     steps=[dict(round_no=6, reserve=1), dict(round_no=7, income=5, reserve=1)]), **change)


class AcrossRounds(TestCase):
    def test_ordered_slots_lock_cash_and_adaptive_substitutes(self):
        for stock, groups, shown, limit, source in (
            ("AABZ", ["AB"], "AZ", 2, None), ("ABBZ", ["AB"], "AA", 2, "A"),
            ("ABCD", ["AB","CD"], "DZ", 3, None), ("ABCZ", ["AB","AC"], "A", 2, "A"),
            ("ABCD", ["AB","CD"], "AC", 2, None), ("BCD", ["AB", "C"], "AZ", 2, None),
            ("AABB", ["A", "B"], "", 2, None)):
            names = set("".join(groups))
            prices = {n: 1 + int(n in "AC") for n in names}
            details = {n:dict(price=prices[n]) for n in names}
            market = {4:(len(stock), 2, {n:stock.count(n) for n in names})}
            family = {"A", "B", "Z"} if source else set()
            effect = (source, family, {4:sum(n in family for n in stock)}) if source else None
            for budget, income, free in ((1,2,1),(2,3,0),(3,2,1)):
                for lock in (False, True):
                    with self.subTest(stock=stock, shown=shown, lock=lock, budget=budget):
                        p = Plan(round_no=4, deadline=5, budget=budget, initial_free=free,
                                 level=4, steps=[dict(round_no=5, income=income)])
                        v = _policy(p, {4:1,5:1}, market, details, [tuple(g) for g in groups],
                                    list(shown), 2-len(shown), lock, limit, effect)
                        expected = exhaustive(stock, prices, groups, shown, budget, income, 1, free, lock,
                                              limit, source, family)
                        self.assertAlmostEqual(v["probability"], float(expected), places=13)

    def test_current_match_and_single_round_reduction(self):
        for money in (3, 5, 7, 12):
            common = dict(level=6, budget=money, routes=[["魔王","妮芙"],["真理","折桠"]], offers=["魔王"])
            with match_scope("GCSF"):
                base = plan_shop_finish(**common, free_refreshes=1)
                now = hunt(**common, round_no=8, deadline=8, initial_free=1)
                self.assertEqual(now["ban_code"], "GCSF")
                self.assertAlmostEqual(now["probability"], base["probability"], places=13)
                with self.assertRaises(ValueError):
                    hunt(**common, round_no=8, deadline=9, ban_code="MATK")

    def test_one_or_both_and_on_gain(self):
        r = run_local_tool(NAME, pair())
        json.dumps(r, allow_nan=False)
        self.assertAlmostEqual(r["ordinary_only"], .03831816339387886, places=13)
        self.assertEqual(r["gain_effects"]["灵知"]["copies_before_purchase"][4], 220)
        self.assertGreater(r["probability"], r["ordinary_only"])
        self.assertEqual(r["dry_route"][0]["actions"][0]["paid"], 0)
        self.assertEqual(r["next_row"]["alone"]["初雪"]["action"], "买初雪")
        any_one = hunt(**pair(routes=[["灵知"],["初雪"]]))
        self.assertAlmostEqual(any_one["probability"], 1-(1668/1736)**20, places=13)
        self.assertEqual(any_one["gain_effects"], {})
        self.assertEqual(len(build_components(NAME, r)), 2)

    def test_buy_and_freeze_preserves_only_unsold_positions(self):
        a = pair(offers=["灵知", "初雪"], initial_free=0, budget=2,
                 steps=[dict(round_no=7, income=5)])
        self.assertEqual(hunt(**a)["probability"], 0)
        v = hunt(**dict(a,budget=3))
        self.assertEqual(v["probability"], 1.)
        bought, locked = v["dry_route"][0]["actions"]
        self.assertEqual(locked["refill"], 1)
        self.assertEqual(set(locked["keep"] + bought["buy"]), {"初雪","灵知"})
        self.assertEqual(v["dry_route"][1]["closing"], 2)
        # Three fresh rows. If none of the first five slots is from the
        # covenant, the replacement in the final slot can still give 初雪.
        reserve = (1699/1735)**5 - (1516/1735)**5 * 36/219
        self.assertAlmostEqual(v["without_freeze"]["probability"], 1-reserve*(1699/1735)**10)

    def test_room_for_a_third_purchase_can_reverse_first_move(self):
        a = dict(ban_code="GCSF", level=6, round_no=10, deadline=11, budget=6,
                 steps=[dict(round_no=11, income=6)], caps=3, offers=["魔王"],
                 routes=[["魔王","妮芙"], ["真理","折桠"]])
        v = hunt(**a)
        self.assertEqual(v["best_first"], "手刷")
        self.assertEqual(v["if_third_allowed"]["best_first"], "买魔王")
        self.assertEqual(v["if_third_allowed"]["first"], hunt(**a, purchase_limit=3)["first"])
        self.assertIn("可买三张", str(build_components(NAME, v)))

    def test_retain_team_count_dual_thresholds_and_total_holding(self):
        v = hunt(ban_code="MATK", level=6, round_no=8, deadline=10, budget=8, caps=2,
                 steps=[dict(round_no=i,income=7) for i in (9,10)],
                 owned="角峰 锏 耶拉 灵知 野鬃".split(), slots=2, targets={"谢拉格":6,"卡西米尔":3})
        self.assertEqual(len(v["routes"]), 6)
        self.assertTrue(all("魔王" in g for g in v["routes"]))
        self.assertEqual(sum(v["taken"].values()), 5)
        self.assertEqual(v["gain_effects"], {})
        self.assertAlmostEqual(v["probability"], .1574124458425439)

    def test_upgrade_cost_and_timing(self):
        v = hunt(**pair(level=3, upgrade_price=3, target=4, by_opening=True, budget=8,
                        steps=[dict(round_no=7,income=5)]))
        self.assertEqual(v["best_first"], "升本")
        self.assertEqual(v["rows"][3]["copies"]["灵知"], 0)
        self.assertEqual(v["rows"][4]["copies"]["灵知"], 32)
        self.assertAlmostEqual(v["ordinary_only"], .106195758068407)
        v = hunt(**pair(level=3, target=4, by_opening=True, budget=2, upgrade_price=3))
        self.assertFalse(v["feasible"])

    def test_need_future_cash_before_late_grant_and_interest(self):
        x = pair(budget=8, economy="利滚利", offers=["初雪","灵知"], caps=0,
                 steps=[dict(round_no=7,income=0,due=6,late=3)])
        v = hunt(**x)
        self.assertEqual(v["probability"], 1)
        self.assertEqual(v["dry_route"][0]["closing"], 8)
        self.assertEqual(v["dry_route"][1]["opening"], 9)
        self.assertEqual(v["dry_route"][1]["closing"], 0)
        self.assertEqual(next(m["probability"] for m in v["first"] if m["action"] == "买初雪"), 1)
        self.assertEqual(hunt(**dict(x,economy="只结转"))["probability"], 0.)

    def test_acquisition_grants_a_roll_but_never_coins(self):
        k = dict(ban_code="AAAA", level=2, round_no=5, deadline=5, budget=6, caps=1,
                 routes=[["奥斯塔","蓝毒"]], offers=["奥斯塔"])
        v = hunt(**k)
        self.assertGreater(v["probability"], 0)
        self.assertEqual(v["ordinary_only"], 0)
        self.assertEqual(hunt(**dict(k, budget=5))["probability"], 0)
        self.assertEqual(v["dry_route"][0]["actions"][1]["paid"], 0)
        shown = hunt(**dict(k, offers=["奥斯塔","蓝毒"]))
        self.assertEqual(shown["dry_route"][0]["free_left"], 1)
        self.assertEqual(shown["dry_route"][0]["closing"], 0)

    def test_upgrade_does_not_draw_but_adds_a_refill_on_lock(self):
        v = hunt(ban_code="MATK", level=3, round_no=5, deadline=6, target=4, by_opening=True,
                 budget=1, upgrade_price=1, routes=[["角峰","蓝毒"]], purchase_prices={"角峰":1},
                 offers=["角峰"], caps=0, steps=[dict(round_no=6, income=4)])
        self.assertAlmostEqual(v["probability"], 28/1736)
        self.assertEqual(v["dry_route"][0]["actions"][-1]["refill"], 1)

    def test_invalid_inputs_and_unavailable(self):
        for kw in (dict(shown=True), dict(offers=["初雪"],empty_slots=5), dict(routes=[["初雪","初雪"]]),
                   dict(level=None), dict(purchase_limit=0), dict(on_gain=1), dict(offers=["灵知"],level=3),
                   dict(operator="初雪"), dict(buy_price=3), dict(row_chance=.4), dict(steps=[dict(round_no=7,rolls=1)])):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                hunt(**pair(**kw))
        self.assertEqual(hunt(**pair(taken={"初雪":36}))["probability"], 0)
        self.assertEqual(hunt(**pair(offers=["初雪"], taken={"初雪":36}, budget=6, steps=[],
                                     purchase_prices={"初雪":1}, deadline=6, caps=1, initial_free=0)
                              )["dry_route"][0]["actions"][0]["buy"], ["初雪"])
