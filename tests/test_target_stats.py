"""Target base defenses must remain distinct from attack modifiers."""
import unittest

from stronghold.battle_inputs import BattleInputs
from stronghold.observation_grid import ObservationGrid


def read(q, previous=()):
    inputs = BattleInputs.parse(q, previous_questions=previous, followup=bool(previous))
    grid = ObservationGrid.parse(q, inputs, previous)
    return inputs, grid


class TargetStatsTests(unittest.TestCase):
    def test_unambiguous_base_stats_with_penetration_or_reduction(self):
        for q, expected in [
            ("固定靶防御800，技能无视300防御和20法抗", (800, None)),
            ("固定靶防御800，被减防300后计算", (800, None)),
            ("固定靶对防御1000的敌人，攻击无视500防御", (1000, None)),
            ("固定靶防御800，法抗-20，降低10法抗", (800, -20)),
            ("固定靶防御1000，法抗0，目标被削减20法抗", (1000, 0)),
            ("固定靶防御为1200，法抗为负20", (1200, -20)),
        ]:
            with self.subTest(question=q):
                inputs, grid = read(q)
                self.assertEqual((inputs.defense, inputs.resistance), expected)
                self.assertFalse(grid.defense or grid.resistance)

    def test_multi_conditions_are_full_grid(self):
        for q in ("固定靶伤害，防御0或800，法抗0或50",
                  "固定靶防御0和800、法抗0与50"):
            inputs, grid = read(q)
            self.assertIsNone(inputs.defense)
            self.assertIsNone(inputs.resistance)
            self.assertEqual(set(grid.cells()), {(None, 0, 0), (None, 0, 50),
                                                 (None, 800, 0), (None, 800, 50)})
        inputs, grid = read("固定靶防御800、1200，法抗-20、30")
        self.assertEqual(grid.defense, (800, 1200))
        self.assertEqual(grid.resistance, (-20, 30))
        self.assertEqual(grid.size, 4)

    def test_common_zero_forms(self):
        for q in ("固定靶0防0抗", "固定靶0防抗", "固定靶无防无抗",
                  "固定靶无防抗", "固定靶双零", "固定靶0防御0法抗"):
            with self.subTest(question=q):
                inputs, grid = read(q)
                self.assertEqual((inputs.defense, inputs.resistance), (0, 0))
                self.assertFalse(grid.defense or grid.resistance)

    def test_followup_updates_one_axis_and_retains_other(self):
        prior = ("固定靶防御1000法抗40",)
        inputs, grid = read("防御改为0或800", prior)
        self.assertIsNone(inputs.defense)
        self.assertEqual(inputs.resistance, 40)
        self.assertEqual(grid.defense, (0, 800))
        self.assertEqual(grid.size, 2)
        inputs, grid = read("其余不变，法抗改成负20或30", prior)
        self.assertEqual(inputs.defense, 1000)
        self.assertEqual(grid.resistance, (-20, 30))

    def test_ranges_are_not_silently_reduced_to_one_or_two_points(self):
        for q in ("固定靶防御800-1200", "固定靶800～1200防", "固定靶法抗-20至50"):
            inputs, grid = read(q)
            self.assertIsNone(inputs.defense, q)
            self.assertIsNone(inputs.resistance, q)
            self.assertFalse(grid.defense or grid.resistance, q)


if __name__ == "__main__":
    unittest.main()
