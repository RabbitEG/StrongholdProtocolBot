"""Independent draw counts, state transitions and final visible ledger."""
import json
from fractions import Fraction
from unittest import TestCase

from stronghold.assistant import run_local_tool
from stronghold.round_hunt import NAME, plan_round_hunt as hunt
from stronghold.report_components import build_components


def hypothetical(**changes):
    return {**dict(round_no=6, deadline=7, budget=6, row_chance=.15, buy_price=3,
                   steps=[dict(round_no=6, reserve=1), dict(round_no=7, income=4, reserve=1)]), **changes}


class Hunt(TestCase):
    def test_hold_on_late_hit(self):
        v = run_local_tool(NAME, hypothetical())
        json.dumps(v, allow_nan=False)
        self.assertAlmostEqual(v["probability"], 1-.85**6)
        self.assertAlmostEqual(v["without_freeze"]["probability"], 1-.85**3)
        move, = v["miss_route"][0]["actions"]
        self.assertEqual((move["rolls"], move["buy_now_first"]), (5, 2))
        self.assertEqual([s["action"] for s in move["on_last_hit"]], ["锁店", "买"])
        self.assertEqual([s["closing"] for s in v["miss_route"]], [1, 4])
        table, = build_components(NAME, v)
        self.assertIn("刷5次付5块", str(table))
        self.assertIn("自然排", str(table))
        k = hypothetical()
        k["steps"][1]["reserve"] = 0
        later = hunt(**k)
        self.assertAlmostEqual(later["probability"], 1-.85**7)
        self.assertAlmostEqual(later["without_freeze"]["probability"], 1-.85**4)

    def test_keep_frozen_until_third_round(self):
        v = hunt(round_no=8, deadline=10, budget=3, buy_price=4, row_chance=.2, caps=[1,0,0],
                 steps=[dict(round_no=9, income=2), dict(round_no=10, income=4)])
        self.assertAlmostEqual(v["probability"], 1-.8**3)
        self.assertAlmostEqual(v["without_freeze"]["probability"], .2)
        self.assertEqual([s["action"] for s in v["miss_route"][0]["actions"][0]["on_last_hit"]],
                         ["锁店", "锁店", "买"])

    def test_pool_probability_before_or_after_upgrade(self):
        k = dict(level=3, target=4, by_opening=True, upgrade_price=3, round_no=6, deadline=7,
                 steps=[dict(round_no=7, income=5)], caps=2, budget=9, operator="初雪", ban_code="MATK")
        v = hunt(**k)
        odds = {s["action"]:s["probability"] for s in v["first"]}
        self.assertEqual(v["best_first"], "手刷")
        self.assertAlmostEqual(odds["手刷"], float(1-Fraction(1252,1288)**8*Fraction(1700,1736)**15))
        self.assertAlmostEqual(odds["升本"], float(1-Fraction(1700,1736)**25))
        self.assertNotIn("过轮", odds)
        m = v["miss_route"][0]["actions"][0]
        self.assertEqual(m["on_last_hit"][0]["after"], 4)
        self.assertEqual(m["on_last_hit"][0]["closing"], 1)
        self.assertEqual(hunt(**k, taken={"初雪":36})["probability"], 0)

    def test_first_free_roll_below_required_level_counts_as_wasted(self):
        x = hunt(round_no=6, deadline=7, level=3, upgrade_price=4, budget=7, initial_free=1, target=4,
                 by_opening=True, operator="灵知", ban_code="MATK", steps=[dict(round_no=7, income=3)],
                 caps=[1,0], allow_freeze=False)
        rates = {s["action"]:s["probability"] for s in x["first"]}
        self.assertEqual(x["best_first"], "升本")
        self.assertAlmostEqual(rates["升本"], 1-(1704/1736)**10)
        self.assertAlmostEqual(rates["手刷"], 1-(1704/1736)**5)
        self.assertEqual(x["miss_route"][0]["actions"][1]["paid"], 0)

    def test_upgrade_does_not_replace_open_row(self):
        x = hunt(round_no=5, deadline=5, budget=12, level=3, target=4, upgrade_price=0,
                 operator="灵知", ban_code="MATK", caps=0)
        self.assertEqual(x["probability"], 0)
        x = hunt(round_no=5, deadline=5, budget=12, level=3, target=4, by_opening=True,
                 upgrade_price=0, operator="灵知", ban_code="MATK")
        self.assertFalse(x["feasible"])

    def test_shown_but_need_later_cash(self):
        v = hunt(**hypothetical(shown=True, budget=1, caps=0))
        self.assertEqual(v["probability"], 1)
        self.assertEqual(v["shown_plan"][0]["action"], "锁店")
        self.assertAlmostEqual(v["without_freeze"]["probability"], .15)

    def test_no_false_guarantees(self):
        k = dict(round_no=11, deadline=11, budget=200, buy_price=1, caps=180)
        self.assertLess(hunt(**k, row_chance=.8)["probability"], 1)
        self.assertEqual(hunt(**k, row_chance=1)["probability"], 1)
        self.assertEqual(hunt(**k, row_chance=0)["probability"], 0)
        self.assertEqual(hunt(**hypothetical(budget=0))["feasible"], False)

    def test_cash_timing_and_end_reserve(self):
        v = hunt(round_no=6, deadline=7, buy_price=3, budget=5, economy="只结转", row_chance=.1,
                 steps=[dict(round_no=7, income=0, due=4, late=3)])
        self.assertAlmostEqual(v["probability"], 1-.9**2)
        x = hunt(**hypothetical(initial_free=1, caps=[0,1]))
        self.assertAlmostEqual(x["probability"], 1-.85**2)

    def test_invalid_inputs(self):
        for change in (dict(row_chance=.7, operator="红蒂"),dict(row_chance=True),dict(allow_freeze=1),
                       dict(buy_price=-1),dict(caps=[]),dict(caps=[4]),dict(caps=False),
                       dict(max_level=4),dict(max_level=4, level=3),dict(steps=[dict(round_no=7, rolls=1)]),
                       dict(row_chance=None),dict(row_chance=1.1),dict(shown=0),dict(level=3, caps=[1,2,3])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                hunt(**hypothetical(**change))
