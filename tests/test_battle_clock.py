import os
import unittest

from stronghold.battle_clock import clock_for, clock_label
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.report_components import build_components
from stronghold.settings import load_config


class ClockTests(unittest.TestCase):
    def test_real_time_and_overtime_are_converted_once(self):
        clock = clock_for({})
        self.assertEqual((clock["real_s"], clock["battle_s"], clock["run_s"]), (160, 240, 270))
        self.assertIn("40 点生命", clock_label({"clock": clock}))
        for lp, t in zip((0, 20, 40, 60), clock["checkpoints_s"], strict=True):
            self.assertEqual(clock_for({"remaining_lp": lp})["battle_s"], t)
            self.assertEqual(clock_for({"real_time_s": 120 + lp})["battle_s"], t)
            self.assertEqual(clock_for({"time_s": t})["battle_s"], t)
        self.assertEqual(clock_for({"target": {"kind":"fixed", "leader_threshold":False},
                                    "real_time_s": 60})["battle_s"], 120)

    def test_invalid_windows(self):
        for args in ({"time_s": 160, "real_time_s": 160}, {"remaining_lp": 1.1},
                     {"remaining_lp": True}, {"real_time_s": 401}, {"boss_round": False},
                     {"target": {"kind":"fixed"}, "boss_round":False, "remaining_lp": 20}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                clock_for(args)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需配置独立上游引擎")
class ClockIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    def fight(self, **opts):
        args = dict(target=dict(kind="fixed", hp=50000000, defense=600, row=10, col=5),
                    trials=1, seed=42, plans=[dict(label="测试", units=[
                        dict(name="克莱门莎", skill=3, elite=True, row=10, col=4, dir="RIGHT")])])
        args.update(opts)
        result = self.engine.run(BATTLE_NAME, args)
        self.assertNotIn("error", result, result.get("error"))
        if result["clock"]["checkpoints_s"]:
            tables = build_components(BATTLE_NAME, result)
            title = next(t["title"] for t in tables if t["id"].startswith("battle-times-"))
            self.assertIn(args["plans"][0]["units"][0]["name"], title)
            self.assertIn(result["model"], title)
        return result["plans"][0]["points"][0]["fights"][0]

    def test_snapshot_matches_independent_runs_and_uses_main_dps(self):
        main = self.fight()
        self.assertEqual(main["ticks_first_seed"], 4800)
        self.assertGreater(main["focus"]["damage"], 0)
        for explicit in (dict(real_time_s=160), dict(remaining_lp=40), dict(time_s=240)):
            other = self.fight(**explicit)
            for field in ("focus", "team", "units", "window_dps", "effective_dps"):
                self.assertEqual(main[field], other[field], field)
        for point in main["checkpoints"]:
            at_t = self.fight(time_s=point["battle_s"])
            self.assertEqual(point["focus"], at_t["focus"]["leader_damage"])
        self.assertGreater(main["checkpoints"][-1]["focus"], main["focus"]["leader_damage"])

    def test_clock_switch_is_per_run(self):
        for boss, frames in ((True,1200), (False,1800), (True,1200)):
            fight = self.fight(time_s=60, boss_round=boss)
            self.assertEqual(fight["ticks_first_seed"], frames)

    def test_wave_is_optional_and_keeps_leader_metric_separate(self):
        opts = dict(target=dict(kind="round15_profile", state_ids=["boss_8:base"]),
                    plans=[dict(label="测试", units=[dict(name="荒芜拉普兰德", skill=2)])])
        baseline = self.fight(**opts)
        wave = self.fight(**opts, model="L2")
        self.assertEqual(baseline["ticks_first_seed"], wave["ticks_first_seed"])
        self.assertFalse(baseline.get("add_counts"))
        for key in ("wave", "summon", "expired"):
            self.assertGreater(wave["add_counts"][key], 0)
        self.assertGreater(wave["focus"]["damage"], wave["focus"]["leader_damage"])
        self.assertEqual(wave["checkpoints"][2]["focus"], wave["focus"]["leader_damage"])
        self.assertEqual(wave["checkpoints"][3]["focus"],
                         self.fight(**opts, model="L2", time_s=270)["focus"]["leader_damage"])
