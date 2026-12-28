"""Requested denominator, trial weighting, and follow-ups for the same roster."""
import unittest
from copy import deepcopy

from stronghold.battle_findings import Comparison
from stronghold.battle_shares import ShareBasis, combined_requested, requested_bases
from tests.test_battle_group_metrics import peers


class ShareCalculation(unittest.TestCase):
    def setUp(self):
        self.fight = dict(
            team={"damage": 100}, team_seed_values=[50, 150],
            units={"a": dict(damage=30, seed_values=[30, 30]),
                   "b": dict(damage=40, seed_values=[10, 70])},
        )

    def test_group_and_trial_aggregation_are_independent(self):
        for selected, per_fight, expected in [
            (False, False, .3), (True, False, 30/70),
            (False, True, .4), (True, True, .525),
        ]:
            outcome = ShareBasis(selected, per_fight).measure(self.fight, "damage", ["a", "b"], 2)
            self.assertAlmostEqual(outcome.ratios[0], expected)
            self.assertEqual(outcome.total, 70 if selected else 100)

    def test_per_fight_requires_nonzero_matched_seeds_in_every_fight(self):
        for samples in ([0, 200], [70, 90], [70], [True, 199], None):
            fight = dict(self.fight, team_seed_values=samples)
            self.assertIsNone(ShareBasis(per_fight=True).measure(fight, "damage", ["a", "b"], 2))
        fight = deepcopy(self.fight)
        for u in fight["units"].values():
            u["seed_values"] = [0, 2 * u["damage"]]
        self.assertIsNone(ShareBasis(True, True).measure(fight, "damage", ["a", "b"], 2))
        self.assertIsNotNone(ShareBasis(False, True).measure(fight, "damage", ["a", "b"], 2))
        self.assertIsNone(ShareBasis().measure(fight, "damage", ["a", "a"], 2))

    def test_review_uses_requested_basis_even_with_unlisted_damage(self):
        group = Comparison.from_results([peers()], "L1", team_names=("甲", "乙"), bases=(ShareBasis(True),))
        self.assertIn("37.50%", group.summary)
        self.assertIn("62.50%", group.summary)
        self.assertFalse(group.review(group.summary)[0])
        self.assertTrue(group.review("甲占比30%。")[0])
        self.assertFalse(group.review("甲占全队30%。")[0])
        self.assertTrue(group.missing_shares("甲占全队30%，乙占全队50%。"))
        self.assertIsNone(Comparison.from_results([peers()], "L1", team_names=("甲", "乙"),
                                                  bases=(ShareBasis(per_fight=True),)))

    def test_followup_changes_one_dimension_only(self):
        team, selected = ShareBasis(), ShareBasis(True)
        initial = "甲乙丙同队，比较三人之间的输出占比。"
        self.assertEqual(requested_bases(initial, 3), (selected,))
        self.assertEqual(requested_bases("这次按全队伤害为分母。", 3, (initial,)), (team,))
        self.assertEqual(requested_bases("还是按整队来算，分别占多少？", 3, (initial, "30秒呢")), (team,))
        self.assertEqual(requested_bases("每场先算占比再取平均", 3, (initial,)), (ShareBasis(True, True),))
        self.assertEqual(requested_bases("换成40秒", 3, (initial,)), (selected,))
        self.assertEqual(requested_bases("这次不需要占比", 3, (initial,)), ())
        self.assertEqual(requested_bases("只算他们仨，合起来算100%，各占多少？", 3), (selected,))
        self.assertEqual(requested_bases("各占全队多少，另外列三人之间的伤害占比", 3), (team, selected))
        self.assertEqual(requested_bases("只拿这三人合计伤害当分母，各占多少", 4), ())
        self.assertEqual(requested_bases("两人合计占全队多少", 2), (team,))

    def test_negation_total_and_group_denominators(self):
        for q in ("分母不要用这两人合计，按全队算", "按全队算，不要只算两人之间",
                  "这两人的伤害合起来占全队多少"):
            self.assertEqual(requested_bases(q, 2), (ShareBasis(),), q)
        for q in ("不看全队占比，只算两人之间的份额", "按两人的总伤归一化看占比",
                  "甲和乙，其他人不算，伤害各占多少"):
            self.assertEqual(requested_bases(q, 2), (ShareBasis(True),), q)
        for q in ("两人的技能伤害各占自己总伤的几成", "按普通攻击总伤为分母，分别占多少"):
            self.assertEqual(requested_bases(q, 2), (), q)
        self.assertTrue(combined_requested("甲乙两人合起来占全队多少？"))
        self.assertFalse(combined_requested("按两人合计做分母，各占多少？"))
        team = Comparison.from_results([peers()], "L1", team_names=("甲","乙"), combined=True)
        self.assertIn("占全队 80.00%", team.summary)
        self.assertTrue(team.review("甲和乙一共占全队100%。")[0])
        self.assertFalse(team.review("这两人合计占全队80%。")[0])
        self.assertFalse(team.review("甲占两人合计伤害37.5%，占全队30%。")[0])
        self.assertTrue(team.review("甲占两人合计伤害30%。")[0])
