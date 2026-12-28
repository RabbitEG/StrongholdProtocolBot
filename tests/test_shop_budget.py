from collections import Counter
from itertools import product
from math import nextafter
import unittest

from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope, decode
from stronghold.lineup_search import plan_lineup
from stronghold.report_components import build_components
from stronghold.shop_budget import Window, plan_shop_budget
from stronghold.shop_probability import calculate_shop_odds
from stronghold.store import KnowledgeStore


TEAM = ["角峰", "锏", "耶拉", "灵知", "野鬃", "魔王"]
ALTERNATIVES = ["凛御银灰", "初雪", "哈洛德", "圣聆初雪", "极光", "雪猎"]


def solve(**kwargs):
    return plan_shop_budget(**dict(dict(alternatives=ALTERNATIVES, level=6, ban_code="MATK", budget=10), **kwargs))


class ShopBudget(unittest.TestCase):
    def test_actual_board_and_affordable_price_windows(self):
        taken = dict.fromkeys(TEAM, 1)
        with match_scope("MATK"):
            choices = plan_lineup(owned=TEAM, slots=1, targets={"谢拉格": 6, "卡西米尔": 3})["last_card_choices"]
            answer = run_local_tool("plan_shop_budget", dict(level=6, budget=10, alternatives=choices, taken=taken))
        self.assertCountEqual(choices, ALTERNATIVES)
        self.assertEqual((answer["eligible_copies"], answer["target_copies"]), (2142, 160))
        current = answer["current"]
        expected = 1-(1982/2142)**30 * (2014/2142)**5
        self.assertAlmostEqual(current["buy_probability"], expected)
        self.assertAlmostEqual(current["see_if_spend_all"], 1-(1982/2142)**50)
        self.assertEqual([(p["first"], p["last"], p["highest_price"]) for p in current["phases"]], [(1,6,4), (7,7,3)])
        self.assertEqual(answer["threshold"]["budget"], 8)
        self.assertLess(answer["threshold"]["previous_probability"], .8)
        self.assertGreater(answer["threshold"]["probability"], .8)
        rival = solve(taken=dict(taken, 初雪=2))
        self.assertEqual((rival["eligible_copies"], rival["target_copies"]), (2140, 158))
        self.assertAlmostEqual(rival["current"]["buy_probability"], 1-(1982/2140)**30 * (2014/2140)**5)
        table, = build_components("plan_shop_budget", answer)
        self.assertEqual([row[0] for row in table["rows"]], ["7","8","10"])
        self.assertIn("92.84%", str(table))
        self.assertIn("第 7 排起只买得起", table["note"])

    def test_three_prices_and_repeated_slots_by_exhaustive_draws(self):
        # Three targets plus one unrelated piece. Exhaust every ordered two-slot
        # row including duplicate names, stop at the first affordable purchase.
        window = Window(4, Counter({2: 1, 3: 1, 4: 1}), 2, 1, 1)
        for funds in range(1, 6):
            rows = max(0, 1+funds-2)
            outcomes = list(product([2, 3, 4, 100], repeat=2*rows))
            hits = sum(any(min(seq[2*i:2*i+2]) <= funds-i for i in range(rows)) for seq in outcomes)
            self.assertAlmostEqual(window.chance(funds), hits / len(outcomes))
        self.assertTrue(window.reaches(2, .4375))
        self.assertFalse(window.reaches(2, nextafter(.4375, 1)))
        self.assertEqual(window.threshold(.4375)["budget"], 2)
        self.assertEqual(window.threshold(nextafter(.4375, 1))["budget"], 3)

    def test_one_target_agrees_with_existing_shop_draw(self):
        actual = solve(alternatives=["初雪"], taken={"初雪": 2})
        legacy = calculate_shop_odds(KnowledgeStore(), operator="初雪", level=6, rows=7, taken_copies=2,
                                     banned_covenants=list(decode("MATK").names))
        self.assertAlmostEqual(actual["next_row_seen"], legacy["next_row"])
        self.assertAlmostEqual(actual["current"]["buy_probability"], legacy["rows_only"])

    def test_no_funds_or_free_rolls_and_equal_budget_rows(self):
        base = dict(alternatives=["初雪", "哈洛德"])
        r = solve(**base)
        self.assertEqual(r["threshold"]["budget"], 14)
        self.assertFalse(r["current"]["meets_goal"])
        self.assertEqual(solve(**base, budget=3)["current"]["buy_probability"], 0)
        free = solve(**base, budget=3, free_refreshes=11)
        self.assertAlmostEqual(free["current"]["buy_probability"], r["threshold"]["probability"])
        self.assertEqual((free["threshold"]["budget"], free["threshold"]["paid_refreshes"]), (3,0))
        self.assertEqual(len(build_components("plan_shop_budget", free)[0]["rows"]), 2)
        no_money = solve(**base, budget=0, free_refreshes=4)
        self.assertGreater(no_money["current"]["see_if_spend_all"], 0)
        self.assertEqual(no_money["current"]["buy_probability"], 0)
        self.assertNotIn("current", solve(budget=None))

    def test_unavailable_depleted_and_personal_stock(self):
        r = solve(level=4, alternatives=["酒神", "魔王", "初雪"], taken={"初雪": 37})
        self.assertIsNone(r["threshold"])
        self.assertEqual(r["current"]["buy_probability"], 0)
        self.assertEqual([r["alternatives"][name]["reason"] for name in ("酒神","魔王","初雪")],
                         ["本局出池","6阶，超过4本","库存已空"])
        base = solve(level=5)
        personal = solve(level=5, alternatives=["重岳"], picks=[dict(name="重岳")], taken={"重岳": 2})
        self.assertEqual(personal["target_copies"], 14)
        self.assertEqual(personal["eligible_copies"], base["eligible_copies"] + 14)
        self.assertEqual(solve(level=4, picks=[dict(name="重岳")])["eligible_copies"], solve(level=4)["eligible_copies"])

    def test_mixed_levels_and_exact_certainty(self):
        self.assertIsNone(solve(confidence=1, budget=10000)["threshold"])
        self.assertFalse(solve(confidence=1, budget=10000)["current"]["meets_goal"])
        only_targets = Window(3, Counter({2: 1, 4: 2}), 2, 1, 0)
        self.assertEqual(only_targets.threshold(1)["budget"], 5)
        self.assertTrue(only_targets.spend(5, 1)["meets_goal"])
        self.assertIsNone(Window(0, Counter(), 3, 1, 0).threshold(.9))
        self.assertEqual(Window(0, Counter(), 3, 1, 0).chance(10), 0)

    def test_invalid_inputs_and_conflicting_match(self):
        for case in (dict(budget=True), dict(level=0), dict(alternatives=[]), dict(alternatives=["初雪","初雪"]),
                     dict(taken={"初雪":-1}), dict(taken={"酒神":1}), dict(taken={"初雪":True}),
                     dict(confidence=0), dict(confidence=float("nan")), dict(free_refreshes=-1), dict(ban_code=None)):
            with self.subTest(case=case), self.assertRaises(ValueError):
                solve(**case)
        with match_scope("GCSF"), self.assertRaisesRegex(ValueError, "冲突"):
            solve()
