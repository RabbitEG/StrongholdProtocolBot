"""The current row is observed and a subsequent row may contain both kinds."""
from collections import Counter
from fractions import Fraction
from itertools import product
from math import nextafter
import json
import unittest

from stronghold import methods
from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.ban_questions import shop_acquisition_request
from stronghold.operator_aliases import OperatorAliases
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.shop_budget import NAME, Window, _priority, plan_shop_budget


CHOICES = ["初雪", "凛御银灰", "哈洛德", "圣聆初雪", "极光", "雪猎"]


def solve(**changes):
    return plan_shop_budget(**{**dict(alternatives=CHOICES, preferred=["初雪"], ban_code="MATK",
                                     level=6, budget=10, offers=["哈洛德"]), **changes})


class ShopPriority(unittest.TestCase):
    def test_switch_before_the_chance_of_filling_the_slot_falls_below_goal(self):
        with match_scope("MATK"):
            answer = run_local_tool(NAME, dict(level=6, budget=10, alternatives=CHOICES,
                                               preferred=["初雪"], offers=["哈洛德"]))
        self.assertEqual(answer, solve())
        json.dumps(answer, allow_nan=False)
        p = answer["priority"]
        self.assertEqual((p["action"], p["backup_now"]), ("继续刷", ["哈洛德"]))
        rec = p["recommended"]
        self.assertEqual((rec["only_first"],rec["accept_from"]), (3,4))
        self.assertEqual(p["limit"],rec)
        self.assertEqual(p["one_more"]["only_first"],4)
        self.assertTrue(rec["meets_goal"])
        self.assertFalse(p["one_more"]["meets_goal"])
        self.assertAlmostEqual(rec["preferred"],.3782290690395887)
        self.assertAlmostEqual(rec["backup"],.4430351261822815)
        self.assertAlmostEqual(rec["bought"],1-(2112/2148)**15*(1988/2148)**15*(2020/2148)**5)
        self.assertAlmostEqual(p["one_more"]["bought"],.75812041)
        self.assertAlmostEqual(p["immediate"]["bought"],answer["current"]["buy_probability"])
        self.assertAlmostEqual(p["exclusive"]["preferred"],1-(2112/2148)**35)
        self.assertEqual(p["exclusive"]["backup"],0)
        table, old = build_components(NAME,answer)
        self.assertEqual(len(table["rows"]),4)
        self.assertIn("82.13%",str(table))
        self.assertIn("75.81%",str(table))
        self.assertIn("第 4 排起",table["note"])
        self.assertIn("92.79%",str(old))

    def test_known_row_costs_no_refresh_and_is_not_another_random_row(self):
        fixed = solve(budget=7)["priority"]
        self.assertEqual(fixed["action"],"买替补")
        self.assertIsNone(fixed["recommended"])
        self.assertIsNone(fixed["one_more"])
        self.assertAlmostEqual(fixed["immediate"]["bought"],1-(1988/2148)**15*(2020/2148)**5)
        self.assertEqual(solve(budget=7,offers=[])["priority"]["action"],"达不到目标")
        p = solve(budget=3,offers=["初雪","哈洛德"])["priority"]
        self.assertEqual(p["action"],"买首选")
        self.assertEqual(p["immediate"]["bought"],0)
        self.assertEqual(p["last_useful"],0)
        self.assertEqual(solve(budget=2,offers=["初雪"])["priority"]["action"],"达不到目标")
        self.assertEqual(solve(offers=["初雪"])["priority"]["recommended"], solve()["priority"]["recommended"])

    def test_last_purchase_window_never_throw_away_a_free_fallback(self):
        for preferred, end in [(["初雪"],7),(["凛御银灰","圣聆初雪"],6)]:
            p = solve(preferred=preferred,confidence=.1)["priority"]
            self.assertEqual((p["last_preferred"],p["last_useful"]), (end,7))
            self.assertEqual(p["limit"]["only_first"],7)
            self.assertIsNone(p["one_more"])
            self.assertEqual(p["recommended"]["accept_from"],end)
            self.assertAlmostEqual(p["recommended"]["preferred"],p["exclusive"]["preferred"])
            self.assertGreater(p["recommended"]["bought"],p["exclusive"]["bought"])

    def test_out_of_stock_or_blocked_favourite_does_not_delay_backup(self):
        for changes in (dict(taken={"初雪":36}), dict(preferred=["酒神"], alternatives=["酒神","哈洛德"]),
                        dict(preferred=["魔王"], alternatives=["魔王","哈洛德"],level=4)):
            p = solve(**changes,confidence=.01)["priority"]
            self.assertEqual(p["action"],"买替补")
            self.assertEqual(p["last_preferred"],0)
            self.assertEqual(p["recommended"]["only_first"],0)
            self.assertEqual(p["immediate"]["preferred"],0)
        r = solve(taken={n:100 for n in CHOICES},offers=[])
        self.assertEqual(r["priority"]["immediate"]["miss"],1)
        self.assertIsNone(r["priority"]["limit"])
        self.assertIn("到不了",str(build_components(NAME,r)))

    def test_no_fake_certainty_or_exhaustion_of_large_budgets(self):
        p = solve(confidence=1,budget=1000000,free_refreshes=10000)["priority"]
        self.assertFalse(p["immediate"]["certain"])
        self.assertFalse(p["exclusive"]["meets_goal"])
        self.assertIsNone(p["limit"])
        self.assertEqual(p["action"],"买替补")
        self.assertEqual(p["last_useful"],1009997)
        self.assertIn("miss",p["exclusive"]["possible"])
        table = build_components(NAME,solve(confidence=1,budget=1000000,free_refreshes=10000))[0]
        self.assertIn("<0.01%",str(table))
        self.assertIn(">99.99%",str(table))

    def test_preference_must_be_a_nonempty_proper_subset(self):
        for change in (dict(preferred=[]),dict(preferred=CHOICES),dict(preferred=["魔王"]),
                       dict(preferred=["初雪","初雪"]),dict(budget=None),dict(offers=["魔王"]),
                       dict(offers=["哈洛德","哈洛德"]),dict(offers=CHOICES),dict(offers=["哈洛德"],preferred=None),
                       dict(offers=["初雪"],taken={"初雪":36}),dict(offers="初雪"),dict(confidence=True)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                solve(**change)

    def test_exact_threshold_and_free_refresh_before_paid_row(self):
        w = Window(4, Counter({1:2}), 1, 1, 1)
        details = {n:dict(price=1,copies=1) for n in ("X","Y")}
        def switch(goal):
            return _priority(w,2,details,["X"],[],goal)
        # X only first, then X or Y. Missing both has chance 3/4 * 1/2.
        self.assertEqual(switch(.625)["limit"]["only_first"],1)
        self.assertEqual(switch(nextafter(.625,1))["limit"]["only_first"],0)
        self.assertIsNone(switch(nextafter(.75,1))["limit"])
        certain = _priority(Window(2,Counter({1:2}),1,1,1),2,details,["X"],[],1)
        self.assertTrue(certain["recommended"]["certain"])
        self.assertEqual(certain["limit"]["only_first"],1)

    def test_exhaustive_slot_sequences_repeat_prices_and_mixed_rows(self):
        # Enumerate independent slots including the same name twice in one reveal.
        items = ["A","B","C","other"]
        costs = {"A":3,"B":2,"C":3}
        w = Window(4,Counter(costs.values()),2,1,1)
        details = {name:dict(price=price,copies=1) for name,price in costs.items()}
        for preferred in (["A"],["B"],["A","B"]):
            tally = [Counter() for _ in range(4)]
            for sequence in product(items,repeat=6):
                rows = [set(sequence[2*i:2*i+2]) for i in range(3)]
                for k,counts in enumerate(tally):
                    for i,row in enumerate(rows):
                        usable = [n for n in row if costs.get(n,99) <= 4-i]
                        if any(n in preferred for n in usable):
                            counts["preferred"]+=1
                            break
                        if i>=k and usable:
                            counts["backup"]+=1
                            break
                    else:
                        counts["miss"]+=1
            for threshold in (.25,.5,.75,.9,.95,.99,1):
                p = _priority(w,4,details,preferred,[],threshold)
                legal = [k for k,z in enumerate(tally) if 1-Fraction(z["miss"],4**6)>=Fraction(str(threshold))]
                self.assertEqual(p["limit"] and p["limit"]["only_first"], max(legal,default=None))
                for label in ("immediate","exclusive","recommended","limit","one_more"):
                    outcome = p[label]
                    if outcome is None:
                        continue
                    for bucket in ("preferred","backup","miss"):
                        self.assertAlmostEqual(outcome[bucket],tally[outcome["only_first"]][bucket]/4**6)

    def test_single_target_shortcut_does_not_hide_preference(self):
        aliases = OperatorAliases(CHOICES)
        for q in ("六本买到初雪的概率多少，首选初雪，哈洛德也行，何时收替补？",
                  "六本刷到初雪的概率，拿不到就凑合用哈洛德，几排开始收替补？",
                  "六本刷5次买到初雪的概率？首选初雪，备选极光。"):
            self.assertIsNone(shop_acquisition_request(q,aliases))
        self.assertEqual(shop_acquisition_request("六本刷5次买到初雪的概率？",aliases).operator,"初雪")

    def test_help_method_and_ordinary_budget_are_separate(self):
        simple = solve(preferred=None,offers=None)
        self.assertNotIn("priority",simple)
        self.assertEqual(len(build_components(NAME,simple)),1)
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn("第几排开始收替补",help_text(scheme,topic="ask"))
        cards = methods.recommend("首选初雪，第几排开始收替补",dict(patch="1.0.1",season="卫戍协议·规程",sequence="Ⅰ"),{NAME})
        self.assertEqual([c.tool for c in cards],[NAME])
        self.assertIn("preferred",cards[0].guide)
