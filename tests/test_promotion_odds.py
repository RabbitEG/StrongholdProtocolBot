"""A fixed number of promotion rewards is a different event from refreshing the shop."""
import json
from math import comb
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant, run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.ban_questions import is_shop_acquisition_query, shop_acquisition_request
from stronghold.operator_aliases import OperatorAliases
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_data import record_calculation
from stronghold.report_layout import capture_report, compose_report, text_report
from stronghold.routing import TopicRouter
from stronghold.shop_history import promotion_window
from stronghold.shop_probability import SHOP_NAME, calculate_shop_odds, shop_followup_context, shop_request_gap
from tests.test_assistant import SampleStore, TracingProvider
from tests.test_route_paths import response


class PromotionOdds(unittest.TestCase):
    def test_drawn_names_and_complementary_seats_are_distinct(self):
        with match_scope("GCSF"):
            result = calculate_shop_odds(SampleStore(), operator="空弦", level=2, rows=0, offers=7)
        draw = result["offer_draw"]
        n = draw["names"]
        self.assertEqual((draw["other_names"], draw["unshown"]), (n-1, n-3))
        self.assertEqual(draw["missed_sets"], comb(n-1, 3))
        self.assertAlmostEqual((draw["missed_sets"]/draw["all_sets"])**7, result["offers_miss"])
        with capture_report(True) as report:
            record_calculation(SHOP_NAME, result)
            record_calculation("lookup_ban_pool", dict(individual=dict(name="空弦", retained=dict(
                mass_numerator=1, mass_denominator=1, probability=1))))
        sections = compose_report(report, "晋升", "结果", [])[2]
        self.assertTrue(next(x for x in sections if x.get("retention_target"))["appendix"])
        body = text_report(report, "结果")
        self.assertNotIn("留池概率", body)
        self.assertIn("留池概率", text_report(report, "结果", details=True))
        self.assertIn(f"C({n-1}, 3)", body)
        self.assertIn(f"({n-3} ÷ {n})^7", body)
        self.assertIn("至少出现一次", body)

    def test_counted_rewards_do_not_use_ordinary_shortcut(self):
        aliases = OperatorAliases(["空弦", "华法琳"])
        for question, level, count in (
            ("五本碰了10次，一直没见到缪缪的概率是多少？", 5, 10),
            ("３本连碰了 １２ 次都没出华法琳的几率？", 3, 12),
            ("二本碰两次至少看到一次空弦的概率？", 2, 2),
            ("六本十一次晋升奖励都没见到目标的概率", 6, 11),
            ("4本升精奖励三次拿到目标的概率", 4, 3),
            ("三本连碰六回没见华法琳，这正常吗？", 3, 6),
            ("四本八回晋升三选一，抽到目标有几成机会？", 4, 8),
            ("2本碰过五次还没见人，算多背？", 2, 5),
        ):
            with self.subTest(question=question):
                self.assertTrue(is_shop_acquisition_query(question))
                self.assertIsNone(shop_acquisition_request(question, aliases))
                context = shop_followup_context(question, (), {"空弦", "华法琳"})
                self.assertEqual((context["promotion_level"], context["offers"]), (level, count))
                self.assertEqual(context["rows"], {0})
                self.assertFalse(context["missed_rows"])

    def test_ordinary_mixed_and_conditional_questions(self):
        q = "三本刷新12次看到空弦的概率？"
        self.assertEqual(shop_acquisition_request(q, OperatorAliases(["空弦"])).paid_refreshes, 12)
        for question in (q, "五本商店碰到缪尔赛思的概率？", "五本碰运气刷十次没找到的概率？",
                         "三本碰三回合的概率？", "二本搜了五排又碰六回，没出正常吗？",
                         "三本碰六回都没见，下回见到有几成？", "三本碰过两回然后升本要多少？",
                         "五本微尘碰撞十次的概率", "五本碰零次没出的概率", "五本碰151次没出的概率",
                         "五本对战碰十次能赢的概率", "五本碰三次没出，再碰一次见到的概率？",
                         "三本刷五次加碰两次拿到华法琳的概率", "四本不碰三次，刷新两次的概率",
                         "四本搜了三次再碰两次见到的概率", "五本碰三次没出，下次找到的几率"):
            self.assertIsNone(promotion_window(question), question)

    def test_previous_observations_survive_a_change_of_plan(self):
        prior = ("四本前五排没见缪尔赛思，再刷三排的概率？",)
        context = shop_followup_context("改成五本碰两次没找到她的概率？", prior, {"缪尔赛思"})
        self.assertEqual((context["observed_level"], context["missed_rows"]), (4, 5))
        self.assertEqual((context["promotion_level"], context["offers"], context["rows"]), (5, 2, {0}))

    def test_right_target_level_and_event_must_match_one_result(self):
        name = "缪尔赛思"
        q = "五本碰了10次都没抽到缪尔赛思的概率呢？"

        def calc(**changes):
            args = dict(level=5, operator=name, rows=0, offers=10)
            return SHOP_NAME, calculate_shop_odds(SampleStore(), **(args | changes))

        with match_scope("FMYB"):
            correct = calc()
            result = correct[1]
            self.assertEqual(result["reward_tier"], 6)
            self.assertEqual(result["next_row"], 0)
            self.assertAlmostEqual(result["next_offer"], 3 / 14)
            self.assertAlmostEqual(result["offers_miss"], (11 / 14)**10)
            self.assertAlmostEqual(result["offers_only"] + result["offers_miss"], 1)
            capped = calc(level=6, offers=150)[1]
            self.assertEqual(capped["reward_tier"], 6)
            self.assertGreater(capped["offers_miss"], 0)
            self.assertAlmostEqual(capped["offers_miss"] / (11 / 14)**150, 1)
            wrong = [calc(rows=10, offers=0), calc(offers=9), calc(offers=0, missed_offers=10),
                     calc(promotion_level=4), calc(operator="空弦"), calc(rows=1)]
            self.assertTrue(shop_request_gap(q, wrong, {name}))
            self.assertIn("8.97%", shop_request_gap(q, [correct], {name}, answer="普通商店没出概率100%。"))
            self.assertFalse(shop_request_gap(q, [correct], {name}, answer="晋升奖励均未出现约8.97%。"))

    def test_cli_calculator_resolves_its_local_store(self):
        data = run_local_tool(SHOP_NAME,dict(operator="华法琳",level=3,rows=0,offers=2,banned_covenants=[]))
        self.assertEqual(data["reward_tier"],4)
        self.assertAlmostEqual(data["offers_miss"]+data["offers_only"],1)

    def test_roster_is_fixed_across_rewards(self):
        result = calculate_shop_odds(SampleStore(), operator="华法琳", level=3, rows=0,
                                     offers=5, banned_covenants=[])
        sizes = result["tier_size_weights_if_retained"]
        self.assertNotIn("offer_draw", result)
        retained = result["prior_retained"]
        conditional = sum(weight * (1 - 3 / n)**5 for n, weight in sizes.items()) / sum(sizes.values())
        self.assertAlmostEqual(result["offers_miss_if_retained"], conditional)
        self.assertAlmostEqual(result["offers_only_if_retained"], 1 - conditional)
        self.assertAlmostEqual(result["offers_miss"], 1 - retained + retained * conditional)
        self.assertNotAlmostEqual(result["offers_miss"], (1 - result["next_offer"])**5)


    def test_known_retention_does_not_use_the_pool_mixture(self):
        name = "华法琳"
        q = "已知华法琳留池，三本碰五次都没有命中的概率？"
        result = calculate_shop_odds(SampleStore(), operator=name, level=3, rows=0, offers=5, banned_covenants=[])
        measured = [(SHOP_NAME,result)]
        correct = f"{result['offers_miss_if_retained']:.2%}"
        mixed = f"{result['offers_miss']:.2%}"
        self.assertNotEqual(correct,mixed)
        self.assertIn(correct,shop_request_gap(q,measured,{name},answer="全未中"+mixed))
        self.assertFalse(shop_request_gap(q,measured,{name},answer="全未中"+correct))


class PromotionReplay(unittest.IsolatedAsyncioTestCase):
    async def test_answered_pool_only_draft_is_reviewed(self):
        name = "缪尔赛思"
        store = SampleStore()
        store.operator_names = lambda: [name]
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["pool"])]))
        self.addAsyncCleanup(router.aclose)

        def call(tool, key, **args):
            return ModelTurn("", [ToolCall(tool, json.dumps(args), key)], [])

        def draft(text):
            return ModelTurn(json.dumps(dict(completion="answered", conclusion=text, answer=text)), [], [])

        provider = TracingProvider([
            call("lookup_ban_pool", "pool", query={"metric": {"operators": {"names": [name]}}}),
            draft("普通五本商店刷新十次均未出现的概率为100%。"),
            call(SHOP_NAME, "rewards", level=5, operator=name, offers=10, rows=0),
            draft("按社区满库存模型，五本碰十次即十次六阶晋升奖励，均未见缪尔赛思约8.97%。"),
        ])
        app = Assistant(provider, store, router=router, public_search=False, require_numeric_workflow=True)
        with capture_answer_receipt() as receipt, match_scope("FMYB"):
            reply = await app.answer("五本碰了10次，一直没见到缪缪的概率是多少？", "g", "a")
        self.assertIn("offers=10", provider.requests[0]["instructions"])
        self.assertIn("尚未核实这组晋升奖励", provider.requests[2]["instructions"])
        self.assertIn("8.97%", reply)
        self.assertNotIn("100%", reply)
        self.assertIn("verified_answer", [e["stage"] for e in receipt.trace], receipt.trace)
