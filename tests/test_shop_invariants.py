"""Regression checks for conditions that change the ordinary shop."""
import unittest

from stronghold.ban_questions import ShopAcquisitionRequest, shop_acquisition_request
from stronghold.operator_aliases import OperatorAliases
from stronghold.pool_state import snapshot
from stronghold.shop_probability import (
    SHOP_NAME, _shop_odds, _taken_count, answer_shop_acquisition, calculate_shop_odds, shop_followup_context, shop_gap, shop_request_gap, stock_question,
)
from tests.test_assistant import SampleStore


class ShopConditions(unittest.TestCase):
    def setUp(self):
        self.aliases = OperatorAliases(row["name"] for row in snapshot()["operators"])
        self.store = SampleStore()

    def test_taken_stock_never_uses_full_stock_shortcut(self):
        for phrase, count in (
            ("拿走了13张", 13), ("拿了十三张", 13), ("持有二十三张", 23),
            ("队友拿到十张", 10), ("已经拿到三张", 3), ("买走两张", 2),
            ("有2张被拿走", 2), ("有两张被队友买走", 2),
        ):
            question = f"四本已经{phrase}空弦，平均刷新多少下能看到空弦"
            with self.subTest(question=question):
                self.assertIsNone(shop_acquisition_request(question, self.aliases))
                self.assertTrue(stock_question(question))
                self.assertEqual(_taken_count(question), count)

    def test_purchase_goal_is_not_existing_stock(self):
        question = "三本想拿到3张空弦，平均刷几面？"
        self.assertIsNone(_taken_count(question))
        self.assertFalse(stock_question(question))

    def test_chinese_stock_count_requires_matching_computation(self):
        question = "三本已经拿走十三张空弦，平均刷新多少下能看到空弦？"
        args = dict(operator="空弦", level=3, banned_covenants=[])
        full = calculate_shop_odds(self.store, **args)
        remaining = calculate_shop_odds(self.store, **args, taken_copies=13)
        good = f'平均 {remaining["mean_rows_if_obtainable"]:.2f} 排'
        self.assertTrue(shop_gap(question, good, full["stock"], [(SHOP_NAME, full)], {"空弦"}))
        self.assertFalse(shop_gap(question, good, remaining["stock"], [(SHOP_NAME, remaining)], {"空弦"}))

    def test_unconditional_and_retained_rates_report_distinct_conditions(self):
        req = ShopAcquisitionRequest("空弦", shop_level=3, average=True)
        odds = _shop_odds(self.store, req)
        result = calculate_shop_odds(self.store, operator="空弦", level=3, banned_covenants=[])
        self.assertLess(result["prior_retained"], 1)
        report = answer_shop_acquisition(self.store, req)
        body = "\n".join(report.analysis)
        conditional_rate = result["next_row"] / result["prior_retained"]
        self.assertIn(f"{conditional_rate:.2%}", body)
        self.assertIn(f'{result["next_row"]:.2%}', body)
        self.assertIn("无条件等待期望为无穷大", body)
        self.assertIn(f"{odds.expected_rows(3):.1f} 排", report.conclusion)

    def test_probability_after_miss_is_bayes_weighted(self):
        args = dict(operator="空弦", level=3, banned_covenants=[])
        first = calculate_shop_odds(self.store, **args, rows=1)
        two = calculate_shop_odds(self.store, **args, rows=2)
        after = calculate_shop_odds(self.store, **args, rows=1, missed_rows=1)
        self.assertAlmostEqual(after["next_row"],
                               (two["rows_only"] - first["next_row"]) / (1 - first["next_row"]))

    def test_unknown_bans_must_not_be_presented_as_no_bans(self):
        q = "空弦已经有2张被拿走。四本手动刷新5次，不算免费排，至少出一张空弦的概率？"
        r = calculate_shop_odds(self.store, operator="空弦", level=4, rows=5, taken_copies=2,
                                banned_covenants=[])
        self.assertAlmostEqual(r["rows_only"], .39572568422844545)
        def gap(a):
            return shop_request_gap(q, [(SHOP_NAME,r)], {"空弦"}, answer=a)
        self.assertTrue(gap("没有盟约禁用时的结果为39.57%。"))
        self.assertTrue(gap("未禁任何盟约，39.57%。"))
        self.assertFalse(gap("没有提供禁用名单，按可能的组合加权为39.57%。"))
        self.assertFalse(gap("并非没有盟约禁用。按可行组合加权为39.57%。"))
        self.assertTrue(gap("按可行组合加权为9.58%。"))
        self.assertTrue(shop_request_gap("Ban了远见，" + q, [(SHOP_NAME,r)], {"空弦"}))
        from stronghold.analysis_partial import partial_analysis_text
        text = partial_analysis_text("只保留已算数据", [(SHOP_NAME, r)])
        self.assertIn("39.57%", text)
        self.assertIn("按可行组合加权", text)

    def test_requested_target_level_and_refresh_count_use_same_result(self):
        question = "三本已经拿走十三张空弦，刷新10次看到空弦的概率是多少？"
        def calc(**kw):
            inputs = dict(operator="空弦", level=3, banned_covenants=[], taken_copies=13, rows=10)
            return (SHOP_NAME, calculate_shop_odds(self.store, **(inputs | kw)))
        for wrong in (calc(operator="华法琳", taken_copies=0), calc(level=4), calc(rows=5), calc(taken_copies=0)):
            with self.subTest(wrong=wrong[1]["inputs"]):
                self.assertTrue(shop_request_gap(question, [wrong], {"空弦"}))
        self.assertFalse(shop_request_gap(question, [calc()], {"空弦"}))
        self.assertFalse(shop_request_gap(question, [calc(rows=11)], {"空弦"}))
        self.assertTrue(shop_request_gap(question + "不算免费的一排", [calc(rows=11)], {"空弦"}))
        self.assertTrue(shop_request_gap(question + "算上免费的一排", [calc()], {"空弦"}))
        # Several individually correct pieces cannot jointly impersonate one valid computation.
        self.assertTrue(shop_request_gap(question, [calc(rows=5), calc(level=4)], {"空弦"}))

    def test_requested_total_rows_and_two_shop_levels(self):
        question = "三本和四本各看8排，找到空弦的概率"
        def calc(level, rows):
            return (SHOP_NAME, calculate_shop_odds(self.store, operator="空弦", level=level,
                                                  rows=rows, banned_covenants=[]))
        self.assertTrue(shop_request_gap(question, [calc(3, 8), calc(4, 4)], {"空弦"}))
        self.assertFalse(shop_request_gap(question, [calc(3, 8), calc(4, 8)], {"空弦"}))

    def test_upgrade_route_is_not_a_request_to_compare_both_levels(self):
        question = "从三本升到四本之后刷新10次抓到空弦的概率"
        result = (SHOP_NAME, calculate_shop_odds(self.store, operator="空弦", level=4,
                    rows=10, banned_covenants=[]))
        self.assertFalse(shop_request_gap(question, [result], {"空弦"}))


class ShopParameterReplay(unittest.IsolatedAsyncioTestCase):
    QUESTION = "三本刷新10次看到空弦的概率，同行也会买牌"

    @staticmethod
    def turn(**overrides):
        import json
        from stronghold.providers import ModelTurn, ToolCall
        args = dict(operator="空弦", level=3, banned_covenants=[], rows=10)
        args.update(overrides)
        return ModelTurn("", [ToolCall(SHOP_NAME, json.dumps(args, ensure_ascii=False), "shop")], [])

    async def replay(self, turns):
        import json
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.assistant import Assistant
        from stronghold.providers import ModelTurn
        from stronghold.routing import TopicRouter
        from tests.test_assistant import TracingProvider
        decision = ModelTurn(json.dumps({
            "topic": "stronghold", "profile": "mechanics", "work": "shop", "followup": False,
            "reference_id": None, "damage_model": "L1", "compare": False, "compare_targets": False,
            "sweep": False, "equal_damage": False, "all_leaders": False, "aggregate_leaders": False,
            "review_conditions": False,
        }), [], [])
        store = SampleStore()
        store.operator_names = lambda: ["空弦", "华法琳"]
        provider = TracingProvider(turns)
        router = TopicRouter(mode="model", model_primary=TracingProvider([decision]))
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(provider, store, public_search=False, require_numeric_workflow=True, router=router)
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer(self.QUESTION, "group", "member")
        return receipt, reply, provider

    async def test_wrong_parameters_then_repair(self):
        from stronghold.providers import ModelTurn
        number = calculate_shop_odds(SampleStore(), operator="空弦", level=3,
                                     banned_covenants=[], rows=10)["rows_only"]
        bad = ModelTurn("命中概率是50%。", [], [])
        good = ModelTurn(f"按满库存模型，三本看10排见到空弦的概率为{number:.2%}。同行买牌会改变概率。", [], [])
        for change in (dict(operator="华法琳"), dict(level=4), dict(rows=5)):
            with self.subTest(change=change):
                receipt, reply, provider = await self.replay([self.turn(**change), bad, self.turn(), good])
                self.assertIn("verified_answer", [x["stage"] for x in receipt.trace], (reply, receipt.trace))
                self.assertIn("商店计算未覆盖", provider.requests[2]["instructions"])
                self.assertIn(f"{number:.2%}", reply)

    async def test_unknown_bans_can_be_corrected_without_recomputing(self):
        from stronghold.providers import ModelTurn
        self.QUESTION = "空弦已经有2张被拿走，四本手动刷新5次不算免费排，至少出一张空弦的概率？"
        bad = ModelTurn("未禁任何盟约时，至少出现一次的概率为39.57%。", [], [])
        good = ModelTurn("禁用名单未知，按可能组合加权为39.57%。", [], [])
        receipt, reply, provider = await self.replay([self.turn(level=4, rows=5, taken_copies=2), bad, good])
        self.assertIn("按可能组合加权", reply)
        self.assertEqual(len(provider.requests), 3)
        self.assertEqual(sum(e.get("tool") == SHOP_NAME for e in receipt.trace), 1)

    async def test_wrong_parameters_cannot_be_verified_when_not_repaired(self):
        from stronghold.providers import ModelTurn
        bad = ModelTurn("三本刷新10次概率为50%。", [], [])
        for change in (dict(operator="华法琳"), dict(level=4), dict(rows=5)):
            with self.subTest(change=change):
                receipt, reply, provider = await self.replay([self.turn(**change), bad,
                    ModelTurn("部分完成，实算条件与题设不同。", [], [])])
                self.assertIn("商店计算未覆盖",provider.requests[2]["instructions"])
                self.assertTrue(receipt.failure)
                self.assertNotIn("verified_answer", [x["stage"] for x in receipt.trace], (reply, receipt.trace))
                self.assertNotIn("概率为50%", reply)


class ShopFollowupConditions(unittest.TestCase):
    previous = "Ban炎之后，四本已经拿走2张空弦，看五排找到空弦的概率？"

    @staticmethod
    def result(**changes):
        inputs = dict(operator="空弦", level=5, banned_covenants=["炎"], taken_copies=2, rows=5, missed_rows=0)
        return (SHOP_NAME, {"inputs": inputs | changes})

    def gap(self, question, *results, operators=frozenset({"空弦"}), answer=""):
        return shop_request_gap(question, list(results), operators, previous_question=self.previous, answer=answer)

    def test_inherit_ban_inventory_and_rows_but_change_level(self):
        question = "其它不变换成五本呢"
        self.assertFalse(self.gap(question, self.result()))
        for wrong in (self.result(level=4), self.result(taken_copies=0), self.result(banned_covenants=[]),
                      self.result(rows=1)):
            self.assertTrue(self.gap(question, wrong), wrong)

    def test_current_override_and_restart(self):
        self.assertFalse(self.gap("其它不变，换成已拿走3张空弦", self.result(level=4, taken_copies=3)))
        self.assertFalse(self.gap("其它不变换成华法琳", self.result(operator="华法琳", level=4, taken_copies=0),
                                  operators={"空弦", "华法琳"}))
        self.assertFalse(self.gap("重新开始，不继承前面条件，五本看2排",
                                  self.result(taken_copies=0, banned_covenants=[], rows=2)))

    def test_more_rolls_needs_correct_window_and_ambiguity_label(self):
        cumulative = self.result(level=4, rows=8)
        conditional = self.result(level=4, rows=3, missed_rows=5)
        wrong = self.result(level=4, rows=3, missed_rows=0)
        self.assertTrue(self.gap("那再刷三次呢", wrong))
        self.assertTrue(self.gap("那再刷三次呢", cumulative, answer="概率为50%。"))
        self.assertFalse(self.gap("那再刷三次呢", cumulative, answer="累计8排概率为50%。"))
        self.assertFalse(self.gap("那再刷三次呢", conditional, answer="此前没中后再刷3排概率为50%。"))
        self.assertTrue(self.gap("那再刷三次呢", conditional, answer="累计8排概率为50%。"))
        self.assertTrue(self.gap("那再刷三次呢", cumulative, answer="此前没中后再刷3排概率为50%。"))
        self.assertTrue(self.gap("前面都没中，再刷三次呢", cumulative))
        self.assertFalse(self.gap("前面都没中，再刷三次呢", conditional))
        self.assertTrue(self.gap("累计再刷三次呢", conditional))
        self.assertFalse(self.gap("累计再刷三次呢", cumulative))

    def test_actual_parent_chain_inherits_latest_values(self):
        history = (self.previous, "其它不变换成五本呢")
        q = "那再刷三次呢"
        def gap(result, answer="累计8排概率"):
            return shop_request_gap(q, [result], {"空弦"}, previous_questions=history, answer=answer)
        self.assertFalse(gap(self.result(rows=8)))
        for wrong in (self.result(level=4, rows=8), self.result(taken_copies=0, rows=8),
                      self.result(banned_covenants=[], rows=8), self.result(rows=3)):
            self.assertTrue(gap(wrong), wrong)
        self.assertFalse(gap(self.result(rows=3, missed_rows=5), answer="此前没中后再刷3排"))
        self.assertTrue(gap(self.result(rows=3, missed_rows=5), answer="累计8排概率"))

    def test_real_chain_applies_overrides_and_reset(self):
        chain = (self.previous, "其它不变换成五本呢", "其它不变，换成已拿走3张空弦")
        self.assertFalse(shop_request_gap("其他不变换成六本", [self.result(level=6, taken_copies=3)],
                                         {"空弦"}, previous_questions=chain))
        self.assertTrue(shop_request_gap("其他不变换成六本", [self.result(level=6, taken_copies=2)],
                                        {"空弦"}, previous_questions=chain))
        chain += ("其它不变换成华法琳",)
        self.assertFalse(shop_request_gap("其它不变换成六本", [self.result(operator="华法琳", level=6, taken_copies=0)],
                                         {"空弦", "华法琳"}, previous_questions=chain))
        reset = chain + ("重新开始，三本看2排华法琳的概率",)
        context = shop_followup_context("其它不变换成六本", reset, {"空弦", "华法琳"})
        self.assertEqual(context["operator"], "华法琳")
        self.assertEqual(context["levels"], {6})
        self.assertEqual(context["rows"], {2})
        self.assertIsNone(context["bans"])
        self.assertIsNone(context["taken_copies"])

    def test_repeated_additional_refreshes(self):
        chain = (self.previous, "其它不变换成五本呢", "累计再刷三次")
        context = shop_followup_context("累计再刷两次", chain, {"空弦"})
        self.assertEqual(context["row_scenarios"], {(10, 0)})
        self.assertFalse(shop_request_gap("累计再刷两次", [self.result(rows=10)], {"空弦"}, previous_questions=chain))
        self.assertTrue(shop_request_gap("累计再刷两次", [self.result(rows=8)], {"空弦"}, previous_questions=chain))

    def test_known_ban_replacement_follows_the_parent_chain(self):
        chain = (self.previous, "其它不变，改为Ban远见之后算")
        self.assertFalse(shop_request_gap("其它不变换成五本",
            [self.result(banned_covenants=["远见"])], {"空弦"}, previous_questions=chain))
        self.assertTrue(shop_request_gap("其它不变换成五本",
            [self.result(banned_covenants=["炎"])], {"空弦"}, previous_questions=chain))

    def test_known_prior_misses_survive_followup_chain(self):
        chain = ("Ban炎之后，四本已经拿走2张空弦，已经看过五排都没中", "其它不变换成五本")
        q = "接下来再刷三次，概率呢"
        correct = self.result(rows=3, missed_rows=5)
        wrong = self.result(rows=8, missed_rows=0)
        self.assertFalse(shop_request_gap(q, [correct], {"空弦"}, previous_questions=chain,
                                          answer="前五排没中后再刷，概率为50%"))
        self.assertTrue(shop_request_gap(q, [wrong], {"空弦"}, previous_questions=chain,
                                         answer="前五排没中后再刷，概率为50%"))

    def test_unknown_bans_and_impossible_no_bans_are_distinct(self):
        unknown = "禁用名单未知，五本看五排空弦的概率"
        no_bans = "没有禁用任何盟约，五本看五排空弦的概率"
        result = self.result(banned_covenants=[], taken_copies=0)
        self.assertFalse(shop_request_gap(unknown, [result], {"空弦"}))
        self.assertIn("固定禁用位", shop_request_gap(no_bans, [result], {"空弦"}))

    def test_prior_misses_can_be_given_inline_or_override_an_earlier_assumption(self):
        for prefix in ("前五排没中", "已看5排没出", "已经刷了5次没中"):
            q = f"空弦四本{prefix}，再刷3次"
            for chain in ((), ("四本空弦，先看十排",)):
                with self.subTest(q=q,chain=chain):
                    state = shop_followup_context(q,chain,{"空弦"})
                    self.assertEqual(state["row_scenarios"],{(3,5)})
                    for rows,missed in ((3,5),(3,0),(8,0),(3,10)):
                        result = self.result(level=4,rows=rows,missed_rows=missed,banned_covenants=[])
                        gap = shop_request_gap(q,[result],{"空弦"},previous_questions=chain,
                                               answer="前五排没刷到后的条件概率为50%。")
                        self.assertEqual(bool(gap),(rows,missed)!=(3,5))
        self.assertEqual(shop_followup_context("四本空弦再刷三次",(),{"空弦"})["rows"], {3})

    def test_followup_rechecks_inherited_at_least_one_probability(self):
        previous = ("Ban炎之后，四本已经拿走2张空弦，看五排至少出一张的概率？",)
        result = calculate_shop_odds(SampleStore(), operator="空弦", level=5,
                                     banned_covenants=["炎"], taken_copies=2, rows=5)
        q = "其它不变换成五本呢"
        self.assertIn("rows_only", shop_request_gap(q, [(SHOP_NAME, result)], {"空弦"},
                                                previous_questions=previous, answer="概率为99.99%。"))
        self.assertFalse(shop_request_gap(q, [(SHOP_NAME, result)], {"空弦"},
                          previous_questions=previous, answer=f"概率为{result['rows_only']:.2%}。"))
        for change in ("其它不变换成五本，平均几排？", "其它不变换成五本，首次出货的分布？",
                       "其它不变换成五本，两人各看到的概率？"):
            self.assertNotIn("rows_only", shop_request_gap(change, [(SHOP_NAME, result)], {"空弦"},
                                                           previous_questions=previous, answer="99.99%"))


class ShopFollowupReplay(unittest.IsolatedAsyncioTestCase):
    async def test_three_question_parent_chain_rejects_lost_conditions(self):
        import json
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.assistant import Assistant
        from stronghold.providers import ModelTurn, ToolCall
        from stronghold.routing import Topic, TopicRouter
        from tests.test_assistant import TracingProvider
        history = (ShopFollowupConditions.previous, "其它不变换成五本呢")
        decision = ModelTurn(json.dumps(dict(topic="stronghold", profile="mechanics", work="shop", followup=True,
            reference_id=None, damage_model="L1", compare=False, compare_targets=False, sweep=False,
            equal_damage=False, all_leaders=False, aggregate_leaders=False, review_conditions=False)), [], [])
        def call(**kw):
            args = dict(operator="空弦", level=5, banned_covenants=["炎"], taken_copies=2, rows=8)
            args.update(kw)
            return ModelTurn("", [ToolCall(SHOP_NAME, json.dumps(args, ensure_ascii=False), "shop")], [])
        result = calculate_shop_odds(SampleStore(), operator="空弦", level=5,
                                     banned_covenants=["炎"], taken_copies=2, rows=8)
        answer = f"累计8排，估算为{result['rows_only']:.2%}。"
        provider = TracingProvider([call(banned_covenants=[], taken_copies=0),
                                    ModelTurn("累计8排，按满库存算。", [], []),
                                    call(), ModelTurn(answer, [], [])])
        store = SampleStore()
        store.operator_names = lambda: ["空弦", "华法琳"]
        router = TopicRouter(mode="model", model_primary=TracingProvider([decision]))
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(provider, store, router=router, public_search=False, require_numeric_workflow=True)
        conversation = assistant._conversation(("group", "member"))
        conversation.exchanges.append((Topic.STRONGHOLD, history[-1], "上一题已计算。"))
        conversation.local_questions = history
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer("那再刷三次呢", "group", "member")
        self.assertIn("verified_answer", [e["stage"] for e in receipt.trace], (reply, receipt.trace))
        self.assertEqual(len(provider.requests), 4)
        self.assertIn("已占用2张", provider.requests[2]["instructions"])
        self.assertIn("已知禁用炎", provider.requests[2]["instructions"])
        self.assertIn(answer, reply)

    async def test_wrong_inherited_conditions_are_repaired(self):
        import json
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.assistant import Assistant
        from stronghold.providers import ModelTurn, ToolCall
        from stronghold.routing import Topic, TopicRouter
        from tests.test_assistant import TracingProvider
        question = "其它不变换成五本呢"
        previous = ShopFollowupConditions.previous
        decision = ModelTurn(json.dumps(dict(topic="stronghold", profile="mechanics", work="shop", followup=True,
            reference_id=None, damage_model="L1", compare=False, compare_targets=False, sweep=False,
            equal_damage=False, all_leaders=False, aggregate_leaders=False, review_conditions=False)), [], [])
        def call(**kw):
            args = dict(operator="空弦", level=5, banned_covenants=["炎"], taken_copies=2, rows=5)
            args.update(kw)
            return ModelTurn("", [ToolCall(SHOP_NAME, json.dumps(args, ensure_ascii=False), "shop")], [])
        result = calculate_shop_odds(SampleStore(), operator="空弦", level=5,
                                     banned_covenants=["炎"], taken_copies=2, rows=5)
        answer = f"五本累计看5排，估算为{result['rows_only']:.2%}。"
        provider = TracingProvider([call(taken_copies=0), ModelTurn("按满库存估算。", [], []),
                                    call(), ModelTurn(answer, [], [])])
        store = SampleStore()
        store.operator_names = lambda: ["空弦", "华法琳"]
        router = TopicRouter(mode="model", model_primary=TracingProvider([decision]))
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(provider, store, router=router, public_search=False, require_numeric_workflow=True)
        assistant._conversation(("group", "member")).exchanges.append((Topic.STRONGHOLD, previous, "上一题已计算。"))
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer(question, "group", "member")
        self.assertIn("verified_answer", [e["stage"] for e in receipt.trace], (reply, receipt.trace))
        self.assertEqual(len(provider.requests), 4)
        self.assertIn("已占用2张", provider.requests[2]["instructions"])
        self.assertIn("已知禁用炎", provider.requests[2]["instructions"])
        self.assertIn(answer, reply)


if __name__ == "__main__":
    unittest.main()
