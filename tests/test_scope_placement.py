import os
import unittest

from stronghold.battle_engine import BattleEngine, BATTLE_NAME
from stronghold.experiment_matrix import matrix_view, scope_layout, _slim
from stronghold.report_components import build_components
from stronghold.settings import load_config


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要固定版本的战斗引擎")
class ScopePlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    def experiment(self, fixed=None, pool=None):
        plan = dict(label="测试", focus=["C"], layers={"阿戈尔":400, "灵巧":100},
                    agility_recipients=["C"], units=[
            dict(name="克莱门莎", skill=3, slot="C", **(fixed or {})),
            dict(name="乌尔比安", skill=3), dict(name="水月", skill=1), dict(name="华法琳", skill=1)])
        return self.engine.run(BATTLE_NAME, dict(plans=[plan], seed=719, trials=1, time_s=34,
                  matrix=dict(equipment=dict(pool=pool or ["进阶精准狙击镜", "动能轰击弩"], slot="C", choose=1))))

    def test_shared_template_covers_both_body_offsets_and_small_targets(self):
        r = self.experiment(pool=["动能轰击弩", "进阶精准狙击镜"])
        self.assertTrue(r.get("complete"), r.get("error") or r.get("warnings"))
        self.assertEqual(r["simulations"], 30)
        a, b = r["plans"]
        self.assertEqual(a["placements"], b["placements"])
        self.assertEqual(r["targets"]["boss_10:base"]["hit_area"]["dx"], 1)
        layout = scope_layout(r)
        self.assertEqual(len(layout["positions"]), 15)
        for k, p in layout["positions"].items():
            with self.subTest(target=k):
                self.assertGreater(p["distance"], 3)
                self.assertGreater(p["scope_hits"], 0)
                self.assertEqual(p["scope_hits"], p["scope_eligible_hits"])
                self.assertTrue(p["agility"])
                self.assertEqual(p["devour_atk"], 899)
        self.assertLess(abs(layout["positions"]["boss_14:armor"]["dx"]), 2)
        self.assertGreaterEqual(abs(layout["positions"]["boss_14:armor_flank"]["dx"]), 2)
        for plan in r["plans"]:
            _slim(plan, r["metric"])
        self.assertEqual(matrix_view(r)["scope_layout"], layout)
        appendix = build_components(BATTLE_NAME, r)[-1]
        self.assertTrue(appendix["appendix"])
        self.assertEqual(len(appendix["rows"]), 15)
        self.assertIn("克莱门莎", appendix["title"])

    def test_explicit_coordinates_override_ideal_distance(self):
        r = self.experiment(dict(row=10, col=7, dir="RIGHT"))
        self.assertTrue(r.get("complete"), r.get("error") or r.get("warnings"))
        for p in scope_layout(r)["positions"].values():
            self.assertEqual((p["distance"], p["dir"], p["scope_eligible_hits"]), (1, "RIGHT", 0))

    def test_short_window_and_small_target_cannot_fake_coverage(self):
        r = self.engine.run(BATTLE_NAME, dict(target=dict(kind="round15_profile",state_ids=["boss_16:base"]),
                   trials=1, time_s=8, plans=[dict(label="开技前",units=[
                       dict(name="克莱门莎",skill=3,items=["进阶精准狙击镜"])])]))
        self.assertTrue(r.get("complete"))
        u=r["plans"][0]["points"][0]["fights"][0]["units"]["克莱门莎"]
        self.assertGreater(u["scope_hits"], 0)
        self.assertEqual(u["scope_eligible_hits"], 0)
