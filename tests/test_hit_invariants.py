"""Do not let an unrelated Python result certify a missing damage value."""
import json
import unittest

from stronghold.assistant import _computed_cases
from stronghold.static_hits import checked_cases


class HitEvidenceTest(unittest.TestCase):
    def test_missing_hit_value_cannot_borrow_same_condition(self):
        result = {"result": {"cases": [
            {"conditions": {"层数": 100}, "metric": "panel", "value": 1200, "unit": "点"},
            {"conditions": {"层数": 100}, "metric": "hit"},
        ]}}
        _, cases = _computed_cases("calculate_python", "{}", result, timeline_required=False, window_required=False)
        self.assertEqual(cases, {json.dumps({"层数": 100}, sort_keys=True, ensure_ascii=False)})
        self.assertFalse(checked_cases("hit", "calculate_python", result, cases))

    def test_valid_hit_and_panel_each_require_finite_value_and_unit(self):
        conditions = {"层数": 100}
        key = json.dumps(conditions, sort_keys=True, ensure_ascii=False)
        for metric in ("panel", "hit"):
            for value, unit in ((None, "点"), (float("nan"), "点"), (float("inf"), "点"), (-1, "点"), (1000, "")):
                result = {"result": {"cases": [
                    {"conditions": conditions, "metric": metric, "value": value, "unit": unit}]}}
                self.assertFalse(checked_cases(metric, "calculate_python", result, {key}), (metric, value, unit))
            result = {"result": {"cases": [{"conditions": conditions, "metric": metric, "value": 1000, "unit": "点"}]}}
            self.assertEqual(checked_cases(metric, "calculate_python", result, {key}), {key})


class EqualDamageEvidenceTest(unittest.TestCase):
    def test_distinct_input_conditions_with_equal_damage_count_separately(self):
        from stronghold.static_hits import calculate
        # Both attacks are reduced to the same 5% floor, although the
        # penetration conditions differ.
        result = calculate(defense=10000, cases=[
            dict(label="方案甲", kind="physical", attack=1000, ignore_pct=0),
            dict(label="方案乙", kind="physical", attack=1000, ignore_pct=10),
        ])
        self.assertEqual(result["cases"][0]["rows"], result["cases"][1]["rows"])
        self.assertEqual(len(checked_cases("hit", "calculate_hit_scan", result, set())), 2)

    def test_rename_and_explicit_defaults_do_not_add_evidence(self):
        from stronghold.static_hits import calculate
        result = calculate(defense=10000, cases=[
            dict(label="方案甲", kind="physical", attack=1000),
            dict(label="任意重命名", kind="physical", attack=1000.0, ignore_pct=0, scale=1, amp=1),
        ])
        self.assertEqual(len(checked_cases("hit", "calculate_hit_scan", result, set())), 1)

    def test_old_result_without_inputs_remains_usable(self):
        from stronghold.static_hits import calculate, evidence_count
        result = calculate(defense=10000, cases=[dict(label="旧记录", kind="physical", attack=1000)])
        new = checked_cases("hit", "calculate_hit_scan", result, set())
        result["cases"][0].pop("calculation_inputs", None)
        old = checked_cases("hit", "calculate_hit_scan", result, set())
        self.assertEqual(len(old), 1)
        self.assertEqual(evidence_count({"calculate_hit_scan": old | new}, {"calculate_hit_scan"}), 1)


class ExplicitComparisonScopeTest(unittest.TestCase):
    def test_three_skills_must_all_be_measured(self):
        from stronghold.static_hits import ComparisonScope, calculate
        scope = ComparisonScope(operators={"贝洛内"}, skills={"贝洛内": (1, 2, 3)})
        result = calculate(defense=0, cases=[
            dict(kind="physical", label="贝洛内 S1 常态", attack=1000),
            dict(kind="physical", label="贝洛内 S1 加攻", attack=1100),
        ])
        scope.observe("calculate_hit_scan", result, "hit", set())
        self.assertEqual(scope.missing(), {"贝洛内": {2, 3}})
        result = calculate(defense=0, cases=[
            dict(kind="physical", label="贝洛内 S2", attack=1200),
            dict(kind="physical", label="贝洛内 S3", attack=1300),
        ])
        scope.observe("calculate_hit_scan", result, "hit", set())
        self.assertFalse(scope.missing())

    def test_each_explicit_subject_must_be_measured(self):
        from stronghold.static_hits import ComparisonScope, calculate
        scope = ComparisonScope(operators={"贝洛内", "斥罪", "荒芜拉普兰德"})
        result = calculate(defense=0, cases=[
            dict(kind="physical", label="贝洛内 S1", attack=1000),
            dict(kind="physical", label="斥罪 S1", attack=1200),
        ])
        scope.observe("calculate_hit_scan", result, "hit", set())
        self.assertEqual(scope.missing(), {"荒芜拉普兰德": set()})

    def test_python_same_condition_invalid_row_cannot_certify_skill(self):
        from stronghold.static_hits import ComparisonScope
        scope = ComparisonScope(operators={"贝洛内"}, skills={"贝洛内": (1, 2)})
        result = {"result": {"cases": [
            {"conditions": {"干员": "贝洛内", "技能": "S1"}, "metric": "hit", "value": 5, "unit": "伤害"},
            {"conditions": {"干员": "贝洛内", "技能": "S2"}, "metric": "hit", "value": None, "unit": "伤害"},
        ]}}
        cases = {json.dumps(row["conditions"], sort_keys=True, ensure_ascii=False)
                 for row in result["result"]["cases"]}
        scope.observe("calculate_python", result, "hit", cases)
        self.assertEqual(scope.missing(), {"贝洛内": {2}})

    def test_no_scope_when_unspecified(self):
        from stronghold.static_hits import ComparisonScope
        self.assertFalse(ComparisonScope().missing())

    def test_ambiguous_skill_label_cannot_certify_two_skills(self):
        from stronghold.static_hits import ComparisonScope, calculate
        scope = ComparisonScope(operators={"贝洛内"}, skills={"贝洛内": (1, 2)})
        result = calculate(defense=0, cases=[dict(kind="physical", label="贝洛内 S1和S2", attack=1000)])
        scope.observe("calculate_hit_scan", result, "hit", set())
        self.assertEqual(scope.missing(), {"贝洛内": {1, 2}})

    def test_different_explicit_subject_cannot_be_assigned_to_sole_subject(self):
        from stronghold.static_hits import ComparisonScope
        scope = ComparisonScope(operators={"贝洛内"}, skills={"贝洛内": (1,)})
        conditions = {"干员": "斥罪", "技能": "S1"}
        key = json.dumps(conditions, sort_keys=True, ensure_ascii=False)
        result = {"result": {"cases": [{"conditions": conditions, "metric": "hit", "value": 500, "unit": "伤害"}]}}
        scope.observe("calculate_python", result, "hit", {key})
        self.assertEqual(scope.missing(), {"贝洛内": {1}})


class AssistantSkillCoverageTest(unittest.IsolatedAsyncioTestCase):
    async def test_missing_second_skill_is_recomputed_before_answer(self):
        from pathlib import Path
        from stronghold.assistant import Assistant
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.battle_engine import BattleEngine
        from stronghold.providers import ModelTurn, ToolCall
        from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
        from tests.test_assistant import SampleStore, TracingProvider

        class Router:
            async def route(self, *args, **kwargs):
                intent = AnalysisIntent(Work.HIT, "L1", False, True, False, False,
                                        False, False, False, False, None)
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.MECHANICS, intent)

        def experiment(*skills):
            return ModelTurn("", [ToolCall("calculate_hit_scan", json.dumps({
                "defense": 0, "cases": [
                    {"kind": "physical", "label": f"贝洛内 S{s}", "attack": 1000 + s * 100}
                    for s in skills
                ],
            }, ensure_ascii=False), "calc" + "".join(map(str, skills)))], [])

        provider = TracingProvider([
            experiment(1, 3),
            ModelTurn("三项都已计算。", [], []),
            experiment(2),
            ModelTurn("三项单段分别为 1100、1200、1300。", [], []),
        ])
        store = SampleStore()
        store.operator_names = lambda: ["贝洛内"]
        app = Assistant(provider, store, router=Router(),
                        battle_engine=BattleEngine(Path("."), Path("node")),
                        public_search=False, require_numeric_workflow=True, allow_python=True)
        with capture_answer_receipt() as receipt:
            answer = await app.answer("贝洛内 S1、S2、S3 各自单段伤害分别是多少？", "test", "tester")
        self.assertIn("1100、1200、1300", answer)
        self.assertEqual(len(provider.requests), 4)
        self.assertIn("S2", provider.requests[2]["instructions"])
        events = [event for event in receipt.trace if event["stage"] == "verified_answer"]
        self.assertEqual(len(events), 1)
        self.assertGreaterEqual(events[0]["round"], 4)

    async def test_three_equal_skill_values_complete_when_all_are_computed(self):
        from pathlib import Path
        from stronghold.assistant import Assistant
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.battle_engine import BattleEngine
        from stronghold.providers import ModelTurn, ToolCall
        from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
        from tests.test_assistant import SampleStore, TracingProvider

        class Router:
            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.MECHANICS,
                    AnalysisIntent(Work.HIT, "L1", False, True, False, False, False, False, False, False, None))

        cases = [{"kind": "physical", "label": f"贝洛内 S{s}", "attack": 1000} for s in (1, 2, 3)]
        turns = [
            ModelTurn("", [ToolCall("calculate_hit_scan", json.dumps({"defense": 0, "cases": cases}, ensure_ascii=False), "calc")], []),
            ModelTurn("三项均为 1000。", [], []),
        ]
        provider = TracingProvider(turns + [ModelTurn("三项均为 1000。", [], [])] * 8)
        store = SampleStore()
        store.operator_names = lambda: ["贝洛内"]
        app = Assistant(provider, store, router=Router(), battle_engine=BattleEngine(Path("."), Path("node")),
                        public_search=False, require_numeric_workflow=True, allow_python=True)
        with capture_answer_receipt() as receipt:
            answer = await app.answer("贝洛内 S1、S2、S3 各自单段伤害分别是多少？", "test", "tester")
        self.assertIn("三项均为 1000", answer)
        self.assertTrue(any(e["stage"] == "verified_answer" for e in receipt.trace))


if __name__ == "__main__":
    unittest.main()
