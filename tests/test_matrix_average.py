"""Aggregate values retain the engine's state weights in the model view."""
import unittest

from stronghold.experiment_matrix import matrix_view


def result(complete=True, point_complete=True):
    # One boss has two states and the other five have one each.
    ids = ["a1", "a2", "b", "c", "d", "e", "f"]
    weights = {key: (1 / 12 if key.startswith("a") else 1 / 6) for key in ids}
    target_values = {key: {"value": (600 if key == "a2" else 0)} for key in ids}
    weighted = sum(target_values[key]["value"] * weights[key] for key in ids)
    return {
        "battle_result_id": 1, "complete": complete, "metric": "leader_damage",
        "model": "L1", "window_s": 240, "seeds": [1], "simulations": 7,
        "matrix": {"layers": {"奥术": [0, 100]}},
        "aggregation": {"method": "六领袖等权，同领袖所列状态等权", "weights": weights},
        "targets": {key: {"label": key} for key in ids}, "warnings": [],
        "sweep": {"name": "奥术", "points": [0, 100]}, "conditions": [],
        "plans": [{"label": "测算", "focus": ["a"], "layers": {}, "roster": [
            {"name": "甲", "uid": "a", "items": [], "skillIndex": 0}],
            "points": [{"x": 0, "target_values": target_values, "value": weighted,
                        "complete": point_complete}]}],
    }


class MatrixAverageTest(unittest.TestCase):
    def test_full_view_keeps_weights_and_weighted_value(self):
        source = result()
        view = matrix_view(source)
        self.assertEqual(view["aggregation"], source["aggregation"])
        self.assertEqual(view["aggregate_rows"], [["测算", 0, 50.0]])
        self.assertNotAlmostEqual(sum(row["value"] for row in source["plans"][0]["points"][0]["target_values"].values()) / 7, 50)

    def test_incomplete_point_must_not_publish_weighted_value(self):
        view = matrix_view(result(complete=False, point_complete=False))
        self.assertEqual(view["aggregate_rows"], [["测算", 0, None]])

    def test_brief_still_preserves_how_weights_were_chosen(self):
        source = result()
        view = matrix_view(source, brief=True)
        self.assertEqual(view["aggregation"], source["aggregation"])


if __name__ == "__main__":
    unittest.main()
