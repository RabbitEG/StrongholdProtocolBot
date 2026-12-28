"""Whole-bond switch remains distinct from zero stacks and comparisons."""
import unittest

from stronghold.battle_inputs import BattleInputs


class DisabledBondsTest(unittest.TestCase):
    def test_explicit_disabled_and_irrelevant_conditions(self):
        for question in ("三个人空装无盟约", "不启用任何盟约", "禁用全部盟约效果", "没有盟约效果",
                         "没开盟约", "不计算盟约", "不计盟约和装备", "不开启盟约"):
            with self.subTest(question=question):
                parsed = BattleInputs.parse(question)
                self.assertIs(parsed.disable_bonds, True)
                self.assertIn("禁用所有盟约效果", parsed.brief())
        for question in ("无盟约层数", "盟约0层", "不额外开盟约", "无盟约装备", "有无盟约对比",
                         "无盟约和有盟约对比", "不考虑盟约层数", "忽略盟约人数", "无盟约限制"):
            with self.subTest(question=question):
                self.assertIsNone(BattleInputs.parse(question).disable_bonds)

    def test_switch_survives_followups_and_can_change_or_compare(self):
        prior = "固定靶，无盟约，防御1000"
        same = BattleInputs.parse("换成领袖", previous_question=prior, followup=True)
        self.assertIs(same.disable_bonds, True)
        enabled = BattleInputs.parse("改成启用盟约", previous_question=prior, followup=True)
        self.assertIs(enabled.disable_bonds, False)
        comparison = BattleInputs.parse("无盟约和有盟约对比", previous_question=prior, followup=True)
        self.assertIsNone(comparison.disable_bonds)

    def test_measured_rule_must_match_requested_switch(self):
        disabled = BattleInputs.parse("无盟约")
        self.assertIn("disable_bonds=true", disabled.gap({}))
        self.assertEqual(disabled.gap({"rules": {"disable_bonds": True}}), "")
        self.assertIn("已激活盟约", disabled.gap({"rules": {"disable_bonds": True},
            "plans": [{"points": [{"bonds": {"a": {"active": True}}}]}]}))
        enabled = BattleInputs.parse("启用盟约")
        self.assertEqual(enabled.gap({}), "")
        self.assertIn("disable_bonds=false", enabled.gap({"rules": {"disable_bonds": True}}))

    def test_switch_clears_old_levels_but_leaves_the_target(self):
        prior = "六叙拉古300层，普通固定靶"
        off = BattleInputs.parse("这次禁用盟约", previous_question=prior, followup=True)
        self.assertTrue(off.fixed and off.disable_bonds)
        self.assertEqual(off.layers, {})
        on = BattleInputs.parse("换成三维100层", previous_questions=(prior, "无盟约"), followup=True)
        self.assertTrue(on.fixed)
        self.assertIs(on.disable_bonds, False)
        self.assertEqual(on.layers, {"维多利亚": (100, 3)})

    def test_switch_cancels_multilevel_experiment(self):
        from stronghold.battle_scope import requested_battle_scope
        from tests.test_battle_scope_attribution import BattleScopeAttributionTests
        fixture = BattleScopeAttributionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        current = requested_battle_scope("无盟约再算一遍", fixture.root, ["塔露拉"],
                                          previous=("六叙300/400层，塔露拉S3固定靶伤害。",))
        self.assertFalse(current.pending())


if __name__ == "__main__":
    unittest.main()
