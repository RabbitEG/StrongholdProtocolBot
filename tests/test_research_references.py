"""Exercise equivalent ways to continue a question through the durable QQ entry point."""
import asyncio
import json
import unittest

from stronghold.assistant import Assistant
from stronghold.routing import TopicRouter
from stronghold.task_quality import correct, review
from stronghold.tasks import TaskStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_damage_goal import route
from tests.test_equipment_wait_reports import query, turns
from tests.test_pool_delivery import LocalPool


class ResearchReferences(unittest.IsolatedAsyncioTestCase):
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    def setUp(self):
        durable.DurableQQTest.setUp(self)
        self.group = str(durable.GROUP)
        self.other = durable.MEMBER + 1
        # Question IDs and task numbers are separate namespaces.
        self.db.add_exchange(self.group, 1, 'earlier', 'stronghold', '无关的私有线索', '无关的旧答复')
        self.classifier = TracingProvider([route("pool") for _ in range(12)])
        router = TopicRouter(mode="model", model_primary=self.classifier)
        self.addAsyncCleanup(router.aclose)
        self.model = TracingProvider([*turns(query(3, '简易通讯机'))] * 12)
        self.bot = Assistant(self.model, LocalPool(), router=router, group_memory=self.db,
                             public_search=False, require_numeric_workflow=True)

    def chain(self, task):
        t = self.store.get(task)
        self.assertEqual(t.stage, 'complete')
        return self.db.parent_questions(self.group, 1, self.store.report_exchange_id(t))

    def prompt(self):
        return str(self.model.requests[-2]['history'])

    async def test_number_quote_and_restart_point_to_the_same_exchange_and_measurements(self):
        original = '三本刷简易通讯机，二十刷内拿到的概率？'
        follow = '同一局，那三十刷内呢？'
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            await self.post('/ask -ban MATK ' + original)
            first = self.store.get(1)
            baseline = {'label':'三本固定库存对照', 'seeds':[65, 91]}
            self.store.update(1, plan=json.dumps(dict(first.plan, baseline=baseline)))
            await self.post('/ask -new -ban MNAV 五本简易通讯机期望几次？', user=self.other)
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            for i, (argument, quote) in enumerate((('T1 ', None), ('', 102), ('答复 #2 ', None), ('T1 ', 101)), 3):
                await self.post('/follow ' + argument + follow, user=self.other, quote=quote)
                context = self.prompt()
                self.assertIn('本轮承接的问答', context)
                self.assertIn('本题 Ban 代号 MATK', context)
                self.assertIn('三本固定库存对照', context)
                self.assertNotIn('MNAV', context)
                self.assertNotIn('无关的旧答复', context)
                self.assertEqual(self.chain(i), (original, argument.strip() + ' ' + follow if argument.startswith('答复') else follow))
            self.assertEqual(len(self.model.requests), 12)
            self.assertEqual(len(self.classifier.requests), 6)

    async def test_later_followup_can_see_only_its_branch_and_never_silently_pins_a_game(self):
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            await self.post('/ask -ban BTTK 三本刷简易通讯机的概率？')
            await self.post('/follow T1 同局，多刷十次呢？', user=self.other)
            await self.post('/follow T1 -ban DGNK 改在这局三本刷呢？')
            await self.post('/ask T2 仍照前面设定，还差两件呢？', user=self.other+1)
            self.assertEqual(len(self.chain(4)), 3)
            self.assertIn('前题 Ban 代号 BTTK', self.prompt())
            self.assertNotIn('DGNK', self.prompt())
            self.assertFalse(self.store.get(4).ban_code)
            self.assertNotIn('本题已指定本局 Ban', self.model.requests[-2]['instructions'])
            await self.post('/follow T3 如果只刷五次呢？', user=self.other+1)
            self.assertIn('本题 Ban 代号 DGNK', self.prompt())
            self.assertNotIn('BTTK', self.prompt())
            await self.post('/ask -new 三本刷简易通讯机平均多少次？', user=self.other+1, quote=102)
            self.assertNotIn('前题 Ban', self.prompt())
            self.assertNotIn('本轮承接的问答', self.prompt())
            self.assertEqual(len(self.chain(6)), 1)
        self.assertIsNone(TaskStore(self.db,'another',self.group).prior_match(1,(2,3)))
        self.assertIsNone(TaskStore(self.db,str(durable.BOT),'other').prior_match(1,(2,3)))
        self.assertIsNone(self.store.prior_match(2,(2,3)))

    async def test_pending_parent_is_visible_before_and_after_both_answers_are_delivered(self):
        gate, started = asyncio.Event(), asyncio.Event()
        request = self.model.request
        async def hold_first(*args, **kwargs):
            if not started.is_set():
                started.set()
                await gate.wait()
            return await request(*args, **kwargs)
        self.model.request = hold_first
        self.classifier.turns = iter([route('pool'), route('pool', followup=True, reference_id=-1),
                                      *[route('pool') for _ in range(8)]])
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            try:
                await self.post('/ask -ban MATK 二本刷简易通讯机，期望几次？', wait=False)
                await asyncio.wait_for(started.wait(), 5)
                for i, cmd in enumerate(('/ask 那三本呢？', '/follow T1 同局三本呢？',
                                         '/follow T1 -ban JJGB 换一局在三本呢？'), 2):
                    await self.post(cmd, user=self.other+i, wait=False)
                    async with asyncio.timeout(5):
                        while self.store.get(i).active:
                            await asyncio.sleep(.01)
                    self.assertEqual(self.store.get(i).stage, 'complete')
                    self.assertTrue(self.store.get(1).active)
                    if i < 4:
                        self.assertIn('前题 Ban 代号 MATK', self.prompt())
                        self.assertFalse(self.store.get(i).ban_code)
                    else:
                        self.assertNotIn('MATK', self.prompt())
                        self.assertIn('JJGB', self.model.requests[-2]['instructions'])
                self.assertIsNone(self.store.prior_match(2, (), linked_task=2))
                self.assertIsNone(TaskStore(self.db,'another',self.group).prior_match(1, (), linked_task=2))
                # A declarative edit to an answer is not an instruction to
                # cancel the only active job, even when they have the same owner.
                for i, cmd in enumerate(('/ask -new -ban GCSF 四本简易通讯机要几刷？',
                                         '/follow 改成三本算平均刷新数',
                                         '/ask 答复＃２ 改看三本十次以内的概率'), 5):
                    await self.post(cmd, wait=False)
                    async with asyncio.timeout(5):
                        while self.store.get(i).active:
                            await asyncio.sleep(.01)
                    self.assertTrue(self.store.get(1).active)
                    self.assertEqual(self.store.get(i).stage, 'complete')
                self.assertEqual(self.chain(6)[0], self.store.get(5).question)
                self.assertIn('前题 Ban 代号 MATK', self.prompt())
                self.assertNotIn('GCSF', self.prompt())
            finally:
                gate.set()
                await asyncio.wait_for(self.queue.join(), 5)
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            await self.post('/follow T2 沿用前面，三本前十刷的概率？', user=self.other)
            self.assertIn('前题 Ban 代号 MATK', self.prompt())
            self.assertNotIn('JJGB', self.prompt())
            await self.post('/follow T4 同样只看十次呢？', user=self.other)
            self.assertIn('本题 Ban 代号 JJGB', self.prompt())
            self.assertNotIn('MATK', self.prompt())

    async def test_reviewed_correction_beats_superseded_analysis(self):
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            await self.post('/ask -ban GCSF 三本刷简易通讯机平均几次？')
            await self.post('/ask -new -ban JJGB 三本刷简易通讯机，重新核算。')
            review(self.store, 2, 1, 'pass')
            correct(self.store, 1, 2)
            await self.post('/follow T1 那么三十次内的概率呢？', user=self.other)
            self.assertIn('JJGB', self.prompt())
            self.assertNotIn('GCSF', self.prompt())
            self.assertEqual(self.chain(3)[0], self.store.get(2).question)

    async def test_quoted_appendix_stays_on_its_branch_and_new_work_respects_corrections(self):
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            await self.post('/ask -ban GCSF 三本刷简易通讯机平均几次？')
            self.store.bind_appendix(1, 1, '-601')
            await self.post('/ask -new -ban JJGB 三本刷简易通讯机，重新核算。')
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            await self.post('/follow 那么三十次内的概率呢？', user=self.other, quote=-601)
            self.assertEqual(self.chain(3)[0], self.store.get(1).question)
            self.assertIn("GCSF", self.prompt())
            self.assertNotIn("JJGB", self.prompt())
            await self.post('/follow T2 三十次内的概率呢？', user=self.other, quote=-601)
            self.assertIn("任务号和引用", self.last())
            self.assertEqual(len(self.classifier.requests), 3)
            review(self.store, 2, 1, 'pass')
            correct(self.store, 1, 2)
            await self.post('/follow T1 同样再算十次呢？', user=self.other, quote=-601)
            self.assertEqual(self.chain(5)[0], self.store.get(2).question)
            self.assertIn("JJGB", self.prompt())
            self.assertNotIn("GCSF", self.prompt())
            self.assertEqual(self.store.resolve_reference("", "-601", str(self.other))[0].id, 1)
            await self.post('/ask -new 三本一般要几次？', user=self.other, quote=-601)
            self.assertEqual(len(self.chain(6)), 1)
            self.assertNotIn("本轮承接的问答", self.prompt())

    async def test_conflicting_references_and_other_personal_tasks_stop_before_routing(self):
        async with self.service(self.bot.answer, research=True, memory=self.bot):
            await self.post('/ask 三本刷简易通讯机平均要几次？')
            await self.post('/ask -new 三本刷简易通讯机，十刷内概率？')
            for cmd, quote in [('/follow T1 四本呢', 104), ('/follow T1 答复 #3 四本呢', None),
                               ('/ask T1 T2 四本呢', None), ('/ask T1 四本呢', 99000)]:
                await self.post(cmd, user=self.other, quote=quote)
                self.assertIn('请', self.last())
            self.assertEqual(len(self.classifier.requests), 2)
            await self.post('/solo -on')
            await self.post('/ask 三本刷简易通讯机要几次？')
            await self.post('/follow T7 那两个呢？', user=self.other)
            self.assertIn('本次讨论中没有', self.last())
            self.assertEqual(len(self.classifier.requests), 3)
