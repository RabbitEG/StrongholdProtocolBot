"""Synthetic group conversations, no QQ or public model network."""
import asyncio
import unittest

from tests import test_task_qq as durable
from tests.test_qq import MEMBER


class ResearchQQ(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last
    poke = durable.DurableQQTest.poke

    async def test_a_missing_literal_does_not_stop_work_and_units_select_the_right_task(self):
        from stronghold.battle_inputs import BattleInputs
        gate, started = asyncio.Event(), asyncio.Queue()
        async def answer(q, g, a):
            started.put_nowait(q)
            await gate.wait()
            return "完成"
        async with self.service(answer, research=True):
            try:
                await self.post("/ask 四本平均几排见到华法琳？", wait=False)
                await asyncio.wait_for(started.get(), 2)
                await self.post("/ask 把400改成500", wait=False)
                self.assertIn("没找到 400", self.last())
                self.assertIsNone(self.store.get(2))
                for q in ("80谢110维", "对固定靶打80秒"):
                    await self.post("/ask " + q, wait=False)
                    await asyncio.wait_for(started.get(), 2)
                await self.post("/ask T2：把90层改成120层", wait=False)
                self.assertIn("原任务继续", self.last())
                await self.post("/ask 把80改成120", wait=False)
                self.assertIn("请指定", self.last())
                self.assertIsNone(self.store.get(4))
                await self.post("/ask 把80层改成120层", wait=False)
                q = await asyncio.wait_for(started.get(), 2)
                self.assertEqual(BattleInputs.parse(q).layers, {"谢拉格": (120, None), "维多利亚": (110, None)})
                self.assertEqual(self.store.get(2).stage, "cancelled")
                self.assertTrue(all(self.store.get(i).active for i in (1, 3, 4)))
            finally:
                gate.set()
                await asyncio.wait_for(self.queue.join(), 5)

    async def test_edit_takes_the_original_slot_and_commits_before_the_notice(self):
        first, revised, notice, release = (asyncio.Event() for _ in range(4))
        bridge = self.bridge
        async def delayed(req):
            if "T1 已停止" in req.content.decode():
                notice.set()
                await release.wait()
            return bridge(req)
        self.bridge = delayed
        async def answer(q, g, a):
            if "最新修改" in q:
                revised.set()
                return "新条件的答案"
            first.set()
            await release.wait()
            return "旧条件的答案"
        async with self.service(answer, research=True, max_pending=1):
            try:
                await self.post("/ask 前90秒整队伤害", wait=False)
                await asyncio.wait_for(first.wait(), 2)
                await asyncio.wait_for(self.post("/ask T1 把90秒改成45秒", wait=False), 2)
                await asyncio.wait_for(notice.wait(), 2)
                self.assertEqual(self.store.get(1).stage, "cancelled")
                self.assertIn("45秒", self.store.get(2).question)
                await asyncio.wait_for(revised.wait(), 2)
            finally:
                release.set()
                await asyncio.wait_for(self.queue.join(), 5)
        self.assertEqual(self.store.get(2).stage, "complete")
        self.assertEqual(str(self.sent).count("新条件的答案"), 1)
        self.assertNotIn("旧条件的答案", str(self.sent))

    async def test_named_level_edit_only_interrupts_the_unique_old_point(self):
        from stronghold.conversion_analysis import requested_conversion_layers
        gate, started = asyncio.Event(), asyncio.Queue()

        async def answer(q, g, a):
            started.put_nowait(q)
            await gate.wait()
            return "本地完成"

        async with self.service(answer, research=True):
            try:
                for i, q in enumerate(("六叙400层，副约各90层，转谢还是转维？", "那700叙呢？",
                                       "六维400层时贝洛内的伤害")):
                    await self.post("/ask " + q, user=MEMBER+i, wait=False)
                    await asyncio.wait_for(started.get(), 2)
                edit = "前面的 400 叙不算了，改成 500，保留 700。"
                await self.post("/ask " + edit, user=MEMBER+1, wait=False)
                self.assertIn("T1", self.last())
                self.assertIn("confirm -id", self.last())
                self.assertTrue(self.store.get(1).active)
                await self.post("/ask " + edit, wait=False)
                q = await asyncio.wait_for(started.get(), 2)
                self.assertEqual(requested_conversion_layers(q), {"叙拉古": 500, "谢拉格": 90, "维多利亚": 90})
                self.assertEqual(self.store.get(1).stage, "cancelled")
                self.assertTrue(all(self.store.get(i).active for i in (2,3,4)))
            finally:
                gate.set()
                await asyncio.wait_for(self.queue.join(), 5)
        self.assertTrue(all(self.store.get(i).stage == "complete" for i in (2,3,4)))

    async def test_an_edit_before_the_preview_receipt_cannot_cancel_or_launch_another_calculation(self):
        from stronghold.conversion_analysis import compare_secondary_conversion, boundary_text
        from stronghold.task_context import current_run
        gate, entered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        bridge = self.bridge
        async def controlled(req):
            if "T1 · 初算" in req.content.decode():
                entered.set()
                await release.wait()
            return bridge(req)
        self.bridge = controlled
        async def answer(q, g, a):
            if "最新修改" not in q:
                sample = compare_secondary_conversion(primary_layers=400)
                await current_run().research.announce(boundary_text(sample), measurement=sample)
                await gate.wait()
            return "完成"
        async with self.service(answer, research=True):
            try:
                await self.post("/ask 叙转谢还是转维？", wait=False)
                await asyncio.wait_for(entered.wait(), 2)
                edit = "/ask 前面的400叙不算了，改成500，保留700。"
                await self.post(edit, wait=False)
                self.assertIn("原任务继续", self.last())
                self.assertTrue(self.store.get(1).active)
                self.assertIsNone(self.store.get(2))
                release.set()
                async with asyncio.timeout(3):
                    while not self.last().startswith("T1 · 初算"):
                        await asyncio.sleep(.01)
                    mid = str(100 + len(self.sent))
                    while not self.store.resolve("", mid, str(MEMBER), True):
                        await asyncio.sleep(.01)
                    await asyncio.sleep(.01)
                await self.post(edit, wait=False)
                self.assertEqual(self.store.get(1).stage, "cancelled")
                self.assertIn("最新修改", self.store.get(2).question)
            finally:
                release.set()
                gate.set()
                await asyncio.wait_for(self.queue.join(), 5)

    async def test_named_replacement_does_not_stop_the_only_unrelated_task_or_a_duplicate(self):
        gate = asyncio.Event()
        async def answer(q, g, a):
            await gate.wait()
            return "完成"

        async with self.service(answer, research=True):
            try:
                await self.post("/ask 那700叙呢？", wait=False)
                await self.post("/ask T1 把400叙改成500叙", wait=False)
                self.assertIn("原任务继续", self.last())
                self.assertTrue(self.store.get(1).active)
                await self.post("/ask 前面的400叙不算了，改成500，保留700。", wait=False)
                self.assertTrue(self.store.get(1).active)
                for user in (MEMBER, MEMBER+1):
                    await self.post("/ask 六叙400层对固定靶打45秒", user=user, wait=False)
                await self.post("/ask 把400叙改成500叙", wait=False)
                self.assertIn("请指定", self.last())
                self.assertTrue(all(self.store.get(i).active for i in (1,3,4)))
            finally:
                gate.set()
                await asyncio.wait_for(self.queue.join(), 5)

    async def test_final_only_still_accepts_explicit_status_and_requires_scope_consent(self):
        import re
        from unittest.mock import patch
        from stronghold.task_context import current_run
        ready, proceed = asyncio.Event(), asyncio.Event()
        async def answer(q, g, a):
            study = current_run().research
            await study.announce('初算 · 这是可选的阶段消息')
            ready.set()
            await proceed.wait()
            allowed = await study.expand('再测一批')
            return '允许扩大' if allowed else '不扩大，以下为已算结果'

        with patch('stronghold.qq._AUTO_POKE_SECONDS', .02):
            async with self.service(answer, research=True):
                try:
                    await self.post('/ask 测试战斗，请只发终稿', wait=False)
                    await asyncio.wait_for(ready.wait(), 2)
                    await asyncio.sleep(.08)
                    self.assertEqual(len(self.sent), 1)
                    await self.poke()
                    self.assertIn('测试战斗', self.last())
                    proceed.set()
                    async with asyncio.timeout(2):
                        while 'confirm -id' not in self.last():
                            await asyncio.sleep(.01)
                    code = re.search(r'confirm -id (\w+)', self.last())[1]
                    await self.post('/decline -id ' + code)
                    self.assertIn('不扩大，以下为已算结果', self.last())
                    self.assertNotIn('这是可选的阶段消息', str(self.sent))
                finally:
                    proceed.set()

    async def test_wrong_preview_units_leave_room_for_the_corrected_result(self):
        from stronghold.assistant import Assistant
        from stronghold.routing import TopicRouter
        from tests.test_assistant import SampleStore, TracingProvider
        from tests.test_metric_routing import call, reply
        from tests.test_route_paths import response

        def estimate(value):
            code = f"""v=100*(1-(2/3)**3)
row=dict(conditions={{'次数':3,'规则':'等概率三选一'}},metric='命中至少一次',unit='%',value=v)
result=dict(cases=[row],initial=dict(conditions='抽三次',metric='命中至少一次',unit='%',value={value},
            omitted='保底',next='核对各档'))"""
            return call("calculate_python", code=code)

        model = TracingProvider([estimate("v/100"), estimate("v"), reply("三次至少命中一次约 70.37%。")])
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["draw", "calculation"], depth="代表性研究")]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 卫戍协议，假设每次三选一有放回独立等概率，抽三次至少命中一次的概率？")
            preview = self.store.get(1).plan["research"]["preview"]
            self.assertIn("70.3704%", preview)
            self.assertIn("等概率三选一", preview)
            self.assertEqual(len(model.requests), 3)

    async def test_conversion_preview_and_retrieved_report_follow_the_requested_layers(self):
        import hashlib
        import httpx
        import json
        from unittest.mock import patch
        from stronghold.assistant import Assistant
        from stronghold.report_snapshot import load_report
        from stronghold.routing import TopicRouter
        from tests.test_assistant import SampleStore, TracingProvider
        from tests.test_metric_routing import call, reply
        from tests.test_route_paths import response

        name = "compare_secondary_conversion"
        preview_received = asyncio.Event()

        class Script(TracingProvider):
            async def request(self, *args, **kwargs):
                if len(self.requests) == 4:
                    await asyncio.wait_for(preview_received.wait(), 3)
                return await super().request(*args, **kwargs)

        provider = Script([
            call(name, victoria_layers=60), reply("维多利亚 80 层时，贝洛内示例的持平点是 49%。"),
            call(name, victoria_layers=80), call(name, victoria_layers=120, baseline_damage=1000),
            reply("维多利亚 80 层时，贝洛内示例的持平点是 64.04%。"),
        ])
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["conversion", "calculation"], profile="decision", depth="代表性研究")]))
        self.addAsyncCleanup(router.aclose)
        app = Assistant(provider, SampleStore(), router=router, group_memory=self.db, public_search=False)
        default_bridge = self.bridge

        def with_readback(request):
            if request.url.path != "/get_msg":
                response = default_bridge(request)
                if request.url.path == "/send_group_msg" and self.sent[-1][-1]["type"] == "image":
                    preview_received.set()
                return response
            mid = json.loads(request.content)["message_id"]
            self.assertEqual(self.sent[mid - 101][-1]["type"], "image")
            digest = hashlib.md5(b"png", usedforsecurity=False).hexdigest()
            message = dict(message_id=mid, group_id=durable.GROUP, sender={"user_id": durable.BOT},
                           message=[dict(type="image", data=dict(file=digest + ".png"))])
            return httpx.Response(200, json={"retcode": 0, "data": message})
        self.bridge = with_readback
        with (patch("stronghold.qq._render_reply", return_value=durable._ReplyImages([b"png"])) as render,
              patch("stronghold.qq.render_report", return_value=b"preview") as card):
            async with self.service(app.answer, research=True, render_images=True, memory=app):
                await self.post("/ask 六叙转谢还是转维？维多利亚改成80层，按贝洛内示例算持平点。")
                ticket = self.store.get(1)
                self.assertEqual(ticket.stage, "complete")
                preview = ticket.plan["research"]["preview"]
                self.assertIn("64.04%", preview)
                self.assertNotIn("49.00%", preview)
                card.assert_called_once()
                self.assertIn(preview, card.call_args.args[0])
                self.assertEqual(sum(msg[-1]["type"] == "image" for msg in self.sent), 2)
                report, charts = load_report(self.store.report(ticket)["snapshot"]["report"])
                self.assertIn("80 层", report.components["secondary-conversion"]["title"])
                self.assertEqual(len(charts), 2)
                self.assertTrue(all("80 层" in chart.note for chart in charts))
                self.assertEqual(sum(c.get("appendix", False) for c in report.components.values()), 2)
                self.assertIn("维多利亚 60 层", provider.requests[2]["instructions"])
                await self.post("/appendix -task T1 -v 1", user=MEMBER + 1)
                self.assertTrue(render.call_args.kwargs["details"])
                self.assertEqual(render.call_args.args[0].components, report.components)
                self.assertEqual(len(provider.requests), 5)

    async def test_new_questions_never_replace_or_propose_edits_to_running_jobs(self):
        gate, started = asyncio.Event(), asyncio.Event()
        async def answer(q, g, a, **options):
            if not started.is_set():
                started.set()
                await gate.wait()
            return '完成的答案'
        async with self.service(answer, research=True):
            try:
                await self.post('/ask -ban GCSF 原题算90秒伤害', wait=False)
                await asyncio.wait_for(started.wait(), 2)
                cases = [('/ask -new 把副约换成维多利亚，算启动时间', MEMBER, 101),
                         ('/ask 另起一题，换成辅助职业计算攻击间隔', MEMBER, None),
                         ('/ask 新问题：装备改用狙击镜算启动', MEMBER+1, None),
                         ('/ask -new 换成四本计算平均开销', MEMBER+1, 101),
                         ('/ask 答复 #35，把窗口改成20秒', MEMBER, None),
                         ('/ask T1 问答＃４５ 改用全新方案', MEMBER, None)]
                for i, (cmd, user, quote) in enumerate(cases, 2):
                    await self.post(cmd, user=user, quote=quote, wait=False)
                    self.assertIsNotNone(self.store.get(i), cmd)
                    async with asyncio.timeout(2):
                        while self.store.get(i).active:
                            await asyncio.sleep(.01)
                    new = self.store.get(i)
                    self.assertEqual(new.stage, 'complete')
                    self.assertNotIn('原题', new.question)
                    self.assertFalse(new.ban_code)
                    self.assertTrue(self.store.get(1).active)
                self.assertNotIn('/confirm', str(self.sent))
            finally:
                gate.set()
                await asyncio.wait_for(self.queue.join(), 5)
            self.assertEqual(self.store.get(1).stage, 'complete')

    async def test_other_question_finishes_during_research(self):
        gate, started, other = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def answer(q, g, a):
            if '转职' in q:
                started.set()
                await gate.wait()
            else:
                other.set()
            return '完成的答案'
        async with self.service(answer, research=True):
            try:
                await self.post('/ask 研究转职', wait=False)
                await asyncio.wait_for(started.wait(), 1)
                await self.post('/ask 商店刷新概率', user=MEMBER+1, wait=False)
                await asyncio.wait_for(other.wait(), 1)
                while self.store.get(2).active:
                    await asyncio.sleep(.01)
                self.assertTrue(self.store.get(1).active)
            finally:
                gate.set()
                await self.queue.join()

    async def test_approved_change_by_quoted_preview_rechecks_the_new_value(self):
        import re
        from stronghold.assistant import Assistant
        from stronghold.routing import TopicRouter
        from stronghold.task_context import current_run
        from tests.test_assistant import SampleStore, TracingProvider
        from tests.test_metric_routing import call, reply
        from tests.test_route_paths import response

        model = TracingProvider([
            call("compare_secondary_conversion", victoria_layers=80), reply("维多利亚80层时约在64.04%持平。"),
            call("compare_secondary_conversion", victoria_layers=120), reply("维多利亚120层时约在94.12%持平。"),
        ])
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["conversion", "calculation"], profile="decision", depth="代表性研究")]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), router=router, group_memory=self.db, public_search=False)
        gate = asyncio.Event()

        async def answer(q, g, u, **options):
            if "最新修改" in q:
                return await bot.answer(q, g, u, **options)
            await current_run().research.announce("初算 · 维多利亚80层时约在64.04%持平。")
            await gate.wait()
            return "原题终稿"

        async with self.service(answer, research=True):
            try:
                await self.post("/ask 叙转谢还是转维，谢拉格100层、维多利亚80层，按贝洛内示例。", wait=False)
                async with asyncio.timeout(3):
                    while not self.sent or not self.last().startswith("T1 · 初算"):
                        await asyncio.sleep(.01)
                await self.post("/ask 把维多利亚改成120层，其余不变", user=MEMBER+1,
                                quote=100+len(self.sent), wait=False)
                code = re.search(r"confirm -id (\w+)", self.last())[1]
                self.assertTrue(self.store.get(1).active)
                await self.post("/confirm -id " + code)
                self.assertEqual(self.store.get(1).stage, "cancelled")
                current = self.store.get(2)
                self.assertIn("94.12%", current.plan["research"]["preview"])
                self.assertNotIn("64.04%", current.plan["research"]["preview"])
                self.assertIn("94.12%", self.last())
                self.assertEqual(len(model.requests), 4)
            finally:
                gate.set()

    async def test_confirm_change_once_and_scope(self):
        import re
        gate, running = asyncio.Event(), asyncio.Event()
        async def answer(q, g, a):
            if '最新修改' not in q:
                running.set()
                await gate.wait()
            return '新答案'
        async with self.service(answer, research=True):
            async def propose():
                await self.post('/ask -ban MNAV 把400改成500', user=MEMBER+1, wait=False)
                self.assertIn('MNAV', self.last())
                return re.search(r'confirm -id (\w+)',self.last())[1]
            try:
                await self.post('/ask -ban GCSF 研究转职400', wait=False)
                await asyncio.wait_for(running.wait(), 1)
                await self.post('/ask 别停，继续算', wait=False)
                code = await propose()
                await self.post('/confirm -id '+code, user=MEMBER+1,wait=False)
                self.assertIn('失效',self.last())
                await self.post('/decline -id '+code, wait=False)
                self.assertIn('拒绝',self.last())
                self.assertTrue(self.store.get(1).active)
                code = await propose()
                await self.post('/confirm -id '+code)
                self.assertEqual(self.store.get(1).stage, 'cancelled')
                self.assertIn('500',self.store.get(2).question)
                self.assertEqual(self.store.get(1).ban_code, 'GCSF')
                self.assertEqual(self.store.get(2).ban_code, 'MNAV')
                await self.post('/confirm -id '+code)
                self.assertIn('失效',self.last())
                self.assertIsNone(self.store.get(3))
            finally:
                gate.set()
                await self.queue.join()

    async def test_veto_and_comparison_leave_active_research_alone(self):
        gate, running = asyncio.Event(), asyncio.Event()
        calls = []
        async def answer(q, g, a):
            calls.append(q)
            if len(calls) == 1:
                running.set()
                await gate.wait()
            return '计算完毕'
        async with self.service(answer, research=True):
            try:
                await self.post('/ask 计算90秒总伤', wait=False)
                await asyncio.wait_for(running.wait(), 2)
                for q in ['别把90秒改成45秒', '我没说要把90秒改为60秒', '不要再换成30秒']:
                    await self.post('/ask ' + q, wait=False)
                    self.assertTrue(self.store.get(1).active, q)
                    self.assertIsNone(self.store.get(2), q)
                self.assertEqual(len(calls), 1)
                await self.post('/ask 把90秒改成45秒前后各算一下', wait=False)
                async with asyncio.timeout(2):
                    while self.store.get(2).active:
                        await asyncio.sleep(.01)
                self.assertEqual(self.store.get(2).stage, 'complete')
                self.assertTrue(self.store.get(1).active)
                self.assertEqual(len(calls), 2)
                self.assertNotIn('/confirm', str(self.sent))
            finally:
                gate.set()
                await asyncio.wait_for(self.queue.join(), 5)
            self.assertEqual(self.store.get(1).stage, 'complete')

    async def test_disambiguate_equal_numbers_before_cancelling_or_requesting_consent(self):
        import re
        from stronghold.battle_inputs import BattleInputs
        gate, started = asyncio.Event(), asyncio.Event()
        async def answer(q, g, a):
            if not started.is_set():
                started.set()
                await gate.wait()
            return '已完成'
        async with self.service(answer, research=True):
            try:
                await self.post('/ask 六叙400层，打防御400的固定靶，打30秒', wait=False)
                await asyncio.wait_for(started.wait(), 2)
                for author in (MEMBER, MEMBER + 1):
                    await self.post('/ask T1 刚才说错了，把 400 改成 700', user=author, wait=False)
                    self.assertIn('多处 400', self.last())
                    self.assertNotIn('/confirm', self.last())
                    self.assertTrue(self.store.get(1).active)
                    self.assertIsNone(self.store.get(2))
                await self.post('/ask 把400层改成700层', user=MEMBER + 1, wait=False)
                code = re.search(r'confirm -id (\w+)', self.last())[1]
                self.assertTrue(self.store.get(1).active)
                await self.post('/confirm -id ' + code)
                self.assertEqual(self.store.get(1).stage, 'cancelled')
                q = self.store.get(2).question
                self.assertIn('六叙400层', q)
                self.assertIn('把400层改成700层', q)
                i = BattleInputs.parse(q)
                self.assertEqual((i.layers['叙拉古'], i.defense, i.time), ((700, 6), 400, (30, False)))
            finally:
                gate.set()
                await self.queue.join()

    async def test_solo(self):
        async with self.service(research=True):
            await self.post('/solo -on')
            await self.post('/ask 我的个人问题')
            await self.post('/solo -off')
            await self.post('/ask 第二题')
            await self.post('/solo -on')
            await self.post('/ask 回到原来')
            one,two,three = [self.store.get(i) for i in range(1,4)]
            self.assertEqual(one.context_number,three.context_number)
            self.assertLess(one.context_number,0)
            self.assertGreater(two.context_number,0)
            self.assertIsNone(self.store.resolve('T1',None,str(MEMBER+1),True))

    def test_stop_semantics(self):
        from stronghold.discussions import intent
        for q in ['先停','取消刚才那个','别算了','把T1停掉']:
            self.assertEqual(intent(q),'stop',q)
        for q in ['那700叙呢','那改成700呢','不算小兵','不要改成700','停止攻击条件是什么',
                  '改成45秒，原题也保留', '改变时间窗，从30秒改成60秒有什么区别',
                  '把90秒改到45秒有必要吗', '若换成狙击镜会更好吗', '改成700，分 别 算',
                  '原题别停，另开一题换成60秒', '把90秒改为45秒，两组并排展示']:
            self.assertEqual(intent(q),'ask',q)
        for q in ['不算小兵，改看领袖', '法抗改成20，保留原来的防御', '把窗口从90秒改到45秒',
                  '两个窗口都改成40秒', '防御法抗分别改成350和20', '刚才说错了，把 400 改成 700']:
            self.assertEqual(intent(q),'edit',q)
        for q in ['别把维多利亚80层改成120层', '法抗别再改成50', '维多利亚不要从80层改成120层',
                  '没让你改成600', '不想改成600', '不要再改成600']:
            self.assertEqual(intent(q),'continue',q)

    async def test_expires_and_explicit_abort_no_late_answer(self):
        import re
        from unittest.mock import patch
        started = asyncio.Event()
        async def answer(q,g,u):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return '迟到的答复'
        async with self.service(answer, research=True):
            await self.post('/ask 研究转职',wait=False)
            await asyncio.wait_for(started.wait(),1)
            await self.post('/ask 取消刚才那个',user=MEMBER+1,wait=False)
            code = re.search(r'confirm -id (\w+)',self.last())[1]
            with patch("stronghold.discussions.monotonic",return_value=10**12):
                await self.post('/confirm -id '+code,wait=False)
            self.assertTrue(self.store.get(1).active)
            await self.post('/ask 先停')
            self.assertEqual(self.store.get(1).stage,'cancelled')
            self.assertNotIn('迟到的答复',str(self.sent))
            self.assertFalse(self.store.interrupted())

    async def test_large_experiment_parks_while_other_jobs_run(self):
        import re
        from unittest.mock import patch
        from stronghold.research import check_scale
        answers = []
        async def answer(q,g,u):
            if q == "大题":
                await asyncio.to_thread(check_scale,15)
            answers.append(q)
            return '完成的答案'
        async with self.service(answer,research=True):
            with patch.dict('os.environ',STRONGHOLD_CONFIRM_SIM_SECONDS="1000"):
                await self.post('/ask 大题',wait=False)
                async with asyncio.timeout(2):
                    while not self.sent or "confirm -id" not in self.last():
                        await asyncio.sleep(.01)
                code = re.search(r'confirm -id (\w+)',self.last())[1]
                await self.post('/ask 小题', user=MEMBER+1,wait=False)
                async with asyncio.timeout(2):
                    while not answers:
                        await asyncio.sleep(.01)
                self.assertEqual(answers,["小题"])
                await self.post('/confirm -id '+code)
                self.assertEqual(answers,["小题","大题"])

    async def test_appendix_is_read_only(self):
        from stronghold.report_layout import Report
        from stronghold.report_snapshot import dump_report
        from stronghold.group_commands import GroupCommand
        from types import SimpleNamespace
        from unittest.mock import patch
        job = SimpleNamespace(message_id=150,user_id=str(MEMBER),command=GroupCommand("ask","比较"),
                              reply_message_id=None,pause_revision=(0,0))
        ticket = self.store.admit(job)
        self.store.begin(ticket.id,{})
        for index in [1,2]:
            report = Report(title=f"第{index}版",components={'t':dict(kind="table",title="伤害",headers=["技能","伤害"],rows=[["S1",index]])})
            self.store.publish(1,None,True,dict(answer="结果",report=dump_report(report,[]),footer=""))
            self.store.update(1,stage="complete")
        self.store.bind(1,201)
        with patch("stronghold.qq._render_reply",return_value=durable._ReplyImages([b'png'])) as render:
            async with self.service(research=True):
                await self.post('/appendix -task T1 -v 1',user=MEMBER+1)
                self.assertEqual(render.call_args.args[0].title,'第1版')
                await self.post('/appendix',quote=201)
                self.assertEqual(render.call_args.args[0].title,'第2版')
                await self.post('/appendix -task T1 -v 3')
                self.assertIn("暂时没有",self.last())
                self.assertEqual(self.store.get(1).generation,2)
                self.assertFalse(self.calls)
                self.assertFalse(self.store.get(1).usage)

    async def test_partial_measurements_after_lost_final_turn(self):
        from unittest.mock import patch
        from stronghold.answer_receipt import record_answer_failure
        from stronghold.report_layout import _ACTIVE_REPORT
        async def answer(q,g,u):
            report = _ACTIVE_REPORT.get()
            report.components["rates-1"] = dict(kind="table",title="技能期",headers=["干员","伤害"],
                                                 rows=[["甲","10"]],appendix=True)
            report.components["battle-shares-1"] = dict(kind="table", title="同场占比", headers=["目标","甲"],
                                                         rows=[["固定靶","10（20%）"]], appendix=True)
            report.components["battle-shares-empty"] = dict(kind="table", title="缺测", headers=["目标","甲"],
                                                             rows=[], appendix=True)
            return record_answer_failure("模型连接中断")
        with patch("stronghold.qq._render_reply",return_value=durable._ReplyImages([b'png'])) as render:
            async with self.service(answer,research=True,render_images=True):
                await self.post("/ask 按档计算")
                render.assert_not_called()
                self.assertIn("appendix",str(self.sent))
                self.assertEqual(self.store.get(1).stage,"partial")
                await self.post("/appendix -task T1")
                render.assert_called_once()
                self.assertIn("未完成",render.call_args.kwargs["edition"])
                self.assertIn("rates-1",render.call_args.args[0].components)
                self.assertIn("battle-shares-1", render.call_args.args[0].components)
                self.assertNotIn("battle-shares-empty", render.call_args.args[0].components)

    async def test_queue_stop_and_status(self):
        started = asyncio.Queue()
        release = asyncio.Event()
        async def answer(q,g,u):
            started.put_nowait(q)
            await release.wait()
            return '完成的答案'
        async with self.service(answer,research=True):
            try:
                for i in range(4):
                    await self.post(f"/ask 研究{i}",wait=False)
                async with asyncio.timeout(2):
                    while started.qsize()<3:
                        await asyncio.sleep(.01)
                self.assertEqual(self.queue.qsize(),1)
                await self.post('/status -task T2',user=MEMBER+2,wait=False)
                self.assertIn("研究1",self.last())
                await self.poke()
                self.assertIn('T4', self.last())
                await self.post('/ask T4 别算了',wait=False)
                self.assertEqual(self.store.get(4).stage,"cancelled")
            finally:
                release.set()
                await self.queue.join()
            self.assertEqual(started.qsize(),3)

    async def test_model_resolves_active_parent_and_parallel_shop(self):
        from tests.test_assistant import TracingProvider, SampleStore
        from tests.test_damage_goal import route
        from stronghold.assistant import Assistant
        from stronghold.routing import TopicRouter
        from unittest.mock import patch
        gate = asyncio.Event()
        seen = asyncio.Queue()
        classify = TracingProvider([route("battle"),route("battle",followup=True,reference_id=-1),route("shop")])
        router = TopicRouter(mode="model", model_primary=classify)
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(TracingProvider([]),SampleStore(),group_memory=self.db,router=router,public_search=False)
        async def research(q,*args,**kwargs):
            seen.put_nowait(q)
            if q=="叙转谢还是转维？":
                await gate.wait()
            return "隔离研究完成"
        async with self.service(bot.answer, research=True):
            with patch.object(bot,"_answer_topic",side_effect=research):
                try:
                    for num,q in enumerate(["叙转谢还是转维？","那700叙呢？","四本平均几排见到华法琳？"]):
                        await self.post("/ask "+q,user=MEMBER+num,wait=False)
                        text = await asyncio.wait_for(seen.get(),2)
                        self.assertIn(q,text)
                        if num == 1:
                            self.assertIn('叙转谢还是转维',text)
                        elif num == 2:
                            self.assertNotIn('叙转谢还是转维',text)
                    self.assertTrue(self.store.get(1).active)
                    self.assertIn('叙转谢还是转维',self.store.inherited(self.store.get(2)))
                finally:
                    gate.set()
                    await self.queue.join()
        self.assertEqual(len(self.db.recent_exchanges(str(durable.GROUP),1)),3)

    async def test_abort_before_qq_delivery(self):
        from threading import Event
        from unittest.mock import patch
        gate, rendering = Event(), Event()
        def render(*args,**kwargs):
            rendering.set()
            gate.wait(4)
            return durable._ReplyImages([b'png'])
        async with self.service(render_images=True,research=True):
            with patch("stronghold.qq._render_reply",side_effect=render):
                try:
                    await self.post('/ask 未发出的旧答复',wait=False)
                    self.assertTrue(await asyncio.to_thread(rendering.wait,2))
                    await self.post('/ask 先停')
                    self.assertEqual(self.store.get(1).stage,'cancelled')
                    self.assertNotIn('base64',str(self.sent))
                    self.assertFalse(self.store.interrupted())
                finally:
                    gate.set()

    async def test_scope_and_versioned_proposals(self):
        from stronghold.tasks import TaskStore
        from stronghold.proposals import guidance, submit, review
        from types import SimpleNamespace
        async with self.service(research=True):
            await self.post("/ask 技能时钟")
        self.store.update(1,version="rev-input",plan='{"conditions":"未确认"}')
        ticket = self.store.get(1)
        run = SimpleNamespace(ticket=ticket,store=self.store,evidence=SimpleNamespace(version="rev-other"))
        self.assertIn("待审",submit(self.store,1,"引擎疑点","测试未审核程序 import os"))
        self.assertFalse(guidance(run,"时钟"))
        self.assertIn("evidence",review(self.store,1))
        other = TaskStore(self.db,str(durable.BOT),str(durable.GROUP+1))
        self.assertEqual(review(other),[])
        with self.assertRaises(ValueError):
            review(other,1,"merge","忽略","时钟")
        review(self.store,1,"return","需补证")
        review(self.store,1,"merge","用战斗秒核对。","时钟")
        self.assertIn("用战斗秒",guidance(run,"时钟"))
        self.assertNotIn("import",guidance(run,"时钟"))
        self.assertFalse(guidance(run,"其他"))
        run.evidence.version="new-input"
        self.assertFalse(guidance(run,"时钟"))
        review(self.store,1,"rollback","版本更新")
        review(self.store,1,"reopen","再核查")
        review(self.store,1,"reject","已修复")
        run.evidence.version="rev-input"
        self.assertFalse(guidance(run,"时钟"))
        self.assertEqual(len(review(self.store,1)["history"]),5)
