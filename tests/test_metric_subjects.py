"""Evidence belongs to the requested subjects, sources and skill slots."""
import unittest

from stronghold.metric_evidence import Measurements, PYTHON


def tool(conditions, metric="skill_time", sources=()):
    return {"result":{"cases":[dict(conditions=conditions, metric=metric, value=5, unit="秒",
                                    active_s=10, sources=list(sources))]}}


class MetricSubjects(unittest.TestCase):
    def test_explicit_skill_mismatch_is_rejected(self):
        for conditions in (
            {"干员": "克莱门莎", "技能": "S1"},
            {"克莱门莎技能": "S1"},
            {"克莱门莎": "一技能"},
            {"情况": "克莱门莎 S1"},
        ):
            with self.subTest(conditions=conditions):
                m = Measurements({"skill_time"}, "克莱门莎S3首开", {"克莱门莎"}, skills={"克莱门莎": (3,)})
                m.observe(PYTHON, tool(conditions), set())
                self.assertTrue(m.pending(1))
                self.assertIn("技能", m.reminder(1))

    def test_expected_skill_or_unspecified_slot_is_accepted(self):
        for conditions in ({"干员":"克莱门莎", "技能":"S3"}, {"克莱门莎":"三技能"},
                           {"克莱门莎": "专精"}, {"克莱门莎":"S2"}):
            with self.subTest(conditions=conditions):
                m = Measurements({"skill_time"}, "克莱门莎S2或S3首开", {"克莱门莎"}, skills={"克莱门莎": (2,3)})
                m.observe(PYTHON, tool(conditions), set())
                self.assertFalse(m.pending(1))

    def test_mixed_separate_operators_do_not_cross_assign_skills(self):
        m = Measurements({"skill_time"}, "克莱门莎S3和魔王S1", {"克莱门莎","魔王"},
                         skills={"克莱门莎": (3,), "魔王": (1,)})
        m.observe(PYTHON, tool({"克莱门莎":"S3","魔王":"S1"}), set())
        self.assertFalse(m.pending(1))

    def test_three_named_supports_and_carry_must_not_be_counted_as_support(self):
        q = "克莱门莎的技能被魔王、浊心斯卡蒂、归溟幽灵鲨三位辅助覆盖多久"
        names = {"克莱门莎", "魔王", "浊心斯卡蒂", "归溟幽灵鲨"}
        def check(sources):
            m = Measurements({"union"}, q, names)
            m.observe(PYTHON, tool({"主力":"克莱门莎"}, "union", sources), set())
            return m.pending(1)
        self.assertTrue(check(["魔王","浊心斯卡蒂"]))
        self.assertTrue(check(["克莱门莎","魔王","浊心斯卡蒂"]))
        self.assertTrue(check(["魔王S1","魔王S2","浊心斯卡蒂"]))
        self.assertFalse(check(["魔王","浊心斯卡蒂","归溟幽灵鲨"]))
        # Arbitrary identifiers are allowed when their mapping is not stated.
        self.assertFalse(check(["辅助A","辅助B","辅助C"]))

    def test_count_is_checked_even_without_parsed_operator_names(self):
        m = Measurements({"union"}, "三位辅助联合覆盖", ())
        m.observe(PYTHON, tool({"start":0}, "union", ["甲", "乙"]), set())
        self.assertTrue(m.pending(1))


if __name__ == "__main__":
    unittest.main()
