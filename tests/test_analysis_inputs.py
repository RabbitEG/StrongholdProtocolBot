import unittest

from stronghold.analysis_inputs import collect_analysis_inputs
from stronghold.analysis_partial import partial_analysis_text, recover_partial_answer
from stronghold.answer_receipt import capture_answer_receipt, record_answer_failure, record_recovered_answer


class ReferenceStore:
    def mentioned_operators(self, question):
        return {name for name in ("荒芜拉普兰德", "拉普兰德", "贝洛内") if name in question}

    def operator_profile(self, name, skill_number=None):
        return {"roster": [{"names": [name], "covenants": ["叙拉古"], "tier": 6}], "skill_number": skill_number}


class AnalysisInputsTests(unittest.TestCase):
    def test_rejected_battle_numbers_cannot_reenter_partial_answer_through_python(self):
        formula = ("calculate_python", {"result": {"cases": [{"metric": "总伤", "value": 71480.43, "unit": "点"}]}})
        self.assertIn("71480", partial_analysis_text("未完成", [formula]))
        rejected = ("run_battle_experiment", {"complete": True, "_partial_verified": False})
        self.assertNotIn("71480", partial_analysis_text("未完成", [formula, rejected]))

    def test_partial_fixed_target_reports_the_metric_and_can_omit_damage_rows(self):
        results = [("run_battle_experiment", {
            "complete": True, "_partial_verified": True,
            "target_kind": "round15_profile", "metric": "leader_damage", "window_s": 90, "simulations": 1,
            "sweep": None, "targets": {"one": {"label": "假想敌：胄"}}, "warnings": [],
            "plans": [{"label": "算例", "points": [{"x": None, "target_values": {"one": {"value": 123_000}}}]}],
        })]
        reply = partial_analysis_text("仍缺曲线。", results)
        self.assertIn("累计施加伤害", reply)
        self.assertIn("12.30 万", reply)
        self.assertEqual(partial_analysis_text("仍缺曲线。", results, include_damage_values=False), "仍缺曲线。")

    def test_unverified_or_incomplete_battle_cannot_be_presented_as_completed(self):
        base = {"target_kind": "round15_profile", "metric": "leader_damage", "window_s": 90, "simulations": 1,
                "sweep": None, "targets": {"one": {"label": "胄"}}, "warnings": [],
                "plans": [{"label": "算例", "points": [{"x": None, "target_values": {"one": {"value": 123000}}}]}]}
        for extra in ({"complete": False, "_partial_verified": True}, {"complete": True},
                      {"complete": True, "_partial_verified": False}):
            results = [("run_battle_experiment", dict(base, **extra))]
            answer = partial_analysis_text("仍缺结果。", results)
            self.assertNotIn("12.30 万", answer)
            self.assertIn("未计入已完成结果", answer)
            self.assertIn("未通过", recover_partial_answer("失败。", results))

    def test_finished_two_plan_result_can_be_recovered_without_another_model_call(self):
        result = {"complete": True, "_partial_verified": True, "target_kind": "round15_profile",
                  "metric": "leader_damage", "window_s": 90, "simulations": 2, "sweep": None,
                  "seeds": [42], "targets": {"one": {"label": "胄"}}, "warnings": [], "plans": [
                      {"label": "A", "roster": [{"name": "甲", "skillIndex": 0}], "focus": ["甲"],
                       "points": [{"x": None, "target_values": {"one": {"value": 123000}}}]},
                      {"label": "B", "roster": [{"name": "乙", "skillIndex": 1}], "focus": ["乙"],
                       "points": [{"x": None, "target_values": {"one": {"value": 234000}}}]},
                  ]}
        answer = recover_partial_answer("模型整理失败。", [("run_battle_experiment", result)], complete=True)
        self.assertIn("12.30／23.40 万", answer)
        with capture_answer_receipt() as receipt:
            record_answer_failure("模型整理失败。")
            record_recovered_answer(answer)
            self.assertIsNone(receipt.failure)
        self.assertIsNone(recover_partial_answer("失败。", [("run_battle_experiment", dict(result, sweep={"id": "x"}))],
                                                 complete=True))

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
