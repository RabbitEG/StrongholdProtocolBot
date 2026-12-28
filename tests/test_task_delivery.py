"""Delivery recovery uses an isolated store and an in-memory OneBot double."""

import hashlib
from pathlib import Path
import tempfile
from time import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from stronghold.group_memory import GroupMemory
from stronghold.task_delivery import Publication, split_text
from stronghold.report_files import _upload_source
from stronghold.tasks import TaskStore


ACCOUNT, GROUP = "1234", "5678"


class TaskDeliveryTest(unittest.IsolatedAsyncioTestCase):
    def test_pdf_name_for_qq_and_desktop(self):
        from stronghold.report_files import pdf_name
        ticket = SimpleNamespace(id=8, generation=1)
        self.assertEqual(pdf_name("digest", ticket, title='  奥术/层数：拉普兰德\n与贝洛内?.PDF'),
                         "奥术 层数：拉普兰德 与贝洛内 · T8.pdf")
        ticket.generation = 2
        name = pdf_name("digest", ticket, title='..\\[CQ:at,qq=123456789]123456789' + "中" * 100)
        self.assertEqual(name, "中" * 60 + " · T8-2.pdf")
        self.assertEqual(pdf_name("digest", title='CON'), "卫戍协议数值回复.pdf")
        self.assertEqual(pdf_name("digest", ticket), "卫戍协议-T8-2-digest.pdf")

    async def test_title_survives_image_fallback_and_delayed_pdf_receipt(self):
        with patch("stronghold.report_files.images_to_pdf", return_value=b"%PDF-converted"):
            manifest = self.pub.pdf_from_images(dict(self.pub.images([b"page"]), pdf_title="多转收益"))
        t, _ = self.saved(manifest)
        self.store.sent(t, "pdf", "accepted")
        pub = Publication(self.store, t, None, self.group, self.bridge, self.bind)
        msg = self.message(55)
        msg["message"] = [{"type":"file", "data":{"file_name":f"多转收益 · T{t.id}.pdf"}}]
        self.bridge.return_value = True, {"messages":[msg]}
        self.assertTrue(await pub.verify_receipt())
        self.group.assert_not_awaited()

    def setUp(self):
        async def run_file_read(func, *args, **kwargs):
            return func(*args, **kwargs)
        worker = patch("stronghold.task_delivery.asyncio.to_thread", run_file_read)
        worker.start()
        self.addCleanup(worker.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "memory.sqlite3"
        self.store = TaskStore(GroupMemory(self.path), ACCOUNT, GROUP)
        job = SimpleNamespace(message_id=10, user_id="11", reply_message_id=None, pause_revision=(0, 0),
                              command=SimpleNamespace(argument="问题", reasoning_effort=None))
        self.ticket = self.store.admit(job)
        self.group = AsyncMock()
        self.bridge = AsyncMock()
        self.bind = AsyncMock()
        self.pub = Publication(self.store, self.ticket, 7, self.group, self.bridge, self.bind)

    def message(self, mid, *, text="", pages=(), group=GROUP, account=ACCOUNT, stamp=None):
        content = ([{"type": "text", "data": {"text": text}}] if text else [
            {"type": "image", "data": {"file": hashlib.md5(page, usedforsecurity=False).hexdigest() + ".png"}}
            for page in pages
        ])
        return {"message_id": mid, "group_id": int(group), "sender": {"user_id": int(account)},
                "time": time() if stamp is None else stamp, "message": content}

    def test_bridge_container_receives_only_a_generated_path_cleaned_on_exit(self):
        data = Path(self.tmp.name) / ".luckylillia/bin/llbot/data"
        data.mkdir(parents=True)
        with (patch("stronghold.report_files.CONFIG_PATH", Path(self.tmp.name) / ".env"),
              patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": "unit-test"})):
            with self.assertRaises(TimeoutError):
                with _upload_source(b"%PDF-private") as remote:
                    local = data / Path(remote).relative_to("/llbot/data")
                    self.assertEqual(local.read_bytes(), b"%PDF-private")
                    self.assertEqual(local.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(local.parent.stat().st_mode & 0o777, 0o700)
                    raise TimeoutError
            self.assertFalse(local.exists())

    def test_explicit_legacy_resend_respects_current_limits_and_retains_original(self):
        old = self.pub.images([b"img"] * 3, b"old-cover")
        with patch("stronghold.report_files.images_to_pdf", return_value=b"%PDF-new") as convert:
            short = self.pub.for_resend(old, 3, 9)
            self.assertEqual(short, {"single":True, "pages":old["pages"]})
            convert.assert_not_called()
            for limit, cap in [(2, 9), (3, 8)]:
                manifest = self.pub.for_resend(old, limit, cap)
                self.assertEqual(self.pub._read(manifest["pdf"]), b"%PDF-new")
                convert.assert_called_with([b"img"] * 3)
            self.assertIsNotNone(old["overview"])
            self.assertNotIn("single", old)

    async def test_pdf_from_this_generation_survives_server_clock_skew(self):
        from stronghold.report_files import pdf_name
        digest = self.pub.pdf(b"%PDF-data")["pdf"]
        msg = self.message(32, stamp=time()-7)
        msg["message"] = [{"type":"file", "data":{"file":pdf_name(digest, self.ticket)}}]
        self.bridge.return_value = True, {"messages":[msg]}
        self.group.return_value = True, {"file_id":"x"}
        await self.pub.send({"pdf":digest})
        self.assertEqual(self.store.delivery(self.ticket,"pdf")["state"],"confirmed")
        self.bind.assert_awaited_once_with("32",7)

    async def test_immediate_readback_cannot_steal_existing_receipt(self):
        self.store.sent(self.ticket,"first","confirmed","52")
        self.bridge.return_value = True, {"messages":[self.message(52,text="答")]}
        self.group.return_value = None, {}
        self.assertIsNone(await self.pub.part("text-2",text="答"))
        self.bind.assert_not_awaited()

    async def test_history_ambiguity_must_not_pick_a_random_receipt(self):
        self.bridge.return_value = True, {"messages":[self.message(32,text="答"), self.message(33,text="答")]}
        self.group.return_value = None, {}
        self.assertIsNone(await self.pub.part("text-1", text="答"))
        self.bind.assert_not_awaited()

    def saved(self, manifest, complete=True):
        exchange = self.store.memory.add_exchange(GROUP, 1, "11", "stronghold", "题", "答")
        t = self.store.publish(self.ticket.id, exchange, complete, {})
        self.store.manifest(t, manifest)
        self.store.update(t.id, stage="accepted" if complete else "partial")
        return self.store.get(t.id), exchange

    async def test_delayed_image_readback_is_exact_and_does_not_rebill(self):
        t, exchange = self.saved(dict(self.pub.images([b"first", b"second"]), single=True))
        self.store.sent(t, "images", "accepted", "73")
        pub = Publication(self.store, t, None, self.group, self.bridge, self.bind)
        for msg in (self.message(73, pages=[b"second",b"first"]), self.message(73, pages=[b"first"]),
                    self.message(73, pages=[b"first",b"second"], group="8080")):
            self.bridge.return_value = True, msg
            self.assertFalse(await pub.verify_receipt())
        self.assertEqual(self.store.pending_receipts(),[t.id])
        self.bridge.return_value = True, self.message(73, pages=[b"first",b"second"])
        self.assertTrue(await pub.verify_receipt())
        self.assertFalse(await pub.verify_receipt())
        self.assertEqual(self.store.pending_receipts(),[])
        updated = self.store.get(t.id)
        self.assertEqual((updated.stage, updated.updated, updated.usage), ("complete", t.updated, t.usage))
        self.assertEqual(self.store.memory.referenced_exchange(GROUP,1,exchange_id=None,reply_message_id="73").id,exchange)
        self.group.assert_not_awaited()

    async def test_late_reply_must_not_complete_partial_or_newer_reports(self):
        t, _ = self.saved({"text":["a"]}, complete=False)
        self.store.sent(t,"text-1","accepted")
        pub = Publication(self.store,t,None,self.group,self.bridge,self.bind)
        self.bridge.return_value = True, {"messages":[self.message(74,text="a")]}
        self.assertTrue(await pub.verify_receipt())
        self.assertEqual(self.store.get(t.id).stage, "partial")
        self.store.sent(t,"text-1","accepted")
        new, _ = self.saved({"text":["b"]})
        self.assertFalse(await pub.verify_receipt())
        self.assertEqual(self.store.get(t.id),new)
        self.group.assert_not_awaited()

    async def test_timeout_reconciles_history_before_any_retry(self):
        self.group.return_value = (None, {})
        self.bridge.return_value = (True, {"messages": [self.message(42, text="结果")]})
        self.assertTrue(await self.pub.part("text-1", text="结果"))
        self.assertEqual(self.bridge.await_args.args[0], "get_group_msg_history")
        self.assertEqual(self.store.delivery(self.ticket, "text-1")["state"], "confirmed")
        self.bind.assert_awaited_once_with("42", 7)
        self.assertTrue(await self.pub.part("text-1", text="结果"))
        self.group.assert_awaited_once()
        self.bridge.assert_awaited_once()

    async def test_history_matches_both_sender_and_group_and_uncertain_never_resends(self):
        self.group.return_value = (None, {})
        self.bridge.return_value = (True, {"messages": [
            self.message(40, text="结果", group="9999"),
            self.message(41, text="结果", account="9999"),
            self.message(42, text="结果", stamp=0),
        ]})
        self.assertIsNone(await self.pub.part("text-1", text="结果"))
        self.assertIsNone(await self.pub.part("text-1", text="结果"))
        self.group.assert_awaited_once()
        self.assertEqual(self.bridge.await_count, 2)
        self.assertEqual(self.store.delivery(self.ticket, "text-1")["state"], "sending")
        self.bind.assert_not_awaited()

    async def test_image_history_requires_exact_digest_and_in_order(self):
        self.group.return_value = (None, {})
        self.bridge.return_value = (True, {"messages": [self.message(42, pages=[b"b", b"a"]) ]})
        self.assertIsNone(await self.pub.part("pair", pages=[b"a", b"b"]))
        self.bridge.return_value = (True, {"messages": [self.message(43, pages=[b"a", b"b"]) ]})
        self.assertTrue(await self.pub.part("pair", pages=[b"a", b"b"]))
        self.group.assert_awaited_once()
        self.assertEqual(self.store.delivery(self.ticket, "pair")["message_id"], "43")

    async def test_text_chunks_resume_after_confirmed_parts_and_reconcile_inflight(self):
        original = "甲" * 60 + "\n" + "乙" * 60 + "\n" + "丙" * 60
        parts = split_text(original, 70)
        self.assertEqual("".join(parts), original)
        self.assertEqual(len(parts), 3)
        self.group.side_effect = [(True, {"message_id": 51}), (None, {})]
        self.bridge.return_value = (False, {})
        result, part = await self.pub.send({"text": parts})
        self.assertIsNone(result)
        self.assertIn("2/3", part)
        self.assertEqual(self.store.delivery(self.ticket, "text-1")["state"], "confirmed")
        # Simulate another process reopening the same SQLite outbox.
        self.store = TaskStore(GroupMemory(self.path), ACCOUNT, GROUP)
        self.pub = Publication(self.store, self.ticket, 7, self.group, self.bridge, self.bind)
        title = f"T{self.ticket.id} · 2/3\n"
        self.bridge.return_value = (True, {"messages": [self.message(52, text=title + parts[1])]})
        self.group.side_effect = [(True, {"message_id": 53})]
        self.assertEqual(await self.pub.send({"text": parts}), (True, ""))
        self.assertEqual(self.group.await_count, 3)
        self.assertIn(parts[2], str(self.group.await_args))

    async def test_readback_digest_mismatch_is_unknown_and_never_recalled_or_resent(self):
        self.group.return_value = (True, {"message_id": 70})
        self.bridge.side_effect = [(True, self.message(70, pages=[b"transcoded"]))]
        self.assertIsNone(await self.pub.part("page-1", pages=[b"original"]))
        self.assertEqual(self.store.delivery(self.ticket, "page-1")["state"], "sending")
        self.assertEqual([call.args[0] for call in self.bridge.await_args_list], ["get_msg"])
        self.group.assert_awaited_once()

    async def test_readback_exact_digest_confirms_but_opaque_name_only_accepts(self):
        self.group.side_effect = [(True, {"message_id": 71}), (True, {"message_id": 72})]
        opaque = self.message(72, pages=[b"page"])
        opaque["message"][0]["data"]["file"] = "opaque-image-id"
        self.bridge.side_effect = [(True, self.message(71, pages=[b"page"])), (True, opaque)]
        self.assertTrue(await self.pub.part("first", pages=[b"page"]))
        self.assertTrue(await self.pub.part("second", pages=[b"page"]))
        self.assertEqual(self.store.delivery(self.ticket, "first")["state"], "confirmed")
        self.assertEqual(self.store.delivery(self.ticket, "second")["state"], "accepted")

    async def test_overview_unknown_stops_before_group_forward(self):
        manifest = self.pub.images([b"page"], overview=b"cover")
        self.bridge.side_effect = [(True, {"message_id": 81}), (False, {})]
        self.group.return_value = (None, {})
        self.assertEqual(await self.pub.send(manifest), (None, "合并转发"))
        self.assertEqual([call.args[0] for call in self.group.await_args_list], ["send_group_msg"])
        self.assertIsNone(self.store.delivery(self.ticket, "forward"))

    async def test_failed_forward_falls_back_to_group_images(self):
        pages = [b"a", b"b", b"c"]
        manifest = self.pub.images(pages, overview=b"cover")
        # Private upload failure is safe to fall back. The group multi-image is read back.
        self.bridge.side_effect = [(False, {}), (True, self.message(91, pages=pages))]
        self.group.return_value = (True, {"message_id": 91})
        self.assertEqual(await self.pub.send(manifest), (True, "第 1–3 页"))
        self.assertEqual(self.store.delivery(self.ticket, "forward")["state"], "rejected")
        self.assertEqual(self.store.delivery(self.ticket, "multi")["state"], "confirmed")
        self.assertEqual(self.group.await_args.args[0], "send_group_msg")

    async def test_rejected_forward_waits_for_overview_recall_before_fallback(self):
        manifest = self.pub.images([b"page"], overview=b"cover")
        self.bridge.side_effect = [
            (True, {"message_id": 201}),
            (True, self.message(202, pages=[b"cover"])),
            (None, {}),  # The first recall is ambiguous.
        ]
        self.group.side_effect = [(True, {"message_id": 202}), (False, {})]
        self.assertEqual(await self.pub.send(manifest), (None, "合并转发"))
        self.assertEqual(self.store.delivery(self.ticket, "forward")["state"], "cleanup_pending")
        self.assertEqual(self.group.await_count, 2)
        # Recovery first confirms removal, then sends the detail page once.
        self.bridge.side_effect = [(True, {}), (True, self.message(203, pages=[b"page"]))]
        self.group.side_effect = [(True, {"message_id": 203})]
        self.assertEqual(await self.pub.send(manifest), (True, ""))
        self.assertEqual(self.bridge.await_args_list[-2].args[0], "delete_msg")
        self.assertEqual(self.store.delivery(self.ticket, "forward")["state"], "rejected")
        self.assertEqual(self.store.delivery(self.ticket, "pair-0")["state"], "confirmed")

    async def test_unresolved_overview_is_reconciled_before_retrying_private_uploads(self):
        manifest = self.pub.images([b"page"], overview=b"cover")
        self.bridge.side_effect = [(True, {"message_id": 211}), (False, {})]
        self.group.return_value = (None, {})
        self.assertEqual(await self.pub.send(manifest), (None, "合并转发"))
        self.bridge.reset_mock()
        self.bridge.side_effect = [(False, {})]
        self.assertEqual(await self.pub.send(manifest), (None, "合并转发"))
        self.assertEqual([call.args[0] for call in self.bridge.await_args_list], ["get_group_msg_history"])

    async def test_rejected_multi_image_falls_back_to_pairs_then_single_pages(self):
        pages = [b"a", b"b", b"c"]
        manifest = self.pub.images(pages)
        self.group.side_effect = [(False, {}), (False, {}), (True, {"message_id": 101}),
                                  (True, {"message_id": 102}), (True, {"message_id": 103})]
        self.bridge.side_effect = [(True, self.message(101, pages=[b"a"])),
                                   (True, self.message(102, pages=[b"b"])),
                                   (True, self.message(103, pages=[b"c"]))]
        self.assertEqual(await self.pub.send(manifest), (True, ""))
        self.assertEqual(self.store.delivery(self.ticket, "multi")["state"], "rejected")
        self.assertEqual(self.store.delivery(self.ticket, "pair-0")["state"], "rejected")
        self.assertTrue(all(self.store.delivery(self.ticket, slot)["state"] == "confirmed"
                            for slot in ("page-0", "page-1", "pair-2")))
        self.assertEqual([len(call.args[1]["message"]) for call in self.group.await_args_list], [3, 2, 1, 1, 1])
        self.assertEqual(await self.pub.send(manifest), (True, ""))
        self.assertEqual(self.group.await_count, 5)

    async def test_partial_multi_image_is_recalled_before_smaller_batches(self):
        pages = [b"a", b"b", b"c"]
        manifest = self.pub.images(pages)
        self.group.side_effect = [(True, {"message_id": 301}), (True, {"message_id": 302}),
                                  (True, {"message_id": 303})]
        self.bridge.side_effect = [
            (True, self.message(301, pages=pages[:2])), (True, {}),
            (True, self.message(302, pages=pages[:2])), (True, self.message(303, pages=pages[2:])),
        ]
        self.assertEqual(await self.pub.send(manifest), (True, ""))
        self.assertEqual([call.args[0] for call in self.bridge.await_args_list],
                         ["get_msg", "delete_msg", "get_msg", "get_msg"])
        self.assertEqual(self.store.delivery(self.ticket, "multi")["state"], "rejected")
        self.assertEqual([len(call.args[1]["message"]) for call in self.group.await_args_list], [3, 2, 1])

    async def test_partial_multi_image_does_not_retry_when_recall_is_unconfirmed(self):
        pages = [b"a", b"b", b"c"]
        manifest = self.pub.images(pages)
        self.group.return_value = (True, {"message_id": 311})
        self.bridge.side_effect = [(True, self.message(311, pages=pages[:2])), (None, {})]
        self.assertEqual(await self.pub.send(manifest), (None, "第 1–3 页"))
        self.group.assert_awaited_once()
        self.assertEqual(self.store.delivery(self.ticket, "multi")["state"], "sending")


if __name__ == "__main__":
    unittest.main()
