"""Several different players' condition changes must not collapse onto the latest text."""

import unittest

from stronghold.battle_inputs import BattleInputs
from stronghold.battle_scope import requested_battle_scope
from stronghold.loadout_evidence import Loadouts
from stronghold.operator_aliases import OperatorAliases
from stronghold.skill_selection import current_lineup, player_skill_choices
from tests import test_battle_scope_attribution as scope_examples
from tests import test_skill_readiness as readiness_examples


class PlayerEdits(unittest.TestCase):
    def setUp(self):
        self.aliases = OperatorAliases(("逻各斯", "能天使", "空弦", "贝洛内", "斥罪", "荒芜拉普兰德"))
        self.base = "精锐逻各斯S3潜能1，满练，Δ模组，空装，单人打60战斗秒"

    def resolve(self, *questions):
        return player_skill_choices(questions[-1], self.aliases, previous_questions=questions[:-1])

    def test_equipment_and_skill_are_independent(self):
        for question, skill in [
            ("模组改成Y，技能换成S1", 1),
            ("潜能改为6，技能换成S1", 1),
            ("逻各斯改成一潜，S2呢", 2),
            ("只换技能改用S2", 2),
            ("带2件装备，换个3级模组", 3),
            ("防御改成1500，法抗改成60", 3),
            ("不要改用S1，保持原技能", 3),
        ]:
            self.assertEqual(self.resolve(self.base, question), {"逻各斯": (skill,)}, question)
        edits = ("模组改成Y，技能换成S1", "潜能改为6，模组不变", "法抗改成65")
        self.assertEqual(self.resolve(self.base, *edits), {"逻各斯": (1,)})
        b = Loadouts.parse(edits[-1], {"逻各斯"}, [self.base, *edits[:-1]])
        self.assertEqual(b.actors[0].potential, 6)
        self.assertEqual(b.actors[0].modules, {"Y"})

    def test_potential_is_not_skill_number(self):
        for s in (1, 2, 3):
            for p in (1, 2, 3, 4, 5, 6):
                for phrase in (f"S{s}潜能{p}", f"S{s} 潜能{p}", f"s{s} {p}潜"):
                    b = Loadouts.parse("精锐能天使" + phrase, {"能天使"})
                    self.assertEqual(b.actors[0].potential, p, phrase)
        for q, want in [
            ("模组改成Y", {"Y"}),
            ("那换成Y模", {"Y"}),
            ("换成无模组", {"none"}),
            ("卸下Δ模组", {"none"}),
            ("把Δ模组换成Y模组", {"Y"}),
            ("取消模组", {"none"}),
            ("取消模组限制", set()),
            ("只看Δ", {"D"}),
            ("模组保持不变", {"D"}),
            ("模组不限", set()),
        ]:
            self.assertEqual(Loadouts.parse(q, {"逻各斯"}, [self.base]).actors[0].modules, want, q)
        for q in ("精锐能天使S3潜能1", "精锐能天使S3，一潜"):
            self.assertEqual(Loadouts.parse(q, {"能天使"}).actors[0].potential, 1)
        self.assertFalse(Loadouts.parse("能天使普通攻击能打几下", {"能天使"}).actors)

    def test_common_conditions_and_explicit_replacement(self):
        q = "普通能天使S3，精锐空弦S1，都一潜满练无模组。"
        b = Loadouts.parse(q, {"能天使", "空弦"})
        self.assertEqual(
            {a.name: (a.elite, a.potential, a.cultivate, a.modules) for a in b.actors},
            {"能天使": (False, 1, 3, {"none"}), "空弦": (True, 1, 3, {"none"})},
        )
        old = "荒芜拉普兰德S2，精锐贝洛内S1"
        new = "把贝洛内换成普通斥罪 S1，其他不动"
        names = {"荒芜拉普兰德", "贝洛内", "斥罪"}
        now, history, out = current_lineup((old,), new, names)
        self.assertEqual(now, {"荒芜拉普兰德", "斥罪"})
        self.assertEqual(out, {"贝洛内"})
        self.assertEqual(self.resolve(old, new), {"荒芜拉普兰德": (2,), "斥罪": (1,)})
        self.assertFalse(Loadouts.parse(new, now, history).actors[0].elite)
        self.assertNotIn("贝洛内", Loadouts.parse(new, now, history).brief())
        for no_swap in ("不要把贝洛内换成斥罪", "贝洛内换成斥罪，和原来比差多少"):
            self.assertFalse(current_lineup((old,), no_swap, names)[-1])

    def test_single_actor_does_not_reuse_previous_personal_module(self):
        new = "换成普通能天使 S1"
        names, history, old = current_lineup((self.base, new), "法抗改成45", {"逻各斯", "能天使"})
        self.assertEqual(names, {"能天使"})
        self.assertEqual(old, {"逻各斯"})
        b = Loadouts.parse("法抗改成45", names, history)
        self.assertEqual(b.actors[0].modules, set())
        self.assertFalse(b.actors[0].elite)

    def test_first_readiness_follows_same_rank_as_battle(self):
        fixture = readiness_examples.ReadinessTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.assertIn("所需技力应为45", fixture.check("精锐克莱门莎S3普通轮首开多久"))
        self.assertFalse(fixture.check("克莱门莎S3普通轮首开多久"))
        q = "普通克莱门莎S3首开多久"
        from stronghold.skill_readiness import check_readiness

        gap = check_readiness(
            q + " 改成精锐",
            fixture.operators,
            fixture.skills,
            fixture.store,
            fixture.wrong,
            loadouts=Loadouts.parse("改成精锐", fixture.operators, [q]),
        )
        self.assertIn("所需技力应为45", gap)

    def test_scope_append_releases_one_per_plan_constraint(self):
        fixture = scope_examples.BattleScopeAttributionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        base = "六叙400层，三奥术200层，塔露拉S3伤害。"
        q = "再测奥术300层"
        scope = requested_battle_scope(q, fixture.root, {"塔露拉"}, {"塔露拉": (3,)}, previous=(base,))
        self.assertEqual(len(scope.cells), 2)
        b = BattleInputs.parse(q, previous_questions=(base,), followup=True).with_scope(scope)
        self.assertNotIn("奥术", b.layers)
        self.assertEqual(b.layers["叙拉古"][0], 400)
        self.assertEqual(scope.activations["a"], 3)
