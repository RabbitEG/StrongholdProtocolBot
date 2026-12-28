"""A failed deployment or reach check must never count as measured zero damage."""

import unittest

from stronghold.battle_archive import battle_index, battle_rows, comparison_grid
from stronghold.decision_context import compact_tool_result
from stronghold.report_data import capture_charts, record_calculation
from stronghold.report_layout import capture_report, compose_report, text_report


def experiment():
    warnings = ["主力 未观察到命中事件，请核对站位、朝向、部署及技能窗口"]
    values = {"valid": 13000, "missed": 0, "blocked": 0}
    fights = [{"target": key, "warnings": warnings if key == "missed" else [],
               "focus": {"leader_damage": n}, "team": {"leader_damage": n},
               "units": {"a": {"leader_damage": n}}} for key, n in values.items()]
    point = {"x": None, "complete": False, "fights": fights,
             "target_values": {key: {"value": n} for key, n in values.items()}}
    return {"battle_result_id": 1, "complete": False, "warnings": warnings, "model": "L1",
            "metric": "leader_damage", "window_s": 90, "seeds": [1], "simulations": 3, "sweep": None,
            "target_kind": "round15_profile", "targets": {key: {"name": key} for key in values},
            "plans": [{"label": "基准", "focus": ["a"], "roster": [{"name": "甲", "uid": "a", "skillIndex": 0}],
                       "layers": {}, "points": [point]}]}


class InvalidSamplesTest(unittest.TestCase):
    def test_unselected_partial_table_is_not_attached_to_valid_answer(self):
        with capture_report(True) as report, capture_charts() as charts:
            record_calculation("run_battle_experiment", experiment())
        report.conclusion = "另一批有效结果"
        self.assertEqual(compose_report(report, "", report.conclusion, charts)[2], [])
        self.assertEqual(text_report(report, report.conclusion), report.conclusion)
        table, = report.components.values()
        report.layout.append((table["id"], ""))
        self.assertEqual(table["rows"], [["valid", "1.30 万"], ["missed", "未命中，需补测"], ["blocked", "0.00 万"]])
        self.assertIn("未命中，需补测", text_report(report, report.conclusion))

    def test_incomplete_aggregate_is_not_plotted_as_measurement(self):
        result = experiment()
        result.update(aggregation={"method": "均值"}, times=[0, 90])
        result["plans"][0]["points"][0]["timeline"] = [0, 13000 / 3]
        with capture_charts() as charts:
            record_calculation("run_battle_experiment", result)
        self.assertEqual(charts, [])

    def test_model_views_separate_missing_cells_from_real_zeros(self):
        result = experiment()
        for grid in (comparison_grid(result, set()), compact_tool_result("run_battle_experiment", result)):
            self.assertEqual(grid["plans"][0]["rows"][0], [[13000, 13000], None, [0, 0]])
            self.assertIn("站位", grid["retry_hint"])
        self.assertFalse(battle_index(result)["complete"])
        self.assertEqual(result["plans"][0]["points"][0]["fights"][1]["focus"]["leader_damage"], 0)

    def test_python_does_not_average_unverified_zeros(self):
        with self.assertRaisesRegex(ValueError, "missed"):
            list(battle_rows([experiment()]))

    def test_matrix_keeps_repair_and_hit_cap_counts_in_compact_views(self):
        from stronghold.battle_archive import statistics_rows
        result = experiment()
        result["matrix"] = {"elite_slots":["a"]}
        result["conditions"] = []
        result["plans"][0]["roster"][0]["items"] = []
        result["plans"][0]["points"][0]["fights"][0]["hit_cap_cancellations"] = 17
        current = compact_tool_result("run_battle_experiment", result)
        self.assertEqual(current["rows"][0][2], [13000, None, 0])
        for view in (battle_index(result), current):
            self.assertEqual(view["partial_recovery"]["retry_target"]["state_ids"], ["missed"])
        rows, _ = statistics_rows([result], valid_targets_only=True)
        self.assertEqual(next(rows)["hit_cap_cancellations"], 17)

    def test_opt_in_keeps_common_targets_and_can_join_repair(self):
        from copy import deepcopy
        from stronghold.battle_archive import recovery_plan, statistics_rows
        result = experiment()
        original = result["plans"][0]
        other = deepcopy(original)
        other["label"] = "对照"
        other["points"][0]["fights"][1]["warnings"] = []
        result["plans"].append(other)
        result["simulations"] = 6
        for meta in result["targets"].values():
            meta["boss_id"] = "boss_8"
        recovery = recovery_plan(result)
        self.assertEqual(recovery["retry_target"]["state_ids"], ["missed"])
        self.assertEqual(recovery["retry_simulations"], 2)
        self.assertEqual(recovery["usable"], ["valid", "blocked"])
        patch = deepcopy(result)
        patch.update(battle_result_id=2, complete=True, warnings=[], targets={"missed": {}}, simulations=2)
        for plan in patch["plans"]:
            fight = plan["points"][0]["fights"][1]
            fight.update(warnings=[], focus={"leader_damage": 7000}, units={"a": {"leader_damage": 7000}})
            plan["points"][0].update(fights=[fight], complete=True)
        rows, notes = statistics_rows([result,patch], valid_targets_only=True)
        values = {(r["target"],r["plan"]): r["focus_value"] for r in rows}
        self.assertEqual(len(values), 6)
        self.assertEqual(values["missed", "基准"], 7000)
        self.assertEqual(values["blocked", "对照"], 0)
        self.assertEqual(notes, [recovery])
        self.assertFalse(result["complete"])
        with self.assertRaisesRegex(ValueError, "valid_targets_only"):
            statistics_rows([result], valid_targets_only=False)

    def test_partial_recovery_requires_localized_warnings_and_full_execution(self):
        from stronghold.battle_archive import recovery_plan, statistics_rows
        result = experiment()
        result["batch_progress"] = {"failed": [1]}
        self.assertFalse(recovery_plan(result))
        del result["batch_progress"]
        result["warnings"] = [*result["warnings"], "未知错误"]
        self.assertFalse(recovery_plan(result))
        result["warnings"].pop()
        result["plans"][0]["points"][0]["fights"].pop()
        with self.assertRaises(ValueError):
            statistics_rows([result], valid_targets_only=True)
