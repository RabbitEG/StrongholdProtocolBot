"""One-lane decisions and recovery. No real provider or QQ requests."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.lane_defense import NAME, _rank, case_keys, run
from stronghold.report_html import _blocks
from stronghold.report_layout import capture_report, record_components, text_report
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_normal_defense import team
from tests.test_route_paths import response


def position(**changes):
    names = ["角峰", "耶拉", "初雪", "锏"]
    return dict(dict(round_no=5, stage=4, seed=1, units=team(*names), move=names), **changes)


def recover(first="老鲤"):
    return dict(round_no=8, seed=6, units=team(first, "余", "森蚺", "截云", "异客"))


class LaneChecks(unittest.TestCase):
    def test_reject_invalid_units_unknown_moves_and_internal_parameters(self):
        with patch("stronghold.normal_defense.simulate") as worker:
            for args in (dict(round_no=14), dict(units=[]), dict(units=[dict(name="灵知", items=["茶"])]),
                         dict(move=None), dict(move=True), dict(move=["锏", "锏"]), dict(move=["阿米娅"]),
                         dict(lane=False), dict(layout_only=True), dict(expected=1), dict(stage=7), dict(seed=0)):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    run(None, position(**args))
            worker.assert_not_called()
        with self.assertRaisesRegex(ValueError, "引擎"):
            run_local_tool(NAME, position())

    def test_exact_reservation_and_limits_before_fighting(self):
        with patch("stronghold.normal_defense.simulate", return_value=dict(moves=[None]*49, seconds=110)) as worker:
            with self.assertRaisesRegex(ValueError, "245场"):
                run(None, position(trials=5))
            with patch("stronghold.lane_defense.check_scale", side_effect=ValueError("取消")) as reserve:
                with self.assertRaisesRegex(ValueError, "取消"):
                    run(None, position(trials=3))
                reserve.assert_called_once_with(147, 110)
            self.assertEqual(worker.call_count, 2)
            self.assertTrue(all(c.args[1]["layout_only"] for c in worker.call_args_list))

    def test_rank_uses_paired_seeds_and_retains_equivalent_original(self):
        moves = [None, dict(name="锏", row=9, col=3), dict(name="锏", row=10, col=4)]
        def calculate(samples):
            cases = [dict(move=m, runs=[dict(seed=i+1, leaks=x, exits=[]) for i, x in enumerate(series)])
                     for m, series in zip(moves, samples)]
            return _rank(dict(cases=cases, moves=moves), dict(position(trials=3), wave_seed=1))
        self.assertIsNone(calculate([[1,2,3], [3,2,1], [2,2,3]])["best"])
        self.assertEqual(calculate([[1,2,3], [4,1,1], [2,2,2]])["best"]["move"], moves[2])
        self.assertEqual(calculate([[1,2,3], [3,0,3], [0,7,0]])["best"]["move"], moves[1])
        with self.assertRaisesRegex(ValueError, "缺失"):
            calculate([[1,2,3], [1,2], [2,2,2]])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class LaneEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_real_wait_until_redeploy_or_battle_end(self):
        data = run_local_tool(NAME, recover(), battle_engine=self.engine)
        sample = data["original"]["first_game"]
        self.assertEqual((data["count"], sample["seconds"], sample["leaks"]), (1, 117, 11))
        first, second = sample["exits"][:2]
        self.assertEqual(first["name"], "截云")
        self.assertEqual((first["ready"], first["returned"], first["wait_dp"]), (99.433, 106.967, 7.533))
        self.assertEqual(first["first_shortage"], dict(at=99.433, dp=20.467, cost=25))
        self.assertEqual((second["name"], second["returned"], second["wait_dp"]), ("异客", None, 10.2))
        self.assertGreater(first["leaks_during"] + second["leaks_during"], sample["leaks"])
        self.assertEqual(data["original"]["exits_by_name"]["老鲤"]["exits"], 2)
        self.assertEqual(build_components(NAME, data)[1]["rows"][1][-1], "未回场")
        other = run(self.engine, recover("角峰"))["original"]
        self.assertEqual(other["leaks"], [12])
        self.assertEqual([e["wait_dp"] for e in other["first_game"]["exits"][:2]], [0, 0])

    def test_every_movable_piece_includes_baseline_and_all_ties(self):
        result = run(self.engine, position(trials=2))
        self.assertEqual((result["count"], result["simulations"], len(case_keys(result))), (49, 98, 49))
        self.assertEqual(result["examples"], [dict(name="锏", row=row, col=8) for row in (9, 10)])
        self.assertEqual((result["original"]["leaks"], result["best"]["leaks"]), ([9, 9], [4, 4]))
        busy = {(u["row"], u["col"]) for u in result["board"]}
        self.assertFalse(any((r,c) in busy for _,r,c,_ in result["alternatives"]))
        with capture_report(True) as report:
            record_components(NAME, result)
            table, picture = report.components.values()
            self.assertIn("锏(10,8)", table["note"])
            markup = _blocks([picture])[0].markup
            self.assertEqual(markup.count('class="origin"'), 1)
            self.assertEqual(markup.count('class="destination"'), 1)
            self.assertIn("4→", markup)
            self.assertIn("4 锏", markup)
            self.assertIn("锏从 (11,5) 移到 (9,8)", text_report(report, "换位"))
            picture["board"][0]["name"] = "<script>alert(1)</script>"
            self.assertNotIn("<script>", _blocks([picture])[0].markup)

    def test_original_is_retained_when_no_improvement(self):
        result = run(self.engine, position(units=team("角峰", "耶拉", "初雪"), move=["角峰"]))
        self.assertEqual((result["count"], result["tied"], result["best"]), (14, 3, None))
        self.assertIn("保留原位", _blocks([build_components(NAME, result)[1]])[0].markup)
        self.assertEqual({x[0] for x in result["alternatives"]}, {"角峰"})


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class LaneChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_single_saved_roster_actual_call_and_reply(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["calculation"], compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([call(NAME, **position(move=["锏"])),
            reply("社区引擎空装样例中，把锏挪到第9行第8列，本路漏怪从9只降到4只。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        battle_engine=BattleEngine.configured(), allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/team save 雪 角峰 耶拉 初雪 锏")
            await self.post("/ask -队 雪 第五轮战场04，只算我这一路，种子1，全员初始空装默认站位。"
                            "只能挪锏一人，站哪能少漏怪？")
            self.assertIn("漏怪从9只降到4只", self.last())
        self.assertEqual(self.store.get(1).stage, "complete")
        first, final = provider.requests
        self.assertIn(NAME, {t["name"] for t in first["tools"]})
        result = json.loads(next(row["output"] for row in reversed(final["history"])
                                 if row.get("call_id") == NAME and "output" in row))
        self.assertEqual(result["best"]["move"], dict(name="锏", row=9, col=8))
        self.assertEqual(result["original"]["leaks"], [9])
        self.assertEqual(result["best"]["leaks"], [4])
