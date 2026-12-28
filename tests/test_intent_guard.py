import unittest
from stronghold.routing import AnalysisIntent, Work, checked_intent


class IntentGuardTests(unittest.TestCase):
    def battle(self, question):
        claimed = AnalysisIntent(Work.BATTLE, "L1", False, True, True, False, False, True, False, False, None)
        return checked_intent(question, claimed)

    def test_one_unchanged_enemy_with_multiple_loadouts(self):
        intent = self.battle("只测理想固定靶，零防零法抗、无限血。对比带和不带装备，5个种子。")
        self.assertFalse(intent.compare_targets)
        self.assertFalse(intent.all_leaders)
        self.assertTrue(intent.compare)
        self.assertIs(intent.work, Work.BATTLE)
        for q in ("固定靶打0防和800防各测一次", "固定靶对比不同体型能差多少", "对比两种固定靶的输出",
                  "对比固定靶和领袖伤害", "固定靶上分别测有盾和无盾"):
            self.assertTrue(self.battle(q).compare_targets, q)

    def test_resource_readiness_only(self):
        for q in ("只算两种状态的首轮技力，几秒能开？", "初始技力从20变30，多久可以开启技能？"):
            self.assertIs(self.battle(q).work, Work.CALCULATION)
        for q in ("多久可以开启技能，累计伤害呢？", "首轮技力和全场伤害", "攻击回复技力，多少秒能开？",
                  "只算首轮技力，受击回技时能快多少？"):
            self.assertIs(self.battle(q).work, Work.BATTLE)

    def test_no_silent_replacement_with_leaders(self):
        from stronghold.decision_flow import fixed_training_only
        from stronghold.assistant import validate_training_target
        q = "理想固定靶，目标0防0抗无限血，同队两人分别占多少？"
        self.assertFalse(self.battle(q).all_leaders)
        self.assertFalse(self.battle(q).compare_targets)
        for t in (None, {}, {"kind":"round15_profile"}, {"kind":"fixed"}, {"kind":"fixed","defense":800,"resistance":0}):
            with self.assertRaises(ValueError):
                validate_training_target(q, t)
        validate_training_target(q, {"kind":"fixed","defense":0,"resistance":0})
        validate_training_target("固定靶0防0抗和800防30抗各跑一次", {"kind":"fixed","defense":800,"resistance":30})
        for q in ("不要固定靶", "不用理想固定靶，打领袖", "固定目标和Boss分别比较", "固定靶上测L2和小兵"):
            self.assertFalse(fixed_training_only(q), q)


class RouteSchemaTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_repair_only_and_no_default_when_invalid(self):
        from unittest.mock import Mock, AsyncMock
        from stronghold.routing import TopicRouter, RouteUnavailable
        from stronghold.providers import ModelTurn
        from stronghold.answer_receipt import capture_answer_receipt
        import json
        provider = Mock()
        bad = ModelTurn('{"topic":"stronghold"}', [], [])
        good = ModelTurn(json.dumps(dict(topic="stronghold",profile="mechanics",work="battle",
            followup=False,reference_id=None,damage_model="L1",compare=True,compare_targets=True,
            sweep=False,equal_damage=False,all_leaders=True,aggregate_leaders=False,review_conditions=True)), [], [])
        provider.request = AsyncMock(side_effect=[bad, good, bad, bad])
        router = TopicRouter(mode="model", model_primary=provider)
        self.addAsyncCleanup(router.aclose)
        with capture_answer_receipt() as receipt:
            r = await router.route("理想固定靶比较两套装备")
        self.assertFalse(r.intent.all_leaders)
        self.assertEqual(receipt.trace[0]["stage"], "route_schema_retry")
        self.assertIn("additionalProperties", provider.request.call_args.args[0])
        with self.assertRaises(RouteUnavailable):
            await router.route("理想固定靶比较两套装备")
        self.assertEqual(provider.request.await_count, 4)
