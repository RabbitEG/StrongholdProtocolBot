import unittest
from unittest.mock import patch

from stronghold.calculator import simulate_clementia_s3
from stronghold.swallow_scan import calculate_swallow_sensitivity


PLAN_A = {"base_attack": 840, "defense": 800, "elite": False, "aegir_layers": 300, "agility_layers": 40, "start_time_s": 31}
PLAN_B = {"base_attack": 954, "defense": 800, "elite": True, "aegir_layers": 300, "agility_layers": 20, "start_time_s": 17}


class SwallowSensitivityTest(unittest.TestCase):
    def test_noncrit_threshold_uses_target_defense_and_exact_integer_boundary(self):
        result = calculate_swallow_sensitivity(plan_a=PLAN_A, plan_b=PLAN_B,
                                               swallowed_attack_values=[4700, 4716], trials=2)
        thresholds = result["noncrit_single_hit_thresholds"]
        ordinary = {case["defense"]: case for case in thresholds["A"]["cases"]}
        elite = {case["defense"]: case for case in thresholds["B"]["cases"]}
        self.assertEqual(ordinary[800]["required_swallowed_attack"], 5160)
        self.assertAlmostEqual(ordinary[0]["required_swallowed_attack"], 10000 / 1.8 - 840)
        self.assertEqual(ordinary[0]["required_whole_swallowed_attack"], 4716)
        self.assertEqual(elite[800]["required_whole_swallowed_attack"], 4446)
        self.assertEqual(elite[0]["required_whole_swallowed_attack"], 4046)
        self.assertLess((840 + 4715) * 1.8 * 0.20, 2000)
        self.assertGreaterEqual((840 + 4716) * 1.8 * 0.20, 2000)

    def test_range_executes_each_plan_and_labels_only_observed_reversals(self):
        result = calculate_swallow_sensitivity(plan_a=PLAN_A, plan_b=PLAN_B,
                                               swallowed_attack_values=[6500, 2500, 4700], trials=24,
                                               seed=42, battle_checkpoints_s=[105, 60])
        self.assertEqual(result["total_trials"], 144)
        self.assertEqual([row["swallowed_attack"] for row in result["samples"]], [2500, 4700, 6500])
        low, middle, high = result["samples"]
        for plan, key in ((PLAN_A, "plan_a"), (PLAN_B, "plan_b")):
            direct = simulate_clementia_s3(**plan, swallowed_attack=4700, trials=24, seed=42, battle_checkpoints_s=[60, 105])
            self.assertEqual(middle[key]["mean_dps"], direct["mean_dps"])
            self.assertEqual(middle[key]["first_s3_timeline"], direct["first_s3_timeline"])
        self.assertLess(low["damage_delta_a_minus_b"], 0)
        self.assertGreater(middle["damage_delta_a_minus_b"], 0)
        self.assertGreater(high["damage_delta_a_minus_b"], 0)
        self.assertEqual(result["damage_crossover_intervals"], [
            {"from_swallowed_attack": 2500, "to_swallowed_attack": 4700, "new_leader": "A"},
        ])
        self.assertEqual(result["dps_crossover_intervals"], [])

    def test_fixed_window_preserves_actual_dps_and_skips_incomplete_deltas(self):
        a = {**PLAN_A, "battle_duration_s": 120}
        b = {**PLAN_B, "battle_duration_s": 120}
        values = {"swallowed_attack_values": [4700, 4716], "trials": 2, "seed": 42, "battle_checkpoints_s": [60]}
        complete = calculate_swallow_sensitivity(plan_a=a, plan_b=b, **values)
        row = complete["samples"][0]
        direct = simulate_clementia_s3(**a, swallowed_attack=4700, trials=2, seed=42, battle_checkpoints_s=[60])
        self.assertEqual(complete["battle_duration_s"], 120)
        self.assertEqual(row["plan_a"]["battle_window"], direct["battle_window"])
        self.assertEqual(row["battle_dps_delta_a_minus_b"], round(
            direct["battle_window"]["mean_dps"] - row["plan_b"]["battle_window"]["mean_dps"], 2,
        ))
        incomplete = calculate_swallow_sensitivity(plan_a={**a, "max_duration_s": 1}, plan_b=b, **values)
        for row in incomplete["samples"]:
            self.assertEqual(row["plan_a"]["battle_window"]["incomplete_trials"], 2)
            self.assertIsNone(row["battle_dps_delta_a_minus_b"])
            self.assertIsNone(row["battle_window_damage_delta_a_minus_b"])
        self.assertEqual(incomplete["battle_dps_crossover_intervals"], [])

    def test_threshold_respects_physical_floor_and_full_erosion_resistance(self):
        a = {**PLAN_A, "base_attack": 100, "defense": 100_000, "erosion_threshold": 1000, "max_duration_s": 1}
        b = {**PLAN_B, "erosion_resistance_percent": 100, "max_duration_s": 1}
        result = calculate_swallow_sensitivity(plan_a=a, plan_b=b, swallowed_attack_values=[0, 1000], trials=2)
        thresholds = result["noncrit_single_hit_thresholds"]
        self.assertAlmostEqual(thresholds["A"]["cases"][0]["required_swallowed_attack"], 100000 / 1.8 - 100)
        self.assertTrue(all(case["required_swallowed_attack"] is None for case in thresholds["B"]["cases"]))

    def test_rejects_invalid_samples_and_excess_work_before_launching(self):
        baseline = {"plan_a": PLAN_A, "plan_b": PLAN_B, "swallowed_attack_values": [4700, 4716], "trials": 2}
        with patch("stronghold.swallow_scan.run_simulation_batches") as run:
            for override in (
                {"swallowed_attack_values": [4700, 4700]},
                {"swallowed_attack_values": [4700, float("nan")]},
                {"swallowed_attack_values": list(range(8)), "trials": 48_000},
                {"plan_a": {**PLAN_A, "swallowed_attack": 4700}},
                {"plan_a": {**PLAN_A, "battle_duration_s": 120}},
            ):
                with self.subTest(override=override), self.assertRaises(ValueError):
                    calculate_swallow_sensitivity(**{**baseline, **override})
            run.assert_not_called()
