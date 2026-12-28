"""The model owns the answer. Deliver usable responses regardless of confidence."""
import hashlib
import json
import unittest
from unittest.mock import patch
from tests import test_task_qq as durable
from stronghold.assistant import Assistant
from stronghold.providers import ModelTurn
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.report_layout import capture_report
from tests.test_assistant import TracingProvider, SampleStore


class NormalDelivery(unittest.IsolatedAsyncioTestCase):
    async def run_answer(self, question, text):
        provider = TracingProvider([ModelTurn(text, [], [])])
        bot = Assistant(provider, SampleStore(), public_search=False)
        with capture_report(True) as report, capture_answer_receipt() as receipt:
            result = await bot.answer(question, "room", "member")
        return result, receipt, report, provider

    async def test_equal_weight_assumption_is_an_answer(self):
        for completion in ('partial','answered',None):
            with self.subTest(completion=completion):
                fields = dict(title="装备获取次数", conditions=["三种独立等概率"], blocks=[],
                              conclusion="按每次命中 1/3，四件的期望是 12 次。未公布实际权重。")
                if completion:
                    fields['completion'] = completion
                answer, receipt, report, provider = await self.run_answer(
                    "凑成两件金装备平均要拿几次？", json.dumps(fields, ensure_ascii=False))
                self.assertIsNone(receipt.failure)
                self.assertEqual(report.conclusion,fields["conclusion"])
                self.assertIn("12 次", answer)
                self.assertEqual(len(provider.requests),1)
                self.assertNotIn('partial_answer', {e['stage'] for e in receipt.trace})

    async def test_normal_prose_no_automatic_redraft(self):
        answer,receipt,_,provider = await self.run_answer("六叙转维好吗？","按当前条件只比较同类伤害，建议先转维。")
        self.assertIsNone(receipt.failure)
        self.assertEqual(len(provider.requests),1)
        self.assertEqual(answer,"按当前条件只比较同类伤害，建议先转维。")

    async def test_empty_report_is_a_processing_failure(self):
        for text in ('','{"title":"空报告","conclusion":"  ","blocks":[]}'):
            with self.subTest(text=text):
                answer,receipt,_,_ = await self.run_answer("转职装备的获取方式", text)
                self.assertTrue(receipt.failure)
                self.assertNotIn('blocks',answer)


class NormalQQ(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    def bridge(self, req):
        if req.url.path == "/get_msg":
            mid = json.loads(req.content)["message_id"]
            data = dict(message_id=mid, group_id=durable.GROUP, sender={"user_id": durable.BOT},
                        message=[{"type":"image","data":{"file":hashlib.md5(b"png",usedforsecurity=False).hexdigest()+".png"}}])
            return durable.httpx.Response(200, json={"retcode": 0, "data": data})
        return durable.DurableQQTest.bridge(self, req)

    last = durable.DurableQQTest.last

    async def test_model_confidence_does_not_route_to_repair(self):
        from tests.test_pool_delivery import LocalPool, Router, Work
        replies = [
            {"title":"获得装备","conclusion":"按等概率平均 12 次。","conditions":["每次独立，命中概率 1/3"],
             "completion":"partial","blocks":[{"note":"四件除以 1/3。"}]},
            {"title":"两种晋升时序","conclusion":"按这两种情况分别为 7.80 次和 9.37 次。",
             "completion":"partial","blocks":[]},
        ]
        model = TracingProvider([ModelTurn(json.dumps(r,ensure_ascii=False), [], []) for r in replies])
        bot = Assistant(model, LocalPool(), router=Router(Work.CALCULATION), group_memory=self.db,public_search=False)
        with patch("stronghold.qq._render_reply",return_value=durable._ReplyImages([b"png"])) as render:
            async with self.service(bot.answer,research=True,render_images=True,memory=bot):
                for n,q in enumerate(("抓取甲合两件金怀表的期望次数？","留牌合精锐，分两种触发方式算期望。"),1):
                    await self.post("/ask "+q)
                    ticket=self.store.get(n)
                    self.assertEqual(ticket.stage,"complete")
                    snapshot=self.store.report(ticket)["snapshot"]
                    self.assertFalse(snapshot["failure"])
                    self.assertIn(replies[n-1]["conclusion"],snapshot["answer"])
                    self.assertEqual(self.sent[-1][-1]["type"],"image")
            self.assertEqual(render.call_count,2)
            self.assertEqual(len(model.requests),2)

    async def test_broken_response_still_marks_delivery_for_recovery(self):
        from tests.test_pool_delivery import LocalPool, Router, Work
        model = TracingProvider([ModelTurn('{"title":"缺少正文","blocks":[]}', [], [])])
        bot = Assistant(model, LocalPool(), router=Router(Work.CALCULATION), group_memory=self.db,public_search=False)
        with patch("stronghold.qq._render_reply") as render:
            async with self.service(bot.answer,research=True,render_images=True,memory=bot):
                await self.post("/ask 用甲的赠品合金色装备需要抓几次？")
                self.assertEqual(self.store.get(1).stage,"partial")
                render.assert_not_called()
