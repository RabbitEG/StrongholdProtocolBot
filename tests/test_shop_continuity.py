"""Shop conditions across actual parent chains."""

import unittest

from stronghold.shop_probability import (
    SHOP_NAME,
    _shop_odds,
    calculate_shop_odds,
    conditional_shop_table,
    shop_followup_context,
    shop_request_gap,
)
from stronghold.ban_questions import ShopAcquisitionRequest
from tests.test_assistant import SampleStore


class ShopContinuity(unittest.TestCase):
    previous = "四本前5排没出空弦，再看3排至少出一张概率？"

    def test_revised_plan_counts_free_row_once_and_preserves_observations(self):
        for prior, past in (("五本前九排没出佩佩，升六本又刷四排没出", {"5": 9, "6": 4}),
                            ("六本前十三排没见佩佩", None)):
            for prompt, future in (("那看四排呢", {4}), ("手动刷新四次，不含免费排", {4}),
                                   ("再刷新四次，算上免费排", {5}), ("算上免费排，手动刷新四次", {5}),
                                   ("再刷四排，包含免费排", {4}), ("手动刷新四次", {4, 5})):
                for prev, q in [((), prior + "，" + prompt), ((prior + "，再刷八排",), prompt)]:
                    state = shop_followup_context(q, prev, {"佩佩"})
                    self.assertEqual(state["row_scenarios"], {(n, 13) for n in future}, (prev, q))
                    self.assertEqual(state["missed_by_level"], past)
                    self.assertIsNone(state["missed_rows"])
                    self.assertIsNone(state["rows"])
        seen = shop_followup_context("手动刷新四次，算上免费排", ("四本前五排见过空弦，再刷七排",), {"空弦"})
        self.assertEqual((seen["seen_rows"], seen["rows"], seen["missed_rows"]), (5, {5}, 0))

    def test_restart_resets_this_games_evidence_but_not_the_subject(self):
        history = ("三本前十一排没见空弦，升四本又刷五排没出，再刷三十排至少中一张概率？",)
        def calc(**kw):
            return [(SHOP_NAME, calculate_shop_odds(SampleStore(), operator="空弦", level=4, rows=2,
                                                    banned_covenants=[], **kw))]
        new, old = calc(), calc(missed_by_level={"3": 11, "4": 5})
        for prefix in ("换一局", "重开", "新开一局", "下一局", "新的一局", "换局", "上把前三排见过空弦，下一局"):
            q = prefix + "四本再看两排呢"
            state = shop_followup_context(q, history, {"空弦"})
            self.assertEqual((state["operator"], state["levels"], state["rows"]), ("空弦", {4}, {2}), q)
            self.assertFalse(shop_request_gap(q, new, {"空弦"}, previous_questions=history), q)
            for stale in (old, calc(seen_rows=3), calc(first_hit_row=1)):
                self.assertTrue(shop_request_gap(q, stale, {"空弦"}, previous_questions=history), q)
        for prefix in ("这局不重开", "不要重开", "没有换局", "不换一局", "不是下一局"):
            q = prefix + "，再看两排"
            self.assertFalse(shop_request_gap(q, old, {"空弦"}, previous_questions=history), q)
            self.assertTrue(shop_request_gap(q, new, {"空弦"}, previous_questions=history), q)
        prior = ("同行也会买牌，已知空弦留池，已有两张空弦被拿走，禁用阿戈尔，四本看两排", "下一局，四本看两排")
        ctx = shop_followup_context("还是看两排", prior, {"空弦"})
        self.assertFalse(ctx["target_retained"] or ctx["bans"] or ctx["taken_copies"])
        self.assertFalse(shop_request_gap("还是看两排", new, {"空弦"}, previous_questions=prior, answer="15.71%"))

    def test_the_last_plan_is_not_itself_a_record_of_misses(self):
        multi = "三本前十一排没见空弦，升四本又刷五排没出，接着刷三十排过半吗？"
        single = "四本前16排没出空弦，按满库存再看30排至少一张的概率？"
        for former, expected in [(multi, {"3": 11, "4": 5}), (single, None)]:
            def follow(q):
                return shop_followup_context(q, (former,), {"空弦"})
            for q, n in [("那再刷两排呢？", 2), ("后面一共再刷两排", 2), ("只再刷两排", 2),
                         ("那再多刷两排", 32), ("此前计划再增加两排", 32)]:
                state = follow(q)
                self.assertEqual(state["row_scenarios"], {(n, 16)}, q)
                self.assertEqual(state["missed_by_level"], expected, q)
            completed = follow("刚才计划的都没出，升五本再刷两排")
            self.assertEqual(completed["row_scenarios"], {(2, 46)})
            self.assertEqual(completed["levels"], {5})
            self.assertEqual(completed["missed_by_level"], {"3": 11, "4": 35} if expected else None)
            self.assertEqual(completed["observed_level"], None if expected else 4)

    def test_new_observations_add_to_history_but_corrections_and_totals_replace_it(self):
        history = (self.previous, "多看七排呢")
        for q, expected in [("又刷了两排还是没出，接着看四排呢？", (4, 7)),
                            ("这十排也都没见到，下一排呢？", (1, 15)),
                            ("刚多刷一排也没出，再看七排呢", (7, 6)),
                            ("现在一共十二排没见空弦，再刷四排。", (4, 12)),
                            ("刚才说错了，前两排没出，再看四排呢？", (4, 2))]:
            context = shop_followup_context(q, history, {"空弦"})
            self.assertEqual(context["row_scenarios"], {expected}, q)
            self.assertEqual(context["observed_level"], 4)
        more = (*history, "又刷了两排还是没出", "接着又看了三排没见到空弦")
        state = shop_followup_context("再刷五排呢", more, {"空弦"})
        self.assertEqual(state["row_scenarios"], {(5, 10)})
        for q in ("重开，四本又刷了两排没出空弦，再刷五排", "换成华法琳，四本又刷了两排没出，再刷五排"):
            state = shop_followup_context(q, more, {"空弦", "华法琳"})
            self.assertEqual(state["row_scenarios"], {(5, 2)}, q)

    def test_adjust_the_remaining_budget_without_turning_plans_into_misses(self):
        history = ("五本前十三排没见到佩佩，升到六本后再刷十二排至少一张的概率？",)
        for question, rows in [("那再多刷一排呢？", 13), ("把预算加两排。", 14),
                               ("其他不变再多刷十次", 22), ("能不能再多看一排？", 13),
                               ("预算减少三次刷新", 9), ("少刷2排呢", 10),
                               ("最多刷两排呢", 2), ("不用再多刷一排", 12),
                               ("这次增加一次晋升奖励", 12)]:
            state = shop_followup_context(question, history, {"佩佩"})
            self.assertEqual((state["observed_level"], state["levels"], state["row_scenarios"]),
                             (5, {6}, {(rows, 13)}), question)
        state = shop_followup_context("那少刷一排", (*history, "多刷三排"), {"佩佩"})
        self.assertEqual(state["row_scenarios"], {(14, 13)})
        free = shop_followup_context("再多刷两排", ("四本手动刷新5次出空弦的概率",), {"空弦"})
        self.assertEqual(free["rows"], {7, 8})

    def test_budget_change_rejects_a_single_row_and_shows_both_required_counts(self):
        history = ("三本十一排没见空弦，禁用未知，按满库存，再刷20排至少出一张概率过半了吗？",)
        for q in ("再多刷一排呢？", "那预算再增加一次刷新呢？", "改成二十一排呢？"):
            def gap(rows, missed):
                result = self.calc(level=3, rows=rows, missed_rows=missed)
                return shop_request_gap(q, [(SHOP_NAME, result)], {"空弦"}, previous_questions=history)
            wrong = gap(1, 0)
            self.assertIn("此前11排未中", wrong)
            self.assertIn("后续看21排", wrong)
            self.assertTrue(gap(21, 0))
            self.assertFalse(gap(21, 11))

    def calc(self, **changes):
        args = dict(operator="空弦", level=4, banned_covenants=[], rows=3)
        return calculate_shop_odds(SampleStore(), **(args | changes))

    def test_change_level_and_existing_target_holding(self):
        for question, patch in (("改成五本呢", {"level": 5}), ("那如果已经拿掉1张呢", {"taken_copies": 1})):
            context = shop_followup_context(question, (self.previous,), {"空弦"})
            self.assertEqual(context["row_scenarios"], {(3, 5)})
            correct = self.calc(missed_rows=5, **patch)
            wrong = self.calc(missed_rows=0, **patch)
            self.assertFalse(
                shop_request_gap(
                    question,
                    [(SHOP_NAME, correct)],
                    {"空弦"},
                    previous_questions=(self.previous,),
                    answer=f"前5排未中，后3排{correct['rows_only']:.2%}。",
                )
            )
            self.assertTrue(
                shop_request_gap(
                    question,
                    [(SHOP_NAME, wrong)],
                    {"空弦"},
                    previous_questions=(self.previous,),
                    answer=f"前5排未中，后3排{wrong['rows_only']:.2%}。",
                )
            )

    def test_switch_target_forgets_old_target_miss(self):
        question = "其它不变，换成华法琳呢"
        context = shop_followup_context(question, (self.previous,), {"空弦", "华法琳"})
        self.assertEqual(context["operator"], "华法琳")
        self.assertEqual(context["rows"], {3})
        self.assertEqual(context["missed_rows"], 0)
        self.assertIsNone(context["row_scenarios"])
        wrong = self.calc(operator="华法琳", missed_rows=5)
        right = self.calc(operator="华法琳")
        self.assertTrue(
            shop_request_gap(
                question, [(SHOP_NAME, wrong)], {"空弦", "华法琳"}, previous_questions=(self.previous,)
            )
        )
        self.assertFalse(
            shop_request_gap(
                question, [(SHOP_NAME, right)], {"空弦", "华法琳"}, previous_questions=(self.previous,)
            )
        )

    def test_previously_seen_and_first_hit_conditioning(self):
        odds = _shop_odds(SampleStore(), ShopAcquisitionRequest("空弦"))
        tier = odds.target["tier"]
        copies = odds.config["pool_copies"][str(tier)]
        sizes = odds.config["slots"]["4"]
        for kind in ("seen_rows", "first_hit_row"):
            result = self.calc(**{kind: 3})
            mass = hit = 0.0
            for (counts, eligible), weight in odds.stock.items():
                total = sum(n * odds.config["pool_copies"][str(i)] for i, n in enumerate(counts[:4], 1))
                p = 1 - (1 - (copies if eligible else 0) / total) ** sizes
                evidence = 1 - (1 - p) ** 3 if kind == "seen_rows" else (1 - p) ** 2 * p
                w = weight * evidence
                mass += w
                hit += w * (1 - (1 - p) ** 3)
            self.assertAlmostEqual(result["rows_only"], hit / mass, places=12)
            self.assertAlmostEqual(result["observation_probability"], mass / odds.mass, places=12)
            self.assertEqual(result["retained_given_misses"], 1)
            self.assertIsNone(result["miss_evidence_probability"])
            self.assertIn("未购买", result["observation_assumptions"])
        with self.assertRaises(ValueError):
            self.calc(seen_rows=3, first_hit_row=3)
        with self.assertRaises(ValueError):
            self.calc(level=2, seen_rows=3)

    def test_ambiguous_observation_requires_both_interpretations(self):
        q = "前三排就出了呢"
        context = shop_followup_context(q, (self.previous,), {"空弦"})
        self.assertEqual(context["hit_ambiguous"], 3)
        self.assertEqual(context["rows"], {3})
        self.assertEqual(context["missed_rows"], 0)
        old = self.calc(missed_rows=5)
        seen = self.calc(seen_rows=3)
        first = self.calc(first_hit_row=3)

        def gap(results, answer):
            return shop_request_gap(
                q,
                [(SHOP_NAME, r) for r in results],
                {"空弦"},
                previous_questions=(self.previous,),
                answer=answer,
            )

        self.assertTrue(gap([old], "前5排没中后概率为19.85%。"))
        self.assertTrue(gap([seen], "前三排至少一次，库存固定。"))
        answer = (
            f"固定库存且未购买。前三排至少一次时后3排概率为{seen['rows_only']:.4%}，"
            f"第3排首次出现时为{first['rows_only']:.4%}。"
        )
        self.assertFalse(gap([seen, first], answer))
        self.assertIsNone(conditional_shop_table(context, [(SHOP_NAME, old)]))

        # A structured Python calculation may supply either reading.
        def python_case(kind, result):
            return dict(
                conditions={"operator": "空弦", "level": 4, "rows": 3, kind: 3},
                metric="probability",
                unit="概率",
                value=result["rows_only"],
            )

        python = (
            "calculate_python",
            {"result": {"cases": [python_case("seen_rows", seen), python_case("first_hit_row", first)]}},
        )
        self.assertFalse(
            shop_request_gap(
                q, [(SHOP_NAME, old), python], {"空弦"}, previous_questions=(self.previous,), answer=answer
            )
        )

    def test_one_known_hit_then_explicit_new_rolls(self):
        for q, name in (
            ("前三排至少出现过，接下来再刷2次", "seen_rows"),
            ("第3排首次出现，接下来再刷2次", "first_hit_row"),
        ):
            with self.subTest(q=q):
                context = shop_followup_context(q, (self.previous,), {"空弦"})
                self.assertEqual(context[name], 3)
                self.assertEqual(context["rows"], {2})
                self.assertEqual(context["missed_rows"], 0)

    def test_ban_added_replaced_cancelled_and_guaranteed_absent(self):
        previous = "Ban炎之后，四本前5排没出空弦，再看3排至少一张概率？"

        def ctx(q):
            return shop_followup_context(q, (previous,), {"空弦"})

        self.assertEqual(ctx("同时还ban维多利亚呢")["bans"], {"炎", "维多利亚"})
        self.assertEqual(ctx("改为ban维多利亚呢")["bans"], {"维多利亚"})
        cancelled = ctx("取消ban炎呢")
        self.assertFalse(cancelled["bans"])
        self.assertFalse(cancelled["not_banned_covenants"])
        self.assertEqual(cancelled["ban_reset_names"], {"炎"})
        fixed = ctx("保证炎不被ban")
        self.assertFalse(fixed["bans"])
        self.assertEqual(fixed["not_banned_covenants"], {"炎"})
        unknown = self.calc(missed_rows=5)
        banned = self.calc(missed_rows=5, banned_covenants=["炎"])
        unbanned = self.calc(missed_rows=5, not_banned_covenants=["炎"])
        q = "取消ban炎呢"
        for wrong in (banned, unbanned):
            self.assertTrue(
                shop_request_gap(q, [(SHOP_NAME, wrong)], {"空弦"}, previous_questions=(previous,))
            )
        self.assertFalse(
            shop_request_gap(q, [(SHOP_NAME, unknown)], {"空弦"}, previous_questions=(previous,))
        )
        q = "保证炎不被ban"
        self.assertTrue(shop_request_gap(q, [(SHOP_NAME, unknown)], {"空弦"}, previous_questions=(previous,)))
        self.assertFalse(
            shop_request_gap(q, [(SHOP_NAME, unbanned)], {"空弦"}, previous_questions=(previous,))
        )
        with self.assertRaises(ValueError):
            self.calc(banned_covenants=["炎"], not_banned_covenants=["炎"])

    def test_explicit_unbanned_pool_is_a_partition_of_prior(self):
        store = SampleStore()
        unknown = _shop_odds(store, ShopAcquisitionRequest("空弦"))
        banned = _shop_odds(store, ShopAcquisitionRequest("空弦", ("炎",)))
        unbanned = _shop_odds(store, ShopAcquisitionRequest("空弦"), ("炎",))
        self.assertEqual(banned.mass + unbanned.mass, unknown.mass)
        whole = unknown.hit(4, rows=3)
        partitioned = (
            banned.hit(4, rows=3) * banned.mass + unbanned.hit(4, rows=3) * unbanned.mass
        ) / unknown.mass
        self.assertAlmostEqual(whole, partitioned, places=12)


class AmbiguousShopReplay(unittest.IsolatedAsyncioTestCase):
    async def test_three_row_hit_recomputes_both_interpretations(self):
        import json
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.assistant import Assistant
        from stronghold.providers import ModelTurn, ToolCall
        from stronghold.routing import Topic, TopicRouter
        from tests.test_assistant import TracingProvider

        base = dict(operator="空弦", level=4, banned_covenants=[], rows=3)

        def tool(call_id, **changes):
            return ToolCall(SHOP_NAME, json.dumps(base | changes, ensure_ascii=False), call_id)

        decision = ModelTurn(
            json.dumps(
                dict(
                    topic="stronghold",
                    profile="mechanics",
                    work="shop",
                    followup=True,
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
        seen = calculate_shop_odds(SampleStore(), **base, seen_rows=3)
        first = calculate_shop_odds(SampleStore(), **base, first_hit_row=3)
        answer = (
            f"固定库存且未购买。前三排至少出现一次时后3排概率为{seen['rows_only']:.4%}，"
            f"第3排首次出现时为{first['rows_only']:.4%}。"
        )
        provider = TracingProvider(
            [
                ModelTurn("", [tool("old", missed_rows=5)], []),
                ModelTurn("之前五排未中，概率是19.85%。", [], []),
                ModelTurn("", [tool("seen", seen_rows=3), tool("first", first_hit_row=3)], []),
                ModelTurn(answer, [], []),
            ]
        )
        store = SampleStore()
        store.operator_names = lambda: ["空弦"]
        router = TopicRouter(mode="model", model_primary=TracingProvider([decision]))
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(
            provider, store, router=router, public_search=False, require_numeric_workflow=True
        )
        chat = assistant._conversation(("group", "member"))
        chat.exchanges.append((Topic.STRONGHOLD, ShopContinuity.previous, "前题已计算。"))
        chat.local_questions = (ShopContinuity.previous,)
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer("前三排就出了呢", "group", "member")
        self.assertIn("verified_answer", [e["stage"] for e in receipt.trace], (reply, receipt.trace))
        self.assertEqual(len(provider.requests), 4)
        self.assertIn("可能指", provider.requests[2]["instructions"])
        self.assertIn(answer, reply)


if __name__ == "__main__":
    unittest.main()
