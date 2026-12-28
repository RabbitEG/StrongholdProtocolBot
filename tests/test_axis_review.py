"""Use observations rather than plan names to verify the requested skill comparisons."""
import unittest

from stronghold import skill_axis
from tests import test_metric_routing as routing
from tests.test_damage_goal import route


def sample(deaths=(), target="fixed"):
    summary = dict(trials=1, observed=1, active_s=10, covered_s=6, gap_s=4, multi_s=2,
                   coverage_pct=60, inspired_pct=30)
    axis = dict(first=summary.copy(), all=summary.copy(),
                first_seed=dict(deaths=[[s, 0] for s in deaths],
                                garrison_sp=[["B", 20, 10, 0], ["A", 20, 10, 4]],
                                rounds=[dict(active_s=10, covered_s=6, multi_s=2,
                                             by_support_s=[3, 5], gaps_s=[[0, 4]])]))
    fight = dict(target=target, units={s: dict(first_start_s=20) for s in "CAB"}, skill_axis=axis)
    plan = dict(label="两人开局都被吞", roster=[dict(uid=s, name=n, skillIndex=1, chessId=s+"_a")
                for s,n in zip("CAB",["主力","辅助甲","辅助乙"])], points=[dict(x=None, fights=[fight])])
    return dict(rules=dict(skill_axis=list("CAB")), model="L1", window_s=60, seeds=[42], plans=[plan])


class AxisReview(unittest.TestCase):
    def test_fixed_only_when_appropriate(self):
        for request, target in (({}, "fixed"), ({"target": {"kind":"round15_profile"}}, "round15_profile"),
                                ({"model":"L2"}, None)):
            request.update(skill_axis=["C","A"], plans=[{}])
            skill_axis.default_focus(request, use_fixed=True)
            self.assertEqual(request.get("target", {}).get("kind"), target)

    def test_short_table_keeps_the_lower_scoring_death_group(self):
        r = sample()
        r["plans"] *= 3
        r["plans"].append(sample(["B"])["plans"][0])
        data = skill_axis.view(r, 2)
        self.assertEqual([row[12] for row in data["rows"]], [[], ["B"]])
        self.assertIn("辅助乙倒地", skill_axis.summary([r]))

    def test_integrity(self):
        r = sample()
        self.assertFalse(skill_axis.gap(r))
        row = r["plans"][0]["points"][0]["fights"][0]["skill_axis"]["all"]
        row["coverage_pct"] = 75
        self.assertTrue(skill_axis.gap(r))
        row["coverage_pct"] = 60
        row["gap_s"] = 3
        self.assertTrue(skill_axis.gap(r))
        row["gap_s"] = 4
        row["observed"] = 3
        self.assertTrue(skill_axis.gap(r))

    def test_aggregates_must_match_first_seed_actual_union(self):
        r=sample()
        for row in r["plans"][0]["points"][0]["fights"][0]["skill_axis"].values():
            if isinstance(row,dict) and "coverage_pct" in row:
                row.update(covered_s=8, gap_s=2, coverage_pct=80)
        self.assertIn("首种子",skill_axis.gap(r))

    def test_support_sum_must_match_union_and_overlap(self):
        r=sample()
        seed=r["plans"][0]["points"][0]["fights"][0]["skill_axis"]["first_seed"]
        seed["rounds"][0]["by_support_s"]=[2,2]
        self.assertIn("辅助覆盖",skill_axis.gap(r))
        seed["rounds"][0]["by_support_s"]=[3,5]
        seed["rounds"][0]["gaps_s"]=[[0,3]]
        self.assertIn("空窗",skill_axis.gap(r))

    def test_three_support_overlap_is_not_forced_to_two_support_formula(self):
        r=sample()
        r["rules"]["skill_axis"].append("D")
        row=r["plans"][0]["points"][0]["fights"][0]["skill_axis"]["first_seed"]["rounds"][0]
        row["by_support_s"]=[3,5,2] # 10 = union 6 + up to 2 × multi 2
        self.assertFalse(skill_axis.gap(r))
        row["by_support_s"]=[6,6,6]
        self.assertIn("重叠",skill_axis.gap(r))

    def test_multiple_seeds_are_checked_as_bounds_not_forced_equal(self):
        r=sample()
        r["seeds"]=[42,43]
        axis=r["plans"][0]["points"][0]["fights"][0]["skill_axis"]
        for key in ("first","all"):
            axis[key].update(trials=2, observed=2, active_s=8, covered_s=4, gap_s=4, multi_s=1, coverage_pct=50)
        self.assertFalse(skill_axis.gap(r))
        axis["all"].update(active_s=4, covered_s=2, gap_s=2, multi_s=1, coverage_pct=50)
        self.assertIn("首种子",skill_axis.gap(r))

    def test_late_sp_and_actual_death_survive_projection(self):
        r = sample(["A"])
        r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"] = {
            "A": {"elite": False, "skill": {"number": 2}}}
        data = skill_axis.view(r)
        self.assertEqual(data["rows"][0][12], ["A"])
        self.assertEqual(data["rows"][0][14], [["A", 1, 4], ["B", 1, 0]])
        self.assertIn("普通辅助甲 S2", skill_axis.summary([r]))

    def test_coverage_across_batches_is_by_event_and_target(self):
        class Names:
            def mentioned(self, text):
                return {n for n in ("辅助甲","辅助乙","主力","阿戈尔") if n in text}
            def kind(self, name):
                return "covenant" if name == "阿戈尔" else "operator"
        q = "对比阿戈尔开局辅助甲和辅助乙是否被吃死，主力技能能覆盖多少？"
        review = skill_axis.OpeningContrast(q, Names())
        review.observe(sample())
        review.observe(sample(["A","B"]))
        self.assertIn("辅助甲", review.missing())
        review.observe(sample(["A"], "other"))
        review.observe(sample(["B"]))
        self.assertTrue(review.missing())
        review.observe(sample(["A"]))
        self.assertFalse(review.missing())
        self.assertFalse(skill_axis.OpeningContrast("辅助甲开局被吃死，求技能覆盖",Names()).missing())


class MetricCheck(unittest.IsolatedAsyncioTestCase):
    async def test_unrelated_source_does_not_leak_into_partial_reply(self):
        from unittest.mock import patch
        with patch.object(routing.SampleStore, "operator_names", return_value=["浊心斯卡蒂","魔王","克莱门莎"], create=True):
            t = routing.MetricRouting()
            t.addAsyncCleanup = self.addAsyncCleanup
            await t.run_case("红蒂和魔王给克莱门莎至少一人覆盖多少秒？",
                             route("timing", objectives=["union"]),
                             routing.call("calculate_python", code="result={'cases':[dict(conditions={'time':20},metric='union',value=17,active_s=20,unit='秒',sources=['甲','乙'])]}"),
                             routing.reply("覆盖17秒。"))
            self.assertFalse(t.verified)
            self.assertNotIn("17",t.result)

    async def test_correct_the_written_result_after_a_valid_measurement(self):
        t = routing.MetricRouting()
        t.addAsyncCleanup = self.addAsyncCleanup
        await t.run_case("空弦还差30技力，攻回还要几次？", route("events", objectives=["event_count"]),
                         routing.call("calculate_sp_readiness",recovery_type="on_attack",required_sp=30,current_sp=0),
                         routing.reply("还需要1次攻击。"), routing.reply("还需要30次攻击。"))
        self.assertIn("30次", t.result)
        self.assertTrue(t.verified)
