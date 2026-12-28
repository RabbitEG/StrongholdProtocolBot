"""Conservative verification of explicit, possibly coordinated bond claims."""

import unittest
from stronghold.bond_findings import BondFindings


class CoordinatedBondClaims(unittest.TestCase):
    def setUp(self):
        self.inactive = BondFindings({n: (1, False, 0) for n in ("奥术", "远见", "绝技")})
        self.mixed = BondFindings({"奥术": (1, False, 0), "远见": (2, True, 0), "绝技": (1, False, 0)})

    def test_correct_coordinated_negative_statements(self):
        for text in (
            "奥术、远见、绝技均未激活。",
            "未激活奥术、远见、绝技。",
            "奥术1、远见1、绝技1，均未激活。",
            "不激活盟约。",
            "奥术和远见都没有激活。",
            "奥术、远见与绝技目前均未激活。",
            "没有激活奥术、远见和绝技。",
            "奥术未激活，远见未激活，绝技未激活。",
        ):
            with self.subTest(text=text):
                self.assertFalse(self.inactive.conflict(text))

    def test_wrong_coordinated_states_are_not_missed(self):
        for text in ("奥术、远见、绝技都已激活。", "奥术和远见均已激活。", "激活奥术、远见和绝技。"):
            with self.subTest(text=text):
                self.assertTrue(self.inactive.conflict(text))
        for text in (
            "奥术、远见、绝技均未激活。",
            "未激活奥术、远见、绝技。",
            "不激活盟约。",
            "奥术1、远见2、绝技1，均未激活。",
        ):
            with self.subTest(text=text):
                self.assertTrue(self.mixed.conflict(text))
        self.assertFalse(self.mixed.conflict("奥术未激活，远见已激活，绝技未激活。"))
        self.assertFalse(self.mixed.conflict("没有激活所有盟约。"))
        self.assertFalse(self.mixed.conflict("没有激活3个盟约。"))
        self.assertTrue(self.mixed.conflict("所有盟约都没有激活。"))
        self.assertTrue(self.mixed.conflict("没有任何盟约被激活。"))
        self.assertTrue(self.mixed.conflict("奥术已激活，远见已激活。"))
        self.assertTrue(self.mixed.conflict("奥术未激活，远见未激活。"))

    def test_conditions_and_skills_are_not_bond_state_claims(self):
        for text in (
            "激活奥术需要三人。",
            "奥术激活需要三人。",
            "奥术和远见要三人才能激活。",
            "如果奥术、远见和绝技均已激活，输出更高。",
            "奥术技能未激活。",
            "奥术伤害效果激活。",
            "奥术不一定激活。",
            "奥术未激活时不提供加成。",
            "并非奥术已激活。",
            "不是奥术已激活。",
            "不确定奥术已激活。",
            "不要激活奥术。",
        ):
            with self.subTest(text=text):
                self.assertFalse(self.inactive.conflict(text))


if __name__ == "__main__":
    unittest.main()
