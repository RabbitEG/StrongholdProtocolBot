"""Large experiments must identify bad setups before launching every scene."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from stronghold.experiment_matrix import run_matrix
from stronghold.task_evidence import EvidenceStore


class Engine:
    def __init__(self):
        self.executed = []
        self.fail = False
        self.invalid = False

    def _invoke(self, payload):
        return {"batch_plan": {"simulations": len(payload["input"]["plans"]) * 30, "axes": {"trials": 2}}}

    def _execute(self, payload):
        plans = payload["input"]["plans"]
        self.executed.append((plans[0]["label"], len(plans)))
        if self.fail and plans[0]["label"] == "E0033":
            return dict(error="中断", failure_stage="simulation", simulations=0)
        warnings = ["队友未完成初始部署，请检查地格和职业"] if self.invalid else []
        rows = []
        for plan in plans:
            fight = dict(target="boss", warnings=warnings, timeline=[], units={}, panels_first_seed={},
                         focus={"damage": 100}, team={"damage": 100})
            rows.append(dict(plan, points=[dict(complete=not warnings, fights=[fight],
                                              target_values={"boss":{"value":100}})]))
        return dict(plans=rows, comparisons=[], targets={"boss":{}}, times=[0, 10], window_s=10,
                    model="L1", metric="damage", sweep=None, clock={}, seeds=[1, 2],
                    complete=not warnings, layer_names={}, conditions=[], warnings=warnings,
                    simulations=len(plans)*15*payload["input"].get("trials",2))


class MatrixReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.engine = Engine()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = EvidenceStore(Path(self.temp.name), 10, "test")
        self.run = SimpleNamespace(ticket=SimpleNamespace(attempt=1), evidence=self.store)

    def experiment(self, count):
        rows = [dict(label=f"E{i+1:04d}") for i in range(count)]
        matrix = {"equipment": dict(variants={p["label"]:[p["label"]] for p in rows},
                                    top=5, equivalent={}, tolerance_pct=0)}
        with patch("stronghold.experiment_matrix.expand", return_value=(rows,matrix)), \
             patch("stronghold.task_context.current_run",return_value=self.run):
            return run_matrix(self.engine,dict(input=dict(matrix={},plans=[{}])))

    def test_reject_invalid_deployment_before_expensive_run(self):
        self.engine.invalid = True
        result = self.experiment(4144)
        self.assertFalse(result.get("complete"))
        self.assertLess(sum(n for _, n in self.engine.executed), 32)
        self.assertIn("队友未完成初始部署",result["error"])
        self.assertIn("boss",result["error"])
        self.assertNotIn("rankings",result.get("matrix",{}))

    def test_retry_only_missing_chunks_in_one_task(self):
        self.engine.fail=True
        failed=self.experiment(64)
        self.assertFalse(failed["complete"])
        self.assertNotIn("rankings",failed["matrix"])
        self.engine.fail=False
        self.engine.executed.clear()
        result=self.experiment(64)
        self.assertTrue(result["complete"])
        self.assertEqual(self.engine.executed,[("E0033",32)])
        self.assertEqual(result["batch_progress"]["restored"],1)
        self.assertEqual(len(result["plans"]),64)
        self.assertEqual(result["simulations"],1920)
        json.dumps(result,allow_nan=False)


@unittest.skipUnless(os.getenv('STRONGHOLD_ENGINE_ROOT'), '需要独立战斗引擎')
class LookupReplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_catalog_is_recoverable_by_same_query(self):
        from stronghold.assistant import Assistant, BATTLE_DETAIL, SEARCH_TOOL
        from stronghold.battle_engine import BATTLE_NAME, CATALOG_NAME, BattleEngine
        from stronghold.providers import ModelTurn, ToolCall
        from stronghold.routing import AnalysisProfile, RouteResult, Topic
        from stronghold.store import KnowledgeStore

        class Router:
            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)

        class Provider:
            supports_web_search = requires_tool_reasoning_replay = False
            turn = 0

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(provider, instructions, history, tools, **kwargs):
                provider.turn += 1
                i = provider.turn
                def call(name, args, key):
                    return ToolCall(name, json.dumps(args), key)
                outputs = {m['call_id']:m['output'] for m in history if 'output' in m}
                query = dict(operators=['克莱门莎','水月','乌尔比安','深巡'], round15=True)
                if i == 1:
                    return ModelTurn('',[call(CATALOG_NAME,query,'first'),
                        call(CATALOG_NAME,dict(operators=['斥罪','贝洛内','荒芜拉普兰德','空弦','华法琳','佩佩'],
                                              bonds=['叙拉古','谢拉格','维多利亚']),'other')],[])
                if i == 2:
                    provider.first = outputs['first']
                    self.assertGreater(len(provider.first),5000)
                    return ModelTurn('',[call(BATTLE_NAME,dict(
                        target=dict(kind='fixed'),time_s=60,trials=1,
                        plans=[dict(label=str(n),units=[dict(name="蕾缪安",skill=3,items=["精准狙击镜"]*n)])
                               for n in [0,1]]),'battle')],[])
                if i == 3:
                    self.assertEqual(provider.first,outputs['first'])
                    # Exhaust the 48 local reads. A folded result must still be retrievable.
                    reads = [call(BATTLE_DETAIL['name'], dict(battle_result_id=1), f'detail-{k}') for k in range(45)]
                    return ModelTurn('',[call(CATALOG_NAME,dict(items=['精准狙击镜']),'extra'), *reads],[])
                if i == 4:
                    names = {t['name'] for t in tools}
                    self.assertNotIn(BATTLE_DETAIL['name'], names)
                    self.assertNotIn(SEARCH_TOOL['name'], names)
                    self.assertIn(CATALOG_NAME, names)
                    self.assertIn('原参数', instructions)
                    self.assertLess(len(outputs['first']),len(provider.first)//2)
                    self.assertIn('克莱门莎',outputs['first'])
                    self.assertIn('battle_result_id',outputs['battle'])
                    return ModelTurn('',[call(CATALOG_NAME,dict(reversed(list(query.items()))),'restore')],[])
                self.assertEqual(i,5)
                self.assertEqual(outputs['restore'],provider.first)
                return ModelTurn('靶场实测已完成。',[],[])
        provider=Provider()
        assistant=Assistant(provider,KnowledgeStore(),router=Router(),battle_engine=BattleEngine.configured(),
                            require_numeric_workflow=True)
        answer=await assistant.answer('蕾缪安带精准狙击镜还是空装备，打固定靶哪个60秒累计伤害高？只看理想输出。','g','u')
        self.assertIn('靶场实测',answer)


class CatalogHistoryTests(unittest.TestCase):
    def test_catalog_compaction_is_local_and_reversible(self):
        from stronghold.lookup_history import CatalogHistory

        class Provider:
            @staticmethod
            def tool_result(key, output):
                return {"role": "tool", "tool_call_id": key, "content": output}

        history = [{"role": "user", "content": "原问题"}]
        cache = CatalogHistory()
        for n in (1, 2):
            view = {"operators": [{"catalog_row_id": f"C{n}", "name": f"干员{n}", "skills": "值"*10000}]}
            payload = json.dumps(view, ensure_ascii=False, separators=(",", ":"))
            cache.track(n, n, str(n), view, payload)
            history.append(Provider.tool_result(str(n), payload))
            if n == 1:
                original = payload
                self.assertEqual(cache.fold(4, history, Provider), 0)
        self.assertEqual(cache.fold(3, history, Provider), 0)
        self.assertGreater(cache.fold(4, history, Provider), 9000)
        self.assertEqual(history[0]["content"], "原问题")
        self.assertEqual(history[1]["tool_call_id"], "1")
        self.assertEqual(history[2]["content"], payload)
        self.assertIn("C1", history[1]["content"])
        self.assertEqual(cache.recall("1", 4, 3, "new"), original)
        self.assertIsNone(cache.recall("new", 4, 4, "dup"))
        row = {"operators": [{"unchanged_catalog_row": "C1"}]}
        self.assertEqual(cache.expand(row), json.loads(original))
        self.assertIsNone(CatalogHistory().recall("1", 4, 1, "new"))
        self.assertEqual(CatalogHistory().expand(row), row)
