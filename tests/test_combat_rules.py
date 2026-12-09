import unittest

from stronghold.combat_rules import run_combat_rule


class CombatRulesTests(unittest.TestCase):
    def rule(self, name, **arguments):
        result = run_combat_rule(name, arguments)
        self.assertTrue(all(source["revision"] > 0 and "oldid=" in source["url"] for source in result["sources"]))
        return result

    def damage(self, **arguments):
        return self.rule("calculate_damage_packet", **arguments)

    def test_attribute_separates_same_zone_percentages_final_flat_and_final_factors(self):
        silverash = self.rule(
            "calculate_combat_attribute", attribute="attack", base=1000, direct_percent=[200, -40],
            final_flat=[500], final_multipliers=[-0.4],
        )
        self.assertEqual(silverash["after_direct_multiply"], 2600)
        self.assertEqual(silverash["after_final_add"], 3100)
        self.assertEqual(silverash["value"], 1860)
        self.assertEqual(self.rule(
            "calculate_combat_attribute", attribute="attack", base=1000,
            direct_percent=[-110], final_flat=[120], final_multipliers=[0.5, 0.5],
        )["value"], 30)

    def test_runes_and_stat_limits_are_separate(self):
        result = self.rule(
            "calculate_combat_attribute", attribute="arts_resistance", base=20, rune_flat=[5],
            rune_multipliers=[2, 1.2], collectible_flat=[10], collectible_percent=[20, 30],
            collectible_final_multipliers=[0.5], direct_flat=[10], final_flat=[75],
        )
        self.assertEqual(result["after_stage_runes"], 60)
        self.assertEqual(result["original_attribute"], 52.5)
        self.assertEqual(result["before_bounds"], 137.5)
        self.assertEqual(result["value"], 100)
        self.assertEqual(self.rule("calculate_combat_attribute", attribute="max_hp", base=-1)["value"], 1)
        self.assertEqual(self.rule("calculate_combat_attribute", attribute="attack_speed", base=800)["value"], 800)

    def test_fixed_penetration_precedes_percentage_and_floor_precedes_incoming(self):
        result = self.damage(
            damage_type="physical", attack=100, attack_multiplier=2, attack_multiplier_boosts=[1.5],
            added_attack=10, mitigation_stat=200, flat_penetration=20, penetration_percent=50,
            outgoing_multipliers=[1.5],
        )
        self.assertEqual(result["raw"], 310)
        self.assertEqual(result["effective_mitigation_stat"], 90)
        self.assertEqual(result["amount"], 330)
        self.assertEqual(self.damage(
            damage_type="physical", attack=100, mitigation_stat=900,
            incoming_effects=[{"kind": "multiplier", "value": 0.5}],
        )["amount"], 2.5)

    def test_damage_types_and_required_defense(self):
        self.assertEqual(self.damage(
            damage_type="arts", attack=200, mitigation_stat=50, flat_penetration=10, penetration_percent=25,
        )["amount"], 140)
        self.assertEqual(self.damage(damage_type="elemental", attack=160, mitigation_stat=100)["amount"], 8)
        self.assertAlmostEqual(self.damage(damage_type="impairment", attack=100, mitigation_stat=25)["amount"], 75)
        self.assertEqual(self.damage(damage_type="true", attack=50, attack_multiplier=2)["amount"], 100)
        self.assertEqual(self.damage(damage_type="healing", attack=50, attack_multiplier=2)["amount"], 100)
        with self.assertRaisesRegex(ValueError, "目标"):
            self.damage(damage_type="physical", attack=100)
        with self.assertRaisesRegex(ValueError, "穿透"):
            self.damage(damage_type="elemental", attack=100, mitigation_stat=10, penetration_percent=30)

    def test_shield_and_barrier_order_is_observable(self):
        fragility = {"kind": "multiplier", "value": 2}
        barrier = {"kind": "barrier", "value": 40}
        first = self.damage(damage_type="true", attack=100, incoming_effects=[barrier, fragility])
        second = self.damage(damage_type="true", attack=100, incoming_effects=[fragility, barrier])
        self.assertEqual((first["amount"], second["amount"]), (120, 160))
        shield = self.damage(damage_type="true", attack=100, incoming_effects=[{"kind": "shield", "value": 2}, barrier])
        self.assertEqual((shield["amount"], shield["packet_outcome"]), (0, "blocked"))
        self.assertEqual([step["remaining"] for step in shield["incoming_trace"]], [1])

    def test_attack_speed_caps_cooldown_and_requires_frame_rule_for_quantization(self):
        result = self.rule("calculate_attack_interval", base_interval_seconds=1.2, attack_speed=800)
        self.assertEqual((result["panel_attack_speed"], result["cooldown_attack_speed"], result["cooldown_seconds"]), (800, 600, 0.2))
        self.assertNotIn("estimated_frames_at_1x", result)
        result = self.rule("calculate_attack_interval", base_interval_seconds=0.75, attack_speed=100, frame_rounding="nearest_even")
        self.assertEqual(result["estimated_frames_at_1x"], 22)
        result = self.rule("calculate_attack_interval", base_interval_seconds=0.75, attack_speed=100, frame_rounding="half_up")
        self.assertEqual(result["estimated_frames_at_1x"], 23)

    def test_inspiration_uses_strongest_rate_even_if_weaker_flat_and_reports_ties(self):
        result = self.rule("calculate_effect_stacking", effect="inspiration", rates_percent=[40, 35], provider_values=[500, 900])
        self.assertEqual(result["final_flat"], 200)
        result = self.rule("calculate_effect_stacking", effect="inspiration", rates_percent=[40, 40], provider_values=[500, 900])
        self.assertIsNone(result["final_flat"])
        self.assertEqual(result["candidate_final_flat"], [200, 360])
        self.assertAlmostEqual(self.rule("calculate_effect_stacking", effect="dodge", rates_percent=[25, 40])["dodge_percent"], 55)
        fragile = self.rule("calculate_effect_stacking", effect="fragile", rates_percent=[30, 40])
        self.assertEqual(fragile["applies_to"], ["physical", "arts", "true"])
        self.assertEqual(fragile["incoming_multiplier"], 1.4)

    def test_buff_cooldown_and_combined_resistance(self):
        self.assertEqual(self.rule("calculate_buff_duration", base_duration_seconds=8, elemental_recovery_speed=2)["nominal_duration_seconds"], 4)
        result = self.rule(
            "calculate_buff_duration", base_duration_seconds=8, status_duration_multiplier=0.5,
            abnormal_resistance_percent=50, slowdown_multiplier=0.5, heavy_mobility_flags=1,
        )
        self.assertEqual((result["decay_rate"], result["nominal_duration_seconds"]), (4, 2))
        self.assertTrue(self.rule("calculate_buff_duration", base_duration_seconds=1, slowdown_multiplier=0)["timer_stopped"])

    def test_sp_uses_integer_ticks_preserving_partial_cooldown(self):
        natural = self.rule(
            "calculate_sp_readiness", recovery_type="natural", required_sp=10, current_sp=7,
            seconds_until_first_tick=0.1, natural_ticks_per_second=2, paused_seconds=0.6,
        )
        self.assertEqual(natural["natural_ticks_needed"], 3)
        self.assertAlmostEqual(natural["nominal_seconds"], 1.7)
        attack = self.rule(
            "calculate_sp_readiness", recovery_type="on_attack", required_sp=9, current_sp=0, sp_per_event=2,
        )
        self.assertEqual(attack["qualified_events_needed"], 5)
        self.assertIsNone(attack["nominal_seconds"])

    def test_invalid_nonfinite_and_wrong_inputs(self):
        for invalid in (True, float("nan"), float("inf"), -50):
            with self.assertRaises(ValueError):
                self.damage(damage_type="true", attack=invalid)
        with self.assertRaises(ValueError):
            self.damage(damage_type="true", attack=200, outgoing_multipliers=[-0.4])
        with self.assertRaises(ValueError):
            run_combat_rule("calculate_damage_packet", {"damage_type": "true", "attack": 200, "random_field": True})


if __name__ == "__main__":
    unittest.main()
