"""A sampling suggestion can defer specialist schemas without closing other paths."""
import unittest
from pathlib import Path

from stronghold.assistant import LOCAL_TOOLS
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.tasks import encode
from tests import test_model_autonomy
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def names(request):
    return {t["name"] for t in request["tools"]}


class SamplingContext(unittest.IsolatedAsyncioTestCase):
    run_question = test_model_autonomy.ModelAutonomy.run_question

    async def test_first_round_keeps_sampling_and_checks_without_extra_requests(self):
        await self.run_question("假设十名里两名符合要求，等概率不放回抽三人，至少中一个概率？",
                                response(paths=["draw", "pool", "calculation"]),
                                call("calculate_draw_probability", population=10, targets=2, draws=3),
                                reply("至少抽中一个的概率为 53.33%。"))
        self.assertEqual(len(self.provider.requests), 2)
        first, last = self.provider.requests
        self.assertTrue({"calculate_python", "lookup_ban_pool", "calculate_draw_probability",
                         "calculate_shop_odds", "lookup_operator", "evaluate_covenant", "evaluate_equipment",
                         "choose_paths", "scan_scenarios"} <= names(first))
        self.assertNotIn("calculate_swallow_sensitivity", names(first))
        self.assertEqual(names(first), names(last))
        self.assertIn("0.53333", str(last["history"]))
        self.assertIn("53.33%", self.result)
        self.assertTrue(any(e["stage"] == "verified_answer" for e in self.trace))

    async def test_explicit_expansion_restores_calculators_and_preserves_earlier_evidence(self):
        await self.run_question("十选一抽中指定干员的概率？如果抽中了，基础间隔1.2秒攻速150多久打一下？",
                                response(paths=["draw", "calculation"]),
                                call("calculate_draw_probability", population=10, targets=1, draws=1),
                                call("choose_paths", paths=["calculation", "battle"]),
                                call("calculate_attack_interval", base_interval_seconds=1.2, attack_speed=150),
                                reply("抽到的概率是10%，名义攻击间隔为0.8秒。"), python=False)
        first, _, expanded, last = self.provider.requests
        self.assertNotIn("calculate_attack_interval", names(first))
        self.assertTrue({t["name"] for t in LOCAL_TOOLS} <= names(expanded))
        self.assertTrue(names(first) <= names(expanded))
        self.assertLess(len(encode(first["tools"])), len(encode(expanded["tools"])) / 2)
        for req in self.provider.requests:
            self.assertFalse({"calculate_python", BATTLE_NAME, "search_public_reference"} & names(req))
        self.assertIn("0.1", str(last["history"]))
        self.assertIn("cooldown_seconds", str(last["history"]))
        self.assertIn("0.8", str(last["history"]))
        self.assertIn("0.8秒", self.result)
        self.assertEqual(len(self.classifier.requests), 1)

    async def test_mixed_methods_and_objectives_keep_specialists_at_the_start(self):
        for paths, objectives in [(["pool", "battle", "calculation"], []),
                                  (["draw", "hit"], []), (["draw"], ["event_count"]),
                                  (["calculation", "shop"], [])]:
            with self.subTest(paths=paths, objectives=objectives):
                await self.run_question("假定抽到了，算下攻击速度的影响", response(paths=paths, objectives=objectives),
                                        call("choose_paths", paths=["direct"]), reply("只给推导。"),
                                        engine=BattleEngine(Path("."), Path("node")))
                first = names(self.provider.requests[0])
                self.assertIn("calculate_attack_interval", first)
                if "battle" in paths:
                    self.assertIn(BATTLE_NAME, first)
