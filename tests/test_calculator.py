import json
import os
import unittest
from unittest.mock import patch

from stronghold.calculator import clementia_agility_examples, run_calculator
from stronghold.simulation_pool import simulation_pool


class CalculatorTests(unittest.TestCase):
    def test_two_rounds_without_equipment(self):
        result = run_calculator("compare_skill_timing", {"ammo_duration_s": 40, "rounds": 2})
        self.assertEqual(result["clementia_windows_s"], [[17, 57], [102, 142]])
        supports = result["support"]
        self.assertEqual(supports["浊心斯卡蒂 S2"]["windows_s"], [[64, None]])
        self.assertEqual(supports["浊心斯卡蒂 S2"]["coverage_seconds_by_round"], [0, 40])
        self.assertEqual(supports["浊心斯卡蒂 S3"]["coverage_seconds_by_round"], [20, 3])
        self.assertEqual(supports["魔王 S2"]["coverage_seconds_by_round"], [32, 28])
        json.dumps(result, allow_nan=False)

    def test_rations_change_first_timing_and_can_reduce_overlap(self):
        result = run_calculator(
            "compare_skill_timing",
            {"ammo_duration_s": 40, "support_equipment": "elite_rations", "same_alliance_count": 7},
        )
        supports = result["support"]
        self.assertEqual(supports["浊心斯卡蒂 S2"]["windows_s"], [[22, None]])
        self.assertEqual(supports["浊心斯卡蒂 S2"]["coverage_seconds_by_round"], [35])
        self.assertEqual(supports["浊心斯卡蒂 S3"]["coverage_seconds_by_round"], [3])

    def test_tea_recurs_and_five_elite_rounds_sp_cost_up(self):
        result = run_calculator(
            "compare_skill_timing",
            {
                "ammo_duration_s": 10,
                "rounds": 2,
                "clementia_equipment": "elite_tea",
                "support_elite": False,
                "elite_sp_discount": True,
            },
        )
        self.assertEqual(result["clementia_windows_s"], [[3.2, 13.2], [38.8, 48.8]])
        self.assertEqual(result["support"]["浊心斯卡蒂 S2"]["first_ready_s"], 66)

    def test_holding_manual_skill_does_not_change_auto_trigger(self):
        result = run_calculator(
            "compare_skill_timing",
            {
                "ammo_duration_s": 40,
                "support_equipment": "elite_rations",
                "same_alliance_count": 7,
                "support_hold_until_s": 17,
            },
        )
        self.assertEqual(result["support"]["浊心斯卡蒂 S2"]["windows_s"], [[22, None]])
        self.assertEqual(result["support"]["浊心斯卡蒂 S3"]["first_ready_s"], 0)
        self.assertEqual(result["support"]["浊心斯卡蒂 S3"]["windows_s"], [[17, 37]])

    def test_later_round_can_have_its_own_duration(self):
        result = run_calculator(
            "compare_skill_timing",
            {"ammo_duration_s": 40, "rounds": 2, "later_ammo_durations_s": [20]},
        )
        self.assertEqual(result["clementia_ammo_durations_s"], [40, 20])
        self.assertEqual(result["clementia_windows_s"], [[17, 57], [102, 122]])
        skadi = result["support"]["浊心斯卡蒂 S2"]
        self.assertEqual(skadi["coverage_seconds_by_round"], [0, 20])
        self.assertAlmostEqual(skadi["coverage_fraction"], 1 / 3, places=6)

    def test_simulation_reproducibility_and_ammo_limit(self):
        args = {
            "base_attack": 867,
            "swallowed_attack": 4678,
            "defense": 800,
            "aegir_layers": 700,
            "ulpi_an_tier": "elite",
            "deep_patroller_tier": "elite",
            "trials": 50,
            "seed": 50,
        }
        result = run_calculator("simulate_clementia_s3", args)
        self.assertEqual(result, run_calculator("simulate_clementia_s3", result["inputs"]))
        self.assertEqual(result["completed_trials"], 50)
        self.assertEqual(result["mean_ammo_fired"], 10)
        self.assertEqual(result["mean_damage_by_type"]["erosion_burst"], 50000)
        self.assertAlmostEqual(sum(result["mean_damage_by_type"].values()), result["mean_damage"], delta=0.03)
        self.assertNotEqual(result["mean_damage"], run_calculator("simulate_clementia_s3", {**args, "seed": 51})["mean_damage"])
        json.dumps(result, allow_nan=False)

    def test_batched_simulation_keeps_results_across_worker_counts(self):
        args = {
            "base_attack": 1100, "defense": 800, "physical_evasion_percent": 23, "max_duration_s": 8,
            "battle_checkpoints_s": [0, 3, 8, 12], "battle_duration_s": 12, "trials": 3017, "seed": 11,
        }
        with patch.dict(os.environ, {"STRONGHOLD_SIM_WORKERS": "1"}), simulation_pool():
            serial = run_calculator("simulate_clementia_s3", args)
        with (patch.dict(os.environ, {"STRONGHOLD_SIM_WORKERS": "2"}),
              patch("stronghold.simulation_pool._cpu_capacity", return_value=2), simulation_pool()):
            parallel = run_calculator("simulate_clementia_s3", args)
        self.assertEqual(serial, parallel)
        self.assertEqual(parallel["trials"], 3017)
        self.assertEqual(parallel["completed_trials"], 0)
        self.assertEqual(parallel["first_s3_timeline"][-1]["mean_cumulative_damage"], parallel["mean_damage"])
        self.assertEqual(parallel["battle_window"]["incomplete_trials"], 3017)
        self.assertEqual(parallel["battle_window"]["mean_normal_damage_after_s3"], 0)
        self.assertGreater(parallel["battle_window"]["dps_standard_error"], 0)

    def test_multiple_bursts_can_share_one_ammo_window(self):
        result = run_calculator(
            "simulate_clementia_s3",
            {"base_attack": 10000, "defense": 0, "aegir_layers": 10000, "agility_layers": 490, "trials": 1},
        )
        self.assertEqual(result["mean_ammo_fired"], 10)
        self.assertGreater(result["mean_erosion_bursts"], 10)
        self.assertEqual(result["mean_seconds"], 34.0)

    def test_simulation_reports_censored_runs(self):
        result = run_calculator(
            "simulate_clementia_s3",
            {"base_attack": 5000, "defense": 0, "physical_evasion_percent": 100, "max_duration_s": 10, "trials": 1},
        )
        self.assertEqual(result["mean_damage"], 0)
        self.assertEqual(result["mean_ammo_fired"], 0)
        self.assertEqual(result["completed_trials"], 0)
        self.assertEqual(result["mean_seconds"], 10)

    def test_first_skill_timeline_counts_hits_at_their_battle_time(self):
        args = {"base_attack": 1000, "defense": 0, "erosion_threshold": 1, "start_time_s": 30, "trials": 1, "seed": 1}
        result = run_calculator("simulate_clementia_s3", {
            **args, "battle_checkpoints_s": [180, 0, 29.99, 30, 30.99, 31, 31.19, 31.2, 120],
        })
        timeline = {row["battle_time_s"]: row["mean_cumulative_damage"] for row in result["first_s3_timeline"]}
        self.assertEqual(timeline, {
            0: 0, 29.99: 0, 30: 7700, 30.99: 12400,
            31: 12400, 31.19: 12400, 31.2: 14400,
            120: result["mean_damage"], 180: result["mean_damage"],
        })
        self.assertEqual(result["completed_trials"], 1)
        self.assertEqual(result, run_calculator("simulate_clementia_s3", result["inputs"]))
        plain = run_calculator("simulate_clementia_s3", args)
        self.assertNotIn("first_s3_timeline", plain)
        self.assertEqual(plain["mean_damage"], result["mean_damage"])
        self.assertEqual(plain["mean_dps"], result["mean_dps"])

    def test_battle_window_keeps_first_skill_and_carries_reduced_defense_into_normal_hits(self):
        arguments = {
            "base_attack": 1000, "defense": 800, "erosion_threshold": 1, "start_time_s": 10,
            "trials": 1, "seed": 1,
        }
        legacy = run_calculator("simulate_clementia_s3", arguments)
        last_impact = 10 + legacy["mean_seconds"]
        window_end = last_impact + 1.25
        times = [1.19, 1.2, 9.99, last_impact + 0.1, window_end]
        result = run_calculator("simulate_clementia_s3", {
            **arguments, "battle_duration_s": window_end, "battle_checkpoints_s": times,
        })
        window = result["battle_window"]
        for field in ("mean_damage", "mean_dps", "mean_seconds", "mean_damage_by_type", "mean_ammo_fired"):
            self.assertEqual(result[field], legacy[field])
        values = [entry["mean_cumulative_damage"] for entry in window["timeline"]]
        self.assertEqual(values[0], 0)
        self.assertGreater(values[1], 0)
        self.assertEqual(values[2], window["mean_normal_damage_before_s3"])
        self.assertEqual(window["mean_first_s3_damage"], legacy["mean_damage"])
        self.assertEqual(values[4], window["mean_damage"])
        # Ten bursts have driven the defense from 800 to zero by the one post-skill normal hit.
        self.assertIn(values[4] - values[3], (1000, 1350))
        # Other normal hits now occur between the final launch and final impact.
        self.assertGreater(window["mean_normal_damage_after_s3"], values[4] - values[3])
        self.assertEqual(window["mean_dps"], round(window["mean_damage"] / window_end, 2))
        self.assertIsNone(window["dps_standard_error"])
        self.assertEqual(window["incomplete_trials"], 0)
        self.assertEqual(result, run_calculator("simulate_clementia_s3", result["inputs"]))

    def test_normals_do_not_proc_erosion_without_first_s3(self):
        arguments = {
            "base_attack": 1000, "defense": 0, "erosion_threshold": 1, "start_time_s": 10,
            "trials": 1, "battle_duration_s": 4, "battle_checkpoints_s": [0, 1.19, 1.2],
        }
        default_hit = run_calculator("simulate_clementia_s3", arguments)["battle_window"]
        immediate_hit = run_calculator("simulate_clementia_s3", {
            **arguments, "normal_first_hit_delay_s": 0,
        })["battle_window"]
        self.assertEqual(default_hit["timeline"][1]["mean_cumulative_damage"], 0)
        self.assertIn(default_hit["timeline"][2]["mean_cumulative_damage"], (1000, 1350))
        self.assertIn(immediate_hit["timeline"][0]["mean_cumulative_damage"], (1000, 1350))
        self.assertGreaterEqual(default_hit["mean_damage"], 3000)
        self.assertLessEqual(default_hit["mean_damage"], 4050)
        self.assertEqual(default_hit["mean_first_s3_damage"], 0)
        self.assertEqual(default_hit["mean_normal_damage_after_s3"], 0)
        self.assertEqual(default_hit["incomplete_trials"], 0)

    def test_scoped_hits_amplify_own_damage_and_trigger_erosion_from_dealt_physical_damage(self):
        arguments = {"base_attack": 1000, "defense": 0, "erosion_threshold": 1, "max_duration_s": 2, "trials": 1, "seed": 1}
        plain = run_calculator("simulate_clementia_s3", arguments)["mean_damage_by_type"]
        scoped = run_calculator("simulate_clementia_s3", {**arguments, "scope_damage_multiplier": 1.5})["mean_damage_by_type"]
        for key in ("attack_physical", "shell_physical", "shell_elemental"):
            self.assertEqual(scoped[key], round(plain[key] * 1.5, 2))
        self.assertEqual(plain["erosion_burst"], 5000)
        self.assertEqual(scoped["erosion_burst"], 5000)

        before_second_attack = {**arguments, "erosion_threshold": 650, "max_duration_s": 1}
        plain = run_calculator("simulate_clementia_s3", before_second_attack)
        scoped = run_calculator("simulate_clementia_s3", {**before_second_attack, "scope_damage_multiplier": 1.5})
        self.assertEqual(plain["mean_erosion_bursts"], 0)
        self.assertEqual(scoped["mean_erosion_bursts"], 1)

    def test_agility_window_uses_same_time_horizon_and_exposes_inputs(self):
        examples = clementia_agility_examples((300,), trials=4, battle_duration_s=97.5)
        self.assertEqual(examples["battle_duration_s"], 97.5)
        self.assertEqual(examples["scenario_inputs"]["A"]["agility_layers"], 40)
        self.assertNotIn("agility_layers", examples["scenario_inputs"]["B"])
        for case in examples["cases"]:
            self.assertIn("crossover_intervals", case["battle_window"])
            for choice in ("A", "B"):
                window = case["battle_window"][choice]
                self.assertEqual(window["timeline"][-1]["battle_time_s"], 97.5)
                self.assertEqual(window["mean_damage"], window["timeline"][-1]["mean_cumulative_damage"])
                self.assertGreater(window["mean_normal_damage_before_s3"], 0)
                self.assertEqual(window["incomplete_trials"], 0)

    def test_agility_example_scan_reports_relative_dps_and_sampled_lead_changes(self):
        examples = clementia_agility_examples(trials=500)
        self.assertEqual(examples["skill_start_s"], {"A": 31, "B": 17})
        self.assertEqual(examples["damage_multipliers"]["A"]["attack_multiplier"], 1.8)
        self.assertEqual(examples["damage_multipliers"]["B"]["attack_multiplier"], 2)
        self.assertEqual(
            [(case["aegir_layers"], case["elite_agility_layers"]) for case in examples["cases"]],
            [(300, None), (700, None), (300, 39), (300, 20)],
        )
        expected_intervals = ((94, 95), (82, 83), None, (100, 101))
        original_normal_dps = (20678.66, 22595.38, 25560.01, 23955.9)
        for case, expected_interval, expected_original_dps in zip(
            examples["cases"], expected_intervals, original_normal_dps, strict=True,
        ):
            with self.subTest(aegir=case["aegir_layers"], elite_agility=case["elite_agility_layers"]):
                timeline = case["first_s3_cumulative_damage"]
                self.assertEqual(timeline["A"][:3], [0, 0, 0])
                self.assertGreater(timeline["B"][1], 0)
                for choice in ("A", "B"):
                    branch = case[choice]
                    self.assertEqual(branch["completed_trials"], examples["trials"])
                    self.assertEqual(timeline[choice][-1], branch["mean_damage"])
                    self.assertEqual(branch["mean_erosion_bursts"], 10)
                    self.assertEqual(branch["erosion_bursts_per_second"], round(10 / branch["mean_seconds"], 4))
                for metric in ("mean_damage", "mean_dps"):
                    relative_percent = round((case["A"][metric] / case["B"][metric] - 1) * 100, 2)
                    self.assertEqual(case["relative_A_to_B_pct"][metric], relative_percent)
                aura_gain = case["normal_rank_aura_gain"]
                forty_dps = case["A"]["mean_dps"]
                self.assertEqual(aura_gain["original_agility_layers"], case["elite_agility_layers"])
                self.assertEqual(aura_gain["original_mean_dps"], expected_original_dps)
                self.assertEqual(aura_gain["forty_mean_dps"], forty_dps)
                self.assertEqual(aura_gain["absolute_dps_gain"], round(forty_dps - expected_original_dps, 2))
                self.assertEqual(aura_gain["relative_dps_gain_pct"], round((forty_dps / expected_original_dps - 1) * 100, 2))
                if expected_interval is None:
                    self.assertEqual(case["crossover_intervals"], [])
                else:
                    before, after = expected_interval
                    self.assertEqual(case["crossover_intervals"], [{"from_s": before, "to_s": after, "new_leader": "A"}])

        shared = {
            "swallowed_attack": 4700, "defense": 800, "erosion_threshold": 2000, "aegir_layers": 700,
            "trials": examples["trials"], "seed": examples["seed"], "battle_checkpoints_s": [82, 83],
        }
        normal = run_calculator("simulate_clementia_s3", {
            **shared, "base_attack": 840, "elite": False, "agility_layers": 40, "start_time_s": 31,
        })
        elite = run_calculator("simulate_clementia_s3", {**shared, "base_attack": 954, "elite": True, "start_time_s": 17})
        self.assertLess(normal["first_s3_timeline"][0]["mean_cumulative_damage"], elite["first_s3_timeline"][0]["mean_cumulative_damage"])
        self.assertGreater(normal["first_s3_timeline"][1]["mean_cumulative_damage"], elite["first_s3_timeline"][1]["mean_cumulative_damage"])
        self.assertIn("https://prts.wiki/index.php?oldid=457327", [source["revision_url"] for source in examples["sources"]])
        json.dumps(examples, allow_nan=False)

    def test_tool_rejects_invalid_arguments(self):
        for args in ({}, {"ammo_duration_s": True}, {"ammo_duration_s": float("nan")}, {"ammo_duration_s": 10, "rounds": 0}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                run_calculator("compare_skill_timing", args)

        for duration in ([False], [0], [float("nan")], [10, 10, 10], [10, 10], 20):
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                run_calculator(
                    "compare_skill_timing",
                    {"rounds": 2, "ammo_duration_s": 10, "later_ammo_durations_s": duration},
                )


if __name__ == "__main__":
    unittest.main()
