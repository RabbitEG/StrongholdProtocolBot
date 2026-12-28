"""DPS statistics must use the experiment's requested enemy-damage metric."""

import unittest
from stronghold.battle_engine import BattleEngine, BATTLE_NAME
from stronghold.settings import load_config
from tests.run_engine_acceptance import clementia, with_leader_waves


class RateAttributionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        if cls.engine is None:
            raise unittest.SkipTest("需要本地战斗引擎")

    def scenario(self, model="L2"):
        a = with_leader_waves(clementia) if model == "L2" else clementia()
        a["target"].update(boss_ids=["boss_8"], state_ids=["boss_8:base"])
        a["plans"] = a["plans"][:1]
        a.update(time_s=240, seed=42, trials=2, sample_every_s=10)
        a["plans"][0]["warmup_s"] = 60
        return a

    def run_case(self, a):
        r = self.engine.run(BATTLE_NAME, a)
        self.assertTrue(r.get("complete"), r)
        f = r["plans"][0]["points"][0]["fights"][0]
        return r, f, f["units"]["克莱门莎"]

    def test_l2_selected_metric_and_seed_averaging(self):
        a = self.scenario()
        results = {}
        for metric in ("leader_damage", "damage"):
            r, f, u = self.run_case(dict(a, metric=metric))
            results[metric] = u
            self.assertEqual(u["rate_metric"], metric)
            start = next(row[metric] for row in f["timeline"] if row["t"] == 60)
            end = next(row[metric] for row in f["timeline"] if row["t"] == 240)
            self.assertAlmostEqual(u["warmed_dps"], (end - start) / 180, places=2)
            singles = []
            for seed in r["seeds"]:
                _, _, one = self.run_case(dict(a, metric=metric, seed=seed, trials=1))
                singles.append(one)
            for key in ("skill_dps", "cycle_dps", "warmed_dps"):
                self.assertTrue(all(row[key] is not None for row in singles), key)
                self.assertAlmostEqual(u[key], sum(row[key] for row in singles) / len(singles), places=2)
        for key in ("skill_dps", "cycle_dps", "warmed_dps"):
            self.assertGreater(results["damage"][key], results["leader_damage"][key], key)

    def test_l1_default_leader_unchanged_and_damage_equal(self):
        a = self.scenario("L1")
        default, _, u = self.run_case(a)
        leader, _, v = self.run_case(dict(a, metric="leader_damage"))
        all_targets, _, w = self.run_case(dict(a, metric="damage"))
        self.assertEqual(default["metric"], "leader_damage")
        self.assertEqual(u["rate_metric"], "leader_damage")
        for key in ("skill_dps", "cycle_dps", "warmed_dps"):
            self.assertEqual(u[key], v[key])
            self.assertAlmostEqual(u[key], w[key], places=3)

    def test_shortened_damage_window_does_not_add_outside_damage(self):
        a = self.scenario()
        a["plans"][0]["effective_output_s"] = 120
        a["plans"][0]["warmup_s"] = 60
        r, f, u = self.run_case(dict(a, metric="damage"))
        start = next(row["damage"] for row in f["timeline"] if row["t"] == 60)
        finish = next(row["damage"] for row in f["timeline"] if row["t"] == 120)
        # Current DPS denominator is the full warmup-to-end interval; only
        # damage inside the effective window contributes to its numerator.
        self.assertAlmostEqual(u["warmed_dps"], (finish - start) / 180, places=2)
