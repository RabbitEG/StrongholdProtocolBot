"""Offline task-store tests. Each test uses a fresh private SQLite database."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from stronghold.group_memory import GroupMemory
from stronghold.tasks import ReplacementUnavailable, TaskStore
from stronghold.usage import UsageTotals


def job(message_id, user="alice", question="比较两个方案"):
    return SimpleNamespace(
        message_id=message_id, user_id=user, reply_message_id=None,
        pause_revision=(0, 0), command=SimpleNamespace(argument=question, reasoning_effort=None),
    )


class TaskStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.memory = GroupMemory(Path(self.tmp.name) / "group.sqlite3")
        self.store = TaskStore(self.memory, "account", "group")

    def reopen(self, account="account", group="group"):
        return TaskStore(GroupMemory(self.memory.path), account, group)

    def test_replacement_rolls_back_on_failure_and_recovers_only_the_new_request(self):
        task = self.store.begin(self.store.admit(job(1)).id, {})
        new = job(2, question="窗口改成45秒")
        with patch.object(self.store, "_bind", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.admit(new, replacing=task)
        self.assertEqual(self.reopen().get(task.id).stage, "running")
        self.assertIsNone(self.store.admit(job(1), replacing=task))
        self.assertIsNone(self.store.get(2))
        replacement = self.store.admit(new, replacing=task)
        self.assertIsNone(self.reopen().admit(new, replacing=replacement))
        reopened = self.reopen()
        self.assertEqual(reopened.get(task.id).stage, "cancelled")
        self.assertEqual([(t.id, t.question) for t in reopened.interrupted()],
                         [(replacement.id, new.command.argument)])

    def test_replacement_checks_owner_context_and_dispatch_before_saving(self):
        task = self.store.admit(job(1))
        with self.assertRaises(ReplacementUnavailable):
            self.store.admit(job(2, "bob"), replacing=task)
        self.store.discussion("alice", True)
        with self.assertRaises(ReplacementUnavailable):
            self.store.admit(job(2), replacing=task)
        self.store.discussion("alice", False)
        delivered = self.store.publish(task.id, None, True, {})
        self.store.sent(delivered, "text", "sent", "25")
        with self.assertRaises(ReplacementUnavailable):
            self.store.admit(job(2), replacing=delivered)
        self.assertEqual(self.store.get(task.id).stage, "publishing")
        self.assertIsNone(self.store.get(2))

    def test_edit_can_cross_worker_transitions_but_not_a_new_resume(self):
        queued = self.store.admit(job(1))
        self.store.begin(queued.id, {})
        replacement = self.store.admit(job(2), replacing=queued)
        running = self.store.begin(replacement.id, {})
        self.store.publish(running.id, None, True, {})
        final = self.store.admit(job(3), replacing=running)
        self.assertTrue(self.store.cancel(final.id))
        resumed = self.store.schedule(final.id, 4, "answer", (0, 0), sent_at=12, arrived=13)
        with self.assertRaises(ReplacementUnavailable):
            self.store.admit(job(5), replacing=final)
        self.assertEqual(self.store.get(final.id), resumed)

    def test_appendix_receipts_only_select_accessible_reports_and_never_control_tasks(self):
        shared = self.store.admit(job(81))
        self.store.publish(shared.id, None, False, {})
        self.store.bind_appendix(shared.id, 1, "-17")
        self.store.publish(shared.id, None, True, {})
        self.store.bind_appendix(shared.id, 2, "-18")
        self.store.bind_appendix(shared.id, 3, "-19")
        self.store.discussion("alice", True)
        private = self.store.admit(job(82))
        self.store.publish(private.id, None, True, {})
        self.store.bind_appendix(private.id, 1, "-20")
        s = self.reopen()
        for message, edition in [("-17", 1), ("-18", 2)]:
            task, n = s.resolve_reference("", message, "bob")
            self.assertEqual((task.id, n), (shared.id, edition))
            self.assertIsNone(s.resolve("", message, "alice", True))
        self.assertEqual(s.resolve_reference("", "-19", "alice"), (None, None))
        self.assertEqual(s.resolve_reference("", "-20", "bob"), (None, None))
        self.assertEqual(s.resolve_reference("", "-20", "alice")[0].id, private.id)
        for other in (self.reopen(group="other"), self.reopen(account="other")):
            self.assertEqual(other.resolve_reference("", "-17", "alice"), (None, None))
            other.bind_appendix(shared.id, 1, "-21")
            self.assertEqual(other.resolve_reference("", "-21", "alice"), (None, None))

    def test_follow_pins_context_at_admission_and_survives_restart(self):
        prior = self.memory.add_exchange("group", 1, "alice", "stronghold", "原题", "答复")
        item = job(8)
        item.command.context_mode = "follow"
        ticket = self.store.admit(item)
        self.memory.add_exchange("group", 1, "alice", "stronghold", "后来", "另一题")
        restored = self.reopen().get(ticket.id)
        self.assertEqual((restored.context_mode, restored.before_exchange), ("follow", prior+1))
        item.message_id = 9
        replacement = self.store.admit(item, replacing=restored)
        self.assertEqual(self.reopen().get(replacement.id).before_exchange, prior+1)

    def test_edited_followup_keeps_the_selected_branch_and_original_snapshot(self):
        item = job(1, "alice", "二本刷简易通讯机的概率？")
        item.command.ban_code = "MATK"
        parent = self.store.admit(item)
        follow = self.store.admit(job(2, "bob", "那三本呢？"))
        conditions = self.store.link(follow, parent)
        self.store.update(parent.id, plan='{"analysis":"原题稍后的计算"}')
        self.store.update(follow.id, plan='{"analysis":"已作废的初算"}')
        self.store.admit(job(3, "bob", "另一道无关的题"))
        revised = self.store.admit(job(4, "bob", "三本改成四本"), replacing=follow)
        revised = self.store.admit(job(5, "bob", "四本改成五本"), replacing=revised)
        store = self.reopen()
        self.assertEqual(store.inherited(revised), conditions)
        self.assertIn("简易通讯机", conditions)
        self.assertIn("MATK", store.prior_match(1, (), linked_task=revised.id))
        self.assertFalse(revised.ban_code)

    def test_restart_and_resume_keep_queue_time_separate_from_task_age(self):
        def admit(number, sent):
            item = job(number)
            item.sent_at, item.arrived = sent, number
            return self.store.admit(item)
        first = admit(1, 500)
        second = admit(2, 100)
        third = admit(3, 200)
        self.assertTrue(self.store.cancel(second.id))
        self.assertEqual([t.id for t in self.reopen().interrupted()], [third.id, first.id])
        self.store.schedule(second.id, 4, "answer", (0, 0), sent_at=600, arrived=601)
        self.assertEqual([t.id for t in self.reopen().interrupted()], [third.id, first.id, second.id])

    def test_existing_tasks_upgrade_without_changing_question_or_effort(self):
        original = job(8)
        original.command.reasoning_effort = "high"
        first = self.store.admit(original)
        with self.store.write() as db:
            # Build a pre-upgrade table even on SQLite 3.26, which lacks DROP COLUMN.
            schema = db.execute("SELECT sql FROM sqlite_master WHERE name='answer_tasks'").fetchone()[0]
            columns = [r[1] for r in db.execute("PRAGMA table_info(answer_tasks)") if r[1] not in ("overrides","context_mode")]
            db.execute("ALTER TABLE answer_tasks RENAME TO current_tasks")
            db.execute(schema.replace("overrides TEXT NOT NULL DEFAULT '{}',", "").replace("context_mode TEXT NOT NULL DEFAULT 'auto',", ""))
            db.execute(f"INSERT INTO answer_tasks SELECT {','.join(columns)} FROM current_tasks")
            self.assertNotIn("overrides", [r[1] for r in db.execute("PRAGMA table_info(answer_tasks)")])
        upgraded = self.reopen()
        self.assertEqual(upgraded.get(first.id), first)
        configured = job(9)
        configured.command.ask_options = (("model", "flash"), ("thinking", "off"))
        second = upgraded.admit(configured)
        self.assertEqual(self.reopen().get(second.id).overrides, dict(configured.command.ask_options))

    def test_event_dedup_survives_restart_but_new_message_creates_task(self):
        first = self.store.admit(job(10))
        self.assertIsNotNone(first)
        self.assertIsNone(self.store.admit(job(10)))
        store = self.reopen()
        self.assertIsNone(store.admit(job(10)))
        second = store.admit(job(11))
        self.assertIsNotNone(second)
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(second.question, first.question)

    def test_opening_receipt_links_to_answer_in_same_discussion(self):
        ticket = self.store.admit(job(10))
        self.store.bind(ticket.id, -42)
        exchange = self.memory.add_exchange("group", 1, "alice", "stronghold", "问题", "结果")
        self.store.publish(ticket.id, exchange, True, {})
        ref = self.memory.referenced_exchange
        self.assertEqual(ref("group", 1, exchange_id=None, reply_message_id="-42").id, exchange)
        self.assertIsNone(ref("group", 2, exchange_id=None, reply_message_id="-42"))
        self.assertIsNone(ref("other", 1, exchange_id=None, reply_message_id="-42"))

    def test_concurrent_delivery_of_same_event_is_admitted_once(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            admitted = list(pool.map(lambda _: self.store.admit(job(20)), range(8)))
        self.assertEqual(sum(ticket is not None for ticket in admitted), 1)

    def test_account_group_and_author_isolation(self):
        first = self.store.admit(job(30))
        group_other = self.reopen(group="other-group")
        account_other = self.reopen(account="other-account")
        self.assertIsNone(group_other.get(first.id))
        self.assertIsNone(account_other.get(first.id))
        self.assertIsNotNone(group_other.admit(job(30)))
        self.assertIsNotNone(account_other.admit(job(30)))
        self.assertEqual(self.store.resolve(f"T{first.id}", None, "alice", False).id, first.id)
        self.assertIsNone(self.store.resolve(f"T{first.id}", None, "bob", False))
        self.assertEqual(self.store.resolve(f"T{first.id}", None, "bob", True).id, first.id)
        self.assertIsNone(self.store.resolve(None, 30, "bob", False))
        self.assertEqual(self.store.resolve(None, 30, "alice", False).id, first.id)

    def test_incremental_usage_and_duplicate_callbacks_are_not_counted_twice(self):
        ticket = self.store.begin(self.store.admit(job(40)).id, {"model": "test"})
        first = UsageTotals(cost_nanos=100, calls=1, priced_calls=1,
                            jev_cost_nanos=5, jev_calls=1, jev_priced_calls=1)
        second = UsageTotals(cost_nanos=220, calls=2, priced_calls=2,
                             jev_cost_nanos=8, jev_calls=2, jev_priced_calls=2)
        self.store.meter(ticket, first)
        self.store.meter(ticket, first)
        self.store.meter(ticket, second)
        self.store.meter(ticket, second)
        reopened = self.reopen()
        actual = reopened.get(ticket.id).usage
        self.assertEqual(actual["cost_nanos"], 220)
        self.assertEqual(actual["jev_cost_nanos"], 8)
        self.assertEqual(actual["calls"], 2)
        group = reopened.memory.record_group_usage("group", UsageTotals())
        self.assertEqual((group.cost_nanos, group.jev_cost_nanos, group.calls, group.jev_calls), (220, 8, 2, 2))

    def test_late_previous_attempt_does_not_modify_resumed_attempt(self):
        first = self.store.begin(self.store.admit(job(50)).id, {})
        self.store.meter(first, UsageTotals(cost_nanos=100, calls=1, priced_calls=1))
        self.store.update(first.id, stage="interrupted")
        self.store.schedule(first.id, 51, "answer", (0, 0))
        second = self.store.begin(first.id, {})
        self.store.meter(second, UsageTotals(cost_nanos=50, calls=1, priced_calls=1))
        self.store.meter(first, UsageTotals(cost_nanos=999, calls=2, priced_calls=2))
        self.assertEqual(self.store.get(first.id).usage["cost_nanos"], 150)
        group = self.memory.record_group_usage("group", UsageTotals())
        self.assertEqual((group.cost_nanos, group.calls), (150, 2))

    def test_concurrent_duplicate_usage_callbacks_commit_once(self):
        ticket = self.store.begin(self.store.admit(job(55)).id, {})
        totals = UsageTotals(cost_nanos=123, calls=1, priced_calls=1)
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: self.store.meter(ticket, totals), range(8)))
        self.assertEqual(self.store.get(ticket.id).usage["cost_nanos"], 123)
        group = self.memory.record_group_usage("group", UsageTotals())
        self.assertEqual((group.cost_nanos, group.calls), (123, 1))

    def test_failed_group_update_rolls_back_task_and_attempt_usage(self):
        ticket = self.store.begin(self.store.admit(job(56)).id, {})
        totals = UsageTotals(cost_nanos=123, calls=1, priced_calls=1)
        with patch.object(self.memory, "add_usage", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaises(RuntimeError):
                self.store.meter(ticket, totals)
        self.assertEqual(self.store.get(ticket.id).usage, {})
        self.store.meter(ticket, totals)
        self.assertEqual(self.store.get(ticket.id).usage["cost_nanos"], 123)
        group = self.memory.record_group_usage("group", UsageTotals())
        self.assertEqual((group.cost_nanos, group.calls), (123, 1))

    def test_restart_recovers_queued_and_non_inflight_running_tasks(self):
        pending = self.store.admit(job(60))
        running = self.store.begin(self.store.admit(job(61)).id, {})
        inflight = self.store.begin(self.store.admit(job(62)).id, {})
        self.store.update(inflight.id, inflight=1)
        store = self.reopen()
        with store.worker_lock():
            recovered = store.interrupted()
        self.assertEqual({t.id for t in recovered}, {pending.id, running.id})
        self.assertTrue(all(t.stage == "queued" for t in recovered))
        self.assertEqual(store.get(inflight.id).stage, "interrupted")
        self.assertIn("费用未确认", store.get(inflight.id).note)

    def test_repeated_interruption_requires_manual_resume(self):
        ticket = self.store.admit(job(70))
        for attempt in (1, 2, 3):
            ticket = self.store.begin(ticket.id, {})
            self.assertEqual(ticket.attempt, attempt)
            with self.store.worker_lock():
                recovered = self.store.interrupted()
            if attempt < 3:
                self.assertEqual([item.id for item in recovered], [ticket.id])
        self.assertEqual(recovered, [])
        self.assertEqual(self.store.get(ticket.id).stage, "interrupted")

    def test_only_one_worker_can_own_recovery_lock(self):
        other = self.reopen()
        with self.store.worker_lock():
            with self.assertRaises(BlockingIOError):
                with other.worker_lock():
                    self.fail("a second worker acquired the same account and group")
        with other.worker_lock():
            pass

    def test_publication_and_outbox_survive_restart(self):
        ticket = self.store.begin(self.store.admit(job(80)).id, {})
        ticket = self.store.publish(ticket.id, 123, True, {"answer": "result"})
        self.store.manifest(ticket, {"pages": 3})
        self.store.sent(ticket, "image-1", "sent", "91")
        store = self.reopen()
        with store.worker_lock():
            recovered = store.interrupted()
        self.assertEqual([item.id for item in recovered], [ticket.id])
        recovered_ticket = store.begin(ticket.id, {})
        self.assertEqual(recovered_ticket.stage, "publishing")
        self.assertEqual(store.report(recovered_ticket)["snapshot"], {"answer": "result"})
        self.assertEqual(store.report(recovered_ticket)["manifest"], {"pages": 3})
        self.assertEqual(store.delivery(recovered_ticket, "image-1")["state"], "sent")
        self.assertEqual(store.resolve(None, "91", "alice", False).id, ticket.id)


if __name__ == "__main__":
    unittest.main()


class TaskRevisionTest(unittest.TestCase):
    def test_reference_follows_completed_revision_in_same_context_only(self):
        with tempfile.TemporaryDirectory() as path:
            memory = GroupMemory(Path(path)/'memory.db')
            store = TaskStore(memory,'account','group')
            t = store.admit(job(11))
            e1 = memory.add_exchange('group',1,'a','stronghold','问题','旧')
            memory.bind_reply('group',e1,'67')
            store.publish(t.id,e1,False,{})
            e2 = memory.add_exchange('group',1,'a','stronghold','问题','新')
            store.publish(t.id,e2,True,{})
            def ref(ctx, msg=None):
                return memory.referenced_exchange('group',ctx,exchange_id=None if msg else e1,reply_message_id=msg)
            self.assertEqual(ref(1).id,e2)
            self.assertEqual(ref(1,'67').id,e2)
            self.assertIsNone(ref(2,'67'))
            store.publish(t.id,memory.add_exchange('group',2,'a','stronghold','问题','跨讨论'),True,{})
            self.assertEqual(ref(1).id,e2)
