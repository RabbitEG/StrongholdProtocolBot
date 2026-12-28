"""Regression checks for the offline battle-acceptance replay's evidence views."""

from copy import deepcopy
import unittest

from stronghold.battle_archive import battle_index
from stronghold.decision_context import battle_detail, battle_detail_index
from tests.run_engine_acceptance import measured_focus_values


class AcceptanceViewsTest(unittest.TestCase):
    def setUp(self):
        self.result = {
            "model": "L1", "complete": True, "metric": "leader_damage",
            "targets": {"boss_a": {}, "boss_b": {}},
            "plans": [{"label": "方案 A", "points": [
                {"x": 100, "fights": [
                    {"target": "boss_a", "focus": {"leader_damage": 101.25}},
                    {"target": "boss_b", "focus": {"leader_damage": 203.75}},
                ]},
                {"x": 200, "fights": [
                    {"target": "boss_a", "focus": {"leader_damage": 305.25}},
                    {"target": "boss_b", "focus": {"leader_damage": 407.75}},
                ]},
            ]}],
        }
        self.header = {"model": "L1", "complete": True, "targets": {"boss_a": {}, "boss_b": {}}}

    def test_grid_uses_target_order_and_preserves_measured_precision(self):
        view = {**self.header, "plans": [{"label": "方案 A", "points": [100, 200],
                                          "rows": [[[101.25], [203.75]], [[305.25], [407.75]]]}]}
        self.assertEqual(measured_focus_values(view, self.result), [101.25, 203.75, 305.25, 407.75])
        rounded = deepcopy(view)
        rounded["plans"][0]["rows"][0][0][0] = 101
        with self.assertRaises(AssertionError):
            measured_focus_values(rounded, self.result)
        bad = deepcopy(view)
        bad["plans"][0]["rows"][0].reverse()
        with self.assertRaises(AssertionError):
            measured_focus_values(bad, self.result)
        bad = deepcopy(view)
        bad["plans"][0]["rows"][1].pop()
        with self.assertRaises(AssertionError):
            measured_focus_values(bad, self.result)

    def test_target_dict_and_detailed_fights_match_every_scan_point(self):
        for key in ("by_target", "fights"):
            def cell(value):
                return [value] if key == "by_target" else {"focus": value}
            points = [{"x": point["x"], key: {
                fight["target"]: cell(fight["focus"]["leader_damage"]) for fight in point["fights"]
            }} for point in self.result["plans"][0]["points"]]
            view = {**self.header, "plans": [{"label": "方案 A", "points": points}]}
            self.assertEqual(measured_focus_values(view, self.result), [101.25, 203.75, 305.25, 407.75])
            bad = deepcopy(view)
            bad["plans"][0]["points"][1][key]["boss_b"] = cell(1)
            with self.assertRaises(AssertionError):
                measured_focus_values(bad, self.result)

    def test_compacted_index_identifies_the_exact_retrievable_detail(self):
        result = deepcopy(self.result)
        result.update(battle_result_id=7, window_s=60, seeds=[42], times=[0, 60])
        plan = result["plans"][0]
        plan.update(layers={"叙拉古": 400}, focus=["main"], effective_output_s=60,
                    placements={"boss_a": {"main": [10, 5, "RIGHT"]},
                                "boss_b": {"main": [10, 4, "RIGHT"]}})
        for point in plan["points"]:
            point.update(bonds={}, complete=True, target_values={})
            for fight in point["fights"]:
                value = fight["focus"]["leader_damage"]
                unit = {"leader_damage": value, "damage": value, "leader_types": {"phys": value},
                        "attempts": 1, "skill_dps": None, "cycle_dps": None, "warmed_dps": None,
                        "cold_damage": 0, "times_first_seed": {"start": [], "end": []}, "scope_hits": 0,
                        "first_deploy_s": 0, "seed_values": [value]}
                fight.update(team={"leader_damage": value * 2}, units={"main": unit}, range=[value, value],
                             actual_span_s=[60, 60], end_reasons=["window"], seed_values=[value],
                             panels_first_seed={}, warnings=[])
                point["target_values"][fight["target"]] = {"timeline": [0, value]}
        index = battle_index(result)
        self.assertEqual(index["battle_result_id"], 7)
        self.assertEqual(index["plans"][0]["points"], [100, 200])
        detail = battle_detail(result, index["plans"][0]["label"], "boss_b", point_index=1)
        detail["battle_result_id"] = index["battle_result_id"]
        summary = battle_detail_index(detail)
        self.assertEqual(summary["read_battle_result"], {"battle_result_id": 7, "plan_label": "方案 A",
                                                         "target": "boss_b", "point_index": 1})
        self.assertEqual(summary["focus_value"], 407.75)
        self.assertEqual(summary["team"], 815.5)
        self.assertEqual(summary["units"]["main"]["team_share"], 0.5)
        with self.assertRaises(ValueError):
            battle_detail(result, "方案 A", "boss_b", point_index=2)


if __name__ == "__main__":
    unittest.main()
