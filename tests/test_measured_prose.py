import json
import unittest

from stronghold.battle_findings import Comparison, Row
from stronghold.battle_standings import MeasuredTables
from stronghold.damage_breakdown import Breakdown


def report(text):
    return json.dumps(
        {"title": "结果", "conclusion": "已计算。", "blocks": [{"note": text}]}, ensure_ascii=False
    )


class MeasuredProseTests(unittest.TestCase):
    def setUp(self):
        self.pair = Comparison(
            (Row("甲", "S1", 10000), Row("乙", "S1", 5000)), 100, "累计伤害", (), team=20000
        )
        self.components = Breakdown(MeasuredTables([], set(), ""), {"方案": {"phys": 6000, "arts": 4000}})

    def test_complete_window_damage_and_dps(self):
        for text in ("甲在100秒内累计伤害为20000。", "甲的累计伤害为10000，整窗DPS为200。"):
            with self.subTest(text=text):
                self.assertTrue(self.pair.review(report(text))[0])
        for text in ("甲在100秒内累计伤害为10000。", "甲的累计伤害为10000，整窗DPS为100。"):
            with self.subTest(text=text):
                self.assertFalse(self.pair.review(report(text))[0])

    def test_do_not_infer_ambiguous_or_conditional_window(self):
        for text in (
            "甲在20秒内累计伤害为20000。",
            "甲技能期DPS为200。",
            "如果甲的整窗DPS为200，结果会变化。",
            "甲和乙的整窗DPS分别为200和50。",
            "甲高血状态的整窗DPS为200。",
            "甲S2的整窗DPS为200。",
            "对铳，甲的整窗DPS为200。",
            "甲的整窗DPS为200不对。",
        ):
            with self.subTest(text=text):
                self.assertFalse(self.pair.review(report(text))[0])

    def test_team_share_with_named_denominator(self):
        self.assertTrue(self.pair.review(report("甲的队伍伤害占比80%。"))[0])
        self.assertFalse(self.pair.review(report("甲的队伍伤害占比50%。"))[0])
        self.assertFalse(self.pair.review(report("两人的队伍伤害占比80%。"))[0])

    def test_type_amounts_and_shares(self):
        for text in ("甲的法伤9000。", "其中法术伤害为9000。", "法术伤害占比90%。", "法伤占总伤的90%。"):
            with self.subTest(text=text):
                self.assertTrue(self.components.conflict(report(text)))
        for text in ("甲的法伤4000。", "其中法术伤害为4000。", "法术伤害占比40%。", "法伤占总伤的40%。"):
            with self.subTest(text=text):
                self.assertFalse(self.components.conflict(report(text)))

    def test_types_do_not_attribute_hypotheticals_or_parts(self):
        for text in (
            "假设法伤9000。",
            "其中技能的法术伤害9000。",
            "高血状态法伤9000。",
            "另一种场景法伤9000。",
            "甲在20秒内法伤9000。",
            "领袖铳时法伤9000。",
            "S2法伤9000。",
            "法伤9000是错误的。",
        ):
            with self.subTest(text=text):
                self.assertFalse(self.components.conflict(report(text)))

    def test_multiple_scenarios_do_not_guess_unnamed_row(self):
        rows = {"方案A": {"phys": 6000, "arts": 4000}, "方案B": {"phys": 0, "arts": 9000}}
        components = Breakdown(MeasuredTables([], set(), ""), rows)
        self.assertFalse(components.conflict(report("法伤9000。")))
        self.assertFalse(components.conflict(report("方案A和方案B的法伤9000。")))
        self.assertTrue(components.conflict(report("方案A的法伤9000。")))


if __name__ == "__main__":
    unittest.main()
