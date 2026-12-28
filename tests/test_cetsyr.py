"""Check real casts, actual contact times and the evidence exposed to the model."""
import os
import unittest

from stronghold.battle_archive import battle_rows
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.decision_context import battle_detail, compact_tool_result
from stronghold.settings import load_config


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要规程引擎")
class CetsyrTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    @staticmethod
    def plan(distance, elite=True):
        return dict(label=str(distance), focus=["魔王"], units=[
            dict(name="魔王", skill=2, elite=elite, row=10, col=8-distance, dir="RIGHT")])

    def test_orbit_is_not_a_disk(self):
        for boss, fps in [(True, 20), (False, 30)]:
            with self.subTest(boss=boss):
                plans = [self.plan(d) for d in [1, 2, 3]]
                r = self.engine.run(BATTLE_NAME, dict(plans=plans, boss_round=boss,
                                    target=dict(kind="fixed"), trials=1, time_s=66))
                self.assertTrue(r.get("complete"), r.get("error") or r.get("warnings"))
                self.assertIn("mote_model", compact_tool_result(BATTLE_NAME, r))
                r["battle_result_id"] = 1
                rows = list(battle_rows([r]))
                for i, row in enumerate(rows):
                    detail = battle_detail(r, str(i+1), "fixed")["units"]["魔王"]
                    contacts = detail["mote_contacts_first_seed"]
                    self.assertEqual(row["units"]["魔王"]["mote_contacts_first_seed"], contacts)
                    stats = detail["mote_counts_by_seed"][0]
                    self.assertEqual(stats["orbit_frames"], fps * 35)
                    self.assertEqual(stats["hits"], len(contacts))
                    self.assertEqual(stats["binds_applied"], len(contacts))
                    self.assertAlmostEqual(stats["damage"], len(contacts)*412.5*2.6)
                    last = {}
                    for c in contacts:
                        self.assertGreaterEqual(c["t"]-last.get(c["slot"], -6), 6-1e-6)
                        last[c["slot"]] = c["t"]
                        self.assertLessEqual(abs(i+1-c["radius"]), 0.400001)
                    if i == 0:
                        self.assertTrue(contacts)
                        self.assertTrue(all(c["radius"] < 2 for c in contacts))
                    elif i == 1:
                        self.assertEqual(set(last), set(range(6)))
                        self.assertGreater(len(contacts), 20)
                    else:
                        self.assertFalse(contacts)

    def test_uncast_is_not_an_observed_zero(self):
        r = self.engine.run(BATTLE_NAME, dict(plans=[self.plan(2)], target=dict(kind="fixed"),
                                               trials=1, time_s=10))
        self.assertFalse(r["complete"])
        self.assertIn("未观察到命中", str(r["warnings"]))

    def test_ordinary_rank_and_offset_rectangle(self):
        r = self.engine.run(BATTLE_NAME, dict(plans=[self.plan(2, False)], trials=1, time_s=66,
                             target=dict(kind="round15_profile", state_ids=["boss_10:base","boss_9:base"])))
        self.assertTrue(r.get("complete"),r.get("error") or r.get("warnings"))
        self.assertEqual(r["targets"]["boss_10:base"]["hit_area"]["dx"], 1)
        counts = {}
        for f in r["plans"][0]["points"][0]["fights"]:
            u = f["units"]["魔王"]
            self.assertAlmostEqual(u["first_start_s"],29.95)
            self.assertAlmostEqual(u["types"]["true"],u["hits"]*336.6*2.2)
            counts[f["target"]] = u["hits"]
        self.assertGreater(counts["boss_10:base"],counts["boss_9:base"])
