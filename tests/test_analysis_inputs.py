import unittest

from stronghold.analysis_inputs import collect_analysis_inputs
from stronghold.analysis_partial import partial_analysis_text


class ReferenceStore:
    def mentioned_operators(self, question):
        return {name for name in ("荒芜拉普兰德", "拉普兰德", "贝洛内") if name in question}

    def operator_profile(self, name, skill_number=None):
        return {"roster": [{"names": [name], "covenants": ["叙拉古"], "tier": 6}], "skill_number": skill_number}


class AnalysisInputsTests(unittest.TestCase):
    def test_partial_comparison_uses_fixed_input_and_covenant_sweeps(self):
        results = collect_analysis_inputs(
            ReferenceStore(), "六叙400层，荒芜拉普兰德奥术多少层能超过贝洛内？", battle=True,
        )
        covenants = [row for tool, row in results if tool == "evaluate_covenant"]
        self.assertEqual([(row["layers"], row["member_count"]) for row in covenants if row["covenant"] == "叙拉古"],
                         [(400, 6)])
        self.assertEqual({(row["layers"], row["member_count"]) for row in covenants if row["covenant"] == "奥术"},
                         {(level, count) for level in (0, 100, 300, 500) for count in (2, 3)})
        self.assertEqual({row["roster"][0]["names"][0] for tool, row in results if tool == "lookup_operator"},
                         {"荒芜拉普兰德", "贝洛内"})

        reply = partial_analysis_text("目前没有整场伤害模型。", results)
        self.assertIn("持续 192 秒", reply)
        self.assertIn("攻击力的 20%／60%／140%／220%", reply)
        self.assertIn("法术抗性最多降低 30 点／35 点／45 点／55 点", reply)
        self.assertIn("假想敌：胄", reply)

    def test_explicit_member_counts_and_layer_range_stay_within_question(self):
        results = collect_analysis_inputs(
            ReferenceStore(), "奥术两人和三人各在 50-250 层时对荒芜拉普兰德的提升", battle=False,
        )
        # Contiguous layer ranges are read directly when tied to the covenant name.
        self.assertEqual({row["member_count"] for name, row in results if name == "evaluate_covenant"}, {2, 3})
        results = collect_analysis_inputs(ReferenceStore(), "奥术 50-250 层怎么样？")
        self.assertEqual({row["layers"] for name, row in results if name == "evaluate_covenant"}, {50, 100, 250})
