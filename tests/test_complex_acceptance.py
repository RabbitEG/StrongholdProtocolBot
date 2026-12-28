"""Regression checks for multi-event, multi-target analysis."""
from fractions import Fraction
import json
from pathlib import Path
import unittest

from stronghold.battle_conditions import requested_battle_conditions
from stronghold.battle_scope import ordered_references
from stronghold.battle_archive import battle_rows
from stronghold.report_layout import Report, accept_report_answer, capture_report, compose_report, parse_report_fields
from stronghold.routing import AnalysisIntent, Work, checked_intent
from stronghold.shop_probability import calculate_shop_odds
from stronghold.store import KnowledgeStore


class ComplexTests(unittest.TestCase):
    def test_roster_order_is_not_rank_order(self):
        q = "阵容按顺序是甲乙S2、丙S1、甲S1。"
        names = {"甲乙", "甲", "丙"}
        self.assertEqual(ordered_references(q + "列前两人占比", names), ("甲乙", "丙"))
        self.assertFalse(ordered_references(q + "列伤害排名前两人", names))
        self.assertFalse(ordered_references("甲乙和丙，前两位", names))

    def test_explicit_table_replaces_ambiguous_drafts_but_keeps_other_layers(self):
        table = dict(kind="table", title="甲 400 层", headers=["领袖", "方案"], rows=[["乙", "12"]])
        parts = {"battle-targets-old": table, "battle-targets-final": dict(table, rows=[["乙", "19"]]),
                 "battle-targets-other": dict(table, title="甲 500 层")}
        report = Report(components=parts, layout=[("battle-targets-final", "")])
        self.assertEqual(compose_report(report, "题目", "答复", ())[2],
                         [parts["battle-targets-final"], parts["battle-targets-other"]])
        report.layout.append(("battle-targets-old", ""))
        self.assertEqual(len(compose_report(report, "题目", "答复", ())[2]), 3)

    def test_one_extraneous_closing_character_does_not_expose_json(self):
        text = '{"title":"表","conclusion":"选择乙","blocks":[{"id":"fake","note":"1 } 2"}},{"note":"说明"}]}'
        with capture_report(True) as report:
            result = accept_report_answer(text, ())
            self.assertEqual(result, "选择乙\n\n1 } 2\n\n说明")
            self.assertEqual(report.layout, [("", "1 } 2"), ("", "说明")])
        self.assertFalse(parse_report_fields(text[:-7]))
        self.assertFalse(parse_report_fields(text + "garbage"))

    def test_counterfactual_can_turn_off_aura(self):
        for q in ("克莱门莎吃40灵巧与无覆盖对比", "克莱门莎吃40灵巧，精锐吃不到"):
            self.assertFalse(requested_battle_conditions(q, {"克莱门莎"}, None).agility)
        self.assertEqual(requested_battle_conditions("甲吃40灵巧", {"甲"}, None).agility, "甲")

    def test_shop_not_just_eligibility(self):
        intent = AnalysisIntent(Work.POOL, "L1", False, False, False, False, False, False, False, False, None)
        self.assertIs(checked_intent("她留池概率和四本普通商店每排概率各是多少", intent).work, Work.SHOP)
        self.assertIs(checked_intent("只看留池概率，不算商店每排", intent).work, Work.POOL)

    def test_shop_misses_condition_on_the_hidden_roster(self):
        store = KnowledgeStore("/nonexistent/stronghold-test.sqlite3")
        args = dict(operator="华法琳", banned_covenants=["精准", "不屈", "远见", "突袭", "坚守"], level=4)
        first = calculate_shop_odds(store, **args, offers=2, promotion_level=3)
        self.assertEqual(first["states"], 252)
        self.assertEqual(first["prior_retained"], 1)
        self.assertAlmostEqual(first["next_row"], 0.09245768225162972)
        self.assertAlmostEqual(first["mean_rows_unconditional"], 10.817482228482652)
        self.assertAlmostEqual(first["offers_only"], 1 - (Fraction(12,15)**2 + Fraction(13,16)**2)/2)
        posterior = calculate_shop_odds(store, **args, rows=5, missed_rows=1)
        self.assertAlmostEqual(posterior["combined"], 0.38433395067106957)
        self.assertNotAlmostEqual(posterior["combined"], 1 - (1 - first["next_row"])**5)
        none = calculate_shop_odds(store, **dict(args, level=3))
        self.assertEqual(none["next_row"], 0)
        self.assertIsNone(none["mean_rows_if_obtainable"])
        self.assertIsNone(none["mean_rows_unconditional"])
        for invalid in (dict(rows=-1), dict(offers=True), dict(level=7), dict(missed_rows=151)):
            with self.assertRaises(ValueError):
                calculate_shop_odds(store, **(args | invalid))

    def test_individual_events_exposed_to_python(self):
        fight = dict(target="t", team={"leader_damage":8}, units={"u":dict(damage=16,leader_damage=8,
            times_first_seed={"start":[17,40]},scope_hits=3,scope_eligible_hits=2)},
            panels_first_seed={"u":{"agility_covered":False,"devour":{"atkFinal":432}}})
        row = next(battle_rows([dict(model="L2",window_s=50,seeds=[1],metric="leader_damage",battle_result_id=3,
            plans=[dict(label="trial",layers={},points=[dict(x=None,fights=[fight])])])]))
        unit = row["units"]["u"]
        self.assertEqual((unit["value"],unit["damage"],unit["first_start_s"],unit["devour_atk"]),(8,16,17,432))
        self.assertFalse(unit["agility_covered"])
