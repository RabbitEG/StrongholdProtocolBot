import json
import unittest
from unittest.mock import Mock

from stronghold.calculator import DEFAULT_CLEMENTIA_TRIALS, MAX_CLEMENTIA_TRIALS
from stronghold.damage_windows import compare_damage_windows
from stronghold.scenario_scan import MAX_SIMULATION_TRIALS, run_scenario_scan


class ScenarioScanTest(unittest.TestCase):
    def test_evaluates_baseline_and_real_damage_windows(self):
        primary = {"name": "甲", "windows": [{"start_s": 0, "end_s": 2, "dps": 100, "multiplier": 1}]}
        secondary = {"name": "乙", "windows": [{"start_s": 0, "end_s": 2, "dps": 175, "multiplier": 1}]}
        stronger = {**primary, "windows": [{**primary["windows"][0], "end_s": 3}]}
        result = run_scenario_scan({
            "calculator": "compare_damage_windows",
            "baseline": {"baseline": 40, "combatants": [primary, secondary]},
            "cases": [{"label": "多打一秒", "overrides": {"combatants": [stronger, secondary]}}],
            "metric_path": ["comparison", 0, "damage"],
            "metric_unit": "伤害",
        }, run_tool=lambda name, inputs: compare_damage_windows(**inputs), allowed_tools={"compare_damage_windows"})
        self.assertEqual(result["baseline"]["value"], 200)
        self.assertEqual(result["cases"][0]["value"], 300)
        self.assertEqual(result["cases"][0]["absolute_change"], 100)
        self.assertEqual(result["cases"][0]["relative_change_percent"], 50)
        self.assertEqual(result["metric_unit"], "伤害")
        self.assertNotIn("sampled_axis", result)

    def test_reports_observed_brackets_without_interpolating(self):
        def calculate(name, inputs):
            x = inputs["x"]
            return {"value": x * (x - 3)}

        result = run_scenario_scan({
            "calculator": "test_calculator", "baseline": {"x": 0}, "metric_path": ["value"],
            "cases": [{"label": str(x), "overrides": {"x": x}} for x in [4, 2, -1]],
            "scan_parameter": "x",
        }, run_tool=calculate, allowed_tools={"test_calculator"})
        self.assertEqual([row["value"] for row in result["cases"]], [4, -2, 4])
        self.assertTrue(all(row["relative_change_percent"] is None for row in result["cases"]))
        self.assertEqual([row["x"] for row in result["sampled_axis"]["samples"]], [-1, 0, 2, 4])
        self.assertEqual(result["sampled_axis"]["opposite_sign_brackets"], [[2, 4]])

    def test_case_failure_does_not_bridge_samples(self):
        def calculate(name, inputs):
            return {"value": {0: 0, 1: -1, 2: float("nan"), 3: 1}[inputs["x"]]}

        result = run_scenario_scan({
            "calculator": "test_calculator", "baseline": {"x": 0}, "metric_path": ["value"],
            "cases": [{"label": str(x), "overrides": {"x": x}} for x in [1, 2, 3]],
            "scan_parameter": "x",
        }, run_tool=calculate, allowed_tools={"test_calculator"})
        self.assertIn("有限数值", result["cases"][1]["error"])
        self.assertEqual(result["sampled_axis"]["opposite_sign_brackets"], [])
        json.dumps(result, allow_nan=False)

    def test_multiple_varied_inputs_get_deltas_without_axis_claims(self):
        result = run_scenario_scan({
            "calculator": "test_calculator", "baseline": {"x": 3, "factor": 1}, "metric_path": ["value"],
            "cases": [{"label": "调整两项", "overrides": {"x": 6, "factor": 2}}],
            "scan_parameter": "x",
        }, run_tool=lambda name, args: {"value": args["x"] * args["factor"]}, allowed_tools={"test_calculator"})
        self.assertEqual(result["cases"][0]["absolute_change"], 9)
        self.assertNotIn("sampled_axis", result)
        self.assertIn("scan_note", result)

    def test_rejects_comparison_when_baseline_or_all_cases_have_no_metric(self):
        arguments = {
            "calculator": "test_calculator", "baseline": {"x": 1}, "metric_path": ["value"],
            "cases": [{"label": "未命中", "overrides": {"x": 2}}],
        }
        run_tool = Mock(return_value={})
        bad_baseline = run_scenario_scan(arguments, run_tool=run_tool, allowed_tools={"test_calculator"})
        self.assertIn("基准无法计算", bad_baseline["error"])
        self.assertEqual(bad_baseline["cases"], [])
        run_tool.assert_called_once()

        no_cases = run_scenario_scan(arguments, run_tool=lambda name, args: {"value": args["x"]} if args["x"] == 1 else {},
                                     allowed_tools={"test_calculator"})
        self.assertIn("没有情景", no_cases["error"])
        self.assertIn("指标路径", no_cases["cases"][0]["error"])

    def test_enforces_total_trial_budget_before_running_baseline(self):
        run_tool = Mock(return_value={"metric": 10})
        remaining = MAX_SIMULATION_TRIALS - MAX_CLEMENTIA_TRIALS - DEFAULT_CLEMENTIA_TRIALS
        arguments = {
            "calculator": "simulate_clementia_s3", "baseline": {"base_attack": 800, "defense": 1000},
            "cases": [{"label": "大样本", "overrides": {"trials": MAX_CLEMENTIA_TRIALS}},
                      {"label": "样例", "overrides": {"trials": remaining + 1}}], "metric_path": ["metric"],
        }
        with self.assertRaisesRegex(ValueError, "合计"):
            run_scenario_scan(arguments, run_tool=run_tool, allowed_tools={"simulate_clementia_s3"})
        run_tool.assert_not_called()

        arguments["cases"][1]["overrides"]["trials"] = remaining
        result = run_scenario_scan(arguments, run_tool=run_tool, allowed_tools={"simulate_clementia_s3"})
        self.assertEqual(result["baseline"]["inputs"]["trials"], DEFAULT_CLEMENTIA_TRIALS)
        self.assertEqual([call.args[1]["trials"] for call in run_tool.call_args_list],
                         [DEFAULT_CLEMENTIA_TRIALS, MAX_CLEMENTIA_TRIALS, remaining])

    def test_defaults_each_simulation_scenario_to_ten_thousand_trials(self):
        run_tool = Mock(return_value={"mean_dps": 10})
        result = run_scenario_scan({
            "calculator": "simulate_clementia_s3", "baseline": {"base_attack": 800, "defense": 1000},
            "cases": [{"label": "比较", "overrides": {"elite": False}}], "metric_path": ["mean_dps"],
        }, run_tool=run_tool, allowed_tools={"simulate_clementia_s3"})
        self.assertNotIn("error", result)
        self.assertEqual([call.args[1]["trials"] for call in run_tool.call_args_list], [10_000, 10_000])

    def test_truncated_window_cannot_produce_a_ranking(self):
        run_tool = Mock(return_value={"battle_window": {"mean_dps": 10, "incomplete_trials": 3}})
        result = run_scenario_scan({
            "calculator": "simulate_clementia_s3", "baseline": {"base_attack": 800, "defense": 1000},
            "cases": [{"label": "比较", "overrides": {"elite": False}}],
            "metric_path": ["battle_window", "mean_dps"],
        }, run_tool=run_tool, allowed_tools={"simulate_clementia_s3"})
        self.assertIn("伤害下限", result["error"])
        self.assertEqual(result["cases"], [])

    def test_rejects_unknown_or_recursive_calculators_and_invalid_paths(self):
        run_tool = Mock()
        arguments = {"baseline": {}, "cases": [{"label": "样例", "overrides": {"x": 1}}], "metric_path": ["x"]}
        for calculator in ("exec", "scan_scenarios"):
            with self.subTest(calculator=calculator), self.assertRaisesRegex(ValueError, "已允许"):
                run_scenario_scan({**arguments, "calculator": calculator}, run_tool=run_tool,
                                  allowed_tools={"scan_scenarios", "test_calculator"})
        with self.assertRaisesRegex(ValueError, "指标路径"):
            run_scenario_scan({**arguments, "calculator": "test_calculator", "metric_path": [-1]},
                              run_tool=run_tool, allowed_tools={"test_calculator"})
        run_tool.assert_not_called()
