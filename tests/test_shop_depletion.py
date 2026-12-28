"""Regression tests for fixed shared stock and averaging conditional shop odds."""
import json
import unittest

from stronghold.providers import ModelTurn, ToolCall
from stronghold.analysis_partial import partial_analysis_text
from stronghold.shop_probability import SHOP_NAME, calculate_shop_odds, shop_gap, stock_question
from tests.test_assistant import SampleStore
from tests import test_shop_stock

QUESTION = "队友已拿走13张空弦，算一下四本和三本分别数学期望上刷几面能找到空弦"


def roll(level, count=13, **kwargs):
    return calculate_shop_odds(SampleStore(), operator="空弦", banned_covenants=[], level=level,
                               taken_copies=count, **kwargs)


class SharedStockTests(unittest.TestCase):
    def test_independent_ban_enumeration(self):
        # Independent enumeration of all 252 * 462 states, including the 95,256 retaining this card.
        for level, probability, mean in [(3, .07446139050379, 13.45149592025), (4, .06609741763006, 15.13880366813)]:
            result = roll(level)
            self.assertEqual(result["remaining_copies"], 23)
            self.assertAlmostEqual(result["next_row"], probability)
            self.assertAlmostEqual(result["mean_rows_unconditional"], mean)
            self.assertAlmostEqual(result["mean_rows_if_obtainable"], mean)
            self.assertEqual(result["retained_given_misses"], 1)
            self.assertEqual(sum(result["tier_size_weights_if_retained"].values()), 95256)
            self.assertNotAlmostEqual(mean, 1 / probability)

    def test_boundaries(self):
        full = roll(3, 0)
        self.assertAlmostEqual(full["mean_rows_if_obtainable"], 8.8252528693)
        self.assertIsNone(full["mean_rows_unconditional"])
        for count in (-1, 37, 2.5, True):
            with self.assertRaises(ValueError):
                roll(3, count)
        with self.assertRaises(ValueError):
            calculate_shop_odds(SampleStore(), operator="空弦", banned_covenants=["远见","精准"],
                                level=3, taken_copies=1)
        exhausted = roll(3, 36)
        self.assertEqual(exhausted["next_row"], 0)
        self.assertIsNone(exhausted["mean_rows_if_obtainable"])
        self.assertLess(roll(3, missed_rows=6)["next_row"], roll(3)["next_row"])
        self.assertEqual(roll(2)["next_row"], 0)
        with self.assertRaises(ValueError):
            roll(3, tier_draws=15)

    def test_coverage(self):
        self.assertTrue(stock_question(QUESTION))
        self.assertFalse(stock_question("三本想拿到3张空弦，平均刷几面？"))
        self.assertFalse(stock_question("我拿了两张装备，打三本敌人伤害多少"))
        a, b = roll(3), roll(4)
        def gap(answer, *rows):
            return shop_gap(QUESTION, answer, a["stock"], [(SHOP_NAME,r) for r in rows], {"空弦"})
        self.assertTrue(gap("三本13.2面，四本14.9面", roll(3,0), roll(4,0)))
        self.assertTrue(gap("三本13.45面", a))
        self.assertTrue(gap("三本13.2面，四本14.9面", a,b))
        self.assertFalse(gap("三本13.45面，四本15.14面", a,b))
        partial = partial_analysis_text("尚缺其他情况", [(SHOP_NAME, a), (SHOP_NAME, b)])
        for value in ("13.45面", "15.14面", "剩23张"):
            self.assertIn(value, partial)


class SharedStockReplay(unittest.IsolatedAsyncioTestCase):
    async def test_model_corrects_full_stock_in_one_batch(self):
        def request(n):
            return ModelTurn("",[ToolCall(SHOP_NAME, json.dumps(dict(operator="空弦", level=level,
                banned_covenants=[], taken_copies=n)), f"{level}-{n}") for level in (3,4)],[])
        receipt, reply, provider = await test_shop_stock.ShopReplyTest.run_reply(self, [
            request(0), ModelTurn("满库存每排期望为8.83和9.89。", [], []),
            request(13), ModelTurn("按社区模型，空弦每种36张，剩23张，三本平均13.45面，四本平均15.14面。", [], [])], QUESTION)
        self.assertIn("taken_copies", provider.requests[2]["instructions"])
        self.assertIn("verified_answer",[x["stage"] for x in receipt.trace])
        self.assertIn("15.14", reply)
