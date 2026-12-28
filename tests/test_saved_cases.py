"""Scoped recovery of dynamically added local calculations and long numerical grids."""

import json
import unittest
from unittest.mock import patch

from stronghold.assistant import Assistant
from stronghold.decision_context import compact_tool_result
from stronghold.model_paths import resume_tools
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from stronghold.task_context import read_cases, restored_view
from stronghold.tasks import encode
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def saved(rows, tables):
    result = dict(execution="isolated_python", result=dict(cases=rows))
    view = compact_tool_result("calculate_python", result)
    payload = encode(dict(view, note="尚需核对"))
    return json.loads(restored_view("calculate_python", result, payload, tables=tables))


def sample(n):
    return dict(conditions={"已过回合": n, "模型": "同局保留库存"}, metric="每轮期望增加",
                unit="点", value=n / 37, changed=bool(n % 2))


class SavedRows(unittest.TestCase):
    def test_local_tool_intersection_never_adds_disabled_or_external_sources(self):
        names = ["shop", "lookup", "not_configured", "calculate_python", "search_public_reference"]
        history = [(name, "{}", {}) for name in names]
        first = [{"name": "lookup", "mode": "default"}]
        choices = {"local": [{"name":"lookup"}, {"name":"shop"}, {"name":"extra"}]}
        self.assertEqual(resume_tools(first, history, choices), first + [{"name":"shop"}])

    def test_compression_keeps_exact_values_conditions_and_annotations(self):
        tables = {}
        rows = [sample(n) for n in range(45)]
        source = encode(rows)
        view = saved(rows, tables)
        self.assertFalse(tables)
        self.assertEqual(view["note"], "尚需核对")
        grid = view["result"]["cases"]
        self.assertEqual(grid["fixed"]["conditions.模型"], "同局保留库存")
        self.assertEqual(grid["columns"], ["conditions.已过回合", "value", "changed"])
        self.assertEqual(grid["rows"], [[n, n/37, bool(n%2)] for n in range(45)])
        self.assertEqual(encode(rows), source)

    def test_pages_include_every_cell_with_no_fabricated_or_repeated_edges(self):
        tables = {}
        first = saved([sample(n) for n in range(350)], tables)["cases"]
        self.assertEqual(first["total"], 350)
        self.assertIn("next_start", first)
        page, values = first, []
        while True:
            self.assertEqual(page["start"], len(values) + 1)
            values.extend(page["rows"])
            if "next_start" not in page:
                break
            chunk = read_cases(tables, encode(dict(table=first["table"], start=page["next_start"])))
            self.assertLessEqual(len(chunk), 6000)
            page = json.loads(chunk)
        self.assertEqual(values, [[n, n/37, bool(n%2)] for n in range(350)])
        for t, n in [(1,0), (1,-1), (1,351), (True,1), (1,True), (2,1)]:
            self.assertIn("error", json.loads(read_cases(tables, encode(dict(table=t, start=n)))))
        self.assertIn("error", json.loads(read_cases({}, '{"table":1,"start":1}')))
        self.assertIn("error", json.loads(read_cases(tables, '{"table":1,"start":1,"task":9}')))

    def test_inconsistent_shapes_are_read_as_original_rows(self):
        tables = {}
        data = [sample(n) for n in range(64)]
        data[-1]["conditions"]["更正"] = "补入一个变量"
        page = saved(data, tables)["cases"]
        self.assertEqual(page["rows"], data[:len(page["rows"])])
        last = read_cases(tables, encode(dict(table=page["table"], start=64)))
        self.assertEqual(json.loads(last)["rows"], data[-1:])


class ResumeAfterPathSelection(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_first_resumed_turn_keeps_unrounded_error_from_the_end_of_a_paged_result(self):
        code = """rows=[dict(conditions={'累计抽数':n}, metric='累计次数', value=n, unit='次') for n in range(1,151)]
rows.extend(dict(conditions={'样本量':150}, metric=k, value=v, unit='点')
            for k,v in [('净差', 1/7), ('配对标准误', 3/17)])
result=dict(cases=rows)"""
        model = TracingProvider([call("calculate_python", code=code), TimeoutError(), reply("选甲更稳。")])
        router = TopicRouter(mode="model", model_primary=TracingProvider(
            [response(paths=["calculation"], depth="深入研究")]*2))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, KnowledgeStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 卫戍协议假设比较两种补给，列出累计次数和净差，报配对标准误。")
            self.assertIn("配对标准误", self.last())
        with patch("stronghold.assistant.calculate_python", side_effect=AssertionError("勿重复抽样")):
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/resume -task T1")
                self.assertIn("配对标准误", self.last())
        restored = str(model.requests[2]["history"])
        for label in ("read_saved_cases", "抽样原值", str(1/7), str(3/17)):
            self.assertIn(label, restored)

    async def test_repeated_program_disagreement_survives_timeout_and_read_only_review(self):
        def batch(n):
            return dict(execution="isolated_python", result=dict(cases=[
                dict(conditions={"抽数":2000}, metric="样本命中率", unit="%", value=n),
                dict(conditions={"抽法":"独立"}, metric="设定命中率", unit="%", value=40)]))
        caller = call("calculate_python", code="result=simulate()")
        answer = reply("两组样本存在差异，设定概率为40%。")
        model = TracingProvider([caller, caller, TimeoutError(), answer, answer])
        router = TopicRouter(mode="model", model_primary=TracingProvider(
            [response(paths=["calculation"], depth="深入研究")]*3))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, KnowledgeStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True)
        with patch("stronghold.assistant.calculate_python", side_effect=[batch(39.4), batch(40.6)]) as execute:
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/ask 卫戍协议假设独立抽取，每次命中率40%，做两批各2000次的模拟，看实际波动。")
                self.assertEqual(self.store.get(1).stage, "partial")
                self.assertIn("同一条件下出现不同结果", self.last())
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/resume -task T1")
                restored = str(model.requests[3]["history"])
                for token in ("39.4", "40.6", "同一条件下出现不同结果"):
                    self.assertIn(token, restored)
                self.assertEqual(self.store.get(1).stage, "complete")
            async with self.service(bot.answer, research=True, memory=bot):
                for version in (1, 2):
                    await self.post(f"/appendix -task T1 -v {version}", user=durable.MEMBER+1)
                    self.assertIn("设定命中率", self.last())
                    self.assertIn("同一条件下出现不同结果", self.last())
                    self.assertNotIn("39.4", self.last())
                    self.assertNotIn("40.6", self.last())
            self.assertEqual(execute.call_count, 2)
            self.assertEqual(len(model.requests), 4)

    async def check_restored_contrast(self, disputed):
        first = """row=dict(conditions={'预算':117,'手续费':'暂忽略'},metric='折算份数',value=117/7,unit='份')
result=dict(cases=[row],initial=dict(row,conditions='忽略费用',omitted='手续费',next='计入固定费用'))"""
        later = f"""result=dict(cases=[dict(conditions={{'预算':i,'手续费':'暂忽略' if {disputed} and i==117 else '扣2点'}},
    metric='折算份数',value=(i-2)/7,unit='份',含税价=i/13) for i in range(3,121)])"""
        answer = reply("显示扣费后的折算份数。")
        model = TracingProvider([call("calculate_python", code=first), call("calculate_python", code=later),
                                 TimeoutError(), answer])
        route = response(paths=["calculation"], depth="深入研究")
        router = TopicRouter(mode="model", model_primary=TracingProvider([route]*3))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, KnowledgeStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 卫戍协议里假定每份7点，3到120点都算扣2点费用后折合多少份，重点比较117点时的差别。")
            self.assertEqual(self.store.get(1).stage, "partial")
            partial = self.last()
            self.assertIn("预算 117", partial)
            self.assertIn("/resume -task T1", partial)
            self.assertEqual("同一条件下出现不同结果" in partial, disputed)
            self.assertEqual("比初算低" in partial, not disputed)
            self.assertEqual("16.4286" in partial, not disputed)
        with patch("stronghold.assistant.calculate_python", side_effect=AssertionError("无需重算")):
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/resume -task T1")
        self.assertEqual(len(model.requests), 4)
        restored = str(model.requests[3]["history"])
        self.assertIn("read_saved_cases", restored)
        self.assertEqual("同一条件下出现不同结果" in restored, disputed)
        self.assertEqual("比初算低" in restored, not disputed)
        self.assertEqual(str(115 / 7) in restored, not disputed)
        self.assertIn("预算 117", restored)
        self.assertNotIn(str(116 / 7), restored)

    async def test_overflow_table_keeps_the_exact_comparison_for_the_first_resumed_turn(self):
        await self.check_restored_contrast(False)

    async def test_overflow_table_keeps_the_conflict_without_quoting_an_unverified_value(self):
        await self.check_restored_contrast(True)

    async def test_restored_distribution_and_reading_late_rows_need_no_recalculation(self):
        code = """r=inputs['pool_results'][-1]
w=r['tier_size_weights_if_retained']
cases=[]
for i in range(1,121):
    p=sum(t*(1-(1-1/int(n))**i) for n,t in w.items())/sum(w.values())
    cases.append(dict(conditions={'抽取次数':i,'范围':'留池且每次等概率有放回抽取'},metric='至少一次',unit='%',value=p*100))
result={'cases':cases}"""
        model = TracingProvider([call("choose_paths", paths=["shop"]),
                                 call("calculate_shop_odds", operator="佩佩", level=4, banned_covenants=[], rows=0),
                                 call("calculate_python", code=code), TimeoutError(),
                                 call("read_saved_cases", table=1, start=119),
                                 reply("按假定条件算完。"), reply("按假定条件算完。")])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["lookup"])]*3))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, KnowledgeStore(), allow_python=True, public_search=False,
                        router=router, group_memory=self.db, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 同一局佩佩已在池，每次等概率有放回抽一位五阶，1到120次各有多大概率见到？")
            self.assertEqual(self.store.get(1).stage, "partial")
            self.assertNotIn("read_saved_cases", {t["name"] for t in model.requests[0]["tools"]})
            self.assertNotIn("calculate_shop_odds", {t["name"] for t in model.requests[0]["tools"]})
        with patch("stronghold.assistant.calculate_python", side_effect=AssertionError("无需重跑")):
            async with self.service(bot.answer, research=True, memory=bot):
                await self.post("/resume -task T1")
        first = model.requests[4]
        self.assertIn("tier_size_weights_if_retained", str(first["history"]))
        self.assertTrue({"calculate_shop_odds","read_saved_cases"} <= {t["name"] for t in first["tools"]})
        page = json.loads(model.requests[5]["history"][-1]["output"])
        self.assertEqual([r[0] for r in page["rows"]], [119,120])
        self.assertLess(page["rows"][0][1], page["rows"][1][1])

    async def check_shop_reallocation(self, *, images=False, timeout=False):
        import hashlib
        import httpx
        from stronghold.report_snapshot import load_report
        original = self.bridge
        def bridge(request):
            if request.url.path == "/get_msg":
                ident = int(json.loads(request.content)["message_id"])
                self.assertEqual(self.sent[ident - 101][0]["type"], "image")
                filename = hashlib.md5(b"image", usedforsecurity=False).hexdigest() + ".png"
                msg = dict(message_id=ident, group_id=durable.GROUP, sender=dict(user_id=durable.BOT),
                           message=[dict(type="image", data=dict(file=filename))])
                return httpx.Response(200, json=dict(retcode=0, data=msg))
            return original(request)
        self.bridge = bridge
        first = call("calculate_shop_odds", operator="薇薇安娜", level=5, banned_covenants=[],
                     rows_by_level={"5": 9, "6": 12}, missed_rows=3)
        program = """t=inputs['pool_results'][-1]['joint_rows']
a,b=t['rates']
cases=[]
for n in range(22):
    v=sum(w*(1-(1-a[i])**n*(1-b[j])**(21-n)) for i,j,w in t['weights'])
    cases.append(dict(conditions={'五本':n,'六本':21-n},metric='至少见一次',unit='%',value=100*v))
result=dict(cases=cases)"""
        answer = reply("五本前3排未中，后续五本9排、六本12排为42.76%，要超过43%，至少在五本刷12排。")
        model = TracingProvider([first, TimeoutError(), call("calculate_python", code=program),
                                 TimeoutError() if timeout else answer, answer])
        route = response(paths=["shop","calculation"], profile="decision", depth="代表性研究")
        router = TopicRouter(mode="model", model_primary=TracingProvider([route]*3))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, KnowledgeStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot, render_images=images):
            await self.post("/ask 终极模拟五本前3排没见薇薇安娜。满库存，禁用未知。接着在五本刷9排，升六本后再看12排。"
                            "允许重分后面的21排，至少在五本刷几排才能超过43%？每种分配都算给我看。")
            self.assertEqual(self.store.get(1).stage, "partial")
            self.assertIn("42.76%", self.last())
        with patch("stronghold.qq._render_reply", return_value=durable._ReplyImages([b"image"])) as render:
            with patch("stronghold.assistant.calculate_shop_odds", side_effect=AssertionError("不应重查商店")):
                async with self.service(bot.answer, research=True, memory=bot, render_images=images):
                    await self.post("/resume -task T1")
                    t = self.store.get(1)
                    self.assertEqual(t.stage, "partial" if timeout else "complete")
                    current = self.store.report(t)["snapshot"]
                    self.assertIn("/appendix -task T1 -v 2", current["footer"])
                    saved, _ = load_report(current["report"])
                    rows = saved.components["calculated-cases"]["rows"]
                    self.assertEqual(len(rows), 22)
                    self.assertEqual([int(r[0]) for r in rows if float(r[2]) > 43], list(range(12, 22)))
                    self.assertNotIn('"weights":[[', str(model.requests[2]["history"]))
                    calls = len(model.requests)
                    await self.post("/appendix -task T1 -v 2", user=durable.MEMBER+1)
                    if images:
                        self.assertTrue(render.call_args.kwargs["details"])
                        self.assertEqual(render.call_args.args[0].components["calculated-cases"]["rows"], rows)
                    else:
                        self.assertIn("12 / 9 / 43.031", self.last())
                        self.assertEqual("原题未完成" in self.last(), timeout)
                    self.assertEqual(len(model.requests), calls)

    async def test_reallocated_rows_survive_a_shop_summary_and_a_restart(self):
        await self.check_shop_reallocation()

    async def test_reallocated_rows_in_partial_image_appendix(self):
        await self.check_shop_reallocation(images=True, timeout=True)

    async def test_reallocated_rows_in_complete_image_appendix(self):
        await self.check_shop_reallocation(images=True)
