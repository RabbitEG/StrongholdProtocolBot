"""Comparison conclusions must not contradict measured bond activation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stronghold.bond_findings import bond_facts


def measured():
    """Two elite units, with an inactive main covenant and active minor bond."""
    bonds = {
        "siracusaShip": {"count": 2, "active": False, "tier": 0, "layers": 0},
        "suntShip": {"count": 2, "active": True, "tier": 1, "layers": 0},
    }
    return {"_partial_verified": True, "complete": True, "warnings": [],
            "plans": [{"points": [{"complete": True, "bonds": bonds,
                                   "fights": [{"warnings": []}]}]}]}


class BondFindingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        folder = cls.root / "data/versions/act3autochess-v3_1_1"
        folder.mkdir(parents=True)
        (folder / "bonds.json").write_text(json.dumps({
            "siracusaShip": {"name": "叙拉古"},
            "suntShip": {"name": "绝技"},
        }, ensure_ascii=False), encoding="utf8")

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_two_operator_bond_status(self):
        finding = bond_facts([measured()], self.root)
        self.assertIsNotNone(finding)
        self.assertIn("叙拉古", finding.summary)
        self.assertIn("绝技", finding.summary)
        self.assertTrue(finding.conflict("2人自然激活叙拉古但层数为0。"))
        self.assertTrue(finding.conflict("叙拉古已激活。"))
        self.assertTrue(finding.conflict("绝技未激活。"))
        self.assertTrue(finding.conflict("没有激活任何盟约。"))
        self.assertFalse(finding.conflict("叙拉古未激活，绝技已激活。"))
        self.assertFalse(finding.conflict("叙拉古层数为0。"))
        self.assertFalse(finding.conflict("没有盟约层数加成。"))
        self.assertFalse(finding.conflict("如果叙拉古激活，伤害可能提高。"))
        self.assertFalse(finding.conflict("假设绝技未激活，需要重新计算。"))
        self.assertFalse(finding.conflict("层数为0不等于叙拉古未激活。"))
        self.assertFalse(finding.conflict("并非所有盟约均未激活。"))
        self.assertFalse(finding.conflict("叙拉古不能自然激活。"))
        self.assertFalse(finding.conflict("叙拉古激活需要3人。"))
        self.assertFalse(finding.conflict("绝技未激活时攻击力较低。"))

    def test_trigger_and_skill_opening_are_not_activation_claims(self):
        finding = bond_facts([measured()], self.root)
        for answer in ("绝技未触发。", "叙拉古真伤触发。", "绝技技能开启。",
                       "叙拉古技能开启。", "绝技效果生效。", "叙拉古技能触发。",
                       "叙拉古真伤激活。", "绝技技能未激活。"):
            with self.subTest(answer=answer):
                self.assertFalse(finding.conflict(answer))

    def test_activated_elite_buff_requires_matching_panels(self):
        r = measured()
        plan = r["plans"][0]
        plan["roster"] = [{"uid": "a"}, {"uid": "b"}]
        point = plan["points"][0]
        point["bonds"]["siracusaShip"]["active"] = True
        panels = {"a": {"elite": True}, "b": {"elite": True}}
        point["fights"][0]["panels_first_seed"] = panels
        f = bond_facts([r], self.root)
        self.assertIn("绝技", f.conflict("其余 4 人只吃叙拉古 300 层，小幅波动。"))
        for text in ("其他人只吃叙拉古的层数加成。", "剩下干员没有转职。", "全队并非只吃叙拉古。"):
            self.assertFalse(f.conflict(text))
        panels["b"]["elite"] = False
        self.assertFalse(bond_facts([r], self.root).conflict("其余人只吃叙拉古。"))

    def test_disagreeing_scenes_are_not_asserted(self):
        a = measured()
        b = measured()
        b["plans"][0]["points"][0]["bonds"]["siracusaShip"]["active"] = True
        b["plans"][0]["points"][0]["bonds"]["siracusaShip"]["count"] = 3
        finding = bond_facts([a,b], self.root)
        self.assertFalse(finding.conflict("叙拉古已经激活。"))
        self.assertFalse(finding.conflict("叙拉古没有激活。"))
        self.assertTrue(finding.conflict("绝技未激活。"))

    def test_unverified_incomplete_or_warned_results_are_ignored(self):
        for key, value in (("_partial_verified", False), ("complete", False), ("warnings", ["bad"])):
            r = measured()
            r[key] = value
            self.assertIsNone(bond_facts([r], self.root), key)
        r = measured()
        r["plans"][0]["points"][0]["fights"][0]["warnings"] = ["bad"]
        self.assertIsNone(bond_facts([r], self.root))


if __name__ == "__main__":
    unittest.main()
