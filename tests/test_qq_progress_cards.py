"""An acknowledgement must not wait for inference or a card renderer."""
import asyncio
from threading import Event
import unittest
from unittest.mock import patch

from stronghold.task_context import current_run
from tests import test_task_qq as durable

LONG = "初算 · " + "已核对两组目标的技能，接下来比较各档累计伤害。" * 6


class ProgressCards(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last
    poke = durable.DurableQQTest.poke

    async def test_receipt_even_before_model_can_start(self):
        async with self.service(research=True):
            async with self.queue.local_locks["config"]:
                await self.post("/ask 干员伤害", wait=False)
                async with asyncio.timeout(1):
                    while not self.sent:
                        await asyncio.sleep(.01)
                self.assertIn("T1", self.last())
                self.assertFalse(self.calls)
            await self.queue.join()
            self.assertEqual(len(self.sent), 2)

    async def test_slow_preview_never_blocks_answer_or_follows_it(self):
        started, release = Event(), Event()
        progressed = asyncio.Event()
        def slow(*args):
            started.set()
            release.wait(4)
            return b"late"
        async def answer(*_):
            await current_run().research.announce(LONG)
            progressed.set()
            await asyncio.to_thread(started.wait, 1)
            return "完成的答复"
        with patch("stronghold.qq.render_report", side_effect=slow), patch(
                "stronghold.qq._render_reply", return_value=durable._ReplyImages([b"final"])):
            async with self.service(answer, render_images=True, research=True):
                try:
                    await self.post("/ask 大题", wait=False)
                    await asyncio.wait_for(progressed.wait(), 1)
                    self.assertTrue(await asyncio.to_thread(started.wait, 1))
                    await asyncio.wait_for(self.queue.join(), 2)
                finally:
                    release.set()
                await asyncio.sleep(.03)
                self.assertEqual([m[-1]["type"] for m in self.sent], ["text","image"])
                self.assertIn("ZmluYWw=", str(self.sent[-1]))

    async def test_card_and_poke_while_running(self):
        gate = asyncio.Event()
        async def answer(*_):
            await current_run().research.announce(LONG)
            await gate.wait()
            return "完成"
        with patch("stronghold.qq.render_report", return_value=b"card"), patch(
                "stronghold.qq._render_reply", return_value=durable._ReplyImages([b"final"])):
            async with self.service(answer, render_images=True, research=True):
                try:
                    await self.post("/ask 大题", wait=False)
                    async with asyncio.timeout(2):
                        while len(self.sent) < 2:
                            await asyncio.sleep(.01)
                    self.assertEqual(self.sent[1][-1]["type"], "image")
                    await self.poke()
                    self.assertEqual(self.sent[-1][-1]["type"], "image")
                    self.assertIn("Y2FyZA==", str(self.sent[-1]))
                finally:
                    gate.set()
                    await self.queue.join()

    async def test_short_preview_and_failed_renderer_stay_text(self):
        for preview in ("初算 · 三档结果相同。", LONG):
            gate = asyncio.Event()
            async def answer(*_):
                await current_run().research.announce(preview)
                await gate.wait()
                return "完成"
            with patch("stronghold.qq.render_report", side_effect=ValueError) as render, patch(
                    "stronghold.qq._render_reply", return_value=durable._ReplyImages([b"final"])):
                async with self.service(answer, render_images=True, research=True):
                    start = len(self.sent)
                    try:
                        await self.post("/ask 初算", wait=False)
                        async with asyncio.timeout(2):
                            while len(self.sent) < start+2:
                                await asyncio.sleep(.01)
                        self.assertIn(preview, self.last())
                        self.assertEqual(render.call_count, int(preview == LONG))
                    finally:
                        gate.set()
                        await self.queue.join()

    async def test_periodic_card_rejected_once_falls_back_to_text(self):
        gate = asyncio.Event()
        async def answer(*_):
            await gate.wait()
            return "完成"
        self.fail_send.add(2)
        with patch("stronghold.qq._AUTO_POKE_SECONDS", .15), patch(
                "stronghold.qq.render_report", return_value=b"progress"), patch(
                "stronghold.qq._render_reply", return_value=durable._ReplyImages([b"final"])):
            async with self.service(answer, render_images=True, research=True):
                try:
                    await self.post("/ask 大题", wait=False)
                    async with asyncio.timeout(3):
                        while len(self.sent) < 3:
                            await asyncio.sleep(.01)
                    self.assertEqual([m[-1]["type"] for m in self.sent[:3]], ["text", "image", "text"])
                    self.assertIn("T1", self.sent[2][-1]["data"]["text"])
                finally:
                    gate.set()
                    await self.queue.join()
