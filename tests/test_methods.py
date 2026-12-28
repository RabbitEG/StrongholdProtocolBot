"""Offline method library, private review and new-task execution checks."""

import gzip
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from stronghold import methods
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant, CLI_TOOLS
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.battle_methods import summarize
from stronghold.group_memory import GroupMemory
from stronghold.method_review import candidates, review
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import AnalysisProfile, RouteResult, Topic
from stronghold.store import KnowledgeStore
from stronghold.task_evidence import EvidenceStore
from stronghold.tasks import TaskStore
from tests.test_assistant import TracingProvider
from tests.test_task_store import job
from tests.test_experiment_matrix import gear_input


V = dict(patch="1.0.1", season="卫戍协议·规程", sequence="Ⅰ")
ENGINE = SimpleNamespace(commit=methods.COMMIT)
TOOLS = {t["name"] for t in CLI_TOOLS}


def row(x, a, b, team=100, plan="六叙", target="胄", **kw):
    return dict(id=1, target=target, x=x, metric="leader_damage", window_s=240,
                comparison_scope=dict(target=target, effective_output_s=240),
                seeds=[1,2] if "focus_seeds" in kw else [1], model="L1", plan=plan, team=team,
                units={"A":{"value":a,"seed_values":[a]}, "B":{"value":b,"seed_values":[b]}}, **kw)


def shares(rows):
    return summarize(dict(method="team_share", parameters={"slots":["A","B"]},
                          battle_rows=rows))["experiments"][0]["series"]


class MethodTests(unittest.TestCase):
    def test_cards_and_version(self):
        self.assertEqual(len(methods.METHODS),len({m.key for m in methods.METHODS}))
        for m in methods.METHODS:
            with self.subTest(m.key):
                self.assertIn(m.tool, TOOLS)
                self.assertIn(m, methods.recommend(m.example, V, TOOLS, ENGINE))
        self.assertEqual(methods.recommend("反超", dict(V, patch="2.0"), TOOLS, ENGINE), [])
        self.assertEqual(methods.recommend("反超", V, TOOLS, SimpleNamespace(commit="old")), [])
        self.assertEqual(methods.recommend("反超", V, {"calculate_python"}, ENGINE), [])
        self.assertFalse(methods.recommend("查一下技能初始技力", V, TOOLS, ENGINE))
        self.assertEqual([m.key for m in methods.recommend("保底格单卖还是精锐卖", V, TOOLS, ENGINE)], ["sale"])
        self.assertNotIn("team_share", [m.key for m in methods.recommend("同队反超", V, TOOLS-{"calculate_python"}, ENGINE)])

    def test_no_mixing_or_interpolation(self):
        actual = shares([row(50,20,20), row(0,20,10), row(30,20,30), row(60,30,20),
                         row(0,10,20, target="鳍"), row(0,20,30,plan="五人")])
        self.assertEqual(len(actual),3)
        test = next(t for t in actual if t["plan"]=="六叙" and t["target"]=="胄")
        self.assertEqual(test["sign_changes"], [[0,30]])
        self.assertEqual(test["ties"],[50])
        self.assertEqual(test["rows"][0], [0,20,10,-10,-50,None,100,20,10])
        self.assertEqual(test["max_abs_difference"],10)
        self.assertIsNone(shares([row(0,0,0,0)])[0]["rows"][0][-1])
        self.assertIsNone(shares([row(0,0,50)])[0]["rows"][0][4])
        with self.assertRaises(ValueError):
            shares([row(0,1,2), row(0,3,4)])
        with self.assertRaises(ValueError):
            shares([row(0,1,2), dict(row(1,3,4),window_s=60)])

    def test_paired_seed_delta_and_missing_side(self):
        a = row(None,0,0,plan="A",focus_value=10,focus_seeds=[9,11])
        b = row(None,0,0,plan="B",focus_value=14,focus_seeds=[11,17])
        args = dict(method="paired_plans", parameters={"plans":["A","B"]})
        result = summarize(dict(args,battle_rows=[a,b]))
        self.assertEqual(result["experiments"][0]["series"][0]["rows"], [[None,10,14,4,40,2]])
        with self.assertRaises(ValueError):
            summarize(dict(args,battle_rows=[a,dict(b,target="鳍")]))
        with self.assertRaises(ValueError):
            summarize(dict(args,battle_rows=[a,dict(b,focus_seeds=[14])]))

    def test_regret_uses_each_state_optimum(self):
        rows = [row(None,0,0,target=t,equipment=[g],focus_value=v)
                for t,g,v in [("胄","A",100),("胄","B",90),("鳍","A",6),("鳍","B",10)]]
        args = dict(method="gear_regret", parameters={"top":1})
        best = summarize(dict(args,battle_rows=rows))["experiments"][0]["ranking"][0]
        self.assertEqual(best["items"],("B",))
        self.assertAlmostEqual(best["worst_pct"],10)
        with self.assertRaises(ValueError):
            summarize(dict(args,battle_rows=rows[:-1]))
        with self.assertRaises(ValueError):
            summarize(dict(args,battle_rows=[dict(r,focus_value=0) for r in rows]))

    def test_no_injection_or_partial_data(self):
        good = dict(method="team_share",inputs={"slots":["A","B"]})
        with patch("stronghold.local_execution.calculate_python",side_effect=AssertionError("ran")):
            for params in (good,dict(good,code="result={}"),dict(good,method="../tmp"),
                           dict(good,inputs={"battle_rows":[]}),dict(good,method=None)):
                with self.assertRaises(ValueError):
                    methods.run_program(params,[{"complete":False}],V,ENGINE)
            with self.assertRaises(ValueError):
                methods.run_program(good,[],V,ENGINE)


class ReviewTest(unittest.TestCase):
    def test_old_source_is_review_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = EvidenceStore(Path(tmp), 1, "v")
            args = '{"code":"private"}'
            archive.save("calculate_python", args, {"execution":"isolated_python","result":{"x":1}})
            path = next(archive.directory.glob("*.json.gz"))
            data = json.loads(gzip.decompress(path.read_bytes()))
            data.pop("sha256")
            data["schema"] = 1
            path.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode()))
            self.assertEqual(list(archive.for_review("calculate_python")), [(json.loads(args), 1)])
            self.assertFalse(archive.previous())
            self.assertIsNone(archive.lookup("calculate_python", args))
            data["arguments"] = '{"code":"altered"}'
            path.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode()))
            self.assertFalse(list(archive.for_review("calculate_python")))

    def test_private_queue_dedup_and_visibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory=GroupMemory(Path(tmp)/"group.sqlite3")
            store=TaskStore(memory,"account","group")
            for i in range(1,3):
                tid=store.admit(job(i)).id
                store.update(tid, version="v")
                store.publish(tid, None, True, {})
                store.update(tid, stage="complete")
                data=EvidenceStore(store.root / "evidence",tid,"v")
                self.assertFalse(candidates(TaskStore(memory,"account","elsewhere")))
                for args, ok in [({"code":"private text","inputs":{"a":i}}, True),
                                 ({"code":"bad"}, False),({"method":"team_share"},True)]:
                    result = {"execution":"isolated_python","result":{"x":i}} if ok else {"error":"bad"}
                    data.save("calculate_python",json.dumps(args),result)
            pending=candidates(store)
            self.assertEqual(len(pending),1)
            self.assertEqual(pending[0]["executions"],2)
            self.assertNotIn("private", str(pending))
            key=pending[0]["id"]
            self.assertEqual(review(store,key)["untrusted_source"],"private text")
            with self.assertRaises(ValueError):
                review(store,key,"arbitrary-code")
            review(store,key,"skip")
            self.assertFalse(candidates(store))
            review(store,key,"pending")
            self.assertEqual(pending,candidates(store))
            review(store,key,"paired_plans")
            self.assertFalse(candidates(store))
            self.assertNotIn("private text",str(methods.METHODS))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class LiveMethodTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=BattleEngine.configured()
        cls.store=KnowledgeStore()
        cls.version=cls.store.status()
        if not methods.compatible(cls.version,cls.engine):
            raise unittest.SkipTest("需要当前版本数据")

    def test_live_gear_and_units(self):
        gear=dict(gear_input(["动能轰击弩","汲取者之镰","进阶精准狙击镜"]),time_s=10,trials=1,target={"kind":"fixed"})
        result=self.engine.run(BATTLE_NAME,gear)
        self.assertTrue(result.get("complete"),result.get("error"))
        args=dict(method="gear_regret",inputs={"top":2})
        g=methods.run_program(args,[dict(result,battle_result_id=1)],self.version,self.engine)
        self.assertEqual(g["execution"],"isolated_python")
        self.assertEqual(g["result"]["experiments"][0]["candidates"],6)
        self.assertEqual(g["result"]["experiments"][0]["ranking"][0]["worst_pct"],0)
        with self.assertRaisesRegex(ValueError, "分批"):
            methods.run_program(args,[dict(result,batch_progress=dict(total=2,completed=1))],self.version,self.engine)
        names=["荒芜拉普兰德","贝洛内","斥罪","忍冬","伺夜","铃兰","卡达"]
        template=dict(label="六叙",units=[dict(name=n) for n in names],focus=names[:3])
        grid=dict(plans=[template],matrix={"layers":{"叙拉古":[300,400,500]}},
                  sweep={"bond":"奥术","values":[0,100]},time_s=7,trials=2,target={"kind":"fixed"})
        result=self.engine.run(BATTLE_NAME,grid)
        self.assertTrue(result.get("complete"),result.get("error"))
        args=dict(method="team_share",inputs={"slots":names[:2]})
        stats=methods.run_program(args,[dict(result,battle_result_id=1)],self.version,self.engine)
        series=stats["result"]["experiments"][0]["series"]
        self.assertEqual(len(series),3)
        for block,plan in zip(series,result["plans"]):
            for line,point in zip(block["rows"],plan["points"]):
                fight=point["fights"][0]
                team=fight["team"][result["metric"]]
                self.assertEqual(line[6], team)
                self.assertAlmostEqual(line[7],100*fight["units"][names[0]][result["metric"]]/team)

    async def test_model_can_choose_method_and_identical_questions_recompute(self):
        class Router:
            async def route(self,*args,**kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)
        args = dict(time_s=10, trials=2, target={"kind":"fixed"},
                    plans=[dict(label="裸", units=[{"name":"蕾缪安"}]),
                           dict(label="镜", units=[{"name":"蕾缪安","items":["精准狙击镜"]}])])
        stats = dict(include_current_wave=True,method="paired_plans",inputs={"plans":["裸","镜"]})
        provider=TracingProvider([ModelTurn("",[ToolCall("calculate_python",json.dumps(stats),"stats"),
                                                 ToolCall(BATTLE_NAME,json.dumps(args),"fight")],[]),
                                  ModelTurn("训练靶下约提升30%。",[],[])]*2)
        assistant=Assistant(provider,self.store,router=Router(),battle_engine=self.engine,
                            require_numeric_workflow=True, allow_python=True,public_search=False)
        for n in range(2):
            with capture_answer_receipt() as receipt:
                reply=await assistant.answer("蕾缪安带精准狙击镜还是空装备，打固定靶哪个累计伤害高？只看理想输出。","g","a")
            self.assertIn("提升30%",reply)
            self.assertIn("paired_plans",provider.requests[2*n]["instructions"])
            self.assertTrue(any(e["stage"]=="method_run" and e["success"] for e in receipt.trace))
            self.assertTrue(any(e.get("tool")==BATTLE_NAME and e["success"] for e in receipt.trace))
            output=next(m for m in provider.requests[2*n+1]["history"] if m.get("call_id")=="stats")
            table=json.loads(output["output"])["result"]["experiments"][0]["series"][0]["rows"]
            self.assertAlmostEqual(table[0][4],30)
