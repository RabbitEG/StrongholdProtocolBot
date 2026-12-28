import unittest

from stronghold.skill_stacks import asks_for_skill_stacks, calculate_skill_stacks, stack_gap
from tests.test_skill_stacks import Roster


class RosterWithTargets(Roster):
    def roster(self):
        return super().roster() + [
            {"names": ["鸿雪"], "covenants": ["萨尔贡", "精准"],
             "initial_trait": "<战斗中>每次开启技能时使已激活的【萨尔贡】【精准】层数+4（每回合至多叠加16层）",
             "elite_trait": "<战斗中>每次开启技能时使已激活的【萨尔贡】【精准】层数+8（每回合至多叠加32层）"},
            {"names": ["云迹"], "covenants": ["灵巧", "奇迹"],
             "initial_trait": "<战斗中>每次开启技能时使自身已激活的盟约层数+3（每回合至多叠加6层）",
             "elite_trait": "<战斗中>每次开启技能时使自身已激活的盟约层数+6（每回合至多叠加12层）"},
        ]


def measure(name, bond, conversion="", checkpoints=(4,), supports=(), coach=0, elite=True):
    result = calculate_skill_stacks(store=RosterWithTargets(), cases=[
        dict(target=name, elite=elite, covenant=bond, conversion=conversion, supports=list(supports),
             coach=coach, checkpoints=list(checkpoints))
    ])
    return ("calculate_skill_stacks", result)


class SkillStackScope(unittest.TestCase):
    def test_activation_questions_and_listing_boundary(self):
        for q in (
            "精锐鸿雪和精锐云迹各开技4次，精准和奇迹都已激活，分别能加多少层？没带辅助",
            "精锐鸿雪转职奇迹、精准和奇迹都已激活，自己开技4次能给这两个盟约分别叠几层，不带辅助",
            "精锐云迹吃阿米娅，开技4次奇迹增加多少层？",
            "普通银灰拐着普通陨星，已经开出灵巧和迅捷，陨星开4次技能给这俩分别叠多少？",
        ):
            self.assertTrue(asks_for_skill_stacks(q), q)
        for q in ("哪些干员开技能可以叠奇迹？", "谁能开技叠精准？", "奇迹有哪些叠层来源？",
                  "蓄力天赋开几次技能叠满", "精准400层鸿雪技能伤害是多少？"):
            self.assertFalse(asks_for_skill_stacks(q), q)

    def test_actual_traits_restricted_and_all_own_bonds(self):
        x = measure("鸿雪", "精准")[1]["cases"][0]
        y = measure("鸿雪", "奇迹", "奇迹")[1]["cases"][0]
        z = measure("云迹", "奇迹")[1]["cases"][0]
        self.assertEqual([p["stacks"] for p in x["checkpoints"] if p["casts"] == 4], [32])
        self.assertEqual([p["stacks"] for p in y["checkpoints"] if p["casts"] == 4], [0])
        self.assertEqual([p["stacks"] for p in z["checkpoints"] if p["casts"] == 4], [12])

    def test_actor_bond_and_checkpoint_coverage(self):
        q = "精锐鸿雪和精锐云迹各开技4次，精准和奇迹都已激活，分别能加多少层？"
        one = measure("鸿雪", "精准")
        two = measure("云迹", "奇迹")
        self.assertIn("云迹", stack_gap(q, q, [one]))
        self.assertEqual("", stack_gap(q, q, [one, two]))
        q2 = "精锐鸿雪转职奇迹、精准和奇迹都已激活，自己开技4次能给这两个盟约分别叠几层"
        self.assertIn("奇迹", stack_gap(q2, q2, [one]))
        self.assertEqual("", stack_gap(q2, q2, [one, measure("鸿雪", "奇迹", "奇迹")]))
        q3 = "精锐云迹吃阿米娅，开技4次奇迹增加多少层？"
        amiya = [{"name":"阿米娅", "elite":True}]
        self.assertIn("checkpoints", stack_gap(q3, q3, [measure("云迹", "奇迹", checkpoints=(), supports=amiya)]))
        complete = measure("云迹", "奇迹", supports=amiya)
        self.assertEqual(16, next(p["stacks"] for p in complete[1]["cases"][0]["checkpoints"] if p["casts"] == 4))
        self.assertEqual("", stack_gap(q3, q3, [complete]))

    def test_comparison_still_verifies_explicit_coach(self):
        q = "金白华法琳和坚雷+15层，分别比较雅雅和空弦叠几层"
        bad = measure("鸿雪", "精准")
        self.assertIn("+15", stack_gap(q, q, [bad]))

    def test_checkpoints_are_combined_by_scenario_across_tool_calls(self):
        q = "精锐云迹开技1、2、4、7次奇迹分别增加多少层？"
        partial = measure("云迹", "奇迹", checkpoints=(1, 2, 4))
        self.assertIn("7", stack_gap(q, q, [partial]))
        finish = measure("云迹", "奇迹", checkpoints=(7,))
        self.assertEqual("", stack_gap(q, q, [partial, finish]))
        other = measure("云迹", "奇迹", checkpoints=(), coach=15)
        self.assertIn("开技", stack_gap(q, q, [partial, other]))
        self.assertEqual("", stack_gap(q, q, [other, partial, finish]))

    def test_actor_matching_skips_supports_and_longer_name_overlap(self):
        q = "用银灰和阿米娅辅助，鸿雪和云迹各开技4次，精准和奇迹分别叠多少层？"
        supports = [{"name":"阿米娅", "elite":True}]
        one = measure("鸿雪", "精准", supports=supports)
        two = measure("云迹", "奇迹", supports=supports)
        self.assertEqual("", stack_gap(q, q, [one, two]))
        q = "精锐荒芜拉普兰德和云迹各开技4次，叙拉古和奇迹分别叠多少层？"
        fake = ("calculate_skill_stacks", {"cases": [{**one[1]["cases"][0],
                 "target": "荒芜拉普兰德", "covenant": "叙拉古"}]})
        self.assertEqual("", stack_gap(q, q, [fake, two]))

    def test_different_cast_counts_belong_to_each_actor(self):
        q = "精锐鸿雪开技3次，精锐云迹开技七次，精准和奇迹分别加多少层？"
        first = measure("鸿雪", "精准", checkpoints=[3])
        second = measure("云迹", "奇迹", checkpoints=[7])
        self.assertEqual("", stack_gap(q, q, [first, second]))
        self.assertIn("云迹", stack_gap(q, q, [first]))
        q = "精锐云迹开技十一、十二次，奇迹分别加多少层？"
        self.assertIn("11", stack_gap(q, q, [second]))
        self.assertEqual("", stack_gap(q, q, [measure("云迹", "奇迹", checkpoints=[11,12])]))

    def test_requested_quality_and_support_are_both_required(self):
        q = "普通阿米娅拐着精锐云迹，已激活奇迹，云迹开技1次、2次分别加多少层？"
        white = [{"name":"阿米娅", "elite":False}]
        gold = [{"name":"阿米娅", "elite":True}]
        for wrong in ([], gold):
            self.assertIn("普通阿米娅", stack_gap(q, q, [measure("云迹", "奇迹", supports=wrong)]))
        self.assertIn("精锐云迹", stack_gap(q, q, [measure("云迹", "奇迹", elite=False, supports=white)]))
        self.assertEqual("", stack_gap(q, q, [measure("云迹", "奇迹", supports=white)]))


if __name__ == "__main__":
    unittest.main()
