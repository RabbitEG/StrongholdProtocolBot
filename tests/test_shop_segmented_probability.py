"""Prior observed misses and additional rows must form one conditional experiment."""

import json
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import TopicRouter
from stronghold.shop_probability import (
    SHOP_NAME,
    calculate_shop_odds,
    shop_followup_context,
    shop_gap,
    shop_request_gap,
)
from tests.test_assistant import SampleStore, TracingProvider


class SegmentedShop(unittest.TestCase):
    def setUp(self):
        self.store = SampleStore()

    def calc(self, **kw):
        args = dict(operator="空弦", level=4, banned_covenants=[], rows=3, missed_rows=5)
        return calculate_shop_odds(self.store, **(args | kw))

    def test_multiple_past_levels_use_one_roster_and_one_posterior(self):
        from stronghold.pool_inputs import pool_inputs
        history = {"4": 5, "3": 11}
        r = self.calc(rows=30, missed_rows=0, missed_by_level=history)
        # Ratio of full-window miss sums over all 116424 legal ban combinations.
        self.assertAlmostEqual(r["rows_only"], .3959087690472394, places=13)
        self.assertEqual(r["inputs"]["missed_rows"], 16)
        self.assertIsNone(r["inputs"]["observed_level"])
        self.assertIn("3 本 11 排、4 本 5 排", r["observation_assumptions"])
        pool, = pool_inputs([(SHOP_NAME, r)])
        self.assertEqual(pool["inputs"]["missed_by_level"], history)
        self.assertAlmostEqual(sum(w * (1-(1-p)**30) for p,w in pool["row_distribution"]), r["rows_only"])
        self.assertFalse(pool_inputs([(SHOP_NAME, dict(r, inputs=dict(r["inputs"], missed_rows=5)))]))
        retained = self.calc(rows=30, target_retained=True, missed_rows=16, missed_by_level=history)
        self.assertAlmostEqual(retained["rows_only"], r["rows_only_if_retained"])
        self.assertAlmostEqual(retained["rows_only"] * r["retained_given_misses"], r["rows_only"])
        triple = self.calc(operator="薇薇安娜", level=6, rows=33, missed_rows=0,
                           missed_by_level={"4": 8, "5": 7, "6": 4})
        self.assertAlmostEqual(triple["rows_only"], .4979046246301526, places=13)

    def test_one_level_equivalence_and_history_validation(self):
        old = self.calc(observed_level=3, missed_rows=12)
        self.assertEqual(self.calc(missed_rows=0, missed_by_level={"3": 12}), old)
        below = self.calc(missed_rows=0, missed_by_level={"2": 9, "3": 12})
        self.assertAlmostEqual(below["rows_only"], old["rows_only"])
        for history in ({}, [], {"0": 2}, {"7": 1}, {"3": True}, {"5": 1.5}, {3: 1},
                        {"3": 0}, {"3": -3}, {"3": 80, "4": 80}):
            with self.assertRaises(ValueError, msg=str(history)):
                self.calc(missed_rows=0, missed_by_level=history)
        with self.assertRaises(ValueError):
            self.calc(missed_rows=8, missed_by_level={"3": 8, "4": 2})
        with self.assertRaises(ValueError):
            self.calc(observed_level=3, missed_rows=0, missed_by_level={"3": 8, "4": 2})

    def test_upgrade_uses_the_original_level_for_misses_not_for_future_rows(self):
        base = dict(missed_rows=15, rows=10)
        stay = self.calc(**base, level=3)
        upgrade = self.calc(**base, level=4, observed_level=3)
        different_history = self.calc(**base, level=4)
        # Independent enumeration over all 116424 legal bans. Counting the
        # fifteen earlier rows as four-shop observations reverses the choice.
        self.assertAlmostEqual(stay["rows_only"], .297320488)
        self.assertAlmostEqual(upgrade["rows_only"], .278718222)
        self.assertAlmostEqual(different_history["rows_only"], .312129323)
        self.assertLess(upgrade["rows_only"], stay["rows_only"])
        self.assertGreater(different_history["rows_only"], stay["rows_only"])
        for key in ("observation_probability", "retained_given_observations", "tier_size_weights_if_retained"):
            self.assertEqual(stay[key], upgrade[key])
        self.assertEqual(upgrade["inputs"]["observed_level"], 3)
        self.assertEqual(upgrade["inputs"]["level"], 4)
        self.assertIn("3本", upgrade["observation_assumptions"])
        self.assertEqual(stay, self.calc(**base, level=3, observed_level=3))

    def test_upgrade_and_followups_retain_only_the_actual_observation(self):
        prior = "三本先看15排没有空弦"
        for chain in ((prior + "，升四本再看10排",), (prior, "那升到四本再看10排呢"),
                      (prior, "那升四本呢", "接下来再看10排"),
                      (prior + "，再看4排", "升四本再刷10次"), (prior, "升四本再看4排", "改成10排")):
            state = shop_followup_context(chain[-1], chain[:-1], {"空弦"})
            self.assertEqual((state["observed_level"], state["levels"], state["row_scenarios"]),
                             (3, {4}, {(10, 15)}), chain)
        whole = shop_followup_context("换成五本", (prior,), {"空弦"})
        self.assertEqual((whole["observed_level"], whole["levels"]), (5, {5}))
        other = shop_followup_context("换成佩佩，升五本再看3排", (prior,), {"空弦", "佩佩"})
        self.assertIsNone(other["observed_level"])
        self.assertEqual(other["missed_rows"], 0)
        reset = shop_followup_context("重开一局，四本看3排空弦", (prior,), {"空弦"})
        self.assertIsNone(reset["observed_level"])

    def test_compare_upgrade_against_staying_with_one_shared_history(self):
        q = "三本看了15排没见到空弦，继续在三本或升到四本各看10排，哪个概率高？"
        def entry(future, past):
            return SHOP_NAME, self.calc(level=future, observed_level=past, missed_rows=15, rows=10)
        stay, upgrade, wrong = entry(3, 3), entry(4, 3), entry(4, 4)
        self.assertIn("observed_level=3", shop_request_gap(q, [stay, wrong], {"空弦"}))
        self.assertTrue(shop_request_gap(q, [upgrade], {"空弦"}))
        self.assertFalse(shop_request_gap(q, [stay, wrong, upgrade], {"空弦"},
                                         answer="三本前15排未中，后10排三本29.73%，四本27.87%。"))

    def test_seen_before_upgrade_is_also_conditional_on_the_original_level(self):
        for prefix, key in [("前5排见过", "seen_rows"), ("第5排首次见到", "first_hit_row")]:
            q = f"三本{prefix}空弦，升四本再看3排呢"
            args = {key: 5, "missed_rows": 0}
            wrong = self.calc(**args)
            right = self.calc(**args, observed_level=3)
            self.assertIn("observed_level=3", shop_request_gap(q, [(SHOP_NAME, wrong)], {"空弦"}))
            self.assertFalse(shop_request_gap(q, [(SHOP_NAME, right)], {"空弦"}))

    def test_seen_and_unseen_partition_future_odds_across_levels(self):
        for opts in ({}, {"taken_copies": 2, "other_same_tier_taken": 3},
                     {"offers": 1, "promotion_level": 2, "missed_offers": 1}):
            args = dict(level=5, observed_level=3, **opts)
            prior = self.calc(**args, missed_rows=0)
            miss = self.calc(**args, missed_rows=3)
            seen = self.calc(**args, missed_rows=0, seen_rows=3)
            first = [self.calc(**args, missed_rows=0, first_hit_row=n) for n in (1, 2, 3)]
            def joint(r):
                return r["observation_probability"] * r["combined"]
            self.assertAlmostEqual(joint(miss) + joint(seen), joint(prior))
            self.assertAlmostEqual(sum(map(joint, first)), joint(seen))
            self.assertAlmostEqual(seen["retained_given_observations"], 1)
            self.assertEqual(prior["combined"], self.calc(**opts, level=5, missed_rows=0)["combined"])

    def test_misses_below_unlock_convey_no_information_and_hits_are_impossible(self):
        args = dict(operator="佩佩", level=5, observed_level=4)
        missed = self.calc(**args)
        prior = self.calc(**args, missed_rows=0)
        self.assertEqual(missed["rows_only"], prior["rows_only"])
        self.assertEqual(missed["observation_probability"], 1)
        with self.assertRaisesRegex(ValueError, "观察不可能"):
            self.calc(**args, missed_rows=0, seen_rows=1)
        for level in (True, 0, 7, "3", 3.0):
            with self.assertRaises(ValueError):
                self.calc(observed_level=level)

    def test_two_segments_with_different_expressions(self):
        for prefix in (
            "先看5排没有空弦",
            "前五排空弦都没出",
            "连续看5排没看到空弦",
            "已看过5排未见到空弦",
            "先刷新5次没有看到空弦",
        ):
            for suffix in ("然后看3排", "再刷三次", "后3排"):
                q = f"四本{prefix}，{suffix}至少出一张空弦的概率？"
                with self.subTest(q=q):
                    state = shop_followup_context(q, (), {"空弦"})
                    self.assertEqual(state["row_scenarios"], {(3, 5)})
                    correct = self.calc()
                    wrong = self.calc(missed_rows=0)
                    good = f"此前5排未中后再看3排，估算概率为{correct['rows_only']:.2%}。"
                    self.assertFalse(shop_request_gap(q, [(SHOP_NAME, correct)], {"空弦"}, answer=good))
                    self.assertTrue(shop_request_gap(q, [(SHOP_NAME, wrong)], {"空弦"}, answer=good))
                    self.assertIn(
                        "rows_only",
                        shop_request_gap(
                            q, [(SHOP_NAME, correct)], {"空弦"}, answer="此前5排未中后再看3排，概率为99.99%。"
                        ),
                    )

    def test_zero_owned_does_not_mean_no_observed_misses(self):
        q = "四本我持有0张空弦，先看5排没有空弦，然后看3排至少出一张的概率？"
        state = shop_followup_context(q, (), {"空弦"})
        self.assertEqual(state["taken_copies"], 0)
        self.assertEqual(state["row_scenarios"], {(3, 5)})
        self.assertTrue(shop_request_gap(q, [(SHOP_NAME, self.calc(missed_rows=0))], {"空弦"}))

    def test_prior_misses_carry_across_followups(self):
        previous = ("四本空弦先看5排没有空弦", "其它不变换成五本")
        q = "再刷3次，至少出一张空弦的概率？"
        correct = self.calc(level=5)
        wrong = self.calc(level=5, missed_rows=0)
        answer = f"此前未中5排，再刷3排估算为{correct['rows_only']:.2%}。"
        self.assertFalse(
            shop_request_gap(q, [(SHOP_NAME, correct)], {"空弦"}, previous_questions=previous, answer=answer)
        )
        self.assertTrue(
            shop_request_gap(q, [(SHOP_NAME, wrong)], {"空弦"}, previous_questions=previous, answer=answer)
        )

    def test_unspecified_other_players_purchases_are_qualified(self):
        q = "四本先看5排没有空弦，然后看3排至少出一张空弦的概率？同行也会买牌。"
        result = self.calc()
        value = result["rows_only"]
        self.assertTrue(
            shop_request_gap(
                q, [(SHOP_NAME, result)], {"空弦"}, answer=f"此前5排未中，后3排概率为{value:.2%}。"
            )
        )
        self.assertFalse(
            shop_request_gap(
                q,
                [(SHOP_NAME, result)],
                {"空弦"},
                answer=f"按其他库存固定的条件估算，此前5排未中，后3排概率为{value:.2%}。",
            )
        )

    def test_other_operator_stock_cannot_be_mistaken_for_target_stock(self):
        for q in ("队友买走5张其他干员，四本刷10次出空弦概率", "其他干员有5张被买走，四本刷10次出空弦概率"):
            with self.subTest(q=q):
                state = shop_followup_context(q, (), {"空弦"})
                self.assertIsNone(state["taken_copies"])
                self.assertTrue(state["other_stock_unmodeled"])
                wrong = self.calc(rows=10, missed_rows=0, taken_copies=5)
                self.assertIn("不能把这些变化当作目标", shop_request_gap(q, [(SHOP_NAME, wrong)], {"空弦"}))

    def test_other_operator_stock_can_use_explicit_conditional_python(self):
        q = "队友买走5张其他干员，四本刷10次出空弦概率"
        shop = (SHOP_NAME, self.calc(rows=10, missed_rows=0))
        row = dict(
            conditions={"目标": "空弦", "本数": 4, "其他可刷新库存减少": 5, "排数": 10},
            metric="probability",
            value=0.32,
            unit="概率",
        )

        def python(**changes):
            return ("calculate_python", {"result": {"cases": [row | changes]}})

        answer = "假设其他被拿走的5张都属于可刷新库存，概率为32%。"
        self.assertFalse(shop_request_gap(q, [shop, python()], {"空弦"}, answer=answer))
        self.assertFalse(shop_gap(q, answer, shop[1]["stock"], [shop, python()], {"空弦"}))
        self.assertTrue(shop_request_gap(q, [shop, python()], {"空弦"}, answer="概率为32%。"))
        self.assertTrue(
            shop_request_gap(q, [shop, python()], {"空弦"}, answer="假设其他卡已拿走，概率为50%。")
        )
        for bad in (
            {"目标": "空弦", "本数": 4, "其他可刷新库存减少": 3, "排数": 10},
            {"目标": "空弦", "本数": 5, "其他可刷新库存减少": 5, "排数": 10},
            {"目标": "空弦", "本数": 4, "其他可刷新库存减少": 5, "排数": 3},
        ):
            self.assertTrue(shop_request_gap(q, [shop, python(conditions=bad)], {"空弦"}, answer=answer))

    def test_same_tier_others_match_independent_state_enumeration(self):
        from stronghold.ban_questions import ShopAcquisitionRequest
        from stronghold.shop_probability import _shop_odds

        odds = _shop_odds(self.store, ShopAcquisitionRequest("空弦"))
        copies = odds.config["pool_copies"]["3"]
        for target_taken, other, misses in ((0, 5, 0), (2, 5, 5), (0, 500, 0), (0, 5, 5)):
            with self.subTest(target_taken=target_taken, other=other, misses=misses):
                model = self.calc(
                    taken_copies=target_taken, other_same_tier_taken=other, missed_rows=misses, rows=3
                )
                valid_weight = valid_retained = posterior = weighted_hit = 0.0
                for (counts, eligible), weight in odds.stock.items():
                    if (target_taken and not eligible) or other > (counts[2] - int(eligible)) * copies:
                        continue
                    total = sum(n * odds.config["pool_copies"][str(i)] for i, n in enumerate(counts[:4], 1))
                    p = (
                        1
                        - (1 - (copies - target_taken) / (total - target_taken - other))
                        ** odds.config["slots"]["4"]
                        if eligible and copies > target_taken
                        else 0
                    )
                    valid_weight += weight
                    valid_retained += weight if eligible else 0
                    posterior_weight = weight * (1 - p) ** misses
                    posterior += posterior_weight
                    weighted_hit += posterior_weight * (1 - (1 - p) ** 3)
                self.assertAlmostEqual(
                    model["stock_feasible_mass_fraction"], valid_weight / odds.mass, places=12
                )
                self.assertAlmostEqual(
                    model["retained_given_stock"], valid_retained / valid_weight, places=12
                )
                self.assertAlmostEqual(model["rows_only"], weighted_hit / posterior, places=12)
                self.assertAlmostEqual(
                    model["miss_evidence_probability"], posterior / valid_weight, places=12
                )
                self.assertIn("不按抽取或购买历史推断似然", model["assumptions"])

    def test_other_occupancy_bounds_and_unreachable_tier(self):
        baseline = self.calc()
        self.assertAlmostEqual(baseline["next_row"], self.calc(other_same_tier_taken=0)["next_row"])
        self.assertEqual(self.calc(level=2, other_same_tier_taken=5)["next_row"], 0)
        for value in (-1, True, 10001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.calc(other_same_tier_taken=value)
        for kwargs in ({"offers": 1}, {"missed_offers": 1}, {"tier_draws": 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.calc(other_same_tier_taken=5, **kwargs)
        with self.assertRaises(ValueError):
            self.calc(other_same_tier_taken=10000)

    def test_only_explicit_same_tier_is_mapped_to_new_input(self):
        for text in ("队友买走5张同阶其他干员", "队友买走5张其他同阶干员"):
            q = f"四本刷10次空弦，{text}"
            with self.subTest(q=q):
                state = shop_followup_context(q, (), {"空弦"})
                self.assertEqual(state["other_same_tier_taken"], 5)
                wrong = self.calc(rows=10, missed_rows=0, taken_copies=5)
                correct = self.calc(rows=10, missed_rows=0, other_same_tier_taken=5)
                self.assertTrue(
                    shop_request_gap(q, [(SHOP_NAME, wrong)], {"空弦"}, answer="按同阶条件计算。")
                )
                self.assertFalse(
                    shop_request_gap(q, [(SHOP_NAME, correct)], {"空弦"}, answer="按同阶条件计算。")
                )
                self.assertFalse(
                    shop_gap(q, "按同阶条件计算。", correct["stock"], [(SHOP_NAME, correct)], {"空弦"})
                )
        for text in ("队友买走5张其他干员", "队友买走5张不同阶其他干员"):
            q = f"四本刷10次空弦，{text}"
            self.assertIsNone(shop_followup_context(q, (), {"空弦"})["other_same_tier_taken"])


class SegmentedShopReplay(unittest.IsolatedAsyncioTestCase):
    async def test_same_tier_occupancy_is_used_instead_of_target_depletion(self):
        question = "四本刷10次至少出一张空弦概率，队友买走5张同阶其他干员"
        decision = ModelTurn(
            json.dumps(
                dict(
                    topic="stronghold",
                    profile="mechanics",
                    work="shop",
                    followup=False,
                    reference_id=None,
                    damage_model="L1",
                    compare=False,
                    compare_targets=False,
                    sweep=False,
                    equal_damage=False,
                    all_leaders=False,
                    aggregate_leaders=False,
                    review_conditions=False,
                )
            ),
            [],
            [],
        )

        def call(**changes):
            params = dict(operator="空弦", level=4, banned_covenants=[], rows=10)
            params.update(changes)
            return ModelTurn("", [ToolCall(SHOP_NAME, json.dumps(params, ensure_ascii=False), "shop")], [])

        result = calculate_shop_odds(
            SampleStore(), operator="空弦", level=4, banned_covenants=[], rows=10, other_same_tier_taken=5
        )
        good = ModelTurn(
            f"按同阶其他干员占用5张的固定库存条件，概率估算为{result['rows_only']:.2%}。", [], []
        )
        provider = TracingProvider(
            [
                call(taken_copies=5),
                ModelTurn("把目标库存减5张计算。", [], []),
                call(other_same_tier_taken=5),
                good,
            ]
        )
        store = SampleStore()
        store.operator_names = lambda: ["空弦"]
        router = TopicRouter(mode="model", model_primary=TracingProvider([decision]))
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(
            provider, store, router=router, public_search=False, require_numeric_workflow=True
        )
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer(question, "group", "member")
        self.assertIn("verified_answer", [e["stage"] for e in receipt.trace], (reply, receipt.trace))
        self.assertEqual(len(provider.requests), 4)
        self.assertIn("同阶非目标已占用5张", provider.requests[2]["instructions"])
        self.assertIn(f"{result['rows_only']:.2%}", reply)

    async def test_model_can_use_python_for_other_stock_conditionally(self):
        from collections import Counter
        from stronghold.ban_questions import ShopAcquisitionRequest
        from stronghold.shop_probability import _shop_odds

        question = "队友买走5张其他干员，四本刷10次出空弦概率"
        decision = ModelTurn(
            json.dumps(
                dict(
                    topic="stronghold",
                    profile="mechanics",
                    work="shop",
                    followup=False,
                    reference_id=None,
                    damage_model="L1",
                    compare=False,
                    compare_targets=False,
                    sweep=False,
                    equal_damage=False,
                    all_leaders=False,
                    aggregate_leaders=False,
                    review_conditions=False,
                )
            ),
            [],
            [],
        )
        shop = dict(operator="空弦", level=4, banned_covenants=[], rows=10)
        odds = _shop_odds(SampleStore(), ShopAcquisitionRequest("空弦"))
        distribution = Counter()
        for (counts, eligible), weight in odds.stock.items():
            size = sum(n * odds.config["pool_copies"][str(i)] for i, n in enumerate(counts[:4], 1))
            distribution[(size, eligible)] += weight
        entries = [(size, eligible, weight) for (size, eligible), weight in distribution.items()]
        probability = sum(
            weight * (1 - (1 - (36 if eligible else 0) / (size - 5)) ** 10)
            for size, eligible, weight in entries
        ) / sum(w for _, _, w in entries)
        code = (
            f"entries={entries!r}\n"
            "prob=sum(w*(1-(1-(36 if eligible else 0)/(size-5))**10) for size,eligible,w in entries)/sum(w for size,eligible,w in entries)\n"
            "result={'cases':[{'conditions':{'目标':'空弦','本数':4,'其他可刷新库存减少':5,"
            "'排数':10,'目标初始份数':36},"
            "'metric':'probability','value':prob,'unit':'概率'}]}"
        )
        answer = f"假设其他5张可刷新库存被拿走，其余库存不变，概率为{probability:.2%}。"
        provider = TracingProvider(
            [
                ModelTurn("", [ToolCall(SHOP_NAME, json.dumps(shop, ensure_ascii=False), "shop")], []),
                ModelTurn(
                    "",
                    [ToolCall("calculate_python", json.dumps(dict(code=code), ensure_ascii=False), "python")],
                    [],
                ),
                ModelTurn(answer, [], []),
            ]
        )
        store = SampleStore()
        store.operator_names = lambda: ["空弦"]
        router = TopicRouter(mode="model", model_primary=TracingProvider([decision]))
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(
            provider,
            store,
            router=router,
            public_search=False,
            require_numeric_workflow=True,
            allow_python=True,
        )
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer(question, "group", "member")
        self.assertIn("verified_answer", [e["stage"] for e in receipt.trace], (reply, receipt.trace))
        self.assertIn(answer, reply)

    async def test_wrong_and_correct_values_under_real_local_calculator(self):
        question = "四本先看5排没有空弦，然后看3排至少出一张空弦的概率？同行也会买牌。"
        decision = ModelTurn(
            json.dumps(
                dict(
                    topic="stronghold",
                    profile="mechanics",
                    work="shop",
                    followup=False,
                    reference_id=None,
                    damage_model="L1",
                    compare=False,
                    compare_targets=False,
                    sweep=False,
                    equal_damage=False,
                    all_leaders=False,
                    aggregate_leaders=False,
                    review_conditions=False,
                )
            ),
            [],
            [],
        )

        def call(missed):
            args = dict(operator="空弦", level=4, banned_covenants=[], rows=3, missed_rows=missed)
            return ModelTurn(
                "", [ToolCall(SHOP_NAME, json.dumps(args, ensure_ascii=False), f"shop{missed}")], []
            )

        correct = calculate_shop_odds(
            SampleStore(), operator="空弦", level=4, banned_covenants=[], rows=3, missed_rows=5
        )
        bad = ModelTurn("此前5排未中，按其他库存固定估算，后3排概率为22.40%。", [], [])
        good = ModelTurn(f"此前5排未中，按其他库存固定估算，后3排概率为{correct['rows_only']:.2%}。", [], [])
        provider = TracingProvider([call(0), bad, call(5), good])
        store = SampleStore()
        store.operator_names = lambda: ["空弦"]
        router = TopicRouter(mode="model", model_primary=TracingProvider([decision]))
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(
            provider, store, router=router, public_search=False, require_numeric_workflow=True
        )
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer(question, "group", "member")
        self.assertIn("verified_answer", [e["stage"] for e in receipt.trace], (reply, receipt.trace))
        self.assertEqual(len(provider.requests), 4)
        self.assertIn(f"{correct['rows_only']:.2%}", reply)
        self.assertNotIn("22.40%", reply)


if __name__ == "__main__":
    unittest.main()
