import json
import os
import unittest
from unittest.mock import patch

from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine, battle_evidence_complete
from stronghold.battle_archive import battle_rows
from stronghold.experiment_matrix import _layer_grid, _rank, expand, matrix_view
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_components import build_components
from stronghold.routing import AnalysisProfile, RouteResult, Topic
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore


class MatrixTests(unittest.TestCase):
    def test_conflicting_axes_and_oversized_grid_rejected(self):
        for axes, sweep in [({"炎": [1, 1]}, None), ({"炎": [2]}, {"bond": "炎"}),
                            ({"炎": [2], "迅捷": [True]}, None),
                            ({"炎": list(range(100)), "迅捷": list(range(100))}, None)]:
            with self.assertRaises(ValueError):
                _layer_grid([{"label": "test"}], axes, sweep)

    def test_group_by_mechanism_then_by_loss_from_best_not_neighbor(self):
        matrix = dict(equipment=dict(variants={k: [k] for k in "abcd"}, equivalent=dict(a="a", b="a", c="a"),
                                     top=3, tolerance_pct=3))
        plans = [dict(label=k, points=[dict(target_values={"boss": dict(value=v)})])
                 for k,v in zip("abcd", [100, 97, 95, 99])]
        ranked = _rank(dict(plans=plans, window_s=10, targets={"boss": {}}, matrix=matrix))["boss"]
        self.assertEqual([r["label"] for r in ranked["rows"]], ["a", "d", "c"])
        self.assertEqual(ranked["rows"][0]["alternatives"], [["b", 3.0]])


def gear_input(pool):
    return dict(plans=[dict(label="主力", focus=["C"], agility_recipients=["C"],
                            units=[dict(name="克莱门莎", slot="C", skill=3), dict(name="乌尔比安"),
                                   dict(name="深巡", items=["变形同构体","进阶灵巧涡轮手套"]), dict(name="水月")],
                            layers={"灵巧":100,"阿戈尔":400}, require_bonds={"灵巧":2, "阿戈尔":4})],
                matrix=dict(equipment=dict(slot="C", choose=2, pool=pool, top=30)))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class EngineMatrixTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    def test_two_slots_one_copy_each(self):
        args = gear_input(["进阶精准狙击镜", "进阶灵巧涡轮手套", "进阶可靠怀表", "进阶维式重锤",
                           "进阶阿戈尔重刃", "进阶迅捷作战粮"])
        args["plans"][0]["units"][2].pop("items")
        args["matrix"]["equipment"]["distinct"] = True
        rows, matrix = expand(self.engine, {"input":args})
        self.assertEqual(len(rows),15)
        self.assertEqual(matrix["equipment"]["excluded"]["超出单件库存"],6)
        self.assertTrue(all(len(set(r["units"][0]["items"]))==2 for r in rows))

    def test_full_catalog_excludes_consumed_and_auto_fusions(self):
        rows, matrix = expand(self.engine, {"input": gear_input("all")})
        gear = matrix["equipment"]
        self.assertEqual(len(rows), len(gear["variants"]))
        self.assertGreater(len(rows), 4000)
        self.assertEqual(gear["excluded"]["异名自动合成"], 5)
        self.assertNotIn("信标", gear["names"].values())
        self.assertNotIn("博士投影", gear["names"].values())
        self.assertEqual(len(set(tuple(items) for items in gear["variants"].values())),len(rows))
        self.assertTrue(all(row["units"][2]["items"] == ["变形同构体","进阶灵巧涡轮手套"] for row in rows))

    def test_equipment_split_and_failed_part_does_not_rank(self):
        args = dict(gear_input(["动能轰击弩","汲取者之镰","进阶精准狙击镜","进阶灵巧涡轮手套","进阶可靠怀表",
                                "进阶维式重锤","进阶阿戈尔重刃","进阶迅捷作战粮","进阶加速维式重锤"]),
                    time_s=10, trials=1, target={"kind":"fixed"})
        result = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(result.get("complete"),result.get("error"))
        self.assertEqual(result["batch_progress"]["completed"], 2)
        self.assertEqual(result["simulations"], 45)
        self.assertTrue(battle_evidence_complete(result, compare=True, sweep=False, require_six=False))
        self.assertEqual(len(build_components(BATTLE_NAME, result)[0]["rows"]), 30)
        self.assertEqual(len(matrix_view(result)["by_target"]["fixed"]["best"]), 5)
        values = list(battle_rows([dict(result,battle_result_id=1)]))
        self.assertEqual(len(values),45)
        best = result["matrix"]["rankings"]["fixed"]["rows"][0]
        self.assertEqual(best["value"], max(r["focus_value"] for r in values))
        original = self.engine._execute
        def fail_second(engine, payload):
            if payload["input"]["plans"][0]["label"] == "E0033":
                return {"error": "中断", "failure_stage": "simulation"}
            return original(payload)
        with patch.object(BattleEngine, "_execute", fail_second):
            result = self.engine.run(BATTLE_NAME, args)
        self.assertFalse(result["complete"])
        self.assertEqual(result["batch_progress"]["completed"],1)
        self.assertNotIn("rankings", result["matrix"])
        self.assertFalse(build_components(BATTLE_NAME, result))

    def test_layers_cross_all_templates_and_scan(self):
        units = [{"name": name} for name in ("荒芜拉普兰德","贝洛内","斥罪","忍冬","伺夜","铃兰","卡达")]
        template = dict(label="六叙",units=units,focus=["荒芜拉普兰德","贝洛内","斥罪"])
        args = dict(plans=[template], matrix={"layers":{"叙拉古":[300,400,500]}},
                    sweep={"bond":"奥术","values":[0,100]}, time_s=7, trials=1,target={"kind":"fixed"})
        result = self.engine.run(BATTLE_NAME,args)
        self.assertTrue(result.get("complete"),result.get("error"))
        self.assertEqual(result["simulations"],6)
        normal = {k:v for k,v in args.items() if k != "matrix"}
        normal["plans"] = [dict(template, label="六叙 叙拉古500", layers={"叙拉古":500})]
        check = self.engine.run(BATTLE_NAME,normal)
        self.assertEqual(result["plans"][-1], check["plans"][0])

    async def test_joint_python_waits_for_all_experiments_and_can_add_a_wave(self):
        class Router:
            async def route(self,*args,**kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)

        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False
            count = 0

            def tool_result(self, call_id, output):
                return dict(call_id=call_id, output=output)

            async def request(provider, instructions, history, tools, **kwargs):
                provider.count += 1
                outputs = {m["call_id"]: json.loads(m["output"]) for m in history if "output" in m}
                def battle(duration):
                    args = dict(time_s=duration, trials=1, target={"kind":"fixed"},
                                plans=[dict(label="裸", units=[{"name":"蕾缪安"}]),
                                       dict(label="镜", units=[{"name":"蕾缪安","items":["精准狙击镜"]}])])
                    return ToolCall(BATTLE_NAME,json.dumps(args),str(duration))
                def analyze(tag, ids):
                    return ToolCall("calculate_python", json.dumps(dict(include_current_wave=True, battle_result_ids=ids,
                        code="result={'windows':sorted(set(r['window_s'] for r in inputs['battle_rows']))}")),tag)
                if provider.count == 1:
                    self.assertIn("include_current_wave",instructions)
                    return ModelTurn("",[analyze("first",[]), battle(10),battle(20)],[])
                self.assertEqual(outputs["first"].get("result"), {"windows":[10,20]}, outputs["first"])
                if provider.count == 2:
                    return ModelTurn("",[battle(30),analyze("second",[1,2])],[])
                self.assertEqual(outputs["second"].get("result"), {"windows":[10,20,30]}, outputs["second"])
                return ModelTurn("靶场实测已完成。",[],[])

        provider = Provider()
        assistant = Assistant(provider,KnowledgeStore(),router=Router(),battle_engine=self.engine,
                              require_numeric_workflow=True, allow_python=True)
        answer = await assistant.answer("蕾缪安带精准狙击镜还是空装备，打固定靶哪个累计伤害高？只看理想输出。","local","tester")
        self.assertIn("靶场实测",answer)
        self.assertEqual(provider.count,3)

    async def test_resumed_detail_and_wave_keep_slots_after_an_incomplete_experiment(self):
        from stronghold.routing import TopicRouter
        from tests.test_assistant import TracingProvider
        from tests.test_route_paths import response
        from tests.test_task_qq import DurableQQTest

        group = DurableQQTest()
        group.setUp()
        self.addCleanup(group.doCleanups)
        def call(tool, tag, **args):
            return ToolCall(tool, json.dumps(args), tag)
        def battle(n):
            return call(BATTLE_NAME, str(n), time_s=n, trials=1, target={"kind":"fixed"},
                        plans=[dict(label="裸", units=[dict(name="蕾缪安")]),
                               dict(label="镜", units=[dict(name="蕾缪安", items=["精准狙击镜"])])])
        def detail(i):
            return call("read_battle_result", f"read{i}", battle_result_id=i,
                        plan_label="裸", target="fixed", view="full")
        def stats(tag, ids, wave=False):
            return call("calculate_python", tag, battle_result_ids=ids, include_current_wave=wave,
                        code="result={'pairs':[[r['id'],r['window_s']] for r in inputs['battle_rows'] if r['plan']=='裸']}")
        def batch(*calls):
            return ModelTurn("", list(calls), [])

        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["battle","calculation"], profile="decision", compare=True, depth="深入研究")]*3))
        self.addAsyncCleanup(router.aclose)
        script = TracingProvider([batch(battle(10), battle(15), battle(20)), batch(stats("before", [1,3])),
                                  TimeoutError(), batch(detail(2), detail(3), stats("missing", [2])),
                                  batch(stats("after", [1,3], True), battle(25)),
                                  ModelTurn("固定靶带精准狙击镜伤害更高。15 秒未计入。", [], [])])
        bot = Assistant(script, KnowledgeStore(), router=router, battle_engine=self.engine, group_memory=group.db,
                        require_numeric_workflow=True, allow_python=True, public_search=False)
        run = BattleEngine.run
        measured = []
        def incomplete(engine, name, args, **kwargs):
            result = run(engine, name, args, **kwargs)
            if name == BATTLE_NAME:
                measured.append(args["time_s"])
                if args["time_s"] == 15:
                    result = dict(result, complete=False)
            return result
        with patch.object(BattleEngine, "run", incomplete):
            async with group.service(bot.answer, research=True, memory=bot):
                await group.post("/ask 卫戍协议蕾缪安带精准狙击镜还是空装备，打固定靶哪个累计伤害高？多测几个时间窗。")
                self.assertEqual(group.store.get(1).stage, "partial")
            async with group.service(bot.answer, research=True, memory=bot):
                await group.post("/resume -task T1")
                self.assertEqual(group.store.get(1).stage, "complete")
        outputs = {m["call_id"]: json.loads(m["output"]) for r in script.requests for m in r["history"] if "output" in m}
        self.assertIn("pairs", str(script.requests[3]["history"]))
        self.assertIn("error", outputs["read2"])
        self.assertIn("error", outputs["missing"])
        self.assertEqual(outputs["read3"]["window_s"], 20)
        self.assertEqual(outputs["before"]["result"]["pairs"], [[1,10], [3,20]])
        self.assertEqual(outputs["after"]["result"]["pairs"], [[1,10], [3,20], [4,25]])
        self.assertCountEqual(measured, [10,15,20,25])

    async def test_layer_function_reaches_report_with_simultaneous_focus(self):
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.report_data import capture_charts
        from stronghold.report_layout import capture_report
        from stronghold.routing import AnalysisIntent, RoutingMode, Work
        query = "设叙拉古层数为x，奥术层数为y，给出荒芜拉普兰德和贝洛内的窗口DPS近似函数。"
        class Router:
            mode = RoutingMode.MODEL
            async def route(self,*args,**kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.MECHANICS,
                    AnalysisIntent(Work.LOOKUP,"L1",False,True,False,True,False,True,False,False,None,
                                   ("battle_damage",),(Work.LOOKUP,Work.CALCULATION,Work.BATTLE)))
        class Provider:
            supports_web_search = requires_tool_reasoning_replay = False
            count = 0
            def tool_result(self, call_id, output):
                return dict(call_id=call_id,output=output)
            async def request(self,instructions,history,tools,**kwargs):
                self.count += 1
                if self.count==1:
                    names=["荒芜拉普兰德","贝洛内","斥罪","卡达"]
                    template=dict(label="对照",units=[dict(name=n) for n in names],focus=names[:2])
                    args=dict(plans=[template], matrix={"layers":{"叙拉古":[250,400],"奥术":[0,80]}},
                              target=dict(kind="round15_profile"),time_s=10,trials=1)
                    return ModelTurn("",[ToolCall(BATTLE_NAME,json.dumps(args),"scan")],[])
                return ModelTurn("按领袖状态分组，在相邻实测层数间对每人累计伤害除以10战斗秒后插值。",[],[])
        provider = Provider()
        bot=Assistant(provider,KnowledgeStore(),router=Router(),public_search=False,require_numeric_workflow=True,
                      battle_engine=self.engine,allow_python=True)
        with capture_charts() as charts,capture_answer_receipt() as receipt,capture_report(True) as report:
            await bot.answer(query,"local","tester")
            self.assertFalse(receipt.failure,[e for e in receipt.trace if e["stage"]=="tool"])
            self.assertEqual(provider.count,2)
            self.assertTrue(any(e["stage"]=="matrix_scan" for e in receipt.trace))
            self.assertTrue(any("DPS" in chart.y_label for chart in charts))
            self.assertTrue(any(key.startswith("scan-dps-") for key in report.components))
