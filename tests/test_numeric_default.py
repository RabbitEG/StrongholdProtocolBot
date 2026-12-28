import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stronghold.__main__ import make_assistant
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.group_memory import GroupMemory
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import AnalysisProfile, RouteResult, Topic, TopicRouter


class LocalTestStore:
    def status(self):
        return {"available": True, "patch": "1.0.1", "sequence": "Ⅰ"}

    def search(self, query, limit, *, base_game_only=False):
        return []

    def operator_profile(self, name, skill_number):
        if name != "克莱门莎":
            return {"roster": [], "skills": []}
        return {
            "roster": [{"names": [name], "covenants": ["阿戈尔"]}],
            "skills": [{
                "operator": name, "skill_number": skill_number, "title": "测试技能",
                "rank_4": None,
                "rank_7": {"initial_sp": 28, "sp_cost": 48, "description": "测试档技能数值"},
            }],
        }


class ScriptedProvider:
    supports_web_search = False
    supports_public_search = False
    requires_tool_reasoning_replay = False

    def __init__(self, *turns):
        self.turns = iter(turns)
        self.requests = []

    async def request(self, instructions, history, tools, *, compact=False):
        self.requests.append({"instructions": instructions, "history": list(history), "tools": list(tools)})
        return next(self.turns)

    def tool_result(self, call_id, output):
        return {"type": "function_call_output", "call_id": call_id, "output": output}


class LookupRouter:
    async def route(self, question, **context):
        return RouteResult(Topic.STRONGHOLD, AnalysisProfile.LOOKUP)


def tool_turn(name, /, **arguments):
    return ModelTurn("", [ToolCall(name, json.dumps(arguments, ensure_ascii=False), "local_test")], [])


class NumericDefaultTest(unittest.IsolatedAsyncioTestCase):
    async def test_vague_stronghold_question_requires_verified_work_before_answer(self):
        provider = ScriptedProvider(
            ModelTurn("光凭感觉挺合适。", [], []),
            tool_turn("evaluate_covenant", covenant="奥术", layers=100, member_count=2),
            ModelTurn("2 名奥术干员、100 层时，单次附伤是攻击力的 60%。", [], []),
        )
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            with patch("stronghold.__main__.make_provider", return_value=provider):
                assistant = make_assistant(LocalTestStore(), group_memory=memory, values={"JEV_MODE": "local"})
            with capture_answer_receipt() as receipt:
                answer = await assistant.answer("卫戍协议的奥术说说呗？", "group", "member")

        self.assertNotIn("光凭感觉", answer)
        self.assertIn("60%", answer)
        self.assertIsNone(receipt.failure)
        self.assertTrue(any(event.get("tool") == "evaluate_covenant" and event.get("success")
                            for event in receipt.trace))
        tool_output = json.loads(provider.requests[-1]["history"][-1]["output"])
        self.assertEqual(tool_output["base"]["additional_arts_damage_attack_percent"], 60)

    async def test_lookup_label_still_requires_a_real_lookup_or_calculation(self):
        provider = ScriptedProvider(
            ModelTurn("初始技力肯定是 999。", [], []),
            tool_turn("lookup_operator", name="克莱门莎", skill_number=3),
            ModelTurn("克莱门莎第 3 技能的初始技力是 28，消耗 48。", [], []),
        )
        assistant = Assistant(provider, LocalTestStore(), router=LookupRouter(), public_search=False,
                              require_numeric_workflow=True)

        with capture_answer_receipt() as receipt:
            answer = await assistant.answer("卫戍协议的克莱门莎第三技能是什么？", "group", "member")

        self.assertNotIn("999", answer)
        self.assertIn("初始技力是 28", answer)
        self.assertIsNone(receipt.failure)
        self.assertTrue(any(event.get("tool") == "lookup_operator" and event.get("success")
                            for event in receipt.trace))

    async def test_failed_local_tool_does_not_unlock_answer(self):
        provider = ScriptedProvider(
            tool_turn("evaluate_covenant", covenant="错误盟约", layers=100, member_count=2),
            ModelTurn("伤害肯定多 99999。", [], []),
            ModelTurn("部分完成。工具报错，缺少有效层数数据。", [], []),
        )
        assistant = Assistant(provider, LocalTestStore(), public_search=False, require_numeric_workflow=True)

        with capture_answer_receipt() as receipt:
            answer = await assistant.answer("卫戍协议的奥术说说呗？", "group", "member")

        self.assertEqual(len(provider.requests), 3)
        self.assertIn("自动", provider.requests[-1]["instructions"])
        self.assertNotIn("99999", answer)
        self.assertTrue(receipt.failure)
        self.assertTrue(any(event.get("tool") == "evaluate_covenant" and event.get("success") is False
                            for event in receipt.trace))

    async def test_unmodeled_battle_comparison_keeps_verified_partial_numbers(self):
        provider = ScriptedProvider(
            tool_turn("evaluate_covenant", covenant="奥术", layers=400, member_count=3),
            ModelTurn("部分完成。还缺少整场伤害。", [], []),
        )
        assistant = Assistant(provider, LocalTestStore(), public_search=False, require_numeric_workflow=True)

        answer = await assistant.answer("六叙400层，荒芜拉普兰德开三奥术有机会追上贝洛内吗？", "group", "member")

        self.assertNotIn("226", answer)
        self.assertIn("180%", answer)
        self.assertIn("整场伤害", answer)
        self.assertIn("\n\n", answer)

    async def test_out_of_scope_does_not_default_to_running_a_calculation(self):
        provider = ScriptedProvider()
        assistant = Assistant(provider, LocalTestStore(), router=TopicRouter(mode="local"), public_search=False,
                              require_numeric_workflow=True)

        answer = await assistant.answer("明天北京的天气怎么样？", "group", "member")

        self.assertIn("数值", answer)
        self.assertEqual(provider.requests, [])

    async def test_base_game_combat_math_still_uses_local_tool_without_web_access(self):
        provider = ScriptedProvider(
            ModelTurn("直接猜是 999 点。", [], []),
            tool_turn("calculate_damage_packet", attack=1000, mitigation_stat=250, damage_type="physical"),
            ModelTurn("这次命中的物理伤害是 750 点。", [], []),
        )
        assistant = Assistant(provider, LocalTestStore(), router=TopicRouter(mode="local"), public_search=False,
                              require_numeric_workflow=True)

        answer = await assistant.answer("明日方舟本体，攻击力1000打250防御，物理伤害是多少？", "group", "member")

        self.assertNotIn("999", answer)
        self.assertIn("750", answer)
        tools = {tool["name"] for request in provider.requests for tool in request["tools"]}
        self.assertIn("calculate_damage_packet", tools)
        self.assertNotIn("search_web_reference", tools)
        self.assertNotIn("search_public_reference", tools)
