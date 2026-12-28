import unittest
from stronghold.skill_modifiers import build


def profile(name="克莱门莎", number=3):
    normal = (
        "攻击范围扩大，每次攻击对目标造成相当于攻击力180%的物理伤害；"
        "轰炸造成3次相当于攻击力250%的物理伤害与相当于攻击力180%的元素伤害。"
    )
    elite = (
        "攻击范围扩大，每次攻击对目标造成相当于攻击力200%的物理伤害；"
        "轰炸造成3次相当于攻击力270%的物理伤害与相当于攻击力200%的元素伤害。"
    )
    return {
        "operator": name,
        "skill_number": number,
        "rank_4": {"description": normal},
        "rank_7": {"description": elite},
    }


class SkillModifierTest(unittest.TestCase):
    def test_promotion_subject_selects_skill_ranks(self):
        for q, ranks in [("克莱门莎进阶与否", ["普通", "精锐"]), ("进阶克莱门莎", ["精锐"]),
                         ("普通克莱门莎带进阶狙击镜", ["普通"]), ("进阶和普通克莱门莎", ["普通", "精锐"])]:
            f = build([profile()], q + "的三技能倍率", {"克莱门莎": (3,)})
            self.assertEqual([row[0] for row in f.ranks], ranks, q)

    def test_damage_ratios_are_not_panel_bonuses(self):
        f = build([profile()], "克莱门莎三技能加多少攻击力", {"克莱门莎": (3,)})
        self.assertIn("技能文本未列出面板加攻", f.summary)
        for text in (
            "180%物理伤害",
            "250%物理伤害",
            "180%元素伤害",
            "200%物理伤害",
            "270%物理伤害",
            "200%元素伤害",
        ):
            self.assertIn(text, f.summary)
        for text in ("克莱门莎三技能攻击力增加200%。", "克莱门莎S3攻击力提升270%。"):
            self.assertTrue(f.conflict(text), text)
        for text in (
            "三技能攻击造成攻击力200%的物理伤害。",
            "三技能伤害提高200%。",
            "盟约下三技能攻击力增加200%。",
            "三技能攻击力没有增加。",
            "如果三技能攻击力增加200%，会怎么样？",
        ):
            self.assertFalse(f.conflict(text), text)

    def test_explicit_rank_and_similar_equipment_word(self):
        p = profile()
        f = build([p], "精锐克莱门莎S3攻击力加多少", {"克莱门莎": (3,)})
        self.assertIn("精锐：", f.summary)
        self.assertNotIn("普通：", f.summary)
        self.assertTrue(f.conflict("精锐三技能攻击力增加200%。"))
        self.assertFalse(f.conflict("普通状态三技能攻击力增加180%。"))
        self.assertFalse(f.conflict("精锐狙击镜下S3攻击力增加200%。"))
        f = build([p], "普通克莱门莎S3攻击力加多少", {"克莱门莎": (3,)})
        self.assertIn("普通：", f.summary)
        self.assertNotIn("精锐：", f.summary)
        self.assertTrue(f.conflict("普通状态S3攻击力增加180%。"))
        f = build([p], "克莱门莎精锐狙击镜时S3攻击力加多少", {"克莱门莎": (3,)})
        self.assertIn("普通：", f.summary)
        self.assertIn("精锐：", f.summary)

    def test_real_panel_bonus_and_unverified_forms(self):
        p = profile("甲", 1)
        p["rank_4"]["description"] = "攻击力+70%，攻击速度+30。"
        p["rank_7"]["description"] = "攻击力+100%，造成相当于攻击力150%的物理伤害。"
        f = build([p], "甲S1加多少攻击力", {"甲": (1,)})
        self.assertIn("面板加攻 +70%", f.summary)
        self.assertIn("面板加攻 +100%", f.summary)
        self.assertTrue(f.conflict("甲S1没有增加攻击力。"))
        self.assertFalse(f.conflict("甲S1攻击力增加100%。"))
        p["rank_7"]["description"] = "生命低于一半时攻击力+100%。"
        f = build([p], "甲S1加多少攻击力", {"甲": (1,)})
        self.assertFalse(f.conflict("甲S1没有增加攻击力。"))
        p["rank_7"]["description"] = "攻击力提升至200%，造成相当于攻击力200%的物理伤害。"
        f = build([p], "甲S1加多少攻击力", {"甲": (1,)})
        self.assertIn("需结合原文核对", f.summary)
        self.assertFalse(f.conflict("甲S1攻击力增加200%。"))

    def test_missing_conflicting_or_ambiguous_sources_fail_open(self):
        p = profile()
        self.assertIsNone(build([p], "问题", {}))
        self.assertIsNone(build([p], "问题", {"克莱门莎": (1, 3)}))
        self.assertIsNone(build([p, p], "问题", {"克莱门莎": (3,)}))
        p["rank_4"] = None
        f = build([p], "克莱门莎S3", {"克莱门莎": (3,)})
        self.assertFalse(f.conflict("克莱门莎S3攻击力增加200%。"))
        self.assertTrue(f.conflict("精锐S3攻击力增加200%。"))

    def test_alias_choice_and_unrelated_skills(self):
        p = profile("浊心斯卡蒂", 3)
        f = build([p], "红蒂S3攻击力加多少", {"浊心斯卡蒂": (3,)})
        self.assertTrue(f.conflict("红蒂S3攻击力增加200%。"))
        self.assertFalse(f.conflict("红蒂S2攻击力增加200%。"))
        self.assertIsNone(build([p], "红蒂S3", {"浊心斯卡蒂": (2,)}))


if __name__ == "__main__":
    unittest.main()
