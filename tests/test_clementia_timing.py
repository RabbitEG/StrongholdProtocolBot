"""Regression checks for the narrow S3 model's stated timing assumptions."""

import unittest
from random import Random

from stronghold.calculator import _Battle, _trial, run_calculator


class ClementiaTimingTests(unittest.TestCase):
    def test_first_shell_and_following_shells_hit_halfway_between_seconds(self):
        result = run_calculator("simulate_clementia_s3", {
            "base_attack": 1000, "defense": 0, "erosion_threshold": 1,
            "attack_speed_bonus": -1000, "max_duration_s": 4, "trials": 1, "seed": 1,
            "battle_checkpoints_s": [0, 0.49, 0.5, 1.49, 1.5, 2.49, 2.5],
        })
        timeline = {row["battle_time_s"]: row["mean_cumulative_damage"] for row in result["first_s3_timeline"]}
        self.assertEqual(timeline[0], timeline[0.49])
        self.assertGreater(timeline[0.5], timeline[0.49])
        self.assertEqual(timeline[1.49], timeline[0.5])
        self.assertGreater(timeline[1.5], timeline[1.49])
        self.assertEqual(timeline[2.49], timeline[1.5])
        self.assertGreater(timeline[2.5], timeline[2.49])
        self.assertTrue(any("尚未实机确认" in entry for entry in result["assumptions"]))

    def test_attack_buff_is_snapshotted_at_launch(self):
        result = run_calculator("simulate_clementia_s3", {
            "base_attack": 1000, "defense": 0, "elite": False,
            "aegir_layers": 1000, "ulpi_an_tier": "elite", "buff_seconds": 0.25,
            "erosion_threshold": 1, "attack_speed_bonus": -1000,
            "max_duration_s": 1, "trials": 1, "seed": 1,
        })
        # The buff ends before the first shell lands, but was active at launch.
        self.assertEqual(result["mean_damage_by_type"]["shell_elemental"], 3600)

    def test_expiring_mark_can_fire_at_the_same_frame_the_tile_unlocks(self):
        battle = _Battle(
            attack_multiplier=2, shell_physical_multiplier=2.7, shell_elemental_multiplier=2,
            attack_in_buff=1000, attack_out_of_buff=1000, interval_in_buff=15, interval_out_of_buff=15,
            buff_end=10000, limit=105, base_defense=0, erosion_threshold=1, erosion_scale=0.2,
            elemental_scale=1, physical_hit_chance=1, physical_scale=1, scope_damage_multiplier=1,
            crit_multiplier=1.35, cooldown_frames=75,
        )
        trial = _trial(battle, Random(1))
        self.assertEqual(trial.rounds_fired, 2)
        self.assertEqual(trial.bursts, 2)

    def test_normals_resume_after_tenth_launch_while_shells_are_still_flying(self):
        base = {
            "base_attack": 10000, "defense": 0, "aegir_layers": 10000,
            "agility_layers": 490, "erosion_threshold": 1, "trials": 1, "seed": 1,
        }
        full = run_calculator("simulate_clementia_s3", base)
        self.assertEqual(full["mean_seconds"], 34.0)
        window = run_calculator("simulate_clementia_s3", {
            **base, "battle_duration_s": 32.5, "battle_checkpoints_s": [32.5],
        })["battle_window"]
        self.assertGreater(window["mean_normal_damage_after_s3"], 0)
        self.assertLess(window["mean_first_s3_damage"], full["mean_damage"])


if __name__ == "__main__":
    unittest.main()
