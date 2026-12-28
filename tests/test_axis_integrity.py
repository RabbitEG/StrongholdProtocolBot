"""Cross-check impossible multi-seed skill-window summaries."""
import copy
import unittest

from stronghold.skill_axis import gap, summary, OpeningContrast
from tests.test_axis_review import sample as summary_sample


def axis_result():
    row = dict(trials=2, observed=2, active_s=10, covered_s=5, multi_s=0,
               gap_s=5, coverage_pct=50, inspired_pct=50)
    sample = dict(active_s=10, covered_s=0, multi_s=0, inspired_s=0,
                  start_s=0, end_s=10, by_support_s=[0, 0], gaps_s=[[0, 10]])
    axis = dict(first=row.copy(), all=row.copy(),
                first_seed=dict(rounds=[sample], deaths=[], garrison_sp=[]))
    return dict(rules=dict(skill_axis=["main", "a", "b"]), seeds=[1, 2], window_s=20,
                plans=[dict(points=[dict(fights=[dict(skill_axis=axis)])])])


def axis(result):
    return result["plans"][0]["points"][0]["fights"][0]["skill_axis"]


class AxisIntegrityTest(unittest.TestCase):
    def test_valid_complementary_seeds(self):
        self.assertFalse(gap(axis_result()))

    def test_first_seed_uncovered_cannot_disappear(self):
        r = axis_result()
        for key in ("first", "all"):
            axis(r)[key].update(covered_s=10, gap_s=0, coverage_pct=100)
        self.assertIn("首种子", gap(r))

    def test_inspiration_and_its_complement_must_fit(self):
        r = axis_result()
        for key in ("first", "all"):
            axis(r)[key]["inspired_pct"] = 100
        self.assertIn("鼓舞", gap(r))
        axis(r)["first"]["inspired_pct"] = 999
        self.assertTrue(gap(r))

    def test_first_and_all_observation_counts_agree(self):
        r = axis_result()
        axis(r)["first"].update(observed=1, active_s=5, covered_s=0, gap_s=5,
                                coverage_pct=0, inspired_pct=0)
        self.assertIn("样本数", gap(r))

    def test_first_duration_cannot_exceed_all_duration(self):
        r = axis_result()
        axis(r)["first"].update(active_s=11, covered_s=5, gap_s=6, coverage_pct=45.455)
        self.assertIn("全窗", gap(r))

    def test_rounding_at_end_of_window(self):
        r = axis_result()
        sample = axis(r)["first_seed"]["rounds"][0]
        sample.update(start_s=10.001, end_s=20.0, active_s=9.999,
                      gaps_s=[[10.001, 20.0]])
        for key in ("first", "all"):
            axis(r)[key].update(active_s=9.999, covered_s=4.999, gap_s=5,
                                coverage_pct=49.995)
        self.assertFalse(gap(r))

    def test_one_observed_sample_cannot_fill_two_windows(self):
        r = axis_result()
        for key in ("first", "all"):
            axis(r)[key].update(observed=1, active_s=11, covered_s=5.5,
                                gap_s=5.5, coverage_pct=50)
        self.assertIn("样本数", gap(r))

    def test_different_layer_scenarios_remain_separate(self):
        first = summary_sample()
        first["plans"][0]["layers"] = {"egirShip": 300}
        second = copy.deepcopy(first)
        second["plans"][0]["layers"]["egirShip"] = 500
        text = summary([first, second], limit=8)
        self.assertIn("egirShip 300", text)
        self.assertIn("egirShip 500", text)
        self.assertEqual(text.count("至少一人覆盖"), 2)

    def test_different_targets_with_same_id_are_not_pooled(self):
        first = summary_sample()
        first["targets"] = {"fixed": {"label": "低防", "stats": {"def": 0}}}
        second = copy.deepcopy(first)
        second["targets"]["fixed"] = {"label": "高防", "stats": {"def": 2000}}
        text = summary([first, second], limit=8)
        self.assertIn("低防", text)
        self.assertIn("高防", text)

    def test_death_contrast_does_not_mix_potentials(self):
        class Names:
            def mentioned(self, text):
                return ["辅助甲", "辅助乙"]
            def kind(self, name):
                return "operator"
        review = OpeningContrast("辅助甲和辅助乙是否被吃死？", Names())
        for death in ((), ("A",), ("B",), ("A", "B")):
            result = summary_sample(death)
            result["plans"][0]["roster"][0]["potential"] = 1 if death == ("A", "B") else 6
            review.observe(result)
        self.assertIn("辅助甲", review.missing())
        self.assertIn("辅助乙", review.missing())


if __name__ == "__main__":
    unittest.main()
