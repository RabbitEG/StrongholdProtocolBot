import unittest

from stronghold.conversion_analysis import compare_secondary_conversion
from stronghold.report_components import build_components


class ConversionAnalysisTests(unittest.TestCase):
    def test_default_conditional_results_and_equipment(self):
        result = compare_secondary_conversion()
        baseline, kjerag, victoria = result["modeled_cases"]
        self.assertEqual(baseline["id"], "no_conversion")
        self.assertEqual(baseline["multiplier"], 1)
        self.assertIsNone(kjerag["multiplier"])
        self.assertEqual(kjerag["bounds"], {"min": 1.25, "max": 2.35})
        self.assertEqual(victoria["multiplier"], 2.05)
        self.assertNotIn("damage", baseline)
        self.assertAlmostEqual(result["crossover"]["cold_damage_share"], 8 / 11)
        self.assertFalse(result["scenario"]["kjerag_cold_wave_active"])
        self.assertEqual(result["equipment"]["victoria"]["wearer_covenants_after_conversion"], ["叙拉古", "维多利亚"])
        self.assertEqual(result["equipment"]["victoria"]["slots_used"], 2)
        self.assertEqual(result["equipment"]["victoria"]["weapon_effect_parameters"]["attack_percent_add"], 15)
        self.assertEqual(result["equipment"]["kjerag"]["weapon_effect_parameters"]["cold_on_damage_nominal_chance_pct"], 12)
        sample = next(row for row in result["sensitivity"]["ice_hit_window"]["examples"] if row["prior_eligible_rolls"] == 7)
        self.assertAlmostEqual(sample["chance_of_cold_at_hit"], 1 - 0.88 ** 7)

    def test_measured_damage_gear_scaling_and_eligible_share(self):
        result = compare_secondary_conversion(
            cold_damage_share=0.8, eligible_damage_share=0.75, baseline_damage=1000,
            victoria_output_multiplier=0.9, kjerag_partner_quality="进阶", victoria_partner_quality="进阶",
            deployment_limit=7,
        )
        baseline, kjerag, victoria = result["modeled_cases"]
        self.assertEqual(baseline["damage"], 1000)
        self.assertEqual(kjerag["damage"], 1847.5)
        self.assertEqual(victoria["damage"], 1608.75)
        self.assertAlmostEqual(result["crossover"]["cold_damage_share"], (1.60875 - 1.1875) / 0.825)
        self.assertEqual(result["equipment"]["victoria"]["weapon_effect_parameters"]["attack_percent_add"], 25)
        self.assertEqual(result["equipment"]["kjerag"]["weapon_effect_parameters"]["cold_on_damage_nominal_chance_pct"], 20)
        sample = next(row for row in result["sensitivity"]["ice_hit_window"]["examples"] if row["prior_eligible_rolls"] == 6)
        self.assertAlmostEqual(sample["chance_of_cold_at_hit"], 0.737856)
        self.assertEqual(result["roster_constraints"]["slots_if_only_carry_overlaps"], {"kjerag": 8, "victoria": 8})
        self.assertEqual(result["roster_constraints"]["fits_if_only_carry_overlaps"], {"kjerag": False, "victoria": False})

    def test_default_worked_examples_and_report_include_hammer_damage(self):
        result = compare_secondary_conversion()
        bellone, lappland = result["worked_examples"]["rows"]
        self.assertEqual(bellone["damage"], {"no_conversion": 5280, "kjerag": 11246.4, "victoria": 11193})
        self.assertEqual(lappland["damage"], {"no_conversion": 1386, "kjerag": 2952.18, "victoria": 3078.075})
        self.assertAlmostEqual(bellone["crossover"]["cold_damage_share"], 0.79080579)
        self.assertAlmostEqual(lappland["crossover"]["cold_damage_share"], 0.88257576)
        report = build_components("compare_secondary_conversion", result)
        self.assertEqual(report[0]["rows"][0], ["贝洛内三技能单次平均伤害", "5,280.0", "11,246.4", "11,193.0", "79.08%"])
        for example in (bellone, lappland):
            at_crossing = next(row for row in example["coverage"]
                               if row["cold_damage_share"] == example["crossover"]["cold_damage_share"])
            self.assertEqual(at_crossing["kjerag_damage"], at_crossing["victoria_damage"])
        self.assertNotIn("2.05 倍", str(report))

    def test_custom_hit_profile_applies_hammer_in_attack_layer_once(self):
        profile = {"base_attack": 1000, "attack_bonus_percent": 100, "damage_type": "physical", "mitigation_stat": 1200}
        result = compare_secondary_conversion(hit_profile=profile, victoria_partner_quality="进阶")
        scenario = result["hit_profile"]
        self.assertEqual(scenario["baseline_attack"], 2000)
        self.assertEqual(scenario["victoria_attack"], 2250)
        self.assertEqual(scenario["victoria_attack_percent_add"], 25)
        no_conversion, _, victoria = result["modeled_cases"]
        self.assertEqual(no_conversion["damage"], 800)
        self.assertEqual(victoria["damage"], 2152.5)

        result = compare_secondary_conversion(hit_profile=profile, victoria_output_multiplier=1.1)
        self.assertEqual(result["modeled_cases"][2]["damage"], 1804)
        self.assertTrue(result["hit_profile"]["victoria_output_multiplier_provided"])
        self.assertNotIn("worked_examples", result)

    def test_threshold_or_equipment_absence_turns_off_bonuses(self):
        result = compare_secondary_conversion(kjerag_members=2, victoria_equipped=False)
        _, kjerag, victoria = result["modeled_cases"]
        self.assertEqual(kjerag["multiplier"], 1)
        self.assertEqual(victoria["multiplier"], 1)
        self.assertEqual(result["crossover"], {"status": "tie_all", "cold_damage_share": None})
        result = compare_secondary_conversion(kjerag_member=False)
        self.assertEqual(result["crossover"]["status"], "victoria_always_higher")
        result = compare_secondary_conversion(victoria_member=False)
        self.assertEqual(result["crossover"]["status"], "kjerag_always_higher")

    def test_scan_and_no_attainable_crossovers(self):
        result = compare_secondary_conversion()
        pairs = {(row["kjerag_layers"], row["victoria_layers"]): row for row in result["sensitivity"]["layers"]}
        self.assertEqual(len(pairs), 4)
        self.assertEqual(pairs[(100, 200)]["status"], "victoria_always_higher")
        self.assertAlmostEqual(pairs[(200, 100)]["cold_damage_share"], 8 / 21)
        p80 = next(row for row in result["sensitivity"]["coverage"] if row["cold_damage_share"] == 0.8)
        self.assertEqual(p80["kjerag_multiplier"], 2.13)
        self.assertEqual(p80["victoria_multiplier"], 2.05)
        edge = compare_secondary_conversion(victoria_layers=140, kjerag_layers=102)
        self.assertEqual(edge["crossover"], {"status": "tie_at_one", "cold_damage_share": 1})

    def test_invalid_numbers_and_types(self):
        for values in (
            {"cold_damage_share": 1.1}, {"kjerag_members": -1}, {"victoria_layers": None},
            {"baseline_damage": float("nan")}, {"victoria_output_multiplier": float("inf")},
            {"victoria_equipped": 1}, {"deployment_limit": 0},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                compare_secondary_conversion(**values)
