import unittest

from stronghold.covenants import ACTIVATION_COUNTS, COVENANT_FORMULAS, evaluate_covenant


class CovenantTests(unittest.TestCase):
    def test_siracusa_attachment_values_and_distinct_member_gate(self):
        result = evaluate_covenant(covenant="叙拉古", layers=960, member_count=6)
        self.assertTrue(result["activation_met"])
        self.assertEqual(result["base"]["attack_speed_bonus"], 793)
        self.assertEqual(result["base"]["attack_speed_duration_s"], 416)
        self.assertEqual(result["base"]["total_attack_speed_cap"], 600)
        self.assertTrue(result["threshold"]["met"])
        self.assertEqual(result["threshold"]["true_damage_per_proc"], 53000)
        self.assertEqual(result["threshold"]["nominal_long_run_mean_damage_per_eligible_event"], 1590)
        no_proc = evaluate_covenant(covenant="叙拉古", layers=960, member_count=5)
        self.assertFalse(no_proc["threshold"]["met"])
        self.assertTrue(no_proc["activation_met"])

    def test_precision_expands_only_at_three(self):
        inputs = {"covenant": "精准", "layers": 226, "target_is_member": False, "target_deploy_type": "全部位"}
        base = evaluate_covenant(**inputs, member_count=2)
        expanded = evaluate_covenant(**inputs, member_count=3)
        self.assertEqual(base["base"]["attack_increase_percent"], 281.2)
        self.assertFalse(base["base"]["target_eligible"])
        self.assertTrue(expanded["base"]["target_eligible"])
        self.assertEqual(expanded["threshold"]["defense_ignored_percent"], 30)
        self.assertEqual(expanded["threshold"]["resistance_ignored_percent"], 30)

    def test_swift_probability_and_agility_range(self):
        base = evaluate_covenant(covenant="迅捷", layers=228)
        guaranteed = evaluate_covenant(covenant="迅捷", layers=229)
        self.assertIsNone(base["activation_met"])
        self.assertEqual(base["base"]["trigger_chance_percent"], 99.8)
        self.assertEqual(guaranteed["base"]["trigger_chance_percent"], 100)
        self.assertEqual(guaranteed["threshold"]["sp_per_proc"], 15)
        self.assertEqual(evaluate_covenant(covenant="灵巧", layers=39)["base"]["neighbor_tiles"], 4)
        self.assertEqual(evaluate_covenant(covenant="灵巧", layers=40)["base"]["neighbor_tiles"], 8)

    def test_aegir_health_and_revival_gate(self):
        result = evaluate_covenant(covenant="阿戈尔", layers=700, member_count=6)
        self.assertEqual(result["base"]["health_increase_percent"], 735)
        self.assertTrue(result["threshold"]["met"])
        self.assertEqual(result["threshold"]["first_defeats_affected"], 3)
        with self.assertRaises(ValueError):
            evaluate_covenant(covenant="阿戈尔", layers=True)

    def test_all_26_report_conditional_numeric_parameters(self):
        self.assertEqual(len(ACTIVATION_COUNTS), 26)
        self.assertEqual(len(COVENANT_FORMULAS), 20)
        self.assertEqual(
            set(ACTIVATION_COUNTS) - COVENANT_FORMULAS,
            {"远见", "投资人", "调和", "协防干员", "独行", "绝技"},
        )
        for name, minimum in ACTIVATION_COUNTS.items():
            with self.subTest(name=name):
                result = evaluate_covenant(covenant=name, layers=100, member_count=minimum)
                self.assertEqual(result["coverage"], "conditional_parameters_only")
                self.assertTrue(result["event_rules"])
                self.assertTrue(result["activation_met"])
                self.assertFalse(evaluate_covenant(covenant=name, layers=100, member_count=minimum - 1)["activation_met"])

    def test_formula_magnitudes_and_current_patch_values(self):
        cases = (
            ("炎", "threshold", "enemy_elemental_recovery_speed_increase_percent", 230),
            ("萨尔贡", "threshold", "arts_damage_per_second_during_skill", 2000),
            ("维多利亚", "base", "damage_multiplier_with_equipment_percent", 205),
            ("谢拉格", "base", "damage_multiplier_against_cold_or_frozen_percent", 235),
            ("卡西米尔", "threshold", "true_damage_attack_percent", 55),
            ("乌萨斯", "threshold", "incoming_damage_converted_to_health_loss_percent", 20),
            ("伊比利亚", "threshold", "arts_damage_per_second_attack_percent", 34),
            ("莱塔尼亚", "threshold", "raw_upgraded_summon_chance_percent", 40),
            ("坚守", "threshold", "retaliation_arts_damage", 1850),
            ("助力", "base", "defense_increase_percent", 135),
            ("奇迹", "base", "raw_free_next_refresh_chance_percent", 43),
            ("突袭", "base", "attack_and_health_increase_percent_during_redeploy", 125),
            ("不屈", "base", "raw_immediate_redeploy_chance_percent", 58),
            ("聚合", "threshold", "sanctuary_percent", 23),
            ("奥术", "threshold", "enemy_resistance_reduction_cap", 35),
        )
        for name, branch, field, expected in cases:
            with self.subTest(name=name, field=field):
                result = evaluate_covenant(covenant=name, layers=100, member_count=6)
                self.assertEqual(result[branch][field], expected)

    def test_different_member_count_and_historical_thresholds(self):
        common = {"covenant": "助力", "layers": 20, "member_count": 2}
        self.assertIsNone(evaluate_covenant(**common)["threshold"]["met"])
        self.assertTrue(evaluate_covenant(**common, threshold_member_count=3)["threshold"]["met"])
        self.assertTrue(evaluate_covenant(covenant="助力", layers=20, member_count=3)["threshold"]["met"])
        first = evaluate_covenant(covenant="远见", layers=80)["threshold"]
        second = evaluate_covenant(covenant="远见", layers=150)["threshold"]
        self.assertTrue(first["layers_met"])
        self.assertFalse(first["second_milestone_layers_met"])
        self.assertTrue(second["second_milestone_layers_met"])
        self.assertFalse(evaluate_covenant(covenant="独行", layers=0, member_count=2)["base"]["single_distinct_member_condition_met"])


if __name__ == "__main__":
    unittest.main()
