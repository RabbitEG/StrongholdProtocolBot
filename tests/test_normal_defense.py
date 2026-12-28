"""Ordinary co-op rounds. No live player data, provider requests or OneBot traffic."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold.assistant import Assistant, run_local_tool, _computed_cases
from stronghold.battle_engine import BattleEngine
from stronghold.normal_defense import NAME, _payload, _summarize, run
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable, test_model_autonomy
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def team(*names):
    return [{"name": name} for name in names]


def scenario(*skills, **opts):
    plans = []
    for skill in skills or (3,):
        plans.append(dict(label=f"锏 S{skill}", a=team("角峰", "耶拉", "初雪"),
                          b=[dict(name="锏", skill=skill), *team("克莱门莎", "逻各斯", "荒芜拉普兰德", "余")]))
    return dict({"round_no": 5, "stage": 4, "seed": 1, "life": {"a": 5, "b": 20}, "plans": plans}, **opts)


class DefenseVisibility(unittest.IsolatedAsyncioTestCase):
    run_question = test_model_autonomy.ModelAutonomy.run_question

    async def test_engine_required_even_after_expanding(self):
        await self.run_question("十选一抽中指定干员的概率？", response(paths=["draw", "calculation"]),
                                call("choose_paths", paths=["calculation"]),
                                call("calculate_draw_probability", population=10, targets=1, draws=1),
                                reply("概率是10%。"))
        for req in self.provider.requests:
            self.assertNotIn(NAME, {t["name"] for t in req["tools"]})


class DefenseChecks(unittest.TestCase):
    def test_reject_before_running(self):
        p = scenario()["plans"][0]
        bad_plans = [[], [p, p], [dict(p, a=team("重岳"))], [dict(p, a=[])], [dict(p, b=team("锏", "锏"))],
                     [dict(p, a=[dict(name="余", row=10, col=6), dict(name="锏", row=10, col=6)])],
                     [dict(p, a=team(*"一二三四五六七八九"))]]
        for field in (dict(skill=True), dict(elite=1), dict(dir="左"), dict(row=10), dict(col=6),
                      dict(row=9, col=1), dict(items=["装备"]), dict(name=None)):
            bad_plans.append([dict(p, b=[{"name": "余", **field}])])
        with patch("stronghold.normal_defense.run_isolated") as worker:
            for bad in [dict(seed=0), dict(trials=True), dict(trials=13), dict(stage=7), dict(stage=3.0),
                        dict(wave_seed=-2), dict(round_no=14), dict(round_no=15), dict(round_no=0),
                        dict(life={"a": 0, "b": 2}), dict(life={"a": 10}), dict(unknown=1),
                        *[dict(plans=x) for x in bad_plans]]:
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    run(None, scenario(**bad))
            with self.assertRaises(ValueError):
                run(None, scenario(1, 2, 3, trials=9))
            worker.assert_not_called()
        with self.assertRaisesRegex(ValueError, "引擎"):
            run_local_tool(NAME, scenario())

    def test_skill_scope_and_reservation(self):
        self.assertNotIn("skill", _payload(scenario(1), {}, {})["plans"][0]["b"][0])
        self.assertEqual(_payload(scenario(1), {"锏": (3,)}, {"锏": (1,)})["plans"][0]["b"][0]["skill"], 1)
        with self.assertRaises(ValueError):
            _payload(scenario(2), {}, {"锏": (1, 3)})
        with patch("stronghold.normal_defense.check_scale", side_effect=ValueError("限额")) as reserve:
            with self.assertRaisesRegex(ValueError, "限额"):
                run(None, scenario(1, 3, trials=4))
            reserve.assert_called_once_with(24, 230)

    def test_refuse_inconsistent_rescue_or_charges(self):
        row = dict(a=dict(leaks=3, perfect=False, loss=0), b=dict(leaks=0, perfect=True, loss=0),
                   helper="b", through=0)
        for bad in (dict(helper=None), dict(through=4), dict(through=1), dict(through=None)):
            with self.assertRaises(ValueError):
                _summarize(dict(samples=[dict(row, **bad)]), 10, {"a": 2, "b": 3})


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class RealRound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_matched_board_changes_rescue_and_survival(self):
        r = run_local_tool(NAME, scenario(1, 3), battle_engine=self.engine)
        self.assertEqual((r["stage_id"], r["cap"], r["wave_seed"]), ("act3autochess_m04", 10, 1))
        a, b = [p["samples"][0] for p in r["plans"]]
        self.assertEqual([a["a"]["leaks"], a["b"]["leaks"], a["helper"], a["through"]], [11, 0, "b", 3])
        self.assertEqual((a["a"]["loss"], a["a"]["remaining"], a["b"]["perfect"]), (3, 2, True))
        self.assertEqual((b["helper"], b["through"], b["a"]["loss"], b["b"]["loss"]), (None, None, 10, 1))
        self.assertEqual((b["a"]["remaining"], r["plans"][1]["both_alive"]), (0, 0))
        self.assertEqual(build_components(NAME, r)[0]["rows"][0], ["锏 S1", "11 / 0", "乙救，过3只", "3 / 0", "2 / 20"])
        r["plans"].append(dict(r["plans"][0], label="别名"))
        cases = _computed_cases(NAME, "", r, timeline_required=False, window_required=False)[1]
        self.assertEqual(len(cases), 2)

    def test_full_rescue_breaks_perfect_and_explicit_positions_match(self):
        args = scenario(3, round_no=3, trials=2)
        args["plans"][0]["a"] = team("角峰")
        args["plans"].append(dict(args["plans"][0], label="指定位置", a=[dict(name="角峰", row=10, col=6)]))
        r = run(self.engine, args)
        first, explicit = r["plans"]
        self.assertEqual(first["samples"], explicit["samples"])
        g = first["samples"][0]
        self.assertEqual([g["a"][k] for k in ("leaks", "perfect", "loss", "streak")], [7, False, 0, False])
        self.assertEqual((g["through"], g["helper"]), (0, "b"))
        self.assertEqual([s["seed"] for s in first["samples"]], [1, 2])
        self.assertTrue(first["boards"]["a"][0]["auto"])
        self.assertFalse(explicit["boards"]["a"][0]["auto"])
        self.assertEqual(len(_computed_cases(NAME, "", r, timeline_required=False, window_required=False)[1]), 1)
        self.assertIn("平均扣血", build_components(NAME, r)[0]["headers"])

    def test_actual_tile_loadout_and_stage_override(self):
        args = scenario(3, round_no=1, seed=2)
        plan = args["plans"][0]
        plan["a"] = [dict(name="角峰", elite=True, dir="LEFT"), dict(name="灵知", row=10, col=6, skill=1)]
        r = run(self.engine, args)
        self.assertEqual(r["stage_id"], "act3autochess_m04")
        first, second = r["plans"][0]["boards"]["a"]
        self.assertEqual((first["elite"], first["dir"], second["row"], second["col"], second["skill"]),
                         (True, "LEFT", 10, 6, 1))
        for bad in (dict(name="角峰", row=9, col=6), dict(name="角峰", skill=3), dict(name="不在场的干员")):
            plan["a"] = [bad]
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                run(self.engine, args)

    def test_through_over_cap_and_swapped_helper(self):
        args = scenario(3, seed=2)
        args.pop("stage")
        p = args["plans"][0]
        p["a"] = team("角峰")
        g = run(self.engine, args)["plans"][0]["samples"][0]
        self.assertEqual((g["helper"], g["through"], g["a"]["leaks"], g["a"]["loss"]), ("b", 13, 20, 10))
        args.update(round_no=3, seed=1)
        p["a"], p["b"] = p["b"], p["a"]
        g = run(self.engine, args)["plans"][0]["samples"][0]
        self.assertEqual(g["helper"], "a")


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class DefenseChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_saved_teams_to_ordinary_round_and_follow(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["calculation"]), response(paths=["calculation"], followup=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([call(NAME, **scenario(1)),
            reply("按社区引擎第5轮样例，甲漏11只，乙联防后甲扣3血，剩2血。"),
            call(NAME, **scenario(3)), reply("乙也漏了1只，没触发联防，甲扣10点，剩余生命为0。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        battle_engine=BattleEngine.configured(), allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/team save 雪 角峰 耶拉 初雪")
            await self.post("/team save 火 锏 克莱门莎 逻各斯 荒芜拉普兰德 余")
            await self.post("/ask -队 雪 -对照 火 第5轮战场04，各守一路，甲5血乙20血，锏一技能。"
                            "普通空装自动站位，种子1，联防后各扣几血？")
            self.assertIn("剩2血", self.last())
            await self.post("/follow 锏改成三技能呢？")
            self.assertIn("没触发联防", self.last())
        for i, expected in enumerate((3, 10)):
            task = self.store.get(i+1)
            self.assertEqual(task.stage, "complete")
            first, final = provider.requests[2*i:2*i+2]
            self.assertIn(NAME, {tool["name"] for tool in first["tools"]})
            data = json.loads(next(row["output"] for row in reversed(final["history"])
                                   if row.get("call_id") == NAME and "output" in row))
            self.assertEqual(data["plans"][0]["samples"][0]["a"]["loss"], expected, data)
        self.assertIn("甲队干员为角峰、耶拉、初雪。", self.store.get(1).question)
        self.assertIn("乙队干员为锏、克莱门莎、逻各斯、荒芜拉普兰德、余。", self.store.get(1).question)
