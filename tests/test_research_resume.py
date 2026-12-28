"""An early result is a comparison point, even when its QQ receipt is missing."""
import asyncio
import httpx
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from stronghold.assistant import Assistant
from stronghold.battle_engine import BattleEngine
from stronghold.providers import ModelTurn, ToolCall
from stronghold.research import Research
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from stronghold.task_context import TaskRun
from stronghold.task_evidence import EvidenceStore
from tests import test_task_qq as durable
from tests.test_assistant import SampleStore, TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


class BattleResume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Mock(root=Path(tmp.name))

    def start(self, prev=None, path="battle"):
        scope = SimpleNamespace(cells=[], grid_axes=[], conditions=SimpleNamespace(description=""))
        ticket = SimpleNamespace(id=1, attempt=prev.ticket.attempt+1 if prev else 1, plan=prev.plan if prev else {},
                                 version=prev.evidence.version if prev else "")
        run = TaskRun(self.store, ticket)
        with patch("stronghold.task_context.source_version", return_value="rev"):
            return run, run.prepare(None, None, scope, {"paths":[path]}, "两次复测", {}, {})

    def test_return_to_earlier_method_keeps_its_new_evidence_separate(self):
        first, _ = self.start()
        name = "run_battle_experiment"
        first.save(name, "{}", dict(complete=True, damage=100))
        other, rows = self.start(first, "calculation")
        self.assertFalse(rows)
        other.save("calculate_python", "{}", dict(result={"damage":200}))
        back, rows = self.start(other)
        self.assertFalse(rows)
        self.assertNotEqual(back.evidence.directory, first.evidence.directory)
        self.assertEqual(back.save(name, "{}", dict(complete=True, damage=300)), 1)
        self.assertFalse(back.storage_problem)
        resumed, rows = self.start(back)
        self.assertEqual(resumed.evidence.version, back.evidence.version)
        self.assertEqual([r["damage"] for _, _, r in rows], [300])
        self.assertEqual(first.evidence.lookup(name, "{}")["damage"], 100)

    def test_lost_tail_file_does_not_reassign_an_issued_number(self):
        first, _ = self.start()
        name = "run_battle_experiment"
        first.save(name, "{}", dict(complete=True))
        path, = first.evidence.directory.glob("*.json.gz")
        path.unlink()
        resumed, rows = self.start(first)
        self.assertFalse(rows)
        self.assertEqual(resumed.save(name, "{}", dict(complete=True)), 2)

    def test_repeat_and_incomplete_battles_keep_their_original_numbers(self):
        run, _ = self.start()
        for i, duration in enumerate([10, 20, 30, 10, 40], 1):
            self.assertEqual(run.save("run_battle_experiment", json.dumps({"time_s": duration}),
                                      dict(complete=i not in (2, 5), window_s=duration)), i)
        for ids in ([1, 3], [3, 4], [1, 2]):
            run.save("calculate_python", json.dumps(dict(battle_result_ids=ids)),
                     dict(execution="isolated_python", result={"pair": ids}))
        resumed, rows = self.start(run)
        self.assertEqual([r["battle_result_id"] for n, _, r in rows if n=="run_battle_experiment"], [1, 3, 4])
        self.assertEqual([r["result"]["pair"] for n, _, r in rows if n=="calculate_python"], [[1, 3], [3, 4]])
        self.assertNotIn("_dependencies", str(rows))
        self.assertEqual(resumed.save("run_battle_experiment", '{"time_s":10}', dict(complete=True)), 6)
        self.assertEqual(list(self.start(resumed)[0].battle_keys), [1, 3, 4, 6])

    def test_replaced_result_with_identical_inputs_cannot_validate_prior_statistics(self):
        run, _ = self.start()
        substitute = EvidenceStore(self.store.root / "other", 1, run.evidence.version)
        name = "run_battle_experiment"
        substitute.save(name, "{}", dict(complete=True, damage=900, battle_result_id=1))
        run.save(name, "{}", dict(complete=True, damage=100))
        run.save("calculate_python", '{"battle_result_ids":[1]}', dict(result={"mean":100}))
        run.save("calculate_python", "{}", dict(result={"other":3}))
        self.assertEqual(len(self.start(run)[1]), 3)
        path, = substitute.directory.glob("*.json.gz")
        path.replace(run.evidence.directory / path.name)
        resumed, rows = self.start(run)
        self.assertEqual([r.get("damage", r.get("result")) for _, _, r in rows], [900, {"other":3}])


class InitialResultResume(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    last = durable.DurableQQTest.last

    def bridge(self, req):
        result = durable.DurableQQTest.bridge(self, req)
        if req.url.path == "/send_group_msg" and self.last().startswith("T1 · 初算"):
            self.preview_attempted.set()
            raise httpx.ReadTimeout("unknown receipt")
        return result

    async def test_reordering_secondary_suggestions_keeps_only_identical_research_evidence(self):
        with tempfile.TemporaryDirectory() as tmp, patch("stronghold.task_context.source_version", return_value="v"):
            scope = SimpleNamespace(cells=[], grid_axes=[], conditions=SimpleNamespace(description=""))
            store = Mock(root=Path(tmp))
            first = SimpleNamespace(id=1, attempt=1, plan={}, version="")
            def start(ticket, paths, *, skills=None, **changes):
                requirements = dict({"paths":paths, "python":True, "model":"L1"}, **changes)
                run = TaskRun(store, ticket)
                rows = run.prepare(None, None, scope, requirements, "保留全部题设", skills or {}, {})
                self.assertEqual(run.plan["paths"], paths)
                return run, rows
            initial, _ = start(first, ["draw", "lookup", "calculation"])
            initial.save("calculate_python", '{"code":"result={\\"n\\":12}"}', {"result":{"n":12}})
            retry = SimpleNamespace(id=1, attempt=2, plan=initial.plan, version=initial.evidence.version)
            reordered = ["draw", "calculation", "lookup"]
            resumed, rows = start(retry, reordered)
            self.assertEqual(resumed.evidence.version, initial.evidence.version)
            self.assertEqual(rows[0][2]["result"]["n"], 12)
            for paths in (["lookup","draw","calculation"], ["draw","calculation"],
                          ["draw","calculation","shop"], [*reordered, "shop"]):
                self.assertFalse(start(retry, paths)[1])
            for changes in (dict(python=False), dict(skills={"空弦": 2}), dict(model="L2")):
                self.assertFalse(start(retry, reordered, **changes)[1])

    async def test_table_preview_after_slow_turn_is_not_repeated_when_resuming(self):
        self.preview_attempted = asyncio.Event()
        ready = self.preview_attempted

        class Delayed(TracingProvider):
            async def request(self, *args, **kwargs):
                if len(self.requests) == 1:
                    await asyncio.wait_for(ready.wait(), 3)
                return await super().request(*args, **kwargs)

        code = """result=dict(cases=[dict(conditions={'预算':10,'单价':p},metric='可换券数',
                                       unit='张',value=10//p) for p in (2,3)])"""
        model = Delayed([call("calculate_python", code=code), TimeoutError(), reply("单价2点能换5张，3点能换3张。")])
        route = response(paths=["calculation"], depth="深入研究")
        router = TopicRouter(mode="model", model_primary=TracingProvider([route]*3))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, router=router, group_memory=self.db,
                        require_numeric_workflow=True, public_search=False)
        with patch("stronghold.research._COMPARISON_WAIT_S", .01):
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/ask 卫戍协议里假定10点预算，券单价2点和3点时各能换几张？")
                first = self.store.get(1)
                self.assertEqual(first.stage, "partial")
                persisted = first.plan["research"]["preview"]
                self.assertIn("预算 10", persisted)
                self.assertIn("可换券数", persisted)
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/resume -task T1")
                final = self.store.get(1)
                self.assertEqual(final.stage, "complete")
                self.assertEqual(final.plan["research"]["preview"], persisted)
        self.assertEqual(sum(m[-1]["data"]["text"].startswith("T1 · 初算") for m in self.sent), 1)
        self.assertEqual(len(model.requests), 3)

    async def test_resume_keeps_first_estimate_without_assuming_delivery_or_announcing_twice(self):
        self.preview_attempted = asyncio.Event()
        ready = self.preview_attempted

        def estimate(count):
            code = f"""v=100*(1-(4/5)**{count})
result=dict(initial=dict(conditions='抽{count}次',metric='至少一次',unit='%',value=v,
                         omitted='保底',next='核对其余档位'),
            cases=[dict(conditions={{'抽数':{count}}},metric='至少一次',unit='%',value=v)])"""
            return call("calculate_python", code=code)

        class Script(TracingProvider):
            async def request(self, *args, **kwargs):
                if len(self.requests) == 1:
                    await asyncio.wait_for(ready.wait(), 3)
                return await super().request(*args, **kwargs)

        model = Script([estimate(1), TimeoutError(), estimate(2), reply("从20%到36%，增加16个百分点。")])
        route = response(paths=["draw", "calculation"], depth="代表性研究")
        router = TopicRouter(mode="model", model_primary=TracingProvider([route] * 4))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, KnowledgeStore(), group_memory=self.db, allow_python=True, router=router,
                        require_numeric_workflow=True, public_search=False)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 假定五选一，等概率独立抽一次和两次，至少命中一次的概率差多少？")
            first = self.store.get(1)
            self.assertEqual(first.stage, "partial")
            original = first.plan["research"]["preview"]
            self.assertIn("20%", original)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/resume -task T1")
            final = self.store.get(1)
            self.assertEqual(final.stage, "complete")
        self.assertEqual(final.plan["research"]["preview"], original)
        self.assertEqual(sum(m[-1]["data"]["text"].startswith("T1 · 初算") for m in self.sent), 1)
        self.assertEqual(len(model.requests), 4)
        for r in model.requests[1:]:
            guide = r["instructions"] + " ".join(m["content"] for m in r["history"]
                                                  if m.get("role") in ("developer", "system"))
            self.assertIn(original, guide)
            self.assertNotIn("已发送的初答", guide)
        self.assertIn("16个百分点", self.last())

    async def test_same_version_only_and_no_restored_spending_approval(self):
        with tempfile.TemporaryDirectory() as tmp, patch("stronghold.task_context.source_version", return_value="v"):
            scope = SimpleNamespace(cells=[], grid_axes=[], conditions=SimpleNamespace(description=""))
            store = Mock(root=Path(tmp))

            def start(ticket, question):
                run = TaskRun(store, ticket)
                run.research = Research(run, AsyncMock(), AsyncMock())
                run.prepare(None, None, scope, {}, question, {}, {})
                return run

            first = start(SimpleNamespace(attempt=1, id=1, plan={}, version=""), "开局")
            previous = dict(preview="初算 · 本轮增加 7 点。", approved=True, programs=12, spent=240, samples=4)
            retry = SimpleNamespace(attempt=2, id=1, plan={"research":previous}, version=first.evidence.version)
            same = start(retry, "开局")
            self.assertIn(previous["preview"], same.research.guide())
            self.assertFalse(same.research.approved)
            self.assertFalse(json.loads(store.update.call_args.kwargs["plan"])["research"]["approved"])
            changed = start(retry, "残局").research
            self.assertFalse(changed.preview)
            self.assertEqual((changed.programs, changed.spent, changed.samples), (12, 240, 4))
            self.assertFalse(changed.approved)
            retry.version = "obsolete"
            self.assertFalse(start(retry, "开局").research.preview)
            retry.version = first.evidence.version
            previous["preview"] = "[CQ:at,qq=123]"
            self.assertFalse(start(retry, "开局").research.preview)

    async def test_program_limit_applies_across_restarts_and_decline_is_not_repeated(self):
        def batch(start, stop):
            return ModelTurn("", [ToolCall("calculate_python", json.dumps({"code": f"result={{'n':{i}}}"}),
                                           f"p{i}") for i in range(start, stop)], [])

        model = TracingProvider([batch(0, 9), TimeoutError(), batch(9, 14), TimeoutError(),
                                 batch(14, 15), reply("按现有结果收尾。"), reply("按现有结果收尾。")])
        route = response(paths=["calculation"])
        router = TopicRouter(mode="model", model_primary=TracingProvider([route] * 5))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), group_memory=self.db, allow_python=True, router=router,
                        battle_engine=BattleEngine(Path("."), Path("node")),
                        require_numeric_workflow=True, public_search=False)
        with patch("stronghold.assistant.calculate_python",
                   return_value={"execution":"isolated_python","result":{"n":1}}) as execute:
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/ask 假设每轮多领一块钱，分档算够钱要几轮")
                self.assertEqual(execute.call_count, 9)
                self.assertEqual(self.store.get(1).stage, "partial")
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/resume -task T1", wait=False)
                async with asyncio.timeout(4):
                    while not (match := re.search(r"confirm -id (\w+)", self.last())):
                        await asyncio.sleep(.01)
                self.assertEqual(execute.call_count, 12)
                await self.post("/decline -id " + match[1])
                self.assertEqual(self.store.get(1).stage, "partial")
                await self.post("/resume -task T1")
                self.assertEqual(execute.call_count, 12)
                self.assertEqual(sum("confirm -id" in str(m) for m in self.sent), 1)
                saved = self.store.get(1).plan["research"]
                self.assertTrue(saved["declined"])
                self.assertEqual(saved["programs"], 12)
