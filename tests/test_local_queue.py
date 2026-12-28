"""Isolation slots are FIFO, bounded, and cancellable while waiting."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from stronghold.cancellation import Cancellation, cancellation_scope
from stronghold.local_execution import _ExecutionQueue, run_isolated, python_available, _PYTHON, _PYTHON_LIBS


def wait_for_waiters(queue, count, timeout=2):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        with queue._condition:
            if len(queue._waiters) == count:
                return
        sleep(.005)
    raise AssertionError(f"排队任务未达到 {count}")


class LocalQueueTests(unittest.TestCase):
    def test_waiters_run_in_arrival_order_without_exceeding_two(self):
        queue = _ExecutionQueue(2)
        self.assertTrue(queue.acquire(.1))
        self.assertTrue(queue.acquire(.1))
        order = []
        entered = [Event() for _ in range(3)]
        release = [Event() for _ in range(3)]
        errors = []
        def worker(i):
            try:
                if not queue.acquire(3):
                    raise AssertionError("排队超时")
                order.append(i)
                entered[i].set()
                if not release[i].wait(3):
                    raise AssertionError("未收到退出信号")
                queue.release()
            except BaseException as e:
                errors.append(e)
        threads = []
        try:
            for i in range(3):
                t = Thread(target=worker, args=(i,))
                threads.append(t)
                t.start()
                wait_for_waiters(queue, i+1)
            queue.release()
            self.assertTrue(entered[0].wait(1))
            self.assertFalse(entered[1].is_set())
            queue.release()
            self.assertTrue(entered[1].wait(1))
            self.assertFalse(entered[2].is_set())
            release[1].set()
            self.assertTrue(entered[2].wait(1))
            self.assertEqual(order, [0, 1, 2])
        finally:
            for e in release: e.set()
            for t in threads: t.join(3)
        self.assertFalse(errors,errors)
        self.assertEqual(queue._running, 0)

    def test_cancel_waiter_removes_it_and_next_can_run(self):
        queue = _ExecutionQueue(1)
        self.assertTrue(queue.acquire(.1))
        stop = Cancellation()
        done = Event()
        cancelled = []
        def cancelled_worker():
            try:
                with cancellation_scope(stop):
                    queue.acquire(3)
            except asyncio.CancelledError:
                cancelled.append(True)
            finally:
                done.set()
        t = Thread(target=cancelled_worker)
        t.start()
        try:
            wait_for_waiters(queue, 1)
            stop.cancel()
            self.assertTrue(done.wait(1), "等待中的取消没有及时生效")
            self.assertEqual(cancelled, [True])
            self.assertEqual(queue._running, 1)
            queue.release()
            self.assertTrue(queue.acquire(.2))
            queue.release()
        finally:
            t.join(2)
        self.assertFalse(queue._waiters)

    def test_timeout_removes_waiter_and_does_not_release_another_job(self):
        queue = _ExecutionQueue(1)
        self.assertTrue(queue.acquire(.1))
        started=monotonic()
        self.assertFalse(queue.acquire(.08))
        self.assertGreaterEqual(monotonic()-started,.06)
        self.assertEqual(queue._running,1)
        self.assertFalse(queue._waiters)
        queue.release()
        self.assertTrue(queue.acquire(.1))
        queue.release()

    def test_run_isolated_wait_is_separate_and_bounded_by_wall(self):
        class Busy:
            def __init__(self):self.waits=[]
            def acquire(self,timeout):self.waits.append(timeout);return False
            def release(self):raise AssertionError("未取得槽位不能释放")
        busy=Busy()
        with patch("stronghold.local_execution._EXECUTION_SLOTS",busy), \
             patch("stronghold.local_execution.isolated_command",return_value=["worker"]):
            for wall in (8,90,200):
                with self.assertRaisesRegex(ValueError,"本地计算排队超过"):
                    run_isolated([],{},mounts={},cpu=1,wall=wall,output_limit=64,memory=1024)
        self.assertEqual(busy.waits,[60,180,300])

    @unittest.skipUnless(python_available(), "需要本地 Python 隔离环境")
    def test_five_actual_isolated_jobs_finish_through_two_slots(self):
        queue = _ExecutionQueue(2)
        barrier = Barrier(5)
        mounts = {str(_PYTHON): _PYTHON, **{str(p): p for p in _PYTHON_LIBS}}
        def work(index):
            barrier.wait(timeout=3)
            return run_isolated([str(_PYTHON), "-I", "-S", "-c",
                                 "import time; time.sleep(0.15); print('{\"ok\":true}')"],
                                {"job":index}, mounts=mounts, cpu=2, wall=3,
                                output_limit=4096, memory=256*1024**2)
        with patch("stronghold.local_execution._EXECUTION_SLOTS", queue):
            with ThreadPoolExecutor(max_workers=5) as pool:
                results=list(pool.map(work, range(5)))
        self.assertEqual(results, [{"ok":True}]*5)
        self.assertEqual(queue._running,0)
        self.assertFalse(queue._waiters)

    def test_cancel_after_admission_does_not_leak_slot(self):
        queue=_ExecutionQueue(1)
        stop=Cancellation()
        with patch("stronghold.local_execution._EXECUTION_SLOTS",queue), \
             patch("stronghold.local_execution.isolated_command",return_value=["worker"]), \
             patch("stronghold.local_execution.check_cancelled",side_effect=[None, None, asyncio.CancelledError()]):
            with self.assertRaises(asyncio.CancelledError):
                run_isolated([],{},mounts={},cpu=1,wall=8,output_limit=64,memory=1024)
        self.assertEqual(queue._running,0)
        self.assertTrue(queue.acquire(.1))
        queue.release()


if __name__ == "__main__":
    unittest.main()
