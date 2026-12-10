import json
from pathlib import Path
import tempfile
import unittest

from stronghold.domain_priors import MAX_PRIORS, decision_priors, read_decision_skill


class DomainPriorsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private.json"

    def write_private(self, *rows):
        self.path.write_text(json.dumps({
            "schema_version": 1,
            "patch": "1.0.1",
            "sequence": "Ⅰ",
            "group_id": "owner-group",
            "priors": rows,
        }, ensure_ascii=False), encoding="utf-8")

    def select(self, question, *, group_id="owner-group", version="1.0.1", sequence="Ⅰ"):
        return decision_priors(question, version=version, sequence=sequence, group_id=group_id, path=self.path)

    def test_private_seed_is_relevance_and_group_scoped(self):
        self.write_private({
            "id": "aegir-setup",
            "evidence_kind": "experiment_default",
            "match_any": ["克莱门莎", "阿戈尔"],
            "statement": "合成测试点，等待验证。",
            "experiment": {"representative_aegir_layers": [320, 390]},
            "local_note": "must stay out of model payload",
        })
        self.assertEqual(self.select("克莱门莎先精锐吗")[0], {
            "id": "aegir-setup",
            "evidence_kind": "experiment_default",
            "statement": "合成测试点，等待验证。",
            "experiment": {"representative_aegir_layers": [320, 390]},
        })
        self.assertNotIn("aegir-setup", str(self.select("叙转谢还是转维")))
        self.assertNotIn("aegir-setup", str(self.select("克莱门莎先精锐吗", group_id="another-group")))
        self.assertNotIn("aegir-setup", str(self.select("克莱门莎先精锐吗", group_id=None)))

    def test_snapshot_mismatches_cannot_supply_defaults(self):
        for query, version, sequence in (
            ("转谢还是转维", "1.0.2", "Ⅰ"),
            ("转谢还是转维", None, "Ⅰ"),
            ("转谢还是转维", "1.0.1", "Ⅱ"),
            ("转谢还是转维，假设 1.0.2", "1.0.1", "Ⅰ"),
            ("比较序列Ⅰ和序列Ⅱ，转谢还是转维", "1.0.1", "Ⅰ"),
        ):
            with self.subTest(query=query, version=version, sequence=sequence):
                self.assertEqual(self.select(query, version=version, sequence=sequence), [])

    def test_private_bundle_is_bounded_and_separates_experience_from_experiment(self):
        self.write_private(*({
            "id": f"observation-{index}",
            "evidence_kind": "user_experience",
            "match_any": ["试验专用词"],
            "statement": "Synthetic player experience.",
            "experiment": {"primary_layers": [300]},
        } for index in range(12)))
        result = self.select("试验专用词")
        self.assertEqual(len(result), MAX_PRIORS)
        for prior in result:
            self.assertEqual(set(prior), {"id", "evidence_kind", "statement"})

    def test_skill_body_loads_without_frontmatter(self):
        body = read_decision_skill()
        self.assertTrue(body.startswith("# 卫戍协议领域决策分析"))
        self.assertIn("基线伤害权重", body)
