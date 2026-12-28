"""Opening deployment evidence remains valid when opening effects kill an operator."""
import unittest
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.settings import load_config


class InitialDeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        if cls.engine is None:
            raise unittest.SkipTest("需要本地战斗引擎")

    def test_devoured_after_opening_was_deployed(self):
        units = [
            dict(name="克莱门莎", slot="C", skill=3, elite=True, row=10, col=4, dir="RIGHT"),
            dict(name="归溟幽灵鲨", slot="G", skill=2, row=11, col=4, dir="UP"),
            dict(name="浊心斯卡蒂", slot="S", skill=3, row=10, col=5, dir="RIGHT"),
            dict(name="魔王", slot="M", skill=3, row=10, col=6, dir="LEFT"),
        ]
        args = dict(plans=[dict(label="吞噬", units=units, focus=["C"])],
                    target=dict(kind="round15_profile", boss_ids=["boss_8"], state_ids=["boss_8:base"]),
                    skill_axis=["C", "M", "S"], seed=1, trials=1)
        result = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(result.get("complete"), result)
        fight = result["plans"][0]["points"][0]["fights"][0]
        self.assertEqual({u for u, t in fight["skill_axis"]["first_seed"]["deaths"] if t == 0}, {"S", "M"})
        self.assertFalse(any("未完成初始部署" in w for w in fight["warnings"]))
        self.assertTrue(fight["panels_first_seed"]["S"]["initially_deployed"])
        self.assertTrue(fight["panels_first_seed"]["M"]["initially_deployed"])

    def test_impossible_duplicate_placement_rejected(self):
        units = [dict(name="克莱门莎", row=10, col=4, dir="RIGHT"),
                 dict(name="魔王", row=10, col=4, dir="RIGHT")]
        result = self.engine.run(BATTLE_NAME, dict(plans=[dict(label="冲突", units=units)],
                                                   target=dict(kind="fixed"), trials=1))
        self.assertIn("重复站位", result.get("error", ""))
