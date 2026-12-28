"""Integration checks against the same read-only simulator mounts as production."""
import os
import unittest
from pathlib import Path

from stronghold.battle_engine import BATTLE_NAME, CATALOG_NAME, BattleEngine
from stronghold.local_execution import run_isolated
from stronghold.settings import load_config
from stronghold.regulation_rules import RULE_REVISION, corrected_source, regulation_mounts


class RegulationPin(unittest.TestCase):
    def test_source_drift_rejected_before_applying_changes(self):
        with self.assertRaisesRegex(ValueError, "已变化"):
            corrected_source("bosses.js", b"unknown version")


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需配置独立战斗引擎")
class RegulationRules(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    def probe(self, file):
        engine = self.engine
        mounts = {"/node": engine.node, "/engine": engine.root, "/probe.mjs": Path(__file__).with_name(file)}
        with regulation_mounts(engine.root) as overlay:
            mounts.update(overlay)
            entry = "import('/probe.mjs').catch(e => console.log(JSON.stringify({probeError:e.stack})))"
            result = run_isolated(["/node", "--input-type=module", "-e", entry], {}, mounts=mounts, cpu=10, wall=20,
                                  memory=3 * 1024**3, output_limit=1_000_000)
        self.assertNotIn("probeError", result, result.get("probeError"))
        return result

    def test_mote_collision_bind_and_bard_priority(self):
        self.assertEqual(self.probe("cetsyr_probe.mjs"), {"hits": 6})

    def test_drone_damage_obeys_leader_limit(self):
        cases = self.probe("leader_link_probe.mjs")["cases"]
        for case, expected in zip(cases, [299999, 299999.02, 0, 215460, 0, 0, 0], strict=True):
            self.assertAlmostEqual(case["credited"], expected, places=6)

    def test_ursus_damage_packets(self):
        results = self.probe("ursus_probe.mjs")
        self.assertEqual(results["twoSources"], [1500, 2, 20, 0])

    def test_full_and_partial_charge_payment(self):
        self.assertEqual(self.probe("charge_probe.mjs"), {"hits": [1, 1, 1, 3]})

    def test_swift_fills_multiple_charges_but_counts_one_cast(self):
        result = self.engine.run(BATTLE_NAME, {
            "plans": [{"label": name, "units": [{"name": op, "skill": 1} for op in ("陨星", "青枳", name)],
                       "focus": [name], "layers": {"迅捷": 229}} for name in ("重岳", "斥罪", "夕")],
            "target": {"kind": "fixed", "defense": 0, "resistance": 0}, "time_s": 30, "trials": 2,
        })
        self.assertTrue(result["complete"])
        for plan in result["plans"]:
            stats = plan["points"][0]["fights"][0]["units"][plan["focus"][0]]["skill_stats"]
            c = stats["charge"]
            mode, cost, extra = {"重岳": ("full_burst", 12, 2), "斥罪": ("all_sp", 8, 1),
                                  "夕": ("stock", 12, 0)}[plan["label"]]
            self.assertEqual((c["charge_mode"], c["full_sp"]), (mode, cost))
            self.assertGreater(c["full_casts"], 0)
            self.assertEqual(c["charges_spent"], stats["casts"] + extra * c["full_casts"])
            self.assertEqual(c["swift_fills"], stats["casts"])
            if extra:
                self.assertEqual(stats["swift_sp_credited"], cost * c["swift_fills"])

    def test_swift_overrides_sp_lock_only_for_its_grants(self):
        results = self.probe("swift_probe.mjs")
        self.assertEqual(results["tier40"], [27, 15])

    def test_siracusa_counter_and_stealth(self):
        self.assertEqual(self.probe("siracusa_probe.mjs"), {
            "guarantee": [720], "shared": [True, False, True, False, True],
            "filter": [False, False, False, False, False, True],
            "owner": True, "foreign": False, "enemy": False, "stat": False, "immune": True,
            "expiry": True, "deadline": False, "cancelled": False, "refrozen": True,
            "repeat": False, "afterExpiry": False,
            "sameTick": True, "extraStealth": True, "extraStealthExpired": False,
        })

    def test_siracusa_damage_is_distinct_from_rolls(self):
        from stronghold.decision_context import battle_detail

        names = ["荒芜拉普兰德", "贝洛内", "斥罪", "忍冬", "伺夜", "铃兰"]
        units = [{"name": name, "skill": skill} for name, skill in zip(names, (2, 1, 1, 3, 3, 3), strict=True)]
        r = self.engine.run(BATTLE_NAME, {
            "plans": [{"label": "六叙", "units": units, "focus": names[:1],
                       "layers": {"叙拉古": 400}, "require_bonds": {"叙拉古": 6}}],
            "target": {"kind": "round15_profile", "state_ids": ["boss_8:base"]},
            "time_s": 60, "trials": 2, "seed": 88,
        })
        self.assertTrue(r["complete"])
        f = r["plans"][0]["points"][0]["fights"][0]
        counts = f["team"]["siracusa"]
        self.assertGreater(counts["rolls"], counts["procs"])
        self.assertGreater(counts["procs"], 0)
        self.assertEqual(counts["leader_procs"], counts["procs"])
        for key in ("rolls", "procs"):
            self.assertEqual(counts[key], sum(u["siracusa"].get(key, 0) for u in f["units"].values()))
        self.assertGreater(f["team"]["triggers"]["bond:siracusa"], counts["procs"])
        detail = battle_detail(r, "六叙", "boss_8:base")
        self.assertEqual(detail["units"][names[0]]["siracusa"], f["focus"]["siracusa"])

    def test_boss_and_bond_events(self):
        result = self.probe("regulation_probe.mjs")
        self.assertEqual(result, {
            "spider": [0, .8, 0, 0, .8, 0, .8, 0], "spiderErrors": 0,
            "columns": [6, 10], "hits": [500, 1000, 1000, 1000, 500, 500],
            "replaced": True, "stable": True, "mechErrors": 0,
            "ursus3": [1000, False], "ursus6": [850, True], "layers3": 2, "layers6": 4,
            "errors3": 0, "errors6": 0, "limit": [False, False, False, True, True],
            "trainingLimit": [False, True], "shield": [[.30, .30, 0], [.25, .25, 0], [.30, .30, 0]],
            "bombs": [1, True, 9, 3.5, 0],
            "precision": [[False, False, False, True, 0], [True, True, False, True, 0]],
            "gas": [[4, 4, 4, 0], [4, 4, 4, 0]], "baton": [1300, 0],
            "crossbow": [True, 1, True, True, 0],
            "riot": [[0, False, False, 0], [3, False, False, 0], [0, False, False, 0], [6, False, False, 0]],
        })

    def run_case(self, target):
        return self.engine.run(BATTLE_NAME, {
            "plans": [{"label": "单人", "units": [{"name": "克莱门莎", "slot": "C", "skill": 3}]}],
            "target": target, "time_s": 60, "trials": 1, "seed": 719,
        })

    def test_only_current_patch_for_lookup_and_experiments(self):
        key = "act3autochess@V3_1_1"
        lookup = self.engine.run(CATALOG_NAME, {"bonds": ["叙拉古", "谢拉格", "炎", "萨尔贡", "卡西米尔"]})
        self.assertEqual(lookup["version"], key)
        self.assertEqual(lookup["rules_revision"], RULE_REVISION)
        self.assertEqual({b["name"]: b["effects"]["effectId"] for b in lookup["bonds"]}, {
            "叙拉古": "bondeffect_siracusa", "谢拉格": "bondeffect_kjerag", "炎": "bondeffect_yan_2",
            "萨尔贡": "bondeffect_sargon_2", "卡西米尔": "bondeffect_kazimierz_2",
        })
        for tool in (CATALOG_NAME, BATTLE_NAME):
            result = self.engine.run(tool, {"version": "act2autochess"})
            self.assertIn("version", result["error"])

    def test_training_stage_is_neutral_and_uses_real_potential(self):
        plans = [{"label": f"{elite}-{pot}", "units": [{"name": "克莱门莎", "slot": "C", "skill": 3,
                  "elite": elite, "potential": pot}]} for elite in (False, True) for pot in (1, 6)]
        for target in ({"kind": "fixed"}, {"kind": "round15_profile", "state_ids": ["boss_8:base"]}):
            r = self.engine.run(BATTLE_NAME, {"plans": plans, "target": target, "trials": 1, "time_s": 10})
            for plan, attack in zip(r["plans"], [839.3, 877.8, 953.7, 992.2], strict=True):
                panel = plan["points"][0]["fights"][0]["panels_first_seed"]["C"]
                self.assertEqual(panel["opening"]["attack_speed"], 100)
                self.assertAlmostEqual(panel["opening"]["attack"], attack)

    @staticmethod
    def unit(result):
        return result["plans"][0]["points"][0]["fights"][0]["units"]["C"]

    def test_erosion_uses_target_threshold(self):
        fixed = {"kind": "fixed"}
        for boss, threshold in [(True, 2000), (False, 1000)]:
            target = dict(fixed, leader_threshold=boss)
            result = self.run_case(target)
            u = self.unit(result)
            self.assertGreater(u["element_gauge"], 0)
            self.assertGreater(u["bombardment_counts_by_seed"][0]["locks"], 0)
            self.assertEqual(result["rules"]["element_threshold"], threshold)
        self.assertIn("error", self.run_case(dict(fixed, erosion_immune="false")))

    def test_profile_uses_current_rules_once(self):
        target = {"kind": "round15_profile", "state_ids": ["boss_8:base"]}
        r = self.run_case(target)
        self.assertEqual(r["rules_revision"], RULE_REVISION)
        self.assertEqual(r["version"], "act3autochess@V3_1_1")
        self.assertGreater(self.unit(r)["bombardment_counts_by_seed"][0]["locks"], 0)
        self.assertTrue(r["rules"]["hit_limit"])
        self.assertEqual(r["rules"]["element_threshold"], 2000)
        self.assertGreater(self.unit(r)["leader_erosion_bursts"], 0)
        self.assertEqual(r["simulations"], 1)
        self.assertNotIn("erosion_check", r)
        self.assertNotIn("erosion_immune", r["rules"])
        self.assertIn("error", self.run_case(dict(target, erosion_immune=True)))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需配置独立战斗引擎")
class AuditDecisions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    def test_native_self_selected_forms_default_and_explicit_skills(self):
        names = ["维什戴尔", "莫菲丝", "赤刃明霄陈"]
        cat = self.engine.run(CATALOG_NAME, {"operators": names})
        self.assertEqual(cat["missing"], [])
        self.assertEqual([x["default_skill"] for x in cat["operators"]], [2, 2, 3, 3, 3, 3])
        for x in cat["operators"]:
            self.assertTrue(x["self_selected"])
            self.assertEqual(x["garrisons"], [])
            self.assertEqual(len(x["skills"]), 3)
        args = dict(time_s=60, trials=1, target={"kind": "round15_profile", "state_ids": ["boss_8:base"]},
                    plans=[dict(label="组队", units=[dict(name=names[0]), dict(name=names[1], elite=False),
                                                    dict(name=names[2], self_tier=6)]),
                           dict(label="换技能", units=[dict(name=names[1], skill=1)])])
        r = self.engine.run(BATTLE_NAME, args, player_skills={names[1]: (3,)})
        self.assertTrue(r["complete"], r.get("error") or r.get("warnings"))
        first, second = r["plans"]
        self.assertIn("victoriaShip", second["points"][0]["bonds"])
        self.assertNotIn("yanShip", second["points"][0]["bonds"])
        self.assertEqual(second["roster"][0]["diy"]["skillIndex"], 2)
        p = first["points"][0]
        for bond in ("emptyShip", "victoriaShip", "yanShip"):
            self.assertEqual(p["bonds"][bond]["count"], 1)
        fight = p["fights"][0]
        panels = fight["panels_first_seed"]
        for name, skill, rank, stage in zip(names, [2, 3, 3], [7, 4, 7], [1, 0, 3], strict=True):
            self.assertEqual(panels[name]["skill"]["number"], skill)
            self.assertEqual(panels[name]["skill"]["level"], rank)
            self.assertEqual(panels[name]["module_level"], stage)
            self.assertTrue(fight["units"][name]["times_first_seed"]["start"])
            self.assertGreater(fight["units"][name]["damage"], 0)
        self.assertAlmostEqual(sum(v["damage"] for v in fight["units"].values()), fight["team"]["damage"], delta=.003)
        self.assertTrue(any("仅供参考" in c for c in r["conditions"]))
        args["plans"] = [{"label": "同阶超限", "units": [{"name": name} for name in names]}]
        self.assertIn("自选", self.engine.run(BATTLE_NAME, args)["error"])

    def test_catalog_filters_each_skill_and_pages(self):
        filters = dict(activation="MANUAL", min_sp=16, max_sp=27, bond="迅捷", limit=2)
        rows = []
        while True:
            page = self.engine.run(CATALOG_NAME, {"candidates":filters})
            rows.extend(page["candidates"])
            if page["next_offset"] is None:
                break
            filters["offset"] = page["next_offset"]
        self.assertEqual(len({r["id"] for r in rows}), page["candidate_total"])
        skills = {(r["name"], s["number"]):s["cost_sp"] for r in rows for s in r["matching_skills"]}
        self.assertTrue(all(16 <= cost <= 27 for cost in skills.values()))
        self.assertEqual(skills["引星棘刺", 2], 24)
        self.assertNotIn(("妮芙",2), skills)
        low = self.engine.run(CATALOG_NAME, {"candidates":dict(include_self=True, activation="MANUAL", max_sp=15, limit=12)})
        self.assertTrue(any(r["self_selected"] for r in low["candidates"]))
        self.assertTrue(all(s["activation"]=="MANUAL" and s["cost_sp"]<=15
                            for r in low["candidates"] for s in r["matching_skills"]))

    def test_swift_refund_separate_from_tocka_manual_cast(self):
        from stronghold.decision_context import battle_detail

        def plan(operator, skill, helper):
            units = [dict(name="陨星", skill=1, row=9, col=5), dict(name="青枳", skill=1, row=9, col=6)]
            if helper:
                units.append(dict(name="冻河", skill=helper, row=11, col=6))
            units.append(dict(name=operator, skill=skill, row=10, col=6))
            return dict(label=operator + str(helper), units=units, focus=[operator], layers={"迅捷": 229})

        prefs = {"冻河": (3, 2)}
        args = dict(plans=[plan("雪猎", 2, x) for x in (0, 3, 2)] + [plan("蓝毒", 1, 2), plan("引星棘刺", 2, 2)],
                    target=dict(kind="fixed", row=10, col=8, defense=800), time_s=45, trials=1)
        r = self.engine.run(BATTLE_NAME, args, skill_preferences=prefs, player_skills={})
        self.assertTrue(r["complete"], r.get("warnings") or r.get("error"))
        units = [p["points"][0]["fights"][0]["units"][p["focus"][0]] for p in r["plans"]]
        base, third, second, auto, member = units
        for u in (base, third):
            self.assertGreater(u["skill_stats"]["swift_sp_credited"], 0)
            self.assertEqual(u["skill_stats"]["tocka_s2_forced_casts"], 0)
            starts = u["times_first_seed"]["start"]
            self.assertTrue(all(b - a >= 1.999 for a, b in zip(starts, starts[1:])))
            self.assertGreater(u["skill_stats"]["manual_ready_cooling_s"], 0)
        for u in (second, member):
            stats = u["skill_stats"]
            self.assertGreater(stats["tocka_s2_casts_during_cooldown"], 0)
            self.assertLessEqual(stats["tocka_s2_casts_during_cooldown"], stats["tocka_s2_forced_casts"])
            self.assertLessEqual(stats["manual_ready_cooling_s"], stats["manual_ready_idle_s"])
        starts = second["times_first_seed"]["start"]
        self.assertTrue(all(b - a >= .199 for a, b in zip(starts, starts[1:])))
        self.assertGreater(second["skill_stats"]["tocka_s2_forced_casts"], 0)
        self.assertGreater(len(starts), len(base["times_first_seed"]["start"]))
        self.assertGreater(auto["skill_stats"]["casts_during_tocka_s2"], 0)
        self.assertEqual(auto["skill_stats"]["tocka_s2_forced_casts"], 0)
        detail = battle_detail(r, "雪猎2", next(iter(r["targets"])))
        self.assertEqual(detail["units"]["雪猎"]["skill_stats"], second["skill_stats"])
        self.assertEqual(r["rules"]["manual_cooldown_s"], 2)
        alternate = self.engine.run(BATTLE_NAME, dict(args, plans=args["plans"][:1], manual_cooldown_s=3))
        self.assertLess(alternate["plans"][0]["points"][0]["fights"][0]["units"]["雪猎"]["skill_stats"]["casts"],
                           base["skill_stats"]["casts"])

    def test_transformed_skill_does_not_recast_every_frame(self):
        plans = [dict(label=str(s), focus=["重岳"], layers={"迅捷":229}, units=[
            dict(name="陨星", skill=1, row=9, col=5), dict(name="青枳", skill=1, row=9, col=6),
            dict(name="冻河", skill=s, row=11, col=6), dict(name="重岳", skill=3, row=10, col=7)])
            for s in (2,3)]
        result = self.engine.run(BATTLE_NAME, dict(plans=plans, time_s=45, trials=1, target=dict(kind="fixed")))
        self.assertTrue(result.get("complete"), result.get("warnings") or result.get("error"))
        for p in result["plans"]:
            unit = p["points"][0]["fights"][0]["units"]["重岳"]
            times = unit["times_first_seed"]["start"]
            self.assertGreater(len(times), 5)
            self.assertLessEqual(unit["skill_stats"]["tocka_s2_forced_casts"], 5)
            self.assertTrue(all(t1-t0 > .3 for t0,t1 in zip(times[5:],times[6:])))
