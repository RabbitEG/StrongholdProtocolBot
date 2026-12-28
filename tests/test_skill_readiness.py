import sqlite3
import tempfile
import unittest
from pathlib import Path

from stronghold.skill_readiness import check_readiness
from stronghold.store import KnowledgeStore, SCHEMA


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "knowledge.sqlite3"
        with sqlite3.connect(path) as conn:
            conn.executescript(SCHEMA)
            conn.execute("INSERT INTO sources VALUES(1, '克莱门莎', 'operator', 'https://example.org', 1)")
            conn.execute("INSERT INTO passages VALUES(1,1,?,?,?,?)", (
                "技能3 / S3 / 海", "技能", "技能", "自动回复 手动触发\n4 │ 攻击目标 │ 27 │ 58\n7 │ 攻击目标 │ 28 │ 45",))
        self.store = KnowledgeStore(path)
        self.operators = {"克莱门莎"}
        self.skills = {"克莱门莎": (3,)}
        self.wrong = {"recovery_type": "natural", "required_sp": 50, "current_sp": 0}

    def check(self, question, arguments=None, **kwargs):
        return check_readiness(question, kwargs.get("operators", self.operators),
                               kwargs.get("skills", self.skills), kwargs.get("store", self.store),
                               self.wrong if arguments is None else arguments)

    def test_actual_reference_schema_and_explicit_rank(self):
        self.assertEqual(self.store.skill_profiles("克莱门莎", 3)[0]["rank_7"]["initial_sp"], 28)
        gap = self.check("精锐克莱门莎S3首开要多久？")
        self.assertIn("所需技力应为45", gap)
        self.assertIn("初始技力应为28", gap)
        self.assertEqual(self.check("精锐克莱门莎S3首开要多久？",
                                    {"recovery_type": "natural", "required_sp":45, "current_sp":28}), "")
        self.assertIn("所需技力应为58", self.check("普通克莱门莎三技能首次开技要多久？"))
        self.assertIn("所需技力应为58", self.check("不精锐克莱门莎S3首开多久？"))
        self.assertIn("回复类型应为natural", self.check("精锐克莱门莎S3首开？",
                      {"recovery_type": "on_attack", "required_sp":45, "current_sp":28}))

    def test_uncertain_or_modified_question_does_not_force_base(self):
        for question in (
            "克莱门莎S3首开要多久？", "精锐克莱门莎首开要多久？",
            "精锐克莱门莎S3开技后下次多久？", "精锐克莱门莎S3当前技力40首开多久？",
            "精锐克莱门莎S3带装备首开多久？", "精锐克莱门莎S3在绝技5人下首开多久？",
            "满潜精锐克莱门莎S3首开多久？", "六潜精锐克莱门莎S3首开多久？",
            "普通和精锐克莱门莎S3首开分别多久？", "精二克莱门莎S3首开多久？",
            "精锐克莱门莎S3和魔王S2首开时间对比？", "精锐克莱门莎S3已经等了5秒首开要多久？",
        ):
            with self.subTest(question=question):
                self.assertEqual(self.check(question), "")
        self.assertEqual(self.check("精锐克莱门莎S3首开？", operators={"克莱门莎", "魔王"}), "")
        self.assertEqual(self.check("精锐克莱门莎S3首开？", skills={"克莱门莎": (2,3)}), "")
        self.assertEqual(self.check("精锐克莱门莎S3首开？", store=object()), "")
        self.assertEqual(self.check("精锐克莱门莎S3首开？", {**self.wrong, "natural_ticks_per_second": 2}), "")
        self.assertEqual(self.check("精锐克莱门莎S3首开？", {**self.wrong, "seconds_until_first_tick": 0.5}), "")

    def test_ambiguous_or_missing_reference_is_not_enforced(self):
        class Broken:
            def skill_profiles(self, name, skill):
                raise sqlite3.OperationalError("absent")
        self.assertEqual(self.check("精锐克莱门莎S3首开？", store=Broken()), "")
        class Conflicting:
            def skill_profiles(inner, name, skill):
                values = self.store.skill_profiles(name, skill)
                copy = dict(values[0]); copy["rank_7"] = {**copy["rank_7"], "sp_cost": 99}
                return [*values, copy]
        self.assertEqual(self.check("精锐克莱门莎S3首开？", store=Conflicting()), "")


if __name__ == "__main__":
    unittest.main()
