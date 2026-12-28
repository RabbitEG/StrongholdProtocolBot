"""Preserve numerical evidence and isolate the changing part of each request."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from stronghold.analysis_focus import AnalysisFocus, project_battle_detail
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant, BATTLE_DETAIL
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.providers import DeepSeekProvider, ModelTurn, OpenAIProvider, ToolCall
from stronghold.routing import AnalysisProfile, RouteResult, Topic
from stronghold.store import KnowledgeStore


class DetailTests(unittest.TestCase):
    def test_dense_skill_events_are_summarized_without_changing_the_measurement(self):
        starts = [i / 20 for i in range(700)]
        unit = dict(skill_times_in_first_seed={"start": starts, "end": starts[:-1]},
                    skill_stats={"casts": 2920}, team_share=.2, seed_values=[10, 20])
        raw = dict(units={"a": unit}, battle_result_id=7, target="x", plan="plan", point_index=3,
                   warnings=["warning"], complete=False, panels_first_seed={"a": {"atk": 123}})
        old = deepcopy(raw)
        view = project_battle_detail(raw, AnalysisFocus.GENERAL)
        self.assertLess(len(json.dumps(view)), len(json.dumps(raw)) // 2)
        self.assertEqual(raw, old)
        self.assertEqual(view["read_battle_result"]["view"], "full")
        self.assertEqual(view["read_battle_result"]["point_index"], 3)
        self.assertEqual(view["units"]["a"]["skill_stats"]["casts"], 2920)
        self.assertEqual(view["panels_first_seed"], old["panels_first_seed"])
        self.assertEqual(view["warnings"], ["warning"])
        self.assertFalse(view["complete"])
        summary = view["units"]["a"]["skill_time_summary_first_seed"]
        self.assertEqual(summary["start"]["count"], 700)
        self.assertEqual(summary["end"]["count"], 699)
        self.assertEqual(summary["start"]["last_s"], starts[-3:])
        self.assertEqual(summary["start"]["min_gap_s"], .05)
        self.assertEqual(summary["start"]["max_gap_s"], .05)

    def test_large_panel_reference_requires_an_identical_panel_in_the_same_wave(self):
        seen = {}
        raw = dict(battle_result_id=1, target="x", plan="方案一", point_index=0,
                   panels_first_seed={"u": {"skill": "a"*2400, "agility_covered": True}},
                   units={}, team=500, warnings=[])
        first = project_battle_detail(raw, AnalysisFocus.GENERAL, seen)
        other = dict(raw, target="y", team=400, warnings=["条件变化"])
        second = project_battle_detail(other, AnalysisFocus.GENERAL, seen)
        self.assertEqual(first, raw)
        self.assertEqual(second["same_panels_as"]["target"], "x")
        self.assertEqual(second["team"], 400)
        self.assertEqual(second["warnings"], ["条件变化"])
        self.assertNotIn("panels_first_seed", second)
        self.assertEqual(project_battle_detail(other, AnalysisFocus.GENERAL, {}), other)
        changed = deepcopy(other)
        changed["panels_first_seed"]["u"]["agility_covered"] = False
        self.assertEqual(project_battle_detail(changed, AnalysisFocus.GENERAL, seen), changed)

    def test_short_timeline_stays_exact(self):
        raw = {"units": {"a": {"skill_times_in_first_seed": {"start": [1.5, 2.5], "end": []}}}}
        self.assertEqual(project_battle_detail(raw, AnalysisFocus.GENERAL), raw)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class RoundTests(unittest.IsolatedAsyncioTestCase):
    async def test_changing_budget_does_not_rewrite_the_initial_instructions(self):
        await self._rounds(OpenAIProvider(None, "gpt-6.2-sol", "default", "high"), "developer")

    async def test_chat_updates_expire_without_disturbing_the_tool_replay(self):
        await self._rounds(DeepSeekProvider(None, "deepseek-flash"), "system")

    async def _rounds(self, provider, update_role):
        class Router:
            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)

        experiment = dict(time_s=60, trials=1, target=dict(kind="fixed", row=10, col=7),
                          plans=[dict(label=str(n), units=[dict(name="蕾缪安", row=10, col=3,
                                  skill=3, items=["精准狙击镜"]*n)]) for n in (0, 1)])
        calls = []
        def tools_turn(*requested):
            replay = []
            if update_role == "system":
                replay.append(dict(role="assistant", content=None, reasoning_content="test-only",
                                   tool_calls=[dict(type="function", id=t.call_id,
                                               function=dict(name=t.name, arguments=t.arguments)) for t in requested]))
            return ModelTurn("", list(requested), replay)

        async def request(provider, instructions, history, tools, **kwargs):
            calls.append((instructions, list(history)))
            if len(calls) == 1:
                return tools_turn(ToolCall(BATTLE_NAME, json.dumps(experiment), "battle"))
            if len(calls) == 2:
                scene = dict(battle_result_id=1, target="fixed", plan_label="1")
                return tools_turn(
                    ToolCall(BATTLE_DETAIL["name"], json.dumps(scene), "a"),
                    ToolCall(BATTLE_DETAIL["name"], json.dumps(dict(scene, point_index=0)), "b"),
                    ToolCall(BATTLE_DETAIL["name"], json.dumps(dict(scene, view="full")), "c"),
                )
            return ModelTurn("靶场实测完成。", [], [])

        assistant = Assistant(provider, KnowledgeStore(), router=Router(), battle_engine=BattleEngine.configured(),
                              require_numeric_workflow=True)
        with patch.object(type(provider), "request", request), capture_answer_receipt() as receipt:
            answer = await assistant.answer("蕾缪安带精准狙击镜还是空装备，打固定靶哪个60秒累计伤害高？只看理想输出。", "g", "u")
        self.assertIn("实测完成", answer)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len({s for s, _ in calls}), 1)
        for _, history in calls:
            updates = [row for row in history if row.get("role") in {"system", "developer"}]
            self.assertEqual(updates, history[-1:])
            self.assertEqual(updates[0]["role"], update_role)
            self.assertIn("剩余计算调用", updates[0]["content"])
        self.assertNotEqual(calls[0][1][-1], calls[1][1][-1])
        outputs = {m["call_id"]: json.loads(m["output"]) for m in calls[-1][1] if "output" in m}
        if update_role == "system":
            messages = calls[-1][1]
            outputs = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m.get("role") == "tool"}
            self.assertEqual(list(outputs), ["battle", "a", "b", "c"])
            for i, m in enumerate(messages):
                if "tool_calls" in m:
                    self.assertEqual(m["reasoning_content"], "test-only")
                    for offset, call in enumerate(m["tool_calls"], 1):
                        self.assertEqual(messages[i+offset]["tool_call_id"], call["id"])
        self.assertIn("panels_first_seed", outputs["a"])
        self.assertEqual(outputs["b"]["already_returned"], "a")
        self.assertIn("panels_first_seed", outputs["c"])
        rounds = [e for e in receipt.trace if e["stage"] == "model_round"]
        self.assertGreater(rounds[-1]["shared_history_chars"], 0)
        self.assertGreater(rounds[-1]["tool_output_chars"], 0)
        self.assertEqual(rounds[-1]["update_chars"], len(calls[-1][1][-1]["content"]))
        self.assertNotIn("test-only", json.dumps(rounds))
        self.assertNotIn("蕾缪安", json.dumps(rounds, ensure_ascii=False))


class HistoryTests(unittest.TestCase):
    def test_keep_early_reads_stable_but_compact_under_pressure(self):
        self._fold(OpenAIProvider(None, "gpt-6.2-sol", "default", "high"))

    def test_chat_messages_count_toward_the_same_limit(self):
        self._fold(DeepSeekProvider(None, "deepseek-flash"))

    def _fold(self, provider):
        from stronghold.lookup_history import CatalogHistory
        reads, history = CatalogHistory(), []
        for i in range(3):
            view = {"operators": [{"catalog_row_id": f"C{i}", "name": "干员", "skills": "a"*11000}]}
            raw = json.dumps(view, ensure_ascii=False, separators=(",", ":"))
            reads.track(1, i, str(i), view, raw)
            history.append(provider.tool_result(str(i), raw))
        self.assertEqual(reads.fold(4, history, provider, stable_prefix=True), 0)
        history.append(provider.tool_result("big", "x"*130000))
        self.assertGreater(reads.fold(5, history, provider, stable_prefix=True), 10000)
        self.assertEqual(history[-1], provider.tool_result("big", "x"*130000))
        restored = reads.recall("0", 6, len(history), "again")
        self.assertEqual(json.loads(restored)["operators"][0]["skills"], "a"*11000)

    def test_history_metrics_detect_replaced_messages_without_exposing_their_values(self):
        from stronghold.lookup_history import RoundHistory
        metrics = RoundHistory()
        base = {"role": "user", "content": "sensitive text"}
        history = [base, {"role": "developer", "content": "progress"}]
        metrics.measure("prompt", history, [{"name": "tool"}])
        history[1] = {"role": "tool", "content": "new data"}
        stats = metrics.measure("prompt", history, [{"name": "tool"}])
        self.assertFalse(stats["tools_changed"])
        self.assertFalse(stats["instructions_changed"])
        self.assertEqual(stats["shared_history_chars"], len(json.dumps(base, separators=(",", ":"))))
        self.assertNotIn("sensitive", json.dumps(stats))
        changed = metrics.measure("updated", history, [])
        self.assertTrue(changed["tools_changed"])
        self.assertTrue(changed["instructions_changed"])
