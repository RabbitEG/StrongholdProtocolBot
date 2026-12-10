import json
import tempfile
import unittest
from pathlib import Path

from stronghold.battle_scope import requested_battle_scope


class BattleScopeAttributionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = self.root / "data/versions/act3autochess-v3_1_1"
        data.mkdir(parents=True)
        (data / "bonds.json").write_text(json.dumps({"s": {"name": "叙拉古"}, "a": {"name": "奥术"}}))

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
