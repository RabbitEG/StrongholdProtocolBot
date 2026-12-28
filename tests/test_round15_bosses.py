import sqlite3
import unittest
from statistics import fmean

from stronghold.calculator import run_calculator
from stronghold.round15_bosses import (
    MAX_ROUND15_TRIALS_PER_PLAN_PER_BOSS,
    compare_round15_clementia_bosses,
    lookup_round15_bosses,
)
from stronghold.store import KnowledgeStore


PLAN_A = {"base_attack": 840, "elite": False, "agility_layers": 40, "aegir_layers": 300,
          "swallowed_attack": 4700, "start_time_s": 31}
PLAN_B = {"base_attack": 954, "elite": True, "aegir_layers": 300, "swallowed_attack": 4700, "start_time_s": 17}


class Round15BossTests(unittest.TestCase):
    def test_reference_lookup_contains_profiles_and_sources_without_plans(self):
        result = lookup_round15_bosses()
        self.assertEqual([boss["alias"] for boss in result["bosses"]], list("胄铳管械茧鳍"))
        self.assertEqual(result["sources"][0]["revision"], 456789)
        self.assertEqual(result["bosses"][2]["hitbox"]["offset_right"], 1)
        self.assertIsNone(result["bosses"][-1]["hitbox"])

    def test_six_profiles_and_both_scenarios_use_real_simulation(self):
        result = compare_round15_clementia_bosses(plan_a=PLAN_A, plan_b=PLAN_B, trials=8)
        rows = result["bosses"]
        self.assertEqual((result["mode"], result["round"], result["enemy_set"]), ("终极模拟", 15, "隐秘核心"))
        self.assertEqual(result["total_trials"], 96)
        self.assertEqual([row["boss"]["alias"] for row in rows], list("胄铳管械茧鳍"))
        self.assertEqual([row["boss"]["round15_hp"] for row in rows],
                         [10_773_000, 8_073_000, 14_079_000, 8_229_375, 10_644_750, 8_196_875])
        self.assertEqual([row["boss"]["hidden_core_base_defense"] for row in rows], [1200, 1100, 700, 600, 800, 600])
        self.assertEqual([row["boss"]["physical_reduction_percent"] for row in rows], [0, 80, 0, 0, 0, 0])
        for row in rows:
            for side, plan in (("plan_a", PLAN_A), ("plan_b", PLAN_B)):
                boss = row["boss"]
                direct = run_calculator("simulate_clementia_s3", {
                    **plan, "defense": boss["hidden_core_base_defense"],
                    "physical_reduction_percent": boss["physical_reduction_percent"],
                    "battle_duration_s": 240, "trials": 8, "battle_checkpoints_s": [0, 60, 120],
                })
                self.assertEqual(row[side]["mean_dps"], direct["mean_dps"])
                self.assertEqual(row[side]["battle_window"]["mean_damage"], direct["battle_window"]["mean_damage"])
        self.assertNotIn("equal_mean", result)
        equal = compare_round15_clementia_bosses(plan_a=PLAN_A, plan_b=PLAN_B, trials=8, aggregate=True)["equal_mean"]
        self.assertEqual(equal["weights"], dict.fromkeys("胄铳管械茧鳍", 1 / 6))
        self.assertEqual(equal["plan_a"]["mean_dps"], round(fmean(row["plan_a"]["mean_dps"] for row in rows), 2))
        self.assertEqual(equal["plan_b"]["battle_window"]["mean_dps"],
                         round(fmean(row["plan_b"]["battle_window"]["mean_dps"] for row in rows), 2))
        self.assertEqual([point["battle_time_s"] for point in equal["plan_a"]["battle_window"]["timeline"]], [0, 60, 120, 180, 210, 240])

    def test_conditional_reductions_are_explicit_fixed_target_states(self):
        plan = {**PLAN_A, "start_time_s": 0}
        result = compare_round15_clementia_bosses(
            plan_a=plan, plan_b=plan, battle_duration_s=12, trials=4,
            gun_adds_present=False, machine_outer_armor=True, fin_shield_active=True,
        )
        profiles = [row["boss"] for row in result["bosses"]]
        self.assertEqual([profile["physical_reduction_percent"] for profile in profiles], [0, 0, 0, 50, 0, 70])
        self.assertEqual([profile["all_damage_reduction_percent"] for profile in profiles], [0, 0, 0, 50, 0, 0])
        self.assertTrue(all(row["battle_dps_delta_a_minus_b"] == 0 for row in result["bosses"]))

    def test_applies_explicit_scope_only_to_the_given_boss_and_plan(self):
        plans = {"plan_a": {**PLAN_A, "scope_damage_multiplier": 1.5}, "plan_b": {**PLAN_B, "scope_damage_multiplier": 1.3}}
        plain = compare_round15_clementia_bosses(**plans, trials=4)
        scoped = compare_round15_clementia_bosses(**plans, trials=4, scope_coverage_by_boss={"胄": {"A": True}})
        self.assertEqual(scoped["bosses"][0]["scope_coverage"], {"A": True, "B": False})
        self.assertEqual(scoped["bosses"][0]["scope_applied_multipliers"], {"A": 1.5, "B": 1})
        self.assertGreater(scoped["bosses"][0]["plan_a"]["mean_damage"], plain["bosses"][0]["plan_a"]["mean_damage"])
        self.assertEqual(scoped["bosses"][0]["plan_b"], plain["bosses"][0]["plan_b"])
        self.assertEqual(scoped["bosses"][1:], plain["bosses"][1:])

    def test_hides_fixed_window_dps_delta_when_simulation_lacks_remaining_events(self):
        plan = {**PLAN_A, "start_time_s": 0, "max_duration_s": 1}
        result = compare_round15_clementia_bosses(plan_a=plan, plan_b=plan, battle_duration_s=20, trials=2, aggregate=True)
        self.assertTrue(all(row["battle_dps_delta_a_minus_b"] is None for row in result["bosses"]))
        self.assertEqual(result["equal_mean"]["plan_a"]["battle_window"]["incomplete_trials"], 12)
        self.assertIsNone(result["equal_mean"]["battle_dps_delta_a_minus_b"])

    def test_verifies_boss_profiles_against_cached_round_and_base_revisions(self):
        store = KnowledgeStore()
        if not store.path.is_file() or store.status()["patch"] != "1.0.1":
            self.skipTest("需要所用的 1.0.1 PRTS 资料快照")

        result = compare_round15_clementia_bosses(plan_a=PLAN_A, plan_b=PLAN_B, battle_duration_s=1, trials=1)
        with sqlite3.connect(store.path.resolve().as_uri() + "?mode=ro", uri=True) as database:
            for row in result["bosses"]:
                boss = row["boss"]
                with self.subTest(boss=boss["alias"]):
                    report = database.execute("""
                        SELECT p.text FROM passages AS p JOIN sources AS s ON p.source_id = s.id
                        WHERE s.kind = 'enemy_report' AND s.revision = 456789
                          AND p.subject = ? AND p.section LIKE '% / 终极模拟'
                    """, (boss["name"],)).fetchone()
                    self.assertIn(f"隐秘核心第15回合领袖生命值 {boss['round15_hp']:,}", report[0])

                    profile = database.execute("""
                        SELECT p.text FROM passages AS p JOIN sources AS s ON p.source_id = s.id
                        WHERE s.title = ? AND s.revision = ? AND p.section = '级别0(隐秘核心)'
                    """, (boss["name"], boss["source"]["revision"])).fetchone()
                    columns = profile[0].split("最大生命值 │ 攻击力 │ 防御力 │ 法术抗性 │ 攻击半径 │ 重量\n", 1)[1].splitlines()[0].split(" │ ")
                    self.assertEqual(int(columns[2]), boss["hidden_core_base_defense"])
                    self.assertEqual(int(columns[3]), boss["hidden_core_base_arts_resistance"])

    def test_rejects_overrides_and_unmodeled_high_hit_cap(self):
        for options in (
            {"plan_a": {**PLAN_A, "defense": 0}},
            {"plan_a": {**PLAN_A, "base_attack": 100_000, "attack_percent_bonus": 100}},
            {"trials": MAX_ROUND15_TRIALS_PER_PLAN_PER_BOSS + 1},
            {"battle_duration_s": 10, "battle_checkpoints_s": [20]},
            {"gun_adds_present": 1},
            {"scope_coverage_by_boss": {"铳": {"A": 0.9}}},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                compare_round15_clementia_bosses(**({"plan_a": PLAN_A, "plan_b": PLAN_B} | options))
