import copy
import unittest

from tests.run_engine_acceptance import measured_focus_values


class AcceptanceViewTests(unittest.TestCase):
    def setUp(self):
        self.result = {
            "model": "L1", "complete": True, "metric": "damage",
            "targets": {"boss_a": {}, "boss_b": {}},
            "plans": [{"label": "对照", "points": [
                {"x": 10, "fights": [
                    {"target": "boss_a", "focus": {"damage": 100.2}},
                    {"target": "boss_b", "focus": {"damage": 200.6}},
                ]},
                {"x": 20, "fights": [
                    {"target": "boss_a", "focus": {"damage": 300.7}},
                    {"target": "boss_b", "focus": {"damage": 400.4}},
                ]},
            ]}],
        }
        base = {key: self.result[key] for key in ("model", "complete", "targets")}
        self.views = [
            {**base, "plans": [{"label": "对照", "points": [
                {"x": 10, "fights": {"boss_a": {"focus": 100.2}, "boss_b": {"focus": 200.6}}},
                {"x": 20, "fights": {"boss_a": {"focus": 300.7}, "boss_b": {"focus": 400.4}}},
            ]}]},
            {**base, "plans": [{"label": "对照", "points": [
                {"x": 10, "by_target": {"boss_a": [100.2], "boss_b": [200.6]}},
                {"x": 20, "by_target": {"boss_a": [300.7], "boss_b": [400.4]}},
            ]}]},
            {**base, "plans": [{"label": "对照", "points": [10, 20],
                                 "rows": [[[100.2], [200.6]], [[300.7], [400.4]]]}]},
        ]

    def test_all_three_views_match_every_measured_point(self):
        for view in self.views:
            with self.subTest(view=view):
                self.assertEqual(len(measured_focus_values(view, self.result)), 4)

    def test_rejects_corruption_after_the_first_target_and_point(self):
        for index, view in enumerate(self.views):
            broken = copy.deepcopy(view)
            plan = broken["plans"][0]
            if index == 0:
                plan["points"][1]["fights"]["boss_b"]["focus"] = 0
            elif index == 1:
                plan["points"][1]["by_target"]["boss_b"][0] = 0
            else:
                plan["rows"][1][1][0] = 0
            with self.subTest(index=index), self.assertRaises(AssertionError):
                measured_focus_values(broken, self.result)

    def test_rejects_missing_scan_point_or_target(self):
        for view in self.views:
            broken = copy.deepcopy(view)
            broken["plans"][0]["points"].pop()
            with self.subTest(view=view), self.assertRaises(AssertionError):
                measured_focus_values(broken, self.result)


if __name__ == "__main__":
    unittest.main()
