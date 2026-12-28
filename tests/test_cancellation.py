"""Use only test-owned isolated children. Never touch a live simulation pool."""

import asyncio
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from stronghold.cancellation import Cancellation, cancellation_scope, check_cancelled, isolated_child


@unittest.skipUnless(os.name == "posix", "requires process groups")
class CancellationTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_current_attempt_loses_its_worker(self):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        stop = Cancellation()

        def run(worker):
            with isolated_child(worker):
                loop.call_soon_threadsafe(started.set)
                worker.wait(timeout=5)

        command = [sys.executable, "-c", "import time; time.sleep(10)"]
        with (subprocess.Popen(command, start_new_session=True) as target,
              subprocess.Popen(command, start_new_session=True) as other):
            try:
                with cancellation_scope(stop):
                    future = asyncio.create_task(asyncio.to_thread(run, target))
                await asyncio.wait_for(started.wait(), 2)
                stop.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(future, 2)
                self.assertIsNotNone(target.returncode)
                self.assertIsNone(other.poll())
                check_cancelled()
                with cancellation_scope(stop), self.assertRaises(asyncio.CancelledError):
                    check_cancelled()
            finally:
                target.kill()
                other.kill()

    async def test_stopped_attempt_cannot_launch_a_fallback(self):
        from stronghold.local_execution import run_isolated
        stop = Cancellation()
        stop.cancel()
        with cancellation_scope(stop), patch("stronghold.local_execution.subprocess.Popen") as start:
            with self.assertRaises(asyncio.CancelledError):
                run_isolated([], {}, mounts={}, cpu=1, wall=1, output_limit=16, memory=512)
            start.assert_not_called()
