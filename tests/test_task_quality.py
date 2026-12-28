from pathlib import Path
import tempfile
import unittest
from stronghold.tasks import TaskStore, GroupMemory
from stronghold.usage import UsageTotals, measure_usage
from tests.test_task_store import job


class TaskQualityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = TaskStore(GroupMemory(Path(tmp.name) / "g.db"), "account", "group")

    def test_peak_is_max_not_sum_and_unpriced_failures_stay_in_total(self):
        from stronghold.task_quality import audit, review

        t = self.store.admit(job(1))
        t = self.store.begin(t.id, {"model": "test"})
        with measure_usage() as meter:
            for value in (100, 150):
                meter.calls += 1
                meter.record_response(model="test", input_tokens=value, output_tokens=5)
                self.store.meter(t, meter.totals())
        self.store.update(t.id, stage="interrupted")
        self.store.schedule(t.id, 2, "answer", (0, 0))
        t = self.store.begin(t.id, {"model": "test"})
        self.store.meter(
            t, UsageTotals(calls=1, priced_calls=1, peak_input_tokens=120, cost_nanos=1000000000)
        )
        self.store.publish(t.id, 11, True, {})
        self.store.update(t.id, stage="complete")
        other = self.store.begin(self.store.admit(job(3)).id, {"model": "test"})
        self.store.meter(other, UsageTotals(calls=1, priced_calls=1, cost_nanos=2000000000))
        self.store.update(other.id, stage="interrupted")
        self.assertIsNone(audit(self.store)["summary"]["usd_per_verified"])
        review(self.store, t.id, 1, "pass")
        report = audit(self.store)
        self.assertEqual(report["summary"]["usd_per_verified"], 3)
        self.assertEqual(report["summary"]["unpriced_calls"], 2)
        self.assertEqual(report["summary"]["peak_input_tokens"], 150)
        self.assertEqual(report["summary"]["first_pass"], 0)
        self.assertEqual(report["unresolved_usd"][0]["task"], other.id)
        self.assertNotIn("question", str(report))
        with self.assertRaises(ValueError):
            review(self.store, t.id, 2, "fail")
        self.assertEqual(audit(TaskStore(self.store.memory, "account", "another"))["summary"]["tasks"], 0)

    def test_correction_requires_review_and_never_crosses_discussions(self):
        from stronghold.task_quality import correct, review, audit

        def publish(i, context):
            t = self.store.begin(self.store.admit(job(i)).id, {})
            eid = self.store.memory.add_exchange("group", context, "alice", "stronghold", "题", "答案")
            self.store.publish(t.id, eid, True, {})
            self.store.update(t.id, stage="complete")
            return t.id, eid

        old, origin = publish(11, 1)
        new, latest = publish(12, 1)
        other, _ = publish(13, 2)
        with self.assertRaises(ValueError):
            correct(self.store, old, new)
        review(self.store, new, 1, "pass")
        review(self.store, other, 1, "pass")
        with self.assertRaises(ValueError):
            correct(self.store, old, other)
        correct(self.store, old, new)
        self.assertEqual(self.store.resolve(f"T{old}", None, "alice", False).id, new)
        self.assertIsNone(self.store.resolve(f"T{old}", None, "bob", False))
        ref = self.store.memory.referenced_exchange("group", 1, exchange_id=origin, reply_message_id=None)
        self.assertEqual(ref.id, latest)
        report = audit(self.store)
        self.assertEqual(report["summary"]["first_pass"], 1)
        self.assertEqual(report["summary"]["qualified"], 2)
        self.assertEqual(report["summary"]["corrected"], 1)
