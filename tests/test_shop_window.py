import unittest
from stronghold.routing import AnalysisIntent, Work, checked_intent
from stronghold.shop_probability import (
    SHOP_NAME,
    calculate_shop_odds,
    shop_followup_context,
    shop_request_gap,
    conditional_shop_table,
    plain_shop_details,
    shop_decision_conflict,
)
from tests.test_assistant import SampleStore


class ShopWindowTests(unittest.TestCase):
    def test_shop_extremes_do_not_round_away_possible_outcomes(self):
        from stronghold.analysis_partial import partial_analysis_text
        from stronghold.probability import display_probability
        for actual, expected in ((0, "0.00%"), (1, "100.00%"), (.5, "50.00%"),
                                 (.499999, "49.9999%"), (.900001, "90.0001%")):
            self.assertEqual(display_probability(actual), expected)
        for known, past, future, endpoint, bound, label in (
                (True, 5, 100, "100.00%", ">99.99%", "超过99.99%"),
                (False, 130, 20, "0.00%", "<0.01%", "小于0.01%")):
            q = f"4本前{past}排没见空弦，{'已知留池，' if known else ''}再看{future}排至少出现一次的概率是多少？"
            results = [(SHOP_NAME, calculate_shop_odds(SampleStore(), operator="空弦", level=4,
                        missed_rows=past, rows=future, target_retained=known, banned_covenants=[]))]
            for verb in ("出现", "见", "刷出", "命中"):
                question = q.replace("出现", verb)
                ctx = shop_followup_context(question, (), {"空弦"})
                self.assertEqual(ctx["metric"], "ordinary_at_least_one")
                self.assertEqual(conditional_shop_table(ctx, results).tables[0]["rows"][0][4], bound)
                self.assertIn(bound, partial_analysis_text("超时", results, shop_context=ctx))
                base = f"前{past}排未中，后{future}排至少出一张的概率"
                wrong = base + "为" + endpoint
                self.assertIn(bound, shop_decision_conflict(question, ctx, results, wrong))
                self.assertIn(bound, shop_request_gap(question, results, {"空弦"}, answer=wrong))
                for value in (bound, label):
                    self.assertFalse(shop_decision_conflict(question, ctx, results, base + value))
                    self.assertFalse(shop_request_gap(question, results, {"空弦"}, answer=base + value))
                reversed_bound = "不超过99.99%" if known else "不低于0.01%"
                self.assertTrue(shop_request_gap(question, results, {"空弦"}, answer=base + reversed_bound))
                for text in ("并非必出。", "留池概率为100%。", "不是100%。", "别把数字当作保底。"):
                    self.assertFalse(shop_decision_conflict(question, ctx, results, text))

    def test_positive_miss_survives_hit_rate_saturating_in_binary_arithmetic(self):
        from decimal import Decimal, localcontext
        from stronghold.analysis_partial import partial_analysis_text
        r = calculate_shop_odds(SampleStore(), operator="角峰", level=1, rows=150, missed_rows=2,
                                target_retained=True, other_same_tier_taken=36, banned_covenants=[])
        with localcontext() as decimal:
            decimal.prec = 70
            miss = sum(Decimal(str(w)) * (1 - Decimal(str(p)))**150 for p,w in r["row_distribution"])
        self.assertLess(float(miss), 1e-16)
        self.assertGreater(r["rows_miss"], 0)
        self.assertAlmostEqual(r["rows_miss"] / float(miss), 1, places=12)
        self.assertEqual(r["rows_miss"], r["rows_miss_if_retained"])
        self.assertEqual(r["rows_only"], 1)
        q = "一本前2排没见角峰，已知留池，后150排至少见一次概率是多少？"
        ctx = shop_followup_context(q, (), {"角峰"})
        results = [(SHOP_NAME, r)]
        self.assertIn(">99.99%", partial_analysis_text("超时", results, shop_context=ctx))
        self.assertIn("仍可能刷不到", shop_decision_conflict(q, ctx, results, "后150排必出。"))
        self.assertIn(">99.99%", shop_request_gap(q, results, {"角峰"}, answer="前2排未中，后150排概率为100%。"))

    def test_threshold_verdict_requires_the_same_event_and_window(self):
        def calc(n, **kw):
            return SHOP_NAME, calculate_shop_odds(SampleStore(), operator="空弦", level=3, rows=n,
                            missed_rows=11, banned_covenants=[], **kw)
        below, above = calc(20), calc(21)
        def review(text, n=20, goal="过半", results=(below, above), extra=""):
            q = f"三本十一排没见空弦，{extra}再看{n}排至少中一张的概率能{goal}吗？"
            return shop_decision_conflict(q, shop_followup_context(q, (), {"空弦"}), results, text)
        self.assertIn("49.55%", review("能过半，约为49.55%。"))
        self.assertIn("50.11%", review("没过半，约为50.11%。", 21))
        self.assertIn("高于 40%", review("不到四成。", goal="超过40%"))
        self.assertIn("低于 60%", review("达到60%。", goal="达到六成"))
        self.assertIn("90.92%", review("已知留池也不能过半。", extra="已知留池，"))
        for text in ("不能过半。", "未过半。", "不到一半。", "如果目标留池，就能过半。",
                     "留池概率过半。", "没出的概率过半。", "再多看一排才能过半。", "下排不能过半。"):
            self.assertFalse(review(text), text)
        self.assertFalse(review("能过半。", 21))
        self.assertFalse(review("能过半。", results=[above]))
        self.assertFalse(review("能过半。", results=[below, calc(20, taken_copies=2)]))
        self.assertFalse(review("能过半。", extra="包含晋升奖励，"))

    def test_a_count_can_be_clear_even_when_the_name_is_unresolved(self):
        for verb in ("没见", "没见到", "没看见", "没出", "未刷到", "没看到"):
            pre = f"三本前十一排{verb}新叫法A"
            ctx = shop_followup_context(pre + "，升四本又刷五排没出，再看三十排呢？", (), {"空弦"})
            self.assertIsNone(ctx["operator"])
            self.assertEqual(ctx["missed_by_level"], {"3": 11, "4": 5}, verb)
            self.assertEqual(ctx["row_scenarios"], {(30, 16)})
            for subject in ("新叫法A", "空弦"):
                q = pre.replace("新叫法A", subject) + "的概率？"
                self.assertFalse(shop_followup_context(q, (), {"空弦"})["missed_rows"], q)
        mixed = "三本十一排没见空弦，升四本又刷五排没见华法琳，再看十排呢？"
        ctx = shop_followup_context(mixed, (), {"空弦", "华法琳"})
        self.assertFalse(ctx["missed_by_level"] or ctx["operator"])

    def test_short_text_must_identify_the_measurement_before_moving_details(self):
        q = "三本十一排没见空弦，升到四本又刷五排没出，再看三十排至少一张概率？"
        ctx = shop_followup_context(q, (), {"空弦"})
        def table(*copies):
            return conditional_shop_table(ctx, [(SHOP_NAME, calculate_shop_odds(
                SampleStore(), operator="空弦", level=4, rows=30, missed_by_level={"3": 11, "4": 5},
                banned_covenants=[], taken_copies=n)) for n in copies])
        answer = "三本十一排、四本五排未中空弦。按满库存、禁用未知，四本再刷三十排至少见一次的概率为39.59%。"
        measured = table(0)
        self.assertTrue(plain_shop_details(ctx, measured, answer)["appendix"])
        self.assertNotIn("appendix", measured.tables[0])
        self.assertIsNone(plain_shop_details(ctx, table(0, 1), answer))
        for a, b in (("三本十一排、", ""), ("三十", "二十"), ("四本再", "五本再"), ("禁用未知", ""),
                     ("满库存", "固定库存"), ("39.59%", "69.56%"), ("空弦", "佩佩"), ("未中", "见到")):
            self.assertIsNone(plain_shop_details(ctx, measured, answer.replace(a, b)), a)

    def test_misses_before_and_after_level_change_survive_explicit_parent_links(self):
        from stronghold.analysis_partial import partial_analysis_text
        from stronghold.question_edits import linked_question, linked_snapshot
        first = "三本前十一排没见空弦，升四本后再看五排呢？"
        last = "这五排也没出，接下来再刷三十排概率过半吗？"
        joined = linked_question(linked_snapshot(first, "考虑六本", "另试五十排"), last)
        one = "三本前十一排没见空弦，升四本刷五排没出，接着刷三十排过半吗？"
        def result(**kwargs):
            return SHOP_NAME, calculate_shop_odds(SampleStore(), operator="空弦", level=4,
                        banned_covenants=[], rows=30, **kwargs)
        good = result(missed_by_level={"3": 11, "4": 5})
        wrong = [result(missed_rows=5), result(missed_rows=16), result(missed_by_level={"3": 5, "4": 11})]
        for prev, question in [((first,), last), ((), joined), ((), one), ((), one.replace("本刷", "本又刷"))]:
            c = shop_followup_context(question, prev, {"空弦"})
            self.assertEqual((c["missed_by_level"], c["observed_level"], c["levels"], c["row_scenarios"]),
                             ({"3": 11, "4": 5}, None, {4}, {(30, 16)}))
            gap = shop_request_gap(question, wrong, {"空弦"}, previous_questions=prev)
            self.assertIn("missed_by_level", gap)
            self.assertFalse(shop_request_gap(question, [*wrong, good], {"空弦"}, previous_questions=prev))
            self.assertIsNone(conditional_shop_table(c, wrong))
            table = conditional_shop_table(c, [wrong[0], good, *wrong[1:]])
            partial = partial_analysis_text("超时", [*wrong, good], shop_context=c)
            for text in (table.summary, partial):
                self.assertIn("3 本 11 排、4 本 5 排", text)
                self.assertIn("39.59%", text)
                for _, bad in wrong:
                    self.assertNotIn(f"{bad['rows_only']:.2%}", text)

    def test_mixed_history_tracks_only_observations_for_this_game_and_operator(self):
        q = "三本前十一排没见空弦，升四本又刷五排没出，升五本又刷两排也没出，再看十排呢？"
        def follow(text):
            return shop_followup_context(text, (q,), {"空弦", "华法琳"})
        c = follow("升六本再多刷两排呢？")
        self.assertEqual((c["missed_by_level"], c["levels"], c["row_scenarios"]),
                         ({"3": 11, "4": 5, "5": 2}, {6}, {(12, 18)}))
        for change in ("改看华法琳", "重开，三本看十排", "说错了，前四排没出空弦，再看五排",
                       "其实前五排见过空弦，再看十排呢？"):
            self.assertIsNone(follow(change)["missed_by_level"], change)

    def test_spoken_counts_keep_past_observations_separate_from_future_rolls(self):
        from stronghold.analysis_partial import partial_analysis_text
        results = [(SHOP_NAME, calculate_shop_odds(SampleStore(), operator="空弦", level=3,
                    banned_covenants=[], rows=20, missed_rows=n)) for n in (0, 11)]
        for q in ("三本十一排没见空弦，按满库存再刷二十排会过半吗？",
                  "空弦，三本前十一排没见，后面20排呢？", "三本前 11 排没见空弦，之后看 20 排。"):
            context = shop_followup_context(q, (), {"空弦"})
            self.assertEqual(context["row_scenarios"], {(20, 11)})
            self.assertTrue(shop_request_gap(q, results[:1], {"空弦"}))
            self.assertFalse(shop_request_gap(q, results, {"空弦"}, answer="十一排没见，再刷20排有49.55%。"))
            for text in (partial_analysis_text("超时", results, shop_context=context),
                         conditional_shop_table(context, results).summary):
                self.assertIn("49.55%", text)
                self.assertNotIn("74.43%", text)
        other = shop_followup_context("五本前二十三排没见到佩佩，升六本再看十二排呢？", (), {"佩佩"})
        self.assertEqual((other["row_scenarios"], other["observed_level"], other["levels"]),
                         ({(12, 23)}, 5, {6}))
        seen = shop_followup_context("五本第十九排第一次见到佩佩，接着看两排呢？", (), {"佩佩"})
        self.assertEqual((seen["first_hit_row"], seen["rows"]), (19, {2}))

    def test_probability_of_a_miss_does_not_establish_an_observation(self):
        for q in ("三本看十一排没出空弦的概率？", "前三十排没见到空弦的几率？"):
            context = shop_followup_context(q, (), {"空弦"})
            for k in ("missed_rows", "seen_rows", "first_hit_row", "hit_ambiguous", "row_scenarios"):
                self.assertFalse(context[k], (q, k))
        other = shop_followup_context("三本刷二十排，假设此前五排没出空弦", (), {"空弦"})
        self.assertEqual(other["missed_rows"], 5)

    def test_live_upgrade_changes_the_future_window_even_after_a_preview(self):
        from stronghold.question_edits import linked_question, linked_snapshot
        original = "终极模拟，三本前15排没见到空弦，按满库存再看10排至少出一次的概率？"
        new = "那升到四本再看8排呢？"
        snapshot = linked_snapshot(original, "换成五本看12排", "四本再刷6排")
        joined = linked_question(snapshot, new)
        context = shop_followup_context(joined, (), {"空弦"})
        self.assertEqual(context, shop_followup_context(new, (original,), {"空弦"}))
        self.assertEqual((context["observed_level"], context["levels"], context["row_scenarios"]),
                         (3, {4}, {(8, 15)}))
        results = [(SHOP_NAME, calculate_shop_odds(SampleStore(), operator="空弦", level=4,
                    banned_covenants=[], observed_level=3, rows=n, missed_rows=15)) for n in (10, 8)]
        self.assertTrue(shop_request_gap(joined, results[:1], {"空弦"}))
        self.assertFalse(shop_request_gap(joined, results, {"空弦"}))
        self.assertIn("24.39%", conditional_shop_table(context, results).summary)

    def test_only_corrected_stock_and_ban_assumptions_survive_an_interruption(self):
        from stronghold.analysis_partial import partial_analysis_text
        store = SampleStore()
        for new, taken, other in ((5, 1, 9), (4, 0, 3)):
            upgrade = "升到五本" if new == 5 else ""
            question = (f"四本，已买走{taken}张华法琳，队友占用{other}张同阶其他卡，"
                        f"先看5排没有华法琳，{upgrade}再看3排至少出一张的概率？")
            ctx = shop_followup_context(question, (), {"华法琳"})
            def result(occupied):
                return SHOP_NAME, calculate_shop_odds(
                    store, operator="华法琳", banned_covenants=[], observed_level=4, level=new,
                    taken_copies=taken, other_same_tier_taken=occupied, missed_rows=5, rows=3)
            old, good = result(0), result(other)
            expected = f"{good[1]['rows_only']:.2%}"
            stale = f"{old[1]['rows_only']:.2%}"
            self.assertNotEqual(expected, stale)
            for trials in ([old, good], [good, old]):
                table = conditional_shop_table(ctx, trials)
                self.assertIn(expected, table.summary)
                self.assertNotIn(stale, table.summary)
                summary = partial_analysis_text("超时", trials, shop_context=ctx)
                self.assertIn(expected, summary)
                self.assertNotIn(stale, summary)
                self.assertIn(f"同阶其他卡已占用{other}张", summary)
                self.assertNotIn("其余卡满库存", summary)
            no_match = partial_analysis_text("超时", [good], shop_context=dict(ctx, bans={"维多利亚"}))
            self.assertIn("条件不符", no_match)
            self.assertNotIn(expected, no_match)
            independent = partial_analysis_text("超时", [old, good])
            self.assertIn(expected, independent)
            self.assertIn(stale, independent)
            self.assertIn("其余卡满库存", independent)

    def test_repaired_window_replaces_wrong_history_in_the_report_and_partial_reply(self):
        from stronghold.analysis_partial import partial_analysis_text
        q = "四本已看15排没见到佩佩，升到五本再看10排，至少见到一张的概率？"
        context = shop_followup_context(q, (), {"佩佩"})
        def result(past):
            return SHOP_NAME, calculate_shop_odds(
                SampleStore(), operator="佩佩", banned_covenants=[], rows=10, level=5,
                observed_level=past, missed_rows=15)
        wrong, right = result(5), result(4)
        self.assertIsNone(conditional_shop_table(context, [wrong]))
        for trials in ([wrong, right], [right, wrong]):
            table = conditional_shop_table(context, trials)
            self.assertIn("4 本", table.tables[0]["title"])
            self.assertIn("5 本", table.tables[0]["title"])
            self.assertIn("16.88%", table.summary)
            self.assertNotIn("11.82%", table.summary)
            partial = partial_analysis_text("超时", trials, shop_context=context)
            self.assertIn("此前4本15排未中", partial)
            self.assertIn("后续5本", partial)
            self.assertIn("16.88%", partial)
            self.assertNotIn("11.82%", partial)
        unrelated = ("search_reference", {"matches": [{"subject": "领袖", "text": "生命值"}]})
        failed = partial_analysis_text("超时", [wrong, unrelated], shop_context=context)
        self.assertIn("条件不符", failed)
        self.assertNotIn("11.82%", failed)
        self.assertNotIn("生命值", failed)
        known = partial_analysis_text("超时", [right], shop_context=dict(context, target_retained=True))
        self.assertIn("已知留池", known)
        self.assertIn("33.76%", known)
        self.assertNotIn("16.88%", known)

    def test_eligibility_change_is_not_a_stock_only_comparison(self):
        q = "四本先看5排没有空弦，然后看3排至少出一张空弦的概率？"
        result = calculate_shop_odds(
            SampleStore(), operator="空弦", banned_covenants=[], level=4, rows=3, missed_rows=5
        )
        result["retained_given_misses"] = 0.72

        def gap(sentence):
            return shop_request_gap(
                q,
                [(SHOP_NAME, result)],
                {"空弦"},
                answer=f"前5排未中，后3排概率为{result['rows_only']:.2%}。" + sentence,
            )

        self.assertIn("留池", gap("同行拿走空弦本体，会减少剩余空弦并降低命中。"))
        self.assertFalse(gap("在已知留池的同一局里，同行拿走空弦本体会降低命中。"))

    def test_proposed_pool_route_when_shop_is_required(self):
        pool = AnalysisIntent(Work.POOL, "L1", False, False, False, False, False, False, False, False, None)
        for q in [
            "四本先看5排没有甲，然后看3排至少出一张甲的概率？同行也会买牌。",
            "五本前四排没见到，后两排见到的概率？",
            "再 D 3 下能出的概率",
        ]:
            self.assertIs(checked_intent(q, pool).work, Work.SHOP)
        for q in [
            "前排站谁能提高命中率",
            "四本有哪些人留池",
            "只问留池概率，不看商店后3排",
            "在四本剩余干员里按留池概率排行，前3名是谁？",
        ]:
            self.assertIs(checked_intent(q, pool).work, Work.POOL)

    def test_known_target_and_other_copies(self):
        q = "四本，已买走2张空弦，队友占用5张同阶其他卡，先看5排没有空弦，再看3排至少出一张的概率？"
        context = shop_followup_context(q, (), {"空弦"})
        self.assertEqual(context["taken_copies"], 2)
        self.assertEqual(context["other_same_tier_taken"], 5)
        self.assertEqual(context["row_scenarios"], {(3, 5)})
        store = SampleStore()

        def sample(taken, m):
            return SHOP_NAME, calculate_shop_odds(
                store,
                operator="空弦",
                banned_covenants=[],
                level=4,
                rows=3,
                missed_rows=m,
                taken_copies=taken,
                other_same_tier_taken=5,
            )

        good = sample(2, 5)
        table = conditional_shop_table(context, [sample(0, 5), sample(2, 0), good])
        self.assertEqual(
            table.tables[0]["rows"],
            [["2", "5", "100.00%", f"{good[1]['next_row']:.2%}", f"{good[1]['rows_only']:.2%}"]],
        )
        self.assertTrue(
            shop_request_gap(
                q, [good], {"空弦"}, answer="同阶库存固定，前5排没中，连同此前5排共8排至少一出约19.85%。"
            )
        )
        self.assertIn(
            "没有目标",
            shop_request_gap(
                q,
                [good],
                {"空弦"},
                answer=f"前5排未中，目标0张、同阶其他5张，后3排约{good[1]['rows_only']:.2%}。",
            ),
        )
        self.assertIn(
            "核对对应行",
            shop_request_gap(q, [good], {"空弦"}, answer="前5排未中，目标2张、同阶其他5张，后3排约99.99%。"),
        )
        self.assertFalse(
            shop_request_gap(
                q,
                [good],
                {"空弦"},
                answer=f"同阶库存固定，前5排未中，后3排概率为{good[1]['rows_only']:.2%}。",
            )
        )
        self.assertFalse(
            shop_request_gap(
                q,
                [good],
                {"空弦"},
                answer=f"同阶库存固定，前5排没有空弦，后3排累计命中率为{good[1]['rows_only']:.2%}。",
            )
        )


class ShopVerdictReplay(unittest.IsolatedAsyncioTestCase):
    async def test_review_answered_report_and_keep_disputed_claim_behind_the_observation(self):
        import json
        from stronghold.assistant import Assistant
        from stronghold.report_layout import capture_report
        from stronghold.routing import TopicRouter
        from tests.test_assistant import TracingProvider
        from tests.test_metric_routing import call, reply
        from tests.test_route_paths import response

        store = SampleStore()
        store.operator_names = lambda: ["空弦"]
        for corrected in (False, True):
            def draft(verdict):
                return reply(json.dumps(dict(title="再刷的把握", conditions=[], completion="answered", blocks=[],
                    conclusion=verdict + "。三本前11排没出空弦，按满库存再看20排有49.55%。"), ensure_ascii=False))
            model = TracingProvider([call(SHOP_NAME, operator="空弦", level=3, missed_rows=11, rows=20,
                                          banned_covenants=[]), draft("能过半"), draft("未过半" if corrected else "能过半")])
            router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["shop"])]))
            self.addAsyncCleanup(router.aclose)
            bot = Assistant(model, store, router=router, require_numeric_workflow=True, public_search=False)
            with capture_report(True) as report:
                await bot.answer("三本前十一排没见空弦，接着看二十排至少中一张概率过半吗？", "group", "user")
            self.assertEqual(len(model.requests), 3)
            self.assertIn("49.55%，低于 50%", model.requests[-1]["instructions"])
            if corrected:
                self.assertTrue(report.conclusion.startswith("未过半"))
                self.assertNotIn("待核对的判断", str(report.layout))
            else:
                self.assertIn("49.55%，低于 50%", report.conclusion)
                self.assertIn("待核对的判断 · 能过半", str(report.layout))
