import unittest
from unittest.mock import patch

from stronghold.assistant import _computed_cases
from stronghold.case_conditions import condition_key
from stronghold.local_execution import _normalize_python_cases, calculate_python
from stronghold.metric_evidence import Measurements
from stronghold.static_hits import checked_cases


class NamedPythonValues(unittest.TestCase):
    def test_same_window_counts_once_and_joins_metrics_without_rounding(self):
        rows = [dict(conditions={"窗口": n}, metric=metric, unit=unit, value=n / 4)
                for metric, unit, windows in (("skill_time", "秒", [40., 60.]), ("overlap", "秒", [40, 60]),
                                              ("panel", "点", [40, 40.])) for n in windows]
        result = {"result": {"cases": rows}}
        name, cases = _computed_cases("calculate_python", "{}", result, timeline_required=False, window_required=False)
        m = Measurements({"skill_time", "overlap"}, question="各档分别看开技和覆盖")
        m.observe(name, result, cases)
        self.assertEqual(len(cases), 2)
        self.assertFalse(m.pending(2))
        self.assertEqual(checked_cases("panel", name, result, cases), {condition_key({"窗口": 40})})
        self.assertIs(type(rows[0]["conditions"]["窗口"]), float)

    def test_nested_settings_preserve_distinct_types_and_fractional_values(self):
        def key(value):
            return condition_key({"正选": [{"数量": value}]})
        self.assertEqual(key(-0.), key(0))
        self.assertEqual(key(5), key(5.0))
        self.assertEqual(len({key(True), key("1"), key(1), key(1.000001)}), 4)

    def result(self, value, **changes):
        row = {"conditions": {"干员": "复奏", "刷新": 5},
               "metric": "新增盟约层数", "unit": "层", "value": value, **changes}
        return {"execution": "isolated_python", "result": {"cases": [row], "notes": "逐项计数"}}

    def test_components_are_measured_with_one_shared_scenario(self):
        original = self.result({"莱塔尼亚": 3, "叙拉古": 3, "奇迹": 0})
        with patch("stronghold.local_execution.python_available", return_value=True), \
             patch("stronghold.local_execution.run_isolated", return_value=original):
            outcome = calculate_python({"code": "result = {}"})
        self.assertEqual(original["result"]["cases"][0]["value"]["奇迹"], 0)
        self.assertEqual(outcome["case_value_maps"][0]["value"], original["result"]["cases"][0]["value"])
        rows = outcome["result"]["cases"]
        self.assertEqual([r["value"] for r in rows], [3, 3, 0])
        self.assertEqual([r["metric"] for r in rows],
                         ["新增盟约层数 · 莱塔尼亚", "新增盟约层数 · 叙拉古", "新增盟约层数 · 奇迹"])
        self.assertTrue(all(r["conditions"] == original["result"]["cases"][0]["conditions"] for r in rows))
        _, cases = _computed_cases("calculate_python", "{}", outcome, timeline_required=False, window_required=False)
        self.assertEqual(len(cases), 1)

    def test_invalid_shapes_are_preserved_and_do_not_become_evidence(self):
        for value, changes in (({"奥术": True}, {}), ({"奥术": {"点数": 2}}, {}),
                               ({"": 2}, {}), ({"奥术": 2}, {"conditions": {}}),
                               ({"奥术": 2}, {"unit": ""}), ({}, {})):
            with self.subTest(value=value, changes=changes):
                original = self.result(value, **changes)
                outcome = _normalize_python_cases(original)
                self.assertEqual(outcome["result"], original["result"])
                self.assertIn("case_normalization_note", outcome)
                _, cases = _computed_cases("calculate_python", "{}", outcome, timeline_required=False, window_required=False)
                self.assertFalse(cases)

    def test_large_expansion_is_bounded(self):
        original = self.result({str(i): i for i in range(128)},
                               conditions={"补充条件": "a" * 1000})
        outcome = _normalize_python_cases(original)
        self.assertEqual(outcome["result"], original["result"])
        self.assertIn("输出限制", outcome["case_normalization_note"])

    def test_other_result_shapes_unchanged(self):
        for result in ({"result": {"x": 1}, "execution": "isolated_python"},
                       {"result": {"cases": [{"conditions":{"x":1}, "metric":"x", "unit":"层", "value":2}]},
                        "execution":"isolated_python"},
                       {"error": "failed"}):
            self.assertEqual(_normalize_python_cases(result), result)

