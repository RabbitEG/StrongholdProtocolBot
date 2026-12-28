"""Assistant integration: a skill's damage ratio is not an ATK-panel bonus."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore, SCHEMA
from tests.test_assistant import TracingProvider
from tests.test_damage_goal import route


WRONG = "克莱门莎三技能攻击力增加200%。"
CORRECT = "三技能本身不增加攻击力。普通攻击造成攻击力180%或精锐时200%的物理伤害。"


def _make_store(path):
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO metadata VALUES (?,?)", ("patch", json.dumps("1.0.1")))
        db.execute(
            "INSERT INTO sources VALUES(1,?,?,?,?)",
            ("克莱门莎", "operator", "https://example.test/clementia", 1),
        )
        db.execute(
            "INSERT INTO sources VALUES(2,?,?,?,?)", ("逻各斯", "operator", "https://example.test/logos", 1)
        )
        records = [
            (
                1,
                1,
                "技能3 / S3 / 与海为敌",
                "自动回复 手动触发\n4 │ 每次攻击对目标造成相当于攻击力180%的物理伤害；轰炸造成相当于攻击力250%的物理伤害与相当于攻击力180%的元素伤害 │ 27 │ 58\n7 │ 每次攻击对目标造成相当于攻击力200%的物理伤害；轰炸造成相当于攻击力270%的物理伤害与相当于攻击力200%的元素伤害 │ 28 │ 45",
            ),
            (
                2,
                2,
                "技能3 / S3 / 延异视阈",
                "自动回复 手动触发\n4 │ 攻击范围扩大，攻击力+200% │ 20 │ 50\n7 │ 攻击范围扩大，攻击力+220% │ 20 │ 50",
            ),
        ]
        for row_id, source, section, text in records:
            db.execute(
                "INSERT INTO passages VALUES (?,?,?,?,?,?)", (row_id, source, section, "技能", "技能", text)
            )
    return KnowledgeStore(path)


class FakeModel(TracingProvider):
    def __init__(self, *, wrong_forever=False, panel_tool=False, good=CORRECT):
        super().__init__([])
        self.wrong_forever = wrong_forever
        self.panel_tool = panel_tool
        self.good = good
        self.answers = 0
        self.tool_used = False

    async def request(self, instructions, history, tools, *, compact=False):
        self.requests.append(
            {"instructions": instructions, "history": list(history), "tools": tools, "compact": compact}
        )
        if self.panel_tool and not self.tool_used and any(t["name"] == "calculate_hit_scan" for t in tools):
            self.tool_used = True
            args = {"cases": [{"label": "克莱门莎S3", "kind": "panel", "attack": 1000, "scale": 2}]}
            return ModelTurn("", [ToolCall("calculate_hit_scan", json.dumps(args), "scan")], [])
        self.answers += 1
        return ModelTurn(WRONG if self.wrong_forever or self.answers == 1 else self.good, [], [])


class SkillFactGuardIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = _make_store(Path(self.tmp.name) / "knowledge.sqlite3")

    async def ask(self, intent, fake, question="克莱门莎三技能加多少攻击力"):
        router = TopicRouter(mode="model", model_primary=TracingProvider([route(intent)]))
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(
            fake,
            self.store,
            router=router,
            public_search=False,
            require_numeric_workflow=True,
            allow_python=False,
        )
        with capture_answer_receipt() as receipt:
            answer = await assistant.answer(question, "g", "u")
        return answer, receipt.trace

    async def test_lookup_wrong_claim_is_corrected_before_verified_answer(self):
        model = FakeModel()
        answer, trace = await self.ask("lookup", model)
        self.assertGreaterEqual(model.answers, 2)
        self.assertEqual(answer, CORRECT)
        self.assertIn("verified_answer", [event["stage"] for event in trace])
        self.assertNotIn(WRONG, answer)

    async def test_panel_routing_also_checks_the_skill_not_just_formula(self):
        model = FakeModel(panel_tool=True)
        answer, trace = await self.ask("panel", model)
        self.assertGreaterEqual(model.answers, 2)
        self.assertEqual(answer, CORRECT)
        self.assertIn("verified_answer", [event["stage"] for event in trace])
        self.assertNotIn(WRONG, answer)

    async def test_repeated_incorrect_claim_is_never_verified(self):
        model = FakeModel(wrong_forever=True)
        answer, trace = await self.ask("lookup", model)
        self.assertNotIn("verified_answer", [event["stage"] for event in trace])
        self.assertNotEqual(answer, WRONG)

    async def test_other_skill_really_adds_attack(self):
        class GoodModel(TracingProvider):
            def __init__(self):
                super().__init__([ModelTurn("逻各斯S3精锐攻击力增加220%。", [], [])])

        model = GoodModel()
        answer, trace = await self.ask("lookup", model, "逻各斯S3攻击力加多少")
        self.assertIn("220%", answer)
        self.assertIn("verified_answer", [event["stage"] for event in trace])
        self.assertEqual(len(model.requests), 1)


if __name__ == "__main__":
    unittest.main()
