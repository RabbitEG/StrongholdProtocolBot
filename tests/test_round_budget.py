"""Cash, timing and nonanticipating grants in regulation I."""
from unittest import TestCase

from stronghold.assistant import run_local_tool
from stronghold.level_route import plan_level_route
from stronghold.report_components import build_components
from stronghold.round_budget import NAME, plan_round_budget as plan


class RoundBudget(TestCase):
    def test_paid_before_receiving(self):
        base = dict(round_no=6, deadline=7, budget=8, economy="只结转")
        early = plan(**base, steps=[dict(round_no=7, income=4, due=9)])
        self.assertEqual((early["spend_now"], early["spend_plan"][-1]["opening"]), (3, 9))
        self.assertIn("另花3块", str(build_components(NAME, early)))
        late = plan(**base, steps=[dict(round_no=7, income=0, due=9, late=4)])
        self.assertFalse(late["feasible"])
        self.assertEqual((late["failure"]["round_no"], late["shortfall"]), (7, 1))
        # Only the unspent part of a late receipt can go to later charges.
        x = plan(round_no=5, deadline=5, budget=2, steps=[dict(round_no=5, due=2, late=5, spend=2)])
        self.assertEqual((x["minimum"], x["spend_now"]), (2, 3))

    def test_free_queue_cannot_pay_for_pick(self):
        base = dict(round_no=6, deadline=7, budget=6, initial_free=2)
        for new, rolls in [(0, 1), (1, 8)]:
            r = plan(**base, steps=[dict(round_no=7, rolls=2, spend=9, free=new)])
            self.assertEqual((r["spend_now"], r["extra_rolls"]), (6, rolls))
            self.assertEqual(r["roll_plan"][1]["closing"], 0)
        bad = plan(**base, steps=[dict(round_no=6, rolls=3), dict(round_no=7, rolls=2, spend=9)])
        self.assertIsNone(bad["minimum"])
        self.assertEqual(bad["failure"]["gap"], 1)
        self.assertEqual(bad["prefix"][0]["closing"], 5)

    def test_quoted_level_and_deadline(self):
        args = dict(round_no=6, deadline=9, budget=10, level=4, upgrade_price=7, target=6,
                    by_opening=True, initial_free=2, steps=[dict(round_no=7, rolls=2, spend=8), dict(round_no=9, spend=4)])
        answer = run_local_tool(NAME, args)
        self.assertEqual((answer["spend_now"], answer["extra_rolls"]), (3, 5))
        self.assertFalse(answer["first"][0]["feasible"])
        self.assertEqual([s["upgrade"] for s in answer["roll_plan"]], [7, 0, 11, 0])
        self.assertEqual([s["closing"] for s in answer["roll_plan"]], [0, 0, 0, 7])
        self.assertIn("刷5次付3块", str(build_components(NAME, answer)))

    def test_plain_route_matches_independent_legacy(self):
        for economy in ("普通", "利滚利"):
            for price in (0, 4, 7, 11):
                for budget in (0, 4, 5, 9, 14, 28):
                    args = dict(economy=economy, round_no=6, level=4, budget=budget,
                                target=6, upgrade_price=price, deadline=9, by_opening=True)
                    fixed = [dict(round_no=7, spend=4), dict(round_no=8, extra=1)]
                    old = plan_level_route(**args, commitments=fixed)
                    new = plan(**args, steps=fixed)
                    for key in ("minimum", "feasible", "spend_now", "shortfall"):
                        self.assertEqual(new.get(key), old.get(key))

    def test_carry_threshold(self):
        for cost, keep in ((15, 4), (16, 5), (17, 5), (18, 6), (22, 10)):
            x = plan(round_no=12, deadline=13, budget=11, economy="利滚利", steps=[dict(round_no=13, spend=cost)])
            self.assertEqual(x["spend_now"], 11 - keep)
            self.assertEqual(x["spend_plan"][0]["interest"], int(keep >= 5))

    def test_show_reserved_cash_separately_from_a_payment(self):
        k = dict(round_no=9, deadline=10, budget=9, economy="利滚利")
        before = plan(**k, steps=[dict(round_no=10, reserve=16)])
        after = plan(**k, steps=[dict(round_no=10, spend=16)])
        self.assertIn("至少留16块", str(build_components(NAME, before)))
        self.assertNotIn("至少留16块", str(build_components(NAME, after)))
        self.assertEqual(before["spend_plan"][-1]["closing"] - after["spend_plan"][-1]["closing"], 16)

    def test_choices_do_not_create_money(self):
        offer = dict(round_no=6, kind="任选", options=[dict(label="给钱", cash=2), dict(label="给次数", free=3)])
        x = plan(round_no=6, deadline=7, budget=4, steps=[dict(round_no=7, rolls=2, spend=9)], reward=offer)
        a, b = x["alternatives"]
        self.assertEqual(a["failure"]["gap"], 1)
        self.assertEqual(b["extra_rolls"], 2)
        self.assertNotIn("guarantee", x)
        self.assertEqual(len(build_components(NAME, x)[0]["rows"]), 2)
        fixed = plan(round_no=6, deadline=7, budget=4, reward=offer,
                     steps=[dict(round_no=6,rolls=2),dict(round_no=7, rolls=2, spend=9)])
        self.assertEqual(fixed["alternatives"][1]["extra_rolls"], 0)
        self.assertIn("已按手刷2次", str(build_components(NAME, fixed)))

    def test_unknown_odds_and_shared_prefix(self):
        args = dict(round_no=5, deadline=7, budget=8, economy="只结转",
                    steps=[dict(round_no=6, income=0, due=6), dict(round_no=7, spend=2)])
        offer = dict(round_no=6, kind="随机", options=[dict(label="未中"), dict(label="得款", cash=4)])
        x = plan(**args, reward=offer)
        self.assertNotIn("feasible_probability", x)
        self.assertEqual(x["guarantee"]["spend_now"], 2)
        a,b = x["guarantee"]["at_roll_limit"]
        self.assertEqual(a["rows"][0], b["rows"][0])
        self.assertEqual([alt["spend_now"] for alt in x["alternatives"]], [2, 6])
        args["steps"].append(dict(round_no=5, spend=5))
        for g, p in zip(offer["options"], (.7, .3)):
            g["probability"] = p
        y = plan(**args, reward=offer)
        self.assertEqual(y["feasible_probability"], .3)
        self.assertEqual(y["covered"], ["得款"])
        self.assertFalse(y["guarantee"]["feasible"])
        self.assertEqual(y["common_prefix"][0]["closing"], 3)

    def test_conditional_early_and_late_rewards(self):
        offer = dict(round_no=7, kind="随机", options=[dict(label="早", cash=3), dict(label="晚", late=4)])
        x = plan(round_no=6, deadline=7, budget=4, economy="只结转", reward=offer,
                 steps=[dict(round_no=7, income=2, due=7)])
        self.assertEqual(x["guarantee"]["shortfall"], 1)
        self.assertEqual(x["alternatives"][0]["spend_now"], 2)

    def test_no_imaginary_first_row(self):
        x = plan(level=4, round_no=15, deadline=15, budget=30, upgrade_price=1, target=6, by_opening=True)
        self.assertFalse(x["feasible"])
        self.assertIn("开店", x["failure"]["reason"])
        y = plan(level=4, round_no=15, deadline=15, budget=30, upgrade_price=1, target=6)
        self.assertEqual(y["spend_now"], 16)

    def test_validation(self):
        for changed in [dict(deadline=16), dict(level=4, target=5), dict(economy="假设"),
                        dict(steps=[dict(round_no=5, income=0)]), dict(steps=[dict(round_no=5, extra=4)]),
                        dict(initial_free=True), dict(by_opening=True), dict(level=3, upgrade_price=12),
                        dict(steps=[dict(round_no=6)]*2), dict(steps=[dict(round_no=6, rolls=False)]),
                        dict(reward=dict(kind="随机", round_no=6, options=[dict(label="a", probability=.5), dict(label="b")])),
                        dict(reward=dict(kind="随机", round_no=6, options=[dict(label="a"), dict(label="a")]))]:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                plan(**{**dict(budget=8, round_no=5, deadline=6), **changed})
