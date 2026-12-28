"""Exercise the same structured router, planner and verifier as the group bot."""
import json
from pathlib import Path
import unittest

from stronghold import static_hits as hits
from stronghold.analysis_partial import partial_analysis_text
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import TopicRouter
from tests.test_assistant import SampleStore, TracingProvider


def route(work, **flags):
    fields = dict(topic="stronghold", profile="mechanics", work=work, followup=False,
                  reference_id=None, damage_model="L1", compare=False, compare_targets=False,
                  sweep=False, equal_damage=False, all_leaders=work == "battle",
                  aggregate_leaders=False, review_conditions=False)
    return ModelTurn(json.dumps({**fields, **flags}), [], [])


def scan(**args):
    return ModelTurn("", [ToolCall(hits.NAME, json.dumps(args), "calc")], [])


class DamageGoalTest(unittest.IsolatedAsyncioTestCase):
    async def run_question(self, question, decision, *answers):
        self.classifier = TracingProvider([decision, decision])
        self.provider = TracingProvider([*answers] + [ModelTurn("无法补充", [], [])] * 4)
        router = TopicRouter(mode="model", model_primary=self.classifier)
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(self.provider, SampleStore(), router=router, public_search=False,
                              require_numeric_workflow=True, battle_engine=BattleEngine(Path("."), Path("node")))
        with capture_answer_receipt() as receipt:
            self.result = await assistant.answer(question, "g", "u")
        self.trace = receipt.trace
        self.plan = next(e for e in self.trace if e["stage"] == "plan")
        self.tools = {t["name"] for t in self.provider.requests[0]["tools"]}

    async def test_known_boundary_cannot_replace_requested_output(self):
        await self.run_question("我已知临界层数，保持这个值不动。比较两种装备在限伤下打领袖的伤害。",
                                route("battle", compare=True))
        self.assertIn(BATTLE_NAME, self.tools)
        self.assertNotIn(hits.NAME, self.plan["required_calculators"])
        self.assertFalse(self.plan["require_sweep"])
        self.assertTrue(self.plan["all_leaders"])

    async def test_rule_question_stays_lookup(self):
        await self.run_question("单段限伤阈值适用于所有攻击力来源吗？", route("lookup"))
        self.assertNotIn(hits.NAME, self.plan["required_calculators"])

    def test_partial_keeps_verified_packets_distinct_from_whole_output(self):
        result = hits.calculate(cases=[dict(label="普通段", kind="true", attack=210000),
                                       dict(label="强化段", kind="true", attack=310000)], defense=0)
        partial = partial_analysis_text("缺少另一套配装。", [(hits.NAME, result)])
        self.assertIn("普通段", partial)
        self.assertIn("强化段", partial)
        self.assertIn("210000", partial.replace(",", ""))
        self.assertIn("取消", partial)
        self.assertNotIn("普通段", partial_analysis_text("未完成", [(hits.NAME, result)], include_damage_values=False))

    async def test_same_words_different_context_follows_model(self):
        from unittest.mock import patch
        question = "沿用刚才那几档，算一下限伤的影响"
        case = dict(kind="true", label="测试段", attack=200000)
        with patch.object(hits, "metric", side_effect=AssertionError("must not reclassify")):
            for work, args in (
                ("panel", dict(cases=[dict(case, kind="panel")])),
                ("hit", dict(cases=[case])),
                ("hit_threshold", dict(cases=[dict(case, attack_step=1000)], max_x=150)),
            ):
                with self.subTest(work=work):
                    await self.run_question(question, route(work), scan(**args), ModelTurn("完成", [], []))
                    self.assertEqual(self.plan["goal"], work)
                    self.assertIn(hits.NAME, self.tools)
                    self.assertNotIn(BATTLE_NAME, self.tools)
                    self.assertIn("verified_answer", {e["stage"] for e in self.trace})
            for sweep in (False, True):
                await self.run_question(question, route("battle", sweep=sweep))
                self.assertEqual(self.plan["require_sweep"], sweep)
                self.assertIn(BATTLE_NAME, self.tools)

    async def test_fixed_inputs_cannot_prove_threshold_and_can_be_repaired(self):
        case = dict(kind="true", label="独立段", attack=250000)
        await self.run_question("反推首次取消的条件", route("hit_threshold"),
                                scan(cases=[case], max_x=999), ModelTurn("未达到", [], []),
                                scan(cases=[dict(case, attack_step=500)], max_x=999),
                                ModelTurn("第100档首次取消", [], []))
        self.assertEqual(len(self.provider.requests), 4)
        self.assertIn("0/1", self.provider.requests[2]["instructions"])
        self.assertIn("第100档", self.result)
        self.assertIn("verified_answer", {e["stage"] for e in self.trace})

    async def test_incomplete_comparison_retains_only_observed_values(self):
        case = dict(kind="true", label="方案一", attack=250000)
        await self.run_question("这两套分别怎样？", route("hit", compare=True),
                                scan(cases=[case, dict(case, label="重命名")], defense=0))
        self.assertNotIn("verified_answer", {e["stage"] for e in self.trace})
        self.assertIn("1/2", self.result)
        self.assertIn("方案一", self.result)

    def test_proof_must_match_metric(self):
        case = dict(kind="true", label="物理以外", attack=200000)
        for step in ({}, {"attack_step": 0}, {"attack_step": 1000, "amp": 0}):
            result = hits.calculate(cases=[dict(case, **step)], max_x=300)
            self.assertFalse(hits.checked_cases("cap", hits.NAME, result, set()))
        sweep = hits.calculate(cases=[dict(case, attack_step=1000)], max_x=300)
        self.assertTrue(hits.checked_cases("cap", hits.NAME, sweep, set()))
        self.assertFalse(hits.checked_cases("hit", hits.NAME, sweep, set()))
        row = dict(conditions={"x": 1}, metric="panel", value=5, unit="点")
        result = {"result": {"cases": [row]}}
        self.assertFalse(hits.checked_cases("hit", "calculate_python", result, {'{"x": 1}'}))
        self.assertTrue(hits.checked_cases("panel", "calculate_python", result, {'{"x": 1}'}))

    def test_first_cancelled_zero_and_miss_are_not_swapped(self):
        result = hits.calculate(cases=[dict(kind="true", label="起点", attack=300000, attack_step=1),
                                       dict(kind="true", label="终点", attack=100, attack_step=10)],
                                max_x=5, defense=0)
        partial = partial_analysis_text("缺另一组", [(hits.NAME, result)])
        self.assertIn("x=0 首次取消", partial)
        self.assertIn("至 x=5 未取消，末档 150", partial)

    async def test_model_partial_preserves_the_option_to_resume(self):
        case = dict(kind="true", label="甲", attack=180000)
        await self.run_question("两种取值各打多少？", route("hit", compare=True),
                                scan(cases=[case]), ModelTurn("部分完成。", [], []),
                                scan(cases=[dict(case, label="乙", attack=190000)]), ModelTurn("两组已算完", [], []))
        self.assertIn("partial_answer", {e["stage"] for e in self.trace})
        self.assertEqual(len(self.provider.requests), 2)
        self.assertNotIn("两组已算完", self.result)

    def test_battle_observations_must_match_objective(self):
        from stronghold.battle_engine import battle_evidence_gap
        measured = dict(complete=True, engine_commit="fixture", times=[0, 1], model="L1",
                        plans=[dict(label="单方案", points=[dict(value=12000)])], comparisons=[],
                        targets={"a": {"boss_id": "a"}})
        self.assertFalse(battle_evidence_gap(measured, compare=False, require_six=False, sweep=False))
        self.assertIn("六种领袖", battle_evidence_gap(measured, compare=False, require_six=True, sweep=False))
        self.assertIn("不同方案", battle_evidence_gap(measured, compare=True, require_six=False, sweep=False))
        measured["sweep"] = {"points": [300, 300]}
        self.assertIn("扫描点", battle_evidence_gap(measured, compare=False, require_six=False, sweep=True))
