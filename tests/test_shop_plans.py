"""A fixed shop roster can span past observations and a future upgrade."""
import unittest

from stronghold.shop_probability import calculate_shop_odds
from tests.test_assistant import SampleStore


class ShopPlanTests(unittest.TestCase):
    def calc(self, **options):
        args = dict(operator="空弦", level=3, banned_covenants=[], missed_rows=11,
                    rows_by_level={"4": 12, "3": 8})
        return calculate_shop_odds(SampleStore(), **(args | options))

    def test_miss_is_conditioned_once_and_plan_does_not_change_the_posterior(self):
        planned = self.calc()
        self.assertEqual(planned["inputs"]["rows"], 20)
        self.assertEqual(list(planned["inputs"]["rows_by_level"]), ["3", "4"])
        # Independently counted all legal rosters and multiplied the 3- and
        # 4-level slot miss rates within each roster before averaging.
        self.assertAlmostEqual(planned["rows_only"], .4868050066158959, places=13)
        first = self.calc(rows=8, rows_by_level=None)
        latter = self.calc(level=4, observed_level=3, rows=12, rows_by_level=None)
        self.assertGreater(1 - first["rows_miss"] * latter["rows_miss"], .5)
        self.assertEqual(planned["next_row"], first["next_row"])
        self.assertEqual(planned["retained_given_observations"], first["retained_given_observations"])
        conditional = self.calc(target_retained=True)
        self.assertAlmostEqual(conditional["rows_only"], planned["rows_only_if_retained"])
        self.assertAlmostEqual(conditional["rows_miss"], planned["rows_miss_if_retained"])
        self.assertEqual(planned["combined"], planned["rows_only"])
        self.assertNotIn("row_distribution", planned)

    def test_across_three_levels_with_prior_observations_and_reward(self):
        for options in (dict(taken_copies=1, other_same_tier_taken=10),
                        dict(offers=1, promotion_level=2, missed_offers=1)):
            start = dict(missed_rows=0, missed_by_level={"2": 3, "3": 9})
            route = self.calc(**start, rows_by_level={"3": 4, "4": 2, "6": 13}, **options)
            first = self.calc(**start, rows=4, rows_by_level=None, **options)
            second = self.calc(level=4, missed_rows=0, missed_by_level={"2": 3, "3": 13},
                               rows=2, rows_by_level=None, **options)
            third = self.calc(level=6, missed_rows=0, missed_by_level={"2": 3, "3": 13, "4": 2},
                              rows=13, rows_by_level=None, **options)
            earlier = first["rows_miss"] * second["rows_miss"]
            self.assertAlmostEqual(route["rows_miss"], earlier * third["rows_miss"], places=13)
            self.assertAlmostEqual(route["combined"], 1-earlier*(1-third["combined"]), places=13)

    def test_one_level_equivalence_and_reject_invalid_plans(self):
        self.assertEqual(self.calc(rows_by_level={"3": 8}), self.calc(rows=8, rows_by_level=None))
        self.assertEqual(self.calc(rows=20), self.calc())
        for plan in ({}, [], {"3": True}, {"3": 1.5}, {"3": 80, "4": 71}, {"3": 0},
                     {"2": 3, "3": 8}, {3: 2}, {"3": 2, "7": 3}):
            with self.assertRaisesRegex(ValueError, "rows_by_level"):
                self.calc(rows_by_level=plan)
        for rows in (0, 12, 20.0, True, None):
            with self.assertRaisesRegex(ValueError, "rows_by_level"):
                self.calc(rows=rows)

    def test_later_upgrade_is_not_an_alternative_or_a_past_observation(self):
        from stronghold.analysis_partial import partial_analysis_text
        from stronghold.shop_probability import (SHOP_NAME, conditional_shop_table, shop_decision_conflict,
                                                  shop_followup_context, shop_request_gap)
        prior = "三本前十一排没见空弦"
        future = "再看八排，升四本后再看十二排，至少见到一次的概率过半吗？"
        q = prior + "。" + future
        context = shop_followup_context(q, (), {"空弦"})
        self.assertEqual(context, shop_followup_context(future, (prior,), {"空弦"}))
        self.assertEqual(context["row_scenarios"], {(20, 11)})
        self.assertEqual(context["rows_by_level"], {"3": 8, "4": 12})
        right = SHOP_NAME, self.calc()
        wrong = SHOP_NAME, self.calc(level=4, observed_level=3, rows_by_level=None, rows=8)
        self.assertIn("rows_by_level", shop_request_gap(q, [wrong], {"空弦"}))
        results = [wrong, right]
        answer = "三本前11排未中，接着看8排、升四本再看12排，概率为48.68%。"
        self.assertFalse(shop_request_gap(q, results, {"空弦"}, answer=answer))
        self.assertIn("48.68%", shop_request_gap(q, results, {"空弦"}, answer=answer.replace("48.68","31.25")))
        for text in (conditional_shop_table(context, results).summary,
                     partial_analysis_text("超时", results, shop_context=context),
                     shop_decision_conflict(q, context, results, "可以过半。")):
            self.assertIn("3 本 8 排、4 本 12 排", text)
            self.assertIn("48.68%", text)
            self.assertNotIn("31.25%", text)

    def test_comparisons_require_the_right_count_for_each_level(self):
        from stronghold.shop_probability import SHOP_NAME, shop_followup_context, shop_request_gap
        q = "三本前十一排没见空弦。继续在三本刷8排还是升到四本看12排？"
        context = shop_followup_context(q, (), {"空弦"})
        self.assertEqual(context["row_options"], {"3": 8, "4": 12})
        self.assertIsNone(context["rows_by_level"])
        def calc(level, n):
            return SHOP_NAME, self.calc(level=level, observed_level=3, rows=n, rows_by_level=None)
        self.assertIn("分别比较", shop_request_gap(q, [calc(4, 8), calc(3, 12)], {"空弦"}))
        self.assertFalse(shop_request_gap(q, [calc(3, 8), calc(4, 12)], {"空弦"}))
        multi = shop_followup_context("三本刷8排，升四本看12排，再升六本刷9排。", (), ())
        self.assertEqual(multi["rows_by_level"], {"3": 8, "4": 12, "6": 9})

    def test_correct_one_part_then_record_the_actual_rolls(self):
        from stronghold.shop_probability import shop_followup_context
        prior = "五本前七排没见佩佩，接着看10排，然后升六本再看14排"
        for edit, expected in (("六本改成十五排", {"5": 10, "6": 15}),
                               ("五本再多看两排", {"5": 12, "6": 14}),
                               ("五本少刷三排", {"5": 7, "6": 14})):
            state = shop_followup_context(edit, (prior,), {"佩佩"})
            self.assertEqual(state["rows_by_level"], expected)
            self.assertEqual(state["observed_level"], 5)
            self.assertEqual(state["row_scenarios"], {(sum(expected.values()), 7)})
            done = shop_followup_context("两段都没刷到，接着看3排", (prior, edit), {"佩佩"})
            self.assertEqual(done["missed_by_level"], {"5": expected["5"] + 7, "6": expected["6"]})
            self.assertEqual(done["levels"], {6})
            self.assertIsNone(done["rows_by_level"])
            self.assertEqual(done["row_scenarios"], {(3, sum(expected.values()) + 7)})
        for text in ("改成全在五本刷20排", "新一局三本看4排"):
            self.assertIsNone(shop_followup_context(text, (prior,), {"佩佩"})["rows_by_level"])
        fresh = "五本先看九排然后升到六本再刷十一排佩佩"
        done = shop_followup_context("这几排都没出，再刷3排", (fresh,), {"佩佩"})
        self.assertEqual(done["missed_by_level"], {"5": 9, "6": 11})
        self.assertEqual(done["row_scenarios"], {(3, 20)})

    def test_upgrade_on_a_future_miss_keeps_the_first_chance_to_hit(self):
        from stronghold.shop_probability import SHOP_NAME, shop_followup_context, shop_request_gap
        goal = "三本前11排没见空弦。再看8排，如果没出就升到四本看12排，至少中一次的概率？"
        state = shop_followup_context(goal, (), {"空弦"})
        self.assertEqual(state["row_scenarios"], {(20, 11)})
        self.assertEqual(state["rows_by_level"], {"3": 8, "4": 12})
        wrong = self.calc(level=4, missed_rows=19, observed_level=3, rows=12, rows_by_level=None)
        self.assertIn("rows_by_level", shop_request_gap(goal, [(SHOP_NAME, wrong)], {"空弦"}))
        self.assertFalse(shop_request_gap(goal, [(SHOP_NAME, self.calc())], {"空弦"}))
        for q in ("五本先看9排，没见佩佩就升六本刷11排", "五本先刷九排，若没出就升六本看十一排"):
            context = shop_followup_context(q, (), {"佩佩"})
            self.assertEqual(context["rows_by_level"], {"5": 9, "6": 11})
            self.assertFalse(context["missed_rows"])
        for q in ("如果五本前9排没出佩佩，升六本看11排的概率呢？", "五本看了九排没见佩佩，升六本再看11排"):
            context = shop_followup_context(q, (), {"佩佩"})
            self.assertIsNone(context["rows_by_level"])
            self.assertEqual(context["row_scenarios"], {(11, 9)})
