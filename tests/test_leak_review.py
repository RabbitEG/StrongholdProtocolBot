"""Check the ordinary-lane leak ledger, timing and real HP credits."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes, lane_defense as lane
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_normal_defense import team
from tests.test_route_paths import response


BOARD = "B1.ARZBMEECBQPGKHAQKEFBA7YYCDTSY"


class ReviewChecks(unittest.TestCase):
    def test_invalid_flag_and_incomplete_ledger(self):
        with patch("stronghold.normal_defense.simulate") as worker, self.assertRaisesRegex(ValueError, "布尔"):
            lane.run(None, dict(units=team("角峰"), round_no=1, review_leaks="true"))
        worker.assert_not_called()
        for rows in ([], [{"cause": "forced"}]):
            with self.assertRaisesRegex(ValueError, "结算"):
                lane._review([dict(seed=1, leaks=1, events=rows)])

    def test_first_nonempty_sample_and_distinct_units(self):
        clear = dict(seed=1, leaks=0, events=[])
        self.assertIsNone(lane._review([clear.copy()])["detail"])
        enemy = dict(enemy="步兵", key="a", cause="goal")
        result = lane._review([clear, dict(seed=2, leaks=2, events=[enemy, dict(enemy, cause="timeout")]),
                               dict(seed=3, leaks=1, events=[enemy])])
        self.assertEqual(result["by_enemy"]["a"], dict(enemy="步兵", goal=2, timeout=1, seeds=[2,3]))
        self.assertEqual(result["detail"]["seed"], 2)
        self.assertEqual(len(result["detail"]["events"]), 2)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class ReviewEngine(unittest.TestCase):
    def test_named_credit_and_independent_samples(self):
        stage, units = board_codes.decode(BOARD)
        data = run_local_tool(lane.NAME, dict(units=units, round_no=4, stage=stage, trials=3, review_leaks=True),
                              battle_engine=BattleEngine.configured())
        review = data["leak_review"]
        self.assertEqual([r["goal"] for r in review["samples"]], [1,3,3])
        self.assertEqual({r["enemy"]:r["goal"] for r in review["by_enemy"].values()}, {"步兵":5,"宿主士兵":2})
        event, = review["detail"]["events"]
        self.assertEqual((event["enemy"], event["at"], event["last"]["name"]), ("步兵",48.367,"灵知"))
        self.assertEqual((event["last"]["at"], event["last"]["equivalent"]), (47.033,1))
        self.assertAlmostEqual(event["hp"],251.698958732)
        self.assertAlmostEqual(event["last"]["removed"],338.25)
        self.assertEqual(set(event["down"]), {"角峰","耶拉","野鬃"})
        parts = build_components(lane.NAME, data)
        self.assertEqual(parts[2]["rows"][0][-1], "1 段")
        self.assertNotIn("events", data["original"]["first_game"])

    def test_timeout_silent_at_goal_hook_with_both_causes_in_one_round(self):
        data = lane.run(BattleEngine.configured(), dict(stage=12, round_no=5, seed=4,
                                                         units=team("角峰"), review_leaks=True))
        review = data["leak_review"]
        self.assertEqual(review["samples"], [dict(seed=4, goal=19, timeout=1)])
        self.assertEqual(len(review["detail"]["events"]), 20)
        late = review["detail"]["events"][-1]
        self.assertEqual((late["enemy"],late["cause"],late["at"]),("深池方阵步兵","timeout",110))
        self.assertAlmostEqual(late["hp"],7939.052)
        table = build_components(lane.NAME, data)[1]
        self.assertEqual(len(table["rows"]),12)
        self.assertIn("超时", table["rows"][-1][1])
        self.assertIn("20 只", table["note"])

    def test_missing_ally_credit_can_still_have_lost_hp(self):
        result = lane.run(BattleEngine.configured(), dict(stage=4, round_no=5, review_leaks=True,
                          units=team("角峰","耶拉","初雪","锏"), move=["锏"]))
        event = result["leak_review"]["detail"]["events"][-1]
        self.assertLess(event["hp"], event["max_hp"])
        self.assertIsNone(event["last"])
        self.assertEqual(result["best"]["leaks"],[4])
        self.assertNotIn("events", result["best"]["first_game"])
        self.assertEqual(build_components(lane.NAME,result)[2]["rows"][-1][-2:],["未记到","—"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class ReviewChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_board_code_to_leak_details(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(lane.NAME, round_no=4, units=team("角峰","锏","耶拉","灵知","野鬃"), review_leaks=True),
            reply("本路那只步兵在48.37秒冲线，剩约252血。灵知上一段打掉338.25血，同样再来一段就够，未必赶得上。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ask -队 "+BOARD+" 第4轮种子1，只算本路。漏的是谁？出门还剩多少血，差几刀？")
            self.assertIn("步兵",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first, last = provider.requests
        self.assertIn(lane.NAME, {t["name"] for t in first["tools"]})
        data = json.loads(next(row["output"] for row in reversed(last["history"])
                               if row.get("call_id")==lane.NAME and "output" in row))
        self.assertFalse(data["auto_stage"])
        self.assertEqual(data["leak_review"]["detail"]["events"][0]["last"]["name"], "灵知")
