"""Read the isolated CN snapshot used by the application, never a network source."""
import unittest

from stronghold.operator_index import PATH
from stronghold.operator_data import by_id
from stronghold.operator_profile import effect, profile_at, ProfileError


class OperatorProfileTest(unittest.TestCase):
    def get(self, key="char_103_angel", **kwargs):
        form = by_id(PATH, key)
        self.assertIsNotNone(form, "请先在测试目录准备 --sync-cn 的国服资料快照")
        return profile_at(form, **kwargs)

    def test_all_bonuses_separate_and_no_combat_talent_in_panel(self):
        x = self.get(potential=6, module="MAR-X", module_level=3)
        stats = x["stats"]
        self.assertEqual([v["atk"] for v in stats.values()], [540, 90, 27, 41, 698])
        self.assertEqual(stats["total"]["cost"], 12)
        self.assertEqual(stats["total"]["maxHp"], 1863)
        self.assertIn("一名", x["talents"][1]["text"])
        self.assertIn("两名", x["module"]["effects"][1]["text"])
        self.assertIn("10%", x["module"]["effects"][1]["text"])
        self.assertIn("110%", x["module"]["effects"][0]["text"])
        self.assertEqual(self.get()["stats"]["total"]["atk"], 630)

    def test_growth_uses_level_one_and_two_point_trust_steps(self):
        for level, expected in ((1, 437), (40, 482), (60, 505), (90, 540)):
            self.assertEqual(self.get(level=level, trust=0)["stats"]["total"]["atk"], expected)
        for trust, expected in ((0, 0), (1, 0), (2, 2), (49, 43), (51, 45), (99, 88), (200, 90)):
            self.assertEqual(self.get(trust=trust)["stats"]["trust"]["atk"], expected)

    def test_low_elite_unavailable_skills_and_rank(self):
        e0 = self.get(elite=0)
        self.assertEqual(e0["level"], 50)
        self.assertEqual(e0["skills"][0]["rank"], 4)
        self.assertIn("精1", e0["skills"][1]["locked"])
        self.assertEqual(self.get(elite=1, skill=2)["skills"][0]["rank"], 7)
        for invalid in (dict(elite=0, skill=2), dict(elite=1, rank=8), dict(level=91), dict(elite=3),
                        dict(potential=7), dict(trust=-1), dict(module="X", level=59), dict(trust=49, module="X", module_level=2),
                        dict(module="D"), dict(module_level=1), dict(skill=True), dict(skill=0), dict(rank=0)):
            with self.subTest(invalid=invalid), self.assertRaises(ProfileError):
                self.get(**invalid)
        self.assertEqual(self.get(module="x", trust=50, module_level=2)["module"]["level"], 2)

    def test_skill_description_and_sp(self):
        skill = self.get(skill=3, rank=10)["skills"][0]
        self.assertEqual((skill["name"], skill["initial"], skill["cost"], skill["duration"]), ("过载模式", 20, 30, 15))
        self.assertIn("5连射", skill["text"])
        self.assertIn("110%", skill["text"])
        self.assertEqual(skill["trigger"], "自动触发")
        self.assertNotIn("duration", self.get(skill=1)["skills"][0])

    def test_form_specific_stats_and_module(self):
        a, b, c = (self.get(k) for k in ("char_002_amiya", "char_1001_amiya2", "char_1037_amiya3"))
        self.assertEqual([len(v["skills"]) for v in (a, b, c)], [3, 2, 2])
        self.assertEqual([v["profession"] for v in (a, b, c)], ["术师", "近卫", "医疗"])
        self.assertEqual(c["stats"]["total"]["atk"], 577)
        self.assertEqual(c["options"][0]["name"], "带有灼痕的裙子")

    def test_games_markup_is_not_html_or_a_python_expression(self):
        row = {"duration": 4, "blackboard": [{"key": "shot@scale", "value": -0.25}]}
        self.assertEqual(effect(r"<@ba.kw>{-SHOT@scale:0%}</>\n<替身>{duration}秒", row), "25%\n<替身>4秒")
        with self.assertRaises(ProfileError):
            effect("{missing}", row)

    def test_restricted_and_mode_only_records(self):
        x = self.get("char_003_kalts", module="a")
        self.assertEqual(x["module"]["scope"], "集成战略")
        self.assertTrue(x["module"]["stats"])
        self.assertTrue(x["module"]["effects"])
        self.assertEqual(self.get("char_508_aguard")["trust"], 0)
        with self.assertRaises(ProfileError):
            self.get("char_508_aguard", trust=100)
