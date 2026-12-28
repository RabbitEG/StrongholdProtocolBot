"""The target's opening panel is not a per-hit measurement."""

import copy
import unittest

from stronghold import mitigation
from stronghold.battle_archive import battle_rows
from stronghold.battle_delivery import measurement_gap
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.damage_breakdown import breakdown
from stronghold.decision_context import _battle_view, battle_detail
from stronghold.settings import load_config
from stronghold.task_baseline import measured
from tests.run_engine_acceptance import clementia, with_leader_waves


def request(operator, skill, **fields):
    unit = dict(name=operator, skill=skill, elite=True, potential=6)
    unit.update(fields)
    return dict(
        plans=[dict(label=operator, units=[unit], focus=[operator])],
        target=dict(kind="fixed", leader_threshold=True, defense=1000, resistance=40, hp=1000000000),
        time_s=80,
        trials=1,
        seed=42,
        boss_round=False,
    )


def unit_stats(r):
    fight = r["plans"][0]["points"][0]["fights"][0]
    return fight["units"][r["plans"][0]["focus"][0]]


class HitEvidenceTests(unittest.TestCase):
    def test_unmatched_and_missing_records_have_no_verified_formula(self):
        self.assertFalse(mitigation.measurement_issue({}, "damage"))
        self.assertTrue(mitigation.measurement_issue({"rate_metric": "damage"}, "leader_damage"))
        row = dict(hp=0, hits=0, unmatched=1, floor_hits=0)
        unit = dict(mitigation={"leader_phys": row}, types={"phys": 200}, leader_types={"phys": 200})
        self.assertFalse(mitigation.measurement_issue(unit, "damage"))
        self.assertEqual(mitigation.compact_inputs(unit, "damage")["leader_phys"]["unmatched"], 1)
        self.assertTrue(
            mitigation.measurement_issue(dict(unit, mitigation={"leader_phys": dict(row, hp=1)}), "damage")
        )

    def test_only_unambiguous_current_explicit_explanations(self):
        row = dict(effective=55, panel=55, ignore_flat=0, ignore_pct=0, hits=63, arts_addition=150)
        rows = {"arts": row}
        self.assertIn("55", mitigation.explanation_issue(rows, "有效法抗为65。"))
        for text in (
            "目标法抗为65。",
            "有效法抗55。",
            "上一题假设有效法抗为30。",
            "有效法抗从30变成55。",
            "如果有效法抗为65。",
            "有效法抗不是65。",
        ):
            self.assertFalse(mitigation.explanation_issue(rows, text), text)
        self.assertFalse(
            mitigation.explanation_issue({"arts": dict(row, effective=[30, 55])}, "有效法抗为30。")
        )


class ActualHitEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        if not cls.engine:
            raise unittest.SkipTest("需要本机引擎")

    def run_case(self, args):
        r = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(r.get("complete"), r.get("error") or r.get("warnings"))
        self.assertFalse(measurement_gap(r))
        return dict(r, battle_result_id=1, _partial_verified=True)

    def test_first_hit_addition_and_penetration_are_distinct(self):
        args = request("逻各斯", 3, module="Δ", potential=1)
        args.update(time_s=60)
        r = self.run_case(args)
        row = mitigation.single_target_inputs([r])["arts"]
        self.assertEqual((row["panel"], row["effective"], row["arts_addition"]), (30, 30, 150))
        self.assertEqual(row["unmatched"], 0)
        self.assertEqual(row["hp"], unit_stats(r)["leader_types"]["arts"])
        args["target"]["resistance"] = 65
        r2 = self.run_case(args)
        after = mitigation.single_target_inputs([r2])["arts"]
        self.assertEqual(after["effective"], 55)
        old = mitigation.element_facts([r])
        current = mitigation.element_facts([r2])
        for events in (old, current):
            self.assertEqual(events["bursts"], {"apoptosis": 1})
            self.assertEqual(events["hp"]["burst"], 12000)
        self.assertEqual(old["hp"]["talent"], 10334.016)
        self.assertEqual(current["hp"]["talent"], 7381.44)
        self.assertEqual(old["first"], {"apoptosis": 32.167})
        self.assertEqual(current["first"], {"apoptosis": 40})
        base = measured(r, r["plans"][0])["leader_element_events"]
        self.assertEqual(base, old)
        self.assertIn("天赋附伤", breakdown([r], "法术伤害分项").measured.summary)
        wrong = "积累更慢，跨过 2000 阈值触发的爆发随之减少。"
        self.assertTrue(mitigation.burst_issue(current, base, wrong))
        self.assertTrue(mitigation.burst_issue(current, None, "凋亡爆发2次。"))
        for statement in (
            "凋亡爆发没有减少。",
            "不代表爆发次数减少。",
            "上次凋亡爆发两次。",
            "如果凋亡爆发两次。",
            "凋亡爆发一次。",
        ):
            self.assertFalse(mitigation.burst_issue(current, base, statement), statement)
        for prior in (None, dict(base, seeds=[77]), dict(base, window=90), dict(base, actor="其他")):
            self.assertFalse(mitigation.burst_issue(current, prior, wrong))
        bad = copy.deepcopy(r2)
        unit_stats(bad)["leader_elemental_sources"]["talent"] += 2
        self.assertIn("元素", measurement_gap(bad))
        bad = copy.deepcopy(r2)
        unit_stats(bad)["first_leader_burst_s_first_seed"]["apoptosis"] = -1
        self.assertIn("首次爆发", measurement_gap(bad))
        self.assertAlmostEqual(after["hp"] / row["hp"], 45 / 70, places=6)
        self.assertFalse(mitigation.single_target_inputs([r, r2]))
        self.assertIn("mitigation_guide", _battle_view(r))
        detail = battle_detail(r, "逻各斯", "fixed")
        self.assertEqual(detail["units"]["逻各斯"]["mitigation"]["leader_arts"], row)
        self.assertEqual(next(battle_rows([r]))["units"]["逻各斯"]["mitigation"]["leader_arts"], row)
        self.assertIn("有效法抗30", breakdown([r], "法术伤害分项").measured.summary)

        ef = self.run_case(request("艾雅法拉", 2))
        arts = mitigation.single_target_inputs([ef])["arts"]
        self.assertEqual((arts["panel"], arts["ignore_flat"], arts["effective"]), (32, 10, 22))
        bad = copy.deepcopy(ef)
        unit_stats(bad)["mitigation"]["leader_arts"]["effective"] = 32
        self.assertIn("穿透", measurement_gap(bad))

    def test_dynamic_defense_buckets_and_floor(self):
        args = request("贝洛内", 1)
        bel = self.run_case(args)
        row = mitigation.single_target_inputs([bel])["phys"]
        self.assertEqual([level for level, _, _ in row["by_effective"]], [650, 720, 790, 860, 930])
        self.assertEqual(row["floor_hits"], 4)
        self.assertEqual(row["by_effective"][0][1], row["hits"] - 4)
        tables = breakdown([bel], "物理伤害分项").measured.tables
        self.assertEqual(tables[-1]["headers"][0], "有效防御")
        self.assertEqual(len(tables[-1]["rows"]), 5)
        corrupted = copy.deepcopy(bel)
        unit_stats(corrupted)["mitigation"]["leader_phys"]["by_effective"][1][1] += 3
        self.assertIn("防抗分档", measurement_gap(corrupted))
        plain = self.run_case(request("能天使", 3))
        floor = mitigation.single_target_inputs([plain])["phys"]
        self.assertEqual(floor["hits"], floor["floor_hits"])
        self.assertGreater(floor["hits"], 0)

    def test_random_ignore_counts_include_all_seeds(self):
        args = request("艾丽妮", 3)
        combined = self.run_case(dict(args, trials=3))
        row = mitigation.single_target_inputs([combined])["phys"]
        self.assertEqual(row["ignore_flat"], 70)
        self.assertEqual(row["ignore_pct"], [0, 50])
        self.assertEqual(row["effective"], [465, 930])
        singles = [
            mitigation.single_target_inputs([self.run_case(dict(args, seed=s))])["phys"]
            for s in combined["seeds"]
        ]
        for i, (level, hits, hp) in enumerate(row["by_effective"]):
            self.assertEqual(level, [465, 930][i])
            for k, value in enumerate((hits, hp), 1):
                self.assertAlmostEqual(value, sum(s["by_effective"][i][k] for s in singles) / 3, delta=0.0011)

    def test_l2_keeps_leader_and_adds_separate(self):
        args = with_leader_waves(clementia)
        args["plans"] = args["plans"][:1]
        args["target"].update(boss_ids=["boss_8"], state_ids=["boss_8:base"])
        args.update(time_s=120, trials=2, seed=42, metric="damage")
        r = self.run_case(args)
        u = unit_stats(r)
        groups = u["mitigation"]
        self.assertGreater(groups["other_phys"]["hp"], 0)
        self.assertAlmostEqual(groups["leader_phys"]["hp"], u["leader_types"]["phys"], delta=0.0011)
        self.assertAlmostEqual(
            groups["leader_phys"]["hp"] + groups["other_phys"]["hp"], u["types"]["phys"], delta=0.00151
        )
        self.assertNotIn("other_phys", mitigation.compact_inputs(u, "leader_damage"))
        self.assertFalse(mitigation.single_target_inputs([r]))
