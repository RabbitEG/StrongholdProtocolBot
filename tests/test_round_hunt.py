"""Independent draw counts, state transitions and final visible ledger."""
import json
from fractions import Fraction
from unittest import TestCase

from stronghold.assistant import run_local_tool
from stronghold.ban_questions import shop_acquisition_request
from stronghold.operator_aliases import OperatorAliases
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
        self.assertIn("可锁时62.29%，不能锁时38.59%", str(table))
        k = hypothetical()
        k["steps"][1]["reserve"] = 0
        later = hunt(**k)
        self.assertAlmostEqual(later["probability"], 1-.85**7)
        self.assertAlmostEqual(later["without_freeze"]["probability"], 1-.85**4)

    def test_both_locking_variants_remain_named(self):
        from stronghold.round_context import anchors, lock_note
        args = hypothetical()
        first = "第6轮手上6块，手刷一块，每排一成出货，买到率多少？"
        ctx = anchors("还可以刷几次？", [first])
        self.assertNotIn("有手刷限制线索",ctx)
        rows = [(NAME,hunt(**args)),(NAME,hunt(**args,allow_freeze=False))]
        text = lock_note(ctx,rows)
        self.assertIn("可锁店买到率62.29%",text)
        self.assertIn("本轮手刷5次",text)
        self.assertIn("禁止锁店才是38.59%",text)
        self.assertFalse(lock_note(anchors("禁止锁店。",[first]),rows))

    def test_hypothesis_with_placeholder_operator_gives_repair_hint(self):
        for bad in (dict(operator="目标"), dict(routes=[["目标"]]),dict(offers=[])):
            with self.assertRaisesRegex(ValueError,"保留row_chance和buy_price"):
                hunt(**hypothetical(),**bad)

    def test_no_assumed_tier_for_fixed_chance(self):
        v = hunt(**hypothetical(level=4))
        self.assertNotIn("4本", str(build_components(NAME,v)))

    def test_keep_frozen_until_third_round(self):
        v = hunt(round_no=8, deadline=10, budget=3, buy_price=4, row_chance=.2, caps=[1,0,0],
                 steps=[dict(round_no=9, income=2), dict(round_no=10, income=4)])
        self.assertAlmostEqual(v["probability"], 1-.8**3)
        self.assertAlmostEqual(v["without_freeze"]["probability"], .2)
        from stronghold.round_context import wallet_note, wallet_conflict
        note = wallet_note([(NAME,v)])
        self.assertIn("第9轮开店时只有2块",note)
        self.assertIn("第10轮才买",note)
        self.assertIn("第8轮锁店，第9轮锁店，第10轮买",note)
        self.assertTrue(wallet_conflict([(NAME,v)], "第9轮拿两块后正好4块，可以买。"))
        self.assertFalse(wallet_conflict([(NAME,v)], "第9轮只有2块不够买，第10轮可以买。"))
        self.assertIn("锁到第10轮买",str(build_components(NAME,v)))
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
        shown = str(build_components(NAME, v))
        self.assertIn("先手刷41.79%", shown)
        self.assertIn("先升本40.78%", shown)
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


class BuyBeforeBills(TestCase):
    def case(self, **changes):
        args = dict(round_no=9, deadline=11, buy_by=10, budget=7, economy="只结转", row_chance=.25, buy_price=3,
                    steps=[dict(round_no=10, income=1), dict(round_no=11, income=0, due=4, late=5)])
        result = run_local_tool(NAME, {**args, **changes})
        json.dumps(result, allow_nan=False)
        return result

    def test_planning_questions_bypass_single_shop_shortcut(self):
        names = OperatorAliases(["初雪", "空弦"])
        for question in ("三本商店买到率多少，概率怎么算？",
                         "三本每排独立有20%出，按时买到率多少，买价3块？",
                         "三本买到初雪的概率？第9轮手里7块，10轮结束前要买，11轮要付款。",
                         "三本刷到空弦的概率，下轮自然开店要四本，能锁店吗？",
                         "三本买到初雪的概率，第九回合到第十一回合",
                         "三本买到初雪的概率，能留两块吗？"):
            with self.subTest(question=question):
                self.assertIsNone(shop_acquisition_request(question, names))
        for name in ("初雪", "空弦"):
            q = f"三本刷新12次看到{name}的概率？"
            self.assertEqual(shop_acquisition_request(q, names).operator, name)

    def test_deadline_is_paid_and_future_bill_is_still_due(self):
        v = self.case()
        self.assertEqual([row["buy_by"] for row in v["windows"]], [9, 10, 11])
        for row, attempts in zip(v["windows"], (1, 2, 8), strict=True):
            self.assertAlmostEqual(row["probability"], 1 - .75 ** attempts)
        self.assertEqual(v["probability"], .4375)
        self.assertEqual([s["round_no"] for s in v["miss_route"]], [9, 10])
        self.assertEqual(v["after_miss"][0]["opening"], 7)
        ex = v["purchase_example"]
        self.assertEqual(ex["moves"][-1]["keep"], 4)
        self.assertEqual(ex["later"][0]["opening"], 4)
        self.assertEqual(ex["later"][0]["closing"], 5)
        self.assertEqual(v["first"][0]["first_rolls"], 1)
        data = str(build_components(NAME, v))
        for text in ("43.75%", "89.99%", "至少留4块", "先付4", "领5", "第10轮后停止追牌"):
            self.assertIn(text, data)

    def test_shown_can_lock_but_too_late_to_pay(self):
        v = self.case(shown=True, budget=1, economy="普通",
                      steps=[dict(round_no=10, income=2), dict(round_no=11, income=5)])
        self.assertEqual([row["probability"] for row in v["windows"]], [0, 0, 1])
        self.assertEqual(v["windows"][-1]["first"], "锁店")
        self.assertNotIn("purchase_example", v)
        self.assertNotIn("-0.00%", str(build_components(NAME, v)))

    def test_shown_is_payable_at_deadline_using_lock(self):
        v = self.case(shown=True, budget=0, steps=[dict(round_no=10, income=3), dict(round_no=11, income=1)])
        self.assertEqual([s["action"] for s in v["shown_plan"]], ["锁店", "买"])
        self.assertAlmostEqual(v["without_freeze"]["probability"], .25)
        self.assertEqual(v["probability"], 1)
        self.assertEqual(len(build_components(NAME, v)), 2)

    def test_interest_at_exact_five_saves_one_roll(self):
        k = dict(budget=9, deadline=10, buy_by=9, steps=[dict(round_no=10, income=0, due=6)])
        v = self.case(**k, economy="利滚利")
        self.assertAlmostEqual(v["probability"], .25)
        self.assertEqual(v["purchase_example"]["moves"][0]["keep"], 5)
        self.assertEqual(v["purchase_example"]["later"][0]["opening"], 6)
        self.assertEqual(self.case(**k)["probability"], 0)

    def test_upgrade_after_purchase_or_before_opening(self):
        k = dict(budget=8, level=3, upgrade_price=4, target=4,
                 steps=[dict(round_no=10, income=0), dict(round_no=11, income=0)])
        v = self.case(**k)
        self.assertAlmostEqual(v["probability"], 1 - .75 ** 4)
        self.assertEqual(v["purchase_example"]["later"][0]["upgrade"], 2)
        self.assertEqual(v["purchase_example"]["moves"][0]["keep"], 2)
        early = self.case(**k, by_opening=True)
        self.assertAlmostEqual(early["probability"], 1 - .75 ** 3)
        self.assertEqual(early["purchase_example"]["moves"][0]["upgrade"], 3)

    def test_hard_conflict_is_not_a_zero_chance(self):
        v = self.case(budget=2, steps=[dict(round_no=10, income=1), dict(round_no=11, income=0, due=5)])
        self.assertFalse(v["feasible"])
        self.assertNotIn("probability", v)
        self.assertEqual((v["minimum_budget"], v["shortfall"]), (4, 2))
        self.assertIn("不买人也差2块", str(build_components(NAME, v)))
        ordinary = self.case(economy="普通")
        self.assertFalse(ordinary["feasible"])
        self.assertNotIn("shortfall", ordinary)
        self.assertIn("只增加本轮现金也不够", str(build_components(NAME, ordinary)))

    def test_certain_natural_is_the_last_possible_opportunity(self):
        v = self.case(buy_by=11, caps=0, row_chance=1)
        self.assertEqual(v["purchase_example"]["round_no"], 10)

    def test_pool_early_deadline_keeps_upgrade_cost_and_free_roll(self):
        k = dict(level=3, target=4, by_opening=True, upgrade_price=3, round_no=6, deadline=7, buy_by=6,
                 steps=[dict(round_no=7, income=5)], caps=2, budget=7, operator="初雪",
                 initial_free=1, ban_code="MATK")
        v = hunt(**k)
        self.assertAlmostEqual(v["probability"], float(1-Fraction(1252,1288)**8))
        self.assertEqual(v["purchase_example"]["moves"][0]["upgrade"], 3)
        self.assertEqual(v["miss_route"][0]["actions"][0]["paid"], 1)
        self.assertEqual(hunt(**k, taken={"初雪":36})["probability"], 0)

    def test_default_single_horizon_matches_explicit_last_round(self):
        for lock in (False, True):
            for budget in range(1, 12):
                k = hypothetical(allow_freeze=lock, budget=budget)
                original = hunt(**k)
                now = hunt(**k, buy_by=7)
                for key in ("feasible", "probability", "first", "best_first"):
                    self.assertEqual(original.get(key), now.get(key))
                self.assertNotIn("windows", original)

    def test_outside_planning_horizon_or_multiple_targets(self):
        for stop in (8, 12, 9.0, True, "10"):
            with self.assertRaises(ValueError):
                hunt(**hypothetical(round_no=9, deadline=11, steps=[], buy_by=stop))
        with self.assertRaisesRegex(ValueError, "仅支持追一张"):
            hunt(round_no=10, deadline=11, buy_by=10, budget=4, routes=[["初雪", "魔王"]])

    def test_locked_card_report_keeps_bills_before_late_cash(self):
        v = self.case(shown=True, budget=1,
                      steps=[dict(round_no=10, income=1, due=2, late=5), dict(round_no=11, income=0, due=2)])
        first, paid = v["purchase_example"]["moves"]
        self.assertEqual((first["before_action"], paid["before_action"], paid["closing"]), (1, 5, 2))
        self.assertIn("先付2、领5、余5块、买下花3块", str(build_components(NAME, v)))
