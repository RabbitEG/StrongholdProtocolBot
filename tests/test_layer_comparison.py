import json
import tempfile
import unittest
from pathlib import Path

from stronghold.battle_inputs import BattleInputs
from stronghold.battle_scope import requested_battle_scope

OLD = "艾雅法拉300层莱多少层奥术能和600叙+229迅捷的贝洛内伤害差不多"
NEW = "艾雅法拉374层莱999层奥术389谢能和多少叙229+迅捷200谢的贝洛内伤害差不多"
NAMES = {"艾雅法拉", "贝洛内"}


class ComparisonTests(unittest.TestCase):
    def test_compact_constants(self):
        self.assertEqual(BattleInputs.parse("374层莱999层奥术").layers,
                         {"莱塔尼亚": (374, None), "奥术": (999, None)})
        self.assertEqual(BattleInputs.parse("六叙400层三奥术200层").layers,
                         {"叙拉古": (400, 6), "奥术": (200, 3)})

    def test_followup_reverses_axis(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "data/versions/act3autochess-v3_1_1"
            path.mkdir(parents=True)
            (path / "bonds.json").write_text(json.dumps({"a": {"name":"奥术"}, "s":{"name":"叙拉古"}}))
            self.assertEqual(requested_battle_scope(OLD, root, NAMES).scan_bond, "a")
            self.assertEqual(requested_battle_scope(NEW, root, NAMES, previous=(OLD,)).scan_bond, "s")

    def test_short_reversal(self):
        short = requested_battle_scope("奥术固定999层，改求多少叙？", None, NAMES, previous=(OLD,))
        self.assertEqual(short.layer_pair.actor, "贝洛内")
        self.assertEqual(short.layer_pair.fixed, {"艾雅法拉":{"莱塔尼亚":300, "奥术":999}, "贝洛内":{"迅捷":229}})
        ambiguous = requested_battle_scope("叙拉古固定500层，多少谢？", None, NAMES, previous=(NEW,))
        self.assertIsNone(ambiguous.layer_pair)

    def test_compact_parity_route(self):
        from stronghold.decision_flow import is_equal_damage_scan
        self.assertTrue(is_equal_damage_scan(NEW))
        self.assertFalse(is_equal_damage_scan("这两个输出差不多吗，差多少伤害"))

    def test_roles(self):
        from stronghold.layer_comparison import comparison
        self.assertEqual(comparison(OLD, NAMES).fixed["贝洛内"], {"叙拉古":600, "迅捷":229})
        pair = comparison(NEW, NAMES)
        self.assertEqual((pair.actor, pair.axis), ("贝洛内", "叙拉古"))
        self.assertEqual(pair.fixed, {"艾雅法拉":{"莱塔尼亚":374,"奥术":999,"谢拉格":389},
                                      "贝洛内":{"迅捷":229,"谢拉格":200}})
        self.assertIn("229+", pair.brief())
        other = comparison("斥罪六叙400层奥术多少层能追平500层阿戈尔的克莱门莎", {"斥罪","克莱门莎"})
        self.assertEqual((other.actor, other.axis), ("斥罪","奥术"))
        self.assertEqual(other.fixed, {"斥罪":{"叙拉古":400},"克莱门莎":{"阿戈尔":500}})
        self.assertEqual(comparison("斥罪6叙400层奥术多少层能追平500层阿戈尔的克莱门莎",
                                    {"斥罪", "克莱门莎"}), other)
        for q in ("艾雅法拉和贝洛内同队多少叙能追平", "艾雅法拉多少莱能和多少叙贝洛内打平",
                  "艾雅法拉300/400层莱能和多少叙的贝洛内打平"):
            self.assertIsNone(comparison(q, NAMES))

    def test_separate_runs(self):
        from stronghold.layer_comparison import comparison
        pair = comparison(NEW, NAMES)
        def run(name, **layers):
            return dict(complete=True, plans=[dict(focus=["u"], roster=[dict(uid="u", name=name)],
                points=[dict(fights=[dict(units={"u":dict(leader_damage=1)})],
                             bonds={k:dict(active=True,layers=v) for k,v in layers.items()})])])
        def advice(runs):
            return pair.advice([sample for r in runs for sample in pair.samples(r)])
        runs = [run("贝洛内", 叙拉古=229, 迅捷=200), run("艾雅法拉", 莱塔尼亚=374, 奥术=500)]
        self.assertIn("奥术999", advice(runs))
        runs += [run("艾雅法拉", 莱塔尼亚=374, 奥术=999, 谢拉格=389),
                 run("贝洛内", 迅捷=229, 谢拉格=200, 叙拉古=400)]
        self.assertIn("叙拉古", advice(runs*2))
        last = run("贝洛内", 迅捷=229, 谢拉格=200, 叙拉古=401)
        self.assertFalse(advice(runs + [last]))
        self.assertTrue(advice(runs + [dict(last, window_s=90)]))
        self.assertTrue(advice(runs + [dict(last, seeds=[1])]))
        last["plans"][0]["points"][0]["bonds"]["谢拉格"]["active"] = False
        self.assertTrue(advice(runs + [last]))
