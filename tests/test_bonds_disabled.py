"""Explicit bond-free counterfactuals must not activate zero-layer bonds."""
import copy
import os
import unittest

from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.settings import load_config


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class DisabledBondTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    @staticmethod
    def request():
        units = [
            dict(name="克莱门莎", skill=3, row=10, col=5, dir="RIGHT"),
            dict(name="浊心斯卡蒂", skill=3, row=10, col=4, dir="RIGHT"),
            dict(name="魔王", skill=2, row=9, col=5, dir="RIGHT"),
        ]
        return dict(plans=[dict(label="三人", units=units, focus=["克莱门莎"])],
                    target=dict(kind="fixed", hp=1_000_000_000, row=10, col=7, leader_threshold=False),
                    skill_axis=["克莱门莎", "浊心斯卡蒂", "魔王"], time_s=60, trials=1, seed=42, model="L1")

    def test_disabled_is_different_from_zero_layers_and_preserves_roster(self):
        original = self.request()
        regular = self.engine.run(BATTLE_NAME, original)
        disabled = self.engine.run(BATTLE_NAME, dict(original, disable_bonds=True))
        self.assertNotIn("error", regular)
        self.assertTrue(disabled["complete"], disabled.get("warnings"))
        self.assertTrue(disabled["rules"]["disable_bonds"])
        a = regular["plans"][0]["points"][0]
        b = disabled["plans"][0]["points"][0]
        self.assertTrue(a["bonds"]["egirShip"]["active"])
        self.assertEqual(a["bonds"]["egirShip"]["layers"], 0)
        self.assertEqual(b["bonds"], {})
        self.assertIn(["克莱门莎", 0], a["fights"][0]["skill_axis"]["first_seed"]["deaths"])
        self.assertEqual(b["fights"][0]["skill_axis"]["first_seed"]["deaths"], [])
        self.assertEqual(len(disabled["plans"][0]["roster"]), 3)

    def test_conflicting_fields_are_rejected(self):
        for part in (
            {"plans": [dict(self.request()["plans"][0], layers={"阿戈尔": 0})]},
            {"plans": [dict(self.request()["plans"][0], require_bonds={"阿戈尔": 3})]},
            {"plans": [dict(self.request()["plans"][0], agility_recipients=["克莱门莎"])]},
            {"sweep": {"bond": "阿戈尔", "values": [0, 1]}},
            {"matrix": {"layers": {"阿戈尔": [0, 1]}}},
        ):
            with self.subTest(part=part):
                args = dict(copy.deepcopy(self.request()), disable_bonds=True, **part)
                result = self.engine.run(BATTLE_NAME, args)
                self.assertIn("error", result)
                self.assertIn("禁用盟约", result["error"])

    def test_non_boolean_rejected(self):
        result = self.engine.run(BATTLE_NAME, dict(self.request(), disable_bonds="true"))
        self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main()
