import unittest

from stronghold.skill_modifiers import build


def facts(description):
    row = {"operator": "某干员", "skill_number": 3,
           "rank_4": {"description": description}, "rank_7": {"description": description}}
    return build([row], "某干员S3攻击力加多少", {"某干员": (3,)})


class SkillSubjectTest(unittest.TestCase):
    def test_other_recipient_is_not_operator_bonus(self):
        for desc in (
            "携带此技能时：装置使一名我方干员的攻击力+12%。",
            "攻击力+34%，有地面敌人时技能范围内的我方单位攻击力+20%。",
            "自身和攻击范围内一名友方获得以下状态：攻击力+60%。",
        ):
            with self.subTest(desc=desc):
                result = facts(desc)
                self.assertIn("面板加攻的表述需结合原文核对", result.summary)
                self.assertNotIn("面板加攻 +", result.summary)
                self.assertIn(desc, result.summary)
                self.assertFalse(result.conflict("S3没有增加攻击力。"))

    def test_stacks_and_non_unconditional_bonus(self):
        for desc in (
            "攻击力+180%，每次攻击后攻击力额外+16%，最多叠加4层。",
            "攻击力+80%，每次造成210%的物理伤害并使攻击力额外+30%。",
            "每次攻击后攻击力+20%，最多叠加4次。",
            "第二次及以后使用时攻击力+25%，且持续时间无限。",
            "攻击力-25%，攻击速度+30。",
        ):
            with self.subTest(desc=desc):
                result = facts(desc)
                self.assertIn("需结合原文核对", result.summary)
                self.assertIn(desc, result.summary)
                self.assertFalse(result.conflict("S3没有增加攻击力。"))

    def test_simple_value_and_damage_multiplier_remain_separate(self):
        result = facts("攻击力+100%，攻击造成相当于攻击力150%的物理伤害。")
        self.assertIn("面板加攻 +100%", result.summary)
        self.assertIn("150%物理伤害", result.summary)
        self.assertTrue(result.conflict("S3没有增加攻击力。"))
        result = facts("攻击造成相当于攻击力150%的物理伤害。")
        self.assertIn("技能文本未列出面板加攻", result.summary)
        self.assertTrue(result.conflict("S3攻击力增加150%。"))

    def test_conditional_damage_alone_does_not_hide_simple_buff(self):
        result = facts("攻击力+80%，每次攻击对目标造成相当于攻击力150%的物理伤害。")
        self.assertIn("面板加攻 +80%", result.summary)


if __name__ == "__main__":
    unittest.main()
