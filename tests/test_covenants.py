import unittest

from stronghold.covenants import ACTIVATION_COUNTS, COVENANT_FORMULAS, evaluate_covenant


class CovenantTests(unittest.TestCase):
    def test_fixed_layer_room_is_per_bond_and_separate_from_the_formula(self):
        for name, before, gain, credited in [
            ("炎", 980, 4, 4), ("助力", 991, 12, 8), ("远见", 999, 20, 0),
            ("奇迹", 997, 2, 2), ("独行", 0, 10, 0),
        ]:
            value = evaluate_covenant(covenant=name, layers=before, after_event={"layer_delta": gain})
            fixed = value["fixed_layers"]
            self.assertEqual(fixed["cap"], 0 if name == "独行" else 999)
            self.assertEqual(fixed["remaining"], fixed["cap"] - before)
            self.assertEqual(fixed["if_eligible_fixed_gain"], {"credited": credited, "total": before + credited})
            self.assertEqual(value["event"]["after"]["layers"], before + gain)

    def test_static_extrapolation_cannot_claim_a_reachable_fixed_gain(self):
        v = evaluate_covenant(covenant="炎", layers=1200, after_event={"layer_delta": 10})
        self.assertEqual(v["layers"], 1200)
        self.assertFalse(v["fixed_layers"]["within_cap"])
        self.assertNotIn("if_eligible_fixed_gain", v["fixed_layers"])
        self.assertNotIn("if_eligible_fixed_gain", evaluate_covenant(
            covenant="奇迹", layers=5, after_event={"layer_delta": -2})["fixed_layers"])

    def test_siracusa_attachment_values_and_distinct_member_gate(self):
        result = evaluate_covenant(covenant="叙拉古", layers=960, member_count=6)
        self.assertTrue(result["activation_met"])
        self.assertEqual(result["base"]["attack_speed_bonus"], 793)
        self.assertEqual(result["base"]["attack_speed_duration_s"], 416)
        self.assertEqual(result["base"]["total_attack_speed_cap"], 600)
        self.assertTrue(result["threshold"]["met"])
        self.assertEqual(result["threshold"]["true_damage_per_proc"], 53000)
        self.assertEqual(result["threshold"]["prd_guaranteed_by_attempt"], 720)
        self.assertIn("自身异常", result["threshold"]["grace_refresh"])
        self.assertEqual(result["threshold"]["nominal_long_run_mean_damage_per_eligible_event"], 1590)
        no_proc = evaluate_covenant(covenant="叙拉古", layers=960, member_count=5)
        self.assertFalse(no_proc["threshold"]["met"])
        self.assertTrue(no_proc["activation_met"])

    def test_ursus_conversion_cap_matches_engine(self):
        for layers, expected in [(400, 35), (1699, 99.95), (1700, 100), (1800, 100)]:
            result = evaluate_covenant(covenant="乌萨斯", layers=layers, member_count=6)
            self.assertEqual(result["threshold"]["incoming_damage_converted_to_health_loss_percent"], expected)

    def test_periodic_source_and_rider_distinguish_additional_hits_from_hp_loss(self):
        for count in (5, 6):
            result = evaluate_covenant(covenant="乌萨斯", layers=40, member_count=count)
            self.assertEqual(result["threshold"]["met"], count == 6)
            self.assertEqual(result["threshold"]["arts_damage_per_second_to_blocked_enemy_attack_percent"], 60)
            self.assertIn("阻挡者本人的周期法伤", "".join(result["event_rules"]))
        arcane = evaluate_covenant(covenant="奥术", layers=30, member_count=2)
        self.assertTrue(arcane["activation_met"])
        self.assertFalse(arcane["threshold"]["met"])
        self.assertEqual(arcane["base"]["additional_arts_damage_attack_percent"], 32)
        rules = "".join(arcane["event_rules"])
        self.assertIn("生命流失、附加伤害不触发", rules)
        self.assertIn("下一帧", rules)
        self.assertIn("非成员", rules)

    def test_arcane_reduction_cap_applies_across_layer_changes(self):
        for layers, expected in [(1399, 99.95), (1400, 100), (1500, 100)]:
            result = evaluate_covenant(covenant="奥术", layers=layers, member_count=3)
            self.assertTrue(result["threshold"]["met"])
            self.assertAlmostEqual(result["threshold"]["enemy_resistance_reduction_cap"], expected)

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
        note = "".join(guaranteed["event_rules"])
        self.assertIn("手动触发", note)
        self.assertIn("2战斗秒", note)
        self.assertIn("manual_cooldown_s=3", note)
        self.assertIn("不延迟技能结束回技", note)
        self.assertIn("仿真假设", note)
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


class CovenantEventTests(unittest.TestCase):
    def test_event_is_optional_and_applied_once(self):
        for name in ACTIVATION_COUNTS:
            snapshot = evaluate_covenant(covenant=name, layers=39, member_count=2)
            self.assertNotIn("event", snapshot)
            case = evaluate_covenant(covenant=name, layers=39, member_count=2,
                                     after_event={"layer_delta": 3, "member_count": 3})
            self.assertEqual(case["event"]["before"]["base"], snapshot["base"])
            self.assertEqual(case["event"]["after"]["layers"], 42)
            self.assertEqual(case["event"]["after"]["base"],
                             evaluate_covenant(covenant=name, layers=42, member_count=3)["base"])

    def test_transition_eligibility_and_breakpoints(self):
        event = evaluate_covenant(covenant="灵巧", layers=39, member_count=2, target_is_member=False,
                                  target_in_agility_aura=False,
                                  after_event={"layer_delta": 1, "target_in_agility_aura": True})["event"]
        changes = event["parameter_changes"]
        self.assertEqual(changes["base.neighbor_tiles"]["delta"], 4)
        self.assertEqual(changes["base.target_eligible"], {"before": False, "after": True})
        swift = evaluate_covenant(covenant="迅捷", layers=228, member_count=2, after_event={"layer_delta": 5})
        self.assertEqual(swift["event"]["parameter_changes"]["base.trigger_chance_percent"]["delta"], .2)
        for bad in ({}, {"layers": 99}, {"layer_delta": True}, {"layer_delta": -3}):
            with self.assertRaises(ValueError):
                evaluate_covenant(covenant="迅捷", layers=1, after_event=bad)
