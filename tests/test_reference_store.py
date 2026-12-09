import unittest

from stronghold.equipment_rules import evaluate_equipment
from stronghold.store import KnowledgeStore


class ReferenceStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = KnowledgeStore()
        if not self.store.path.is_file():
            self.skipTest("Run python -m stronghold.ingest to build the PRTS snapshot")

    def test_chinese_skill_aliases_rank_matching_skill_first(self):
        cases = [
            ("异拉 S2", "荒芜拉普兰德", "S2"),
            ("克莱门莎三技能", "克莱门莎", "S3"),
            ("红蒂2技能", "浊心斯卡蒂", "S2"),
            ("红蒂技能2", "浊心斯卡蒂", "S2"),
        ]
        for query, title, skill in cases:
            with self.subTest(query=query):
                first = self.store.search(query, limit=1)[0]
                self.assertEqual(first["title"], title)
                self.assertIn(f"/ {skill} /", first["section"])

    def test_comparison_keeps_skills_with_their_operators(self):
        hits = self.store.search("红蒂S3对比斯卡蒂S2", limit=2)
        self.assertEqual({(item["title"], item["section"].split(" / ")[1]) for item in hits},
                         {("浊心斯卡蒂", "S3"), ("斯卡蒂", "S2")})

    def test_glossary_retains_both_erosion_forms_and_current_revision(self):
        hits = self.store.search("侵蚀损伤", limit=6)
        glossary = {item["subject"]: item for item in hits if item["kind"] == "glossary"}
        self.assertIn("侵蚀损伤", glossary)
        self.assertIn("侵蚀损伤·我方", glossary)
        self.assertIn("2000", glossary["侵蚀损伤·我方"]["text"])
        self.assertGreater(glossary["侵蚀损伤·我方"]["revision"], 0)

    def test_enemy_health_preserves_mode_and_hidden_round(self):
        result = self.store.search("终极模拟 隐秘核心 假想敌：胄", limit=1)[0]
        self.assertIn("终极模拟", result["section"])
        self.assertIn("隐秘核心第15回合", result["text"])
        if self.store.status()["patch"] == "1.0.1":
            self.assertIn("10,773,000", result["text"])
            self.assertNotIn("6,840,000", result["text"])

    def test_operator_profile_returns_mode_trait_and_base_skill_ranks(self):
        result = self.store.operator_profile("红蒂", 3)
        trait = result["roster"][0]
        self.assertEqual(trait["names"][0], "浊心斯卡蒂")
        self.assertIn("阿戈尔", trait["covenants"])
        self.assertTrue(trait["initial_trait"] and trait["elite_trait"])
        skill = result["skills"][0]
        self.assertEqual(skill["trigger"], {"sp_recovery": "自动回复", "activation": "手动触发"})
        self.assertEqual(skill["rank_4"]["sp_cost"], 39)
        self.assertEqual(skill["rank_7"]["sp_cost"], 38)
        self.assertEqual(skill["rank_7"]["listed_duration_s"], 20)

    def test_roster_data_preserves_multiline_and_unlisted_elite_traits(self):
        split = self.store.roster("海沫")[0]
        unlisted = self.store.roster("角峰")[0]
        self.assertIn("至多为4", split["initial_trait"])
        self.assertIn("继承初始状态海沫的特质叠加次数", split["elite_trait"])
        self.assertEqual(unlisted["trait_status"], "unsplit")
        self.assertIn("每次触发后升级", unlisted["initial_trait"])
        self.assertIsNone(unlisted["elite_trait"])

    def test_equipment_conversion_links_to_the_cached_advanced_bonus(self):
        result = evaluate_equipment(equipped=[
            {"name": "转职球"},
            {"name": "阿戈尔重刃", "quality": "进阶"},
        ])
        self.assertIn("攻击力+60%", result["equipment_references"]["阿戈尔重刃"]["text"])


if __name__ == "__main__":
    unittest.main()
