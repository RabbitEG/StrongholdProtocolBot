import json
import tempfile
import unittest
from pathlib import Path

from stronghold.battle_scope import requested_battle_scope
from stronghold.battle_inputs import BattleInputs


class BattleScopeAttributionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = self.root / "data/versions/act3autochess-v3_1_1"
        data.mkdir(parents=True)
        (data / "bonds.json").write_text(json.dumps({"s": {"name": "叙拉古", "isCore": True, "thresholds": [3, 6]},
                                                       "v": {"name": "维多利亚", "isCore": True, "thresholds": [3, 6]},
                                                       "a": {"name": "奥术", "isCore": False}}))
        (data / "chess.json").write_text(json.dumps({
            "one": {"name": "甲", "isGolden": True, "visible": True, "bonds": ["s"]},
            "two": {"name": "乙", "isGolden": True, "visible": True, "bonds": ["v"]},
        }))

    def scope(self, question, skills):
        return requested_battle_scope(question, self.root, skills.keys(), skills)

    def result(self, name, skill, *, window=60, layers=(300, 400, 500), focus=True, observed_skill=None, target="胄"):
        slot = "输出位"
        fight = {"units": {slot: {"first_deploy_s": 0, "leader_damage": 12}},
                 "panels_first_seed": {slot: {"skill": {"number": observed_skill or skill}}}}
        return {"complete": True, "seeds": [1, 2], "targets": {target: {"name": target}}, "metric": "leader_damage",
                "window_s": window, "plans": [
                    {"roster": [{"name": name, "skillIndex": skill - 1, "uid": slot}],
                     "focus": [slot] if focus else [], "points": [
                         {"complete": True, "bonds": {"s": {"count": 6, "layers": n}}, "fights": [fight]}]}
                    for n in layers]}

    def test_teammate_list_is_not_a_request_for_everyones_damage(self):
        skills = {"甲": (1, 3), "乙": (3,), "丙": (2,)}
        question = "六叙300、400、500层，甲用S1或S3，队友为乙S3、丙S2，逐档算甲个人伤害。"
        scope = self.scope(question, skills)
        self.assertEqual(scope.individual_tests, {("甲", 1), ("甲", 3)})
        self.assertTrue(scope.discrete_levels_only(question))
        self.assertFalse(scope.discrete_levels_only(question + "还要求精确反超点。"))
        scope.observe(self.result("甲", 1))
        self.assertEqual(len(scope.pending()), 3)
        scope.observe(self.result("甲", 3))
        self.assertFalse(scope.pending())
        self.assertIn("乙", self.scope(question + "也要乙的伤害。", skills).individuals)

    def test_other_party_uncredited_or_wrong_actual_skill_does_not_count(self):
        scope = self.scope("六叙300/400/500层时，克莱门莎S3分别能打多少伤害？", {"克莱门莎": (3,)})
        for result in [self.result("荒芜拉普兰德", 2), self.result("克莱门莎", 3, focus=False),
                       self.result("克莱门莎", 3, observed_skill=2)]:
            scope.observe(result)
            self.assertEqual(len(scope.pending()), 3)
        scope.observe(self.result("克莱门莎", 3))
        self.assertEqual(scope.pending(), [])

    def test_independent_operators_and_skills_accumulate_only_in_matching_conditions(self):
        skills = {"克莱门莎": (2, 3), "贝洛内": (1,)}
        scope = self.scope("六叙300/400/500层时，克莱门莎S2/S3和贝洛内S1各自的伤害？", skills)
        scope.observe(self.result("克莱门莎", 2))
        scope.observe(self.result("克莱门莎", 3))
        scope.observe(self.result("贝洛内", 1, window=30))
        scope.observe(self.result("贝洛内", 1, target="铳"))
        self.assertEqual(len(scope.pending()), 3)
        scope.observe(self.result("贝洛内", 1, layers=(300,)))
        self.assertEqual(len(scope.pending()), 2)
        scope.observe(self.result("贝洛内", 1, layers=(400, 500)))
        self.assertTrue(scope.individual_comparison_complete)

    def test_support_and_excluded_operators_are_not_requested_output_slots(self):
        scope = self.scope("六叙300/400层，有红蒂时克莱门莎S3能打多少伤害，不带贝洛内。",
                           {"红蒂": (3,), "克莱门莎": (3,), "贝洛内": (1,)})
        self.assertEqual(scope.individuals, ("克莱门莎",))

    def test_same_party_shares_cannot_be_credited_on_two_separate_rosters(self):
        scope = self.scope("六叙300/400/500层时，克莱门莎S3和贝洛内S1在同队的伤害占比？",
                           {"克莱门莎": (3,), "贝洛内": (1,)})
        scope.observe(self.result("克莱门莎", 3))
        scope.observe(self.result("贝洛内", 1))
        self.assertEqual(len(scope.pending()), 3)

    def test_all_main_covenants_requires_each_main_and_each_requested_layer(self):
        scope = self.scope("所有大盟约300/400层，小盟约任选两个叠200时分别排榜", {})
        self.assertEqual(set(scope.pending()) - set(scope.unresolved),
                         {"叙拉古300层", "叙拉古400层", "维多利亚300层", "维多利亚400层"})
        self.assertEqual(len(scope.unresolved), 1)
        scope.observe(self.result("克莱门莎", 3, layers=(300, 400)))
        self.assertEqual(set(scope.pending()) - set(scope.unresolved), {"维多利亚300层", "维多利亚400层"})

    def test_ranking_can_complete_after_full_roster_is_measured_in_same_secondary_setting(self):
        scope = self.scope("所有大盟约300层的主C按输出排榜", {})
        first = self.result("甲", 1, layers=(300,))
        first["plans"][0]["layers"] = {"s": 300, "a": 100}
        scope.observe(first)
        second = self.result("乙", 1, layers=(300,))
        second["plans"][0]["points"][0]["bonds"] = {"v": {"count": 6, "layers": 300}}
        second["plans"][0]["layers"] = {"v": 300, "a": 200}
        scope.observe(second)
        self.assertTrue(scope.unresolved)
        second["plans"][0]["layers"]["a"] = 100
        scope.observe(second)
        self.assertFalse(scope.pending())

    def test_same_fight_shares_preserve_a_single_denominator(self):
        skills = {"甲": (1,), "乙": (2,)}
        for phrase in ("同队输出对比", "分别占同场全队多少", "各占队伍总伤害多少", "全队伤害占比", "两人分别占全队的百分之几"):
            with self.subTest(phrase):
                scope = self.scope("甲S1与乙S2同队谁累计伤害高，" + phrase, skills)
                self.assertTrue(scope.same_team)
                result = self.result("甲", 1, layers=(100,))
                plan = result["plans"][0]
                plan["roster"].append(dict(name="乙", uid="b", skillIndex=1))
                fight = plan["points"][0]["fights"][0]
                fight["units"]["b"] = dict(first_deploy_s=0, leader_damage=8)
                fight["panels_first_seed"]["b"] = {"skill": {"number": 2}}
                scope.observe(result)
                self.assertTrue(scope.pending(), "缺少同场分母")
                fight["team"] = {"leader_damage": 20}
                scope.observe(result)
                self.assertFalse(scope.pending())
        self.assertFalse(self.scope("甲和乙同队的全队总伤害", skills).same_team)

    def test_finite_grid_still_requires_every_level(self):
        q = "六叙0、150、400层比较甲S1打多少伤害。只比这三档，不用找连续交点。"
        scope = self.scope(q, {"甲": (1,)})
        self.assertTrue(scope.discrete_levels_only(q))
        self.assertFalse(scope.discrete_levels_only(q + "再算最低多少层反超。"))
        scope.observe(self.result("甲", 1, layers=(0, 400)))
        self.assertEqual(scope.pending(), ["叙拉古150层"])
        scope.observe(self.result("甲", 1, layers=(150,)))
        self.assertFalse(scope.pending())

    def test_ordered_share_grid_keeps_supports_but_only_two_damage_rows(self):
        q = "六叙300、400、500层，阵容按顺序是乙S1、甲S1、丙S2。逐档列前两人同场的伤害和占全队比例。"
        scope = self.scope(q, {"甲": (1,), "乙": (1,), "丙": (2,)})
        self.assertTrue(scope.discrete_levels_only(q))
        self.assertFalse(scope.discrete_levels_only(q + "另画曲线找交点。"))
        self.assertEqual(scope.individuals, ("乙", "甲"))
        self.assertEqual(set(scope.subjects), {"丙", "甲", "乙"})
        result = self.result("乙", 1)
        for plan in result["plans"]:
            plan["roster"].append(dict(name="甲", uid="a", skillIndex=0))
            fight = plan["points"][0]["fights"][0]
            fight["units"]["a"] = dict(first_deploy_s=0, leader_damage=4)
            fight["panels_first_seed"]["a"] = {"skill": {"number": 1}}
            fight["team"] = {"leader_damage": 20}
        scope.observe(result)
        self.assertEqual(len(scope.pending()), 3)
        for plan in result["plans"]:
            plan["roster"].append(dict(name="丙", uid="c", skillIndex=0))
            plan["points"][0]["fights"][0]["units"]["c"] = dict(first_deploy_s=0)
        scope.observe(result)
        self.assertEqual(len(scope.pending()), 3)
        for plan in result["plans"]:
            plan["roster"][-1]["skillIndex"] = 1
            plan["points"][0]["fights"][0]["panels_first_seed"]["c"] = {"skill": {"number": 2}}
        scope.observe(result)
        self.assertFalse(scope.pending())

    def test_explicit_discrete_axes_must_be_crossed(self):
        q = "六叙300、400、500层，三奥术分别试0、125、250、375、500层，甲S1逐档伤害。"
        scope = self.scope(q, {"甲": (1,)})
        self.assertTrue(scope.discrete_levels_only(q))
        self.assertEqual(len(scope.cells), 15)
        self.assertEqual(scope.activations, {"s":6, "a":3})
        for n in (0, 125, 250, 375):
            result = self.result("甲", 1)
            for p in result["plans"]:
                p["points"][0]["bonds"]["a"] = {"count":3,"layers":n}
            scope.observe(result)
        self.assertEqual(len(scope.pending()), 3)
        self.assertFalse(scope.discrete_levels_only(q + "最低多少层能反超？"))

    def test_unrequested_secondary_bond_cannot_mix_across_level_cells(self):
        scope = self.scope("六叙300/400层时，甲S1伤害？", {"甲": (1,)})
        a = self.result("甲", 1, layers=(300,))
        b = self.result("甲", 1, layers=(400,))
        a["plans"][0]["points"][0]["bonds"]["a"] = {"count": 3, "layers": 100}
        b["plans"][0]["points"][0]["bonds"]["a"] = {"count": 3, "layers": 500}
        scope.observe(a)
        scope.observe(b)
        self.assertTrue(scope.pending())
        b["plans"][0]["points"][0]["bonds"]["a"]["layers"] = 100
        scope.observe(b)
        self.assertFalse(scope.pending())

    def test_multiple_points_in_one_plan_cover_discrete_levels(self):
        scope = self.scope("六叙300/400层时，甲S1伤害？", {"甲": (1,)})
        result = self.result("甲", 1, layers=(300,))
        result["plans"][0]["points"].append(self.result("甲", 1, layers=(400,))["plans"][0]["points"][0])
        scope.observe(result)
        self.assertFalse(scope.pending())

    def test_single_level_checks_tier_too(self):
        q = "三叙300层时，甲S1伤害？"
        request = BattleInputs.parse(q)
        scope = self.scope(q, {"甲": (1,)})
        result = self.result("甲", 1, layers=(300,))
        result["layer_names"] = {"s": "叙拉古"}
        self.assertTrue(request.gap(result, thresholds=scope.thresholds))
        result["plans"][0]["points"][0]["bonds"]["s"]["count"] = 4
        self.assertFalse(request.gap(result, thresholds=scope.thresholds))

    def test_activation_tier_uses_threshold_not_just_minimum_count(self):
        scope = self.scope("三叙300/400层时，甲S1伤害？", {"甲": (1,)})
        result = self.result("甲", 1, layers=(300, 400))
        scope.observe(result)
        self.assertEqual(len(scope.pending()), 2, "六叙不能当成三叙")
        for plan in result["plans"]:
            plan["points"][0]["bonds"]["s"]["count"] = 4
        scope.observe(result)
        self.assertFalse(scope.pending(), "4 人仍处于 3 人激活档")

    def test_finite_two_axes_cross_and_do_not_mix_extras(self):
        scope = self.scope("六叙300/400层，三奥术0/100层，甲S1逐档伤害。", {"甲": (1,)})
        self.assertEqual(len(scope.cells), 4)
        for n in (300, 400):
            for a in (0, 100):
                result = self.result("甲", 1, layers=(n,))
                result["plans"][0]["points"][0]["bonds"]["a"] = {"count": 3, "layers": a}
                result["plans"][0]["points"][0]["bonds"]["v"] = {"count": 3, "layers": 100 if n == 300 else 200}
                scope.observe(result)
        self.assertTrue(scope.pending())
        for a in (0, 100):
            result = self.result("甲", 1, layers=(400,))
            result["plans"][0]["points"][0]["bonds"]["a"] = {"count": 3, "layers": a}
            result["plans"][0]["points"][0]["bonds"]["v"] = {"count": 3, "layers": 100}
            scope.observe(result)
        self.assertFalse(scope.pending())

    def test_explicit_alternatives_are_not_a_cross_product(self):
        scope = self.scope("六叙300/400层还是三奥术100/200层，甲S1伤害？", {"甲": (1,)})
        self.assertEqual(len(scope.cells), 4)
        self.assertTrue(scope.alternative_axes)
        for n in (300, 400):
            scope.observe(self.result("甲", 1, layers=(n,)))
        for n in (100, 200):
            result = self.result("甲", 1, layers=(0,))
            result["plans"][0]["points"][0]["bonds"] = {"a": {"count": 3, "layers": n}}
            scope.observe(result)
        self.assertFalse(scope.pending())

    def test_operator_alternatives_do_not_change_bond_axes(self):
        scope = self.scope("六叙300/400层、三奥术100/200层，甲S1还是乙S1伤害高？",
                           {"甲": (1,), "乙": (1,)})
        self.assertFalse(scope.alternative_axes)
        self.assertEqual(len(scope.cells), 4)
        self.assertTrue(all(set(cell) == {"s", "a"} for cell in scope.cells.values()))

class PairedEvidenceTest(unittest.TestCase):
    def test_seed_sets_cannot_be_pooled_without_matching(self):
        from stronghold.battle_scope import BattleScope
        scope = BattleScope(names={'s':'叙'},cells={'300':{'s':300},'400':{'s':400}})
        def measure(n,seeds):
            return dict(complete=True,targets={'boss':{}},seeds=seeds,plans=[dict(roster=[],focus=[],points=[
                dict(bonds={'s':{'layers':n}},fights=[{'units':{}}])])])
        scope.observe(measure(300,[1,2]))
        scope.observe(measure(400,[8,9]))
        self.assertTrue(scope.pending())
        scope.observe(measure(400,[1,2]))
        self.assertFalse(scope.pending())
