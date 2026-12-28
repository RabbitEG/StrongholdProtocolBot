"""Explicit edits preserve the user's own question ancestry in model routing."""

import json
from pathlib import Path
import tempfile
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.group_memory import GroupMemory
from stronghold.providers import ModelTurn
from stronghold.routing import Topic, TopicRouter, is_condition_followup
from tests.test_assistant import SampleStore, TracingProvider


ROOT_QUESTION = "塔露拉S3三奥术200层，固定靶防御1200法抗35，打90战斗秒，种子51和52，算累计伤害"


def choice(*, followup=False, topic=Topic.STRONGHOLD):
    return ModelTurn(
        json.dumps(
            {
                "topic": topic.value,
                "profile": "mechanics" if topic is Topic.STRONGHOLD else None,
                "work": "battle",
                "objectives": ["battle_damage"],
                "followup": followup,
                "reference_id": None,
                "damage_model": "L1",
                "compare": False,
                "compare_targets": False,
                "sweep": False,
                "equal_damage": False,
                "all_leaders": False,
                "aggregate_leaders": False,
                "review_conditions": False,
            }
        ),
        [],
        [],
    )


class ExplicitConditionEdits(unittest.IsolatedAsyncioTestCase):
    def test_explicit_edits_and_independent_questions(self):
        for text in (
            "法抗改成65",
            "那换成防御1500呢？",
            "其他不变，法抗改成65",
            "那换成500呢？",
            "种子改成67和68",
            "奥术改成300层",
            "时长改成120战斗秒",
            "按刚才的条件重新算",
            "换成S2呢？",
            "技能改成三技能",
            "那改带Δ模组",
            "模组改成Y",
            "取消模组",
            "换成实际领袖",
        ):
            self.assertTrue(is_condition_followup(text), text)
        for text in (
            "那今天吃什么",
            "那塔露拉和克莱门莎哪个好",
            "克莱门莎防御改成65后伤害多少",
            "另开一题，防御改成1200，其余不变",
            "其余不变，换成明日方舟本体",
        ):
            self.assertFalse(is_condition_followup(text), text)

    async def test_router_only_repairs_an_anchored_edit_in_the_same_topic(self):
        provider = TracingProvider(
            [
                choice(),
                choice(),
                choice(),
                choice(followup=True),
                choice(),
                choice(followup=True),
            ]
        )
        router = TopicRouter(mode="model", model_primary=provider)
        self.addAsyncCleanup(router.aclose)
        cases = [
            ("法抗改成65", ROOT_QUESTION, Topic.STRONGHOLD, True),
            ("法抗改成65", None, Topic.STRONGHOLD, False),
            ("法抗改成65", ROOT_QUESTION, Topic.ARKNIGHTS_NUMERIC, False),
            ("另开一题，防御改成1500，其余不变", ROOT_QUESTION, Topic.STRONGHOLD, False),
            ("那塔露拉和克莱门莎哪个好", ROOT_QUESTION, Topic.STRONGHOLD, False),
            ("为啥这么低呢？", ROOT_QUESTION, Topic.STRONGHOLD, True),
        ]
        for question, old, topic, expected in cases:
            with self.subTest(question=question, previous=old, topic=topic):
                result = await router.route(question, previous_question=old, previous_topic=topic)
                self.assertEqual(result.intent.followup, expected)

    async def test_live_model_route_builds_latest_conditions_and_persists_parent(self):
        store = SampleStore()
        store.operator_names = lambda: ["塔露拉"]
        cases = [
            ("法抗改成65", "防御1200，法抗65"),
            ("那换成防御1500呢？", "防御1500，法抗35"),
            ("换成S2呢？", "防御1200，法抗35"),
            ("那改带Δ模组", "防御1200，法抗35"),
        ]
        for question, target in cases:
            with self.subTest(question=question), tempfile.TemporaryDirectory() as directory:
                memory = GroupMemory(Path(directory) / "memory.sqlite3")
                parent = memory.add_exchange("g", 1, "asker", "stronghold", ROOT_QUESTION, "原问答复。")
                memory.add_exchange("g", 1, "other", "stronghold", "克莱门莎技能", "与本题无关。")
                small = TracingProvider([choice()])
                main = TracingProvider([ModelTurn("尚未实测。", [], []) for _ in range(8)])
                router = TopicRouter(mode="model", model_primary=small)
                assistant = Assistant(
                    main,
                    store,
                    group_memory=memory,
                    public_search=False,
                    router=router,
                    battle_engine=object(),
                    require_numeric_workflow=True,
                )
                try:
                    with capture_answer_receipt() as receipt:
                        await assistant.answer(question, "g", "asker")
                finally:
                    await router.aclose()
                payload = json.loads(main.requests[0]["history"][-1]["content"].split("\n")[1])
                conditions = payload["主实验需满足的题设"]
                for requirement in ("固定靶", "90战斗秒", target, "奥术200层", "种子51、52"):
                    self.assertIn(requirement, conditions)
                if question == "换成S2呢？":
                    self.assertEqual(payload["玩家明确指定的技能"]["塔露拉"], [2])
                if question == "那改带Δ模组":
                    self.assertIn("Δ模组", payload["干员条件"])
                self.assertIn("本轮承接的问答", payload)
                self.assertTrue(next(row for row in receipt.trace if row["stage"] == "route")["followup"])
                self.assertEqual(memory.direct_parent("g", 1, receipt.exchange_id).id, parent)


if __name__ == "__main__":
    unittest.main()
