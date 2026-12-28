"""Run large simulation batches in a bounded pool shared by one bot."""

import logging
import multiprocessing
import os
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import TypeVar

from .cancellation import check_cancelled


LOGGER = logging.getLogger(__name__)
SIM_WORKERS_DEFAULT = "2"
SIM_WORKERS_MAX = 64
_Batch = TypeVar("_Batch")
_Result = TypeVar("_Result")


def _cpu_capacity() -> int:
    affinity = getattr(os, "sched_getaffinity", None)
    try:
        capacity = len(affinity(0)) if affinity else (os.cpu_count() or 1)
    except OSError:
        capacity = os.cpu_count() or 1

    root = Path("/sys/fs/cgroup")
    try:
        scope = next(line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines() if line.startswith("0::"))
    except (OSError, StopIteration):
        return capacity

    directory = root / scope.lstrip("/")
    for path in (directory, *directory.parents):
        if not path.is_relative_to(root):
            break
        try:
            limit, period = (path / "cpu.max").read_text().split()
            if limit != "max":
                capacity = min(capacity, max(1, int(limit) // int(period)))
        except (OSError, ValueError, ZeroDivisionError):
            pass
    return capacity


class _SimulationPool:
    def __init__(self, workers: int):
        self.workers = workers
        self._slots = BoundedSemaphore(workers)
        self._lock = Lock()
        self._executor = None
        self._closed = False

    @contextmanager
    def worker_slot(self):
        """Resident simulators and the Python pool share a single concurrency limit."""
        with self._slots:
            if self._closed:
                raise RuntimeError("仿真进程池已关闭")
            yield

    def _submit(self, function, batch):
        self._slots.acquire()
        try:
            check_cancelled()
            with self._lock:
                if self._closed:
                    raise RuntimeError("仿真进程池已关闭")
                if self._executor is None:
                    self._executor = ProcessPoolExecutor(
                        max_workers=self.workers, mp_context=multiprocessing.get_context("spawn"),
                    )
                    LOGGER.info("Starting simulation pool with %s workers", self.workers)
                future = self._executor.submit(function, batch)
        except BaseException:
            self._slots.release()
            raise
        future.add_done_callback(lambda _: self._slots.release())
        return future

    def run(self, function: Callable[[_Batch], _Result], batches: Iterable[_Batch]) -> list[_Result]:
        futures = []
        try:
            for batch in batches:
                futures.append(self._submit(function, batch))
            return [future.result() for future in futures]
        finally:
            for future in futures:
                future.cancel()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            executor = self._executor
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)


_ACTIVE_POOL: ContextVar[_SimulationPool | None] = ContextVar("simulation_pool", default=None)


def active_pool():
    return _ACTIVE_POOL.get()


def configured_worker_count(value: str | None = None) -> int:
    configured = os.environ.get("STRONGHOLD_SIM_WORKERS", SIM_WORKERS_DEFAULT) if value is None else value
    try:
        workers = int(configured)
    except ValueError:
        workers = 0
    if not 1 <= workers <= SIM_WORKERS_MAX:
        raise ValueError(f"STRONGHOLD_SIM_WORKERS 必须是 1 到 {SIM_WORKERS_MAX} 的整数")
    return workers


def open_simulation_pool(configured_workers: int) -> _SimulationPool | None:
    workers = min(configured_workers, _cpu_capacity())
    if os.name == "nt":
        workers = min(workers, 61)  # ProcessPoolExecutor's Windows limit.
    return _SimulationPool(workers) if workers > 1 else None


@contextmanager
def use_simulation_pool(pool: _SimulationPool | None):
    """Borrow an existing process pool for this request and its tasks."""
    token = _ACTIVE_POOL.set(pool)
    try:
        yield
    finally:
        _ACTIVE_POOL.reset(token)


@contextmanager
def simulation_pool():
    """Open a pool for the lifetime of a CLI command."""
    pool = open_simulation_pool(configured_worker_count())
    try:
        with use_simulation_pool(pool):
            yield
    finally:
        if pool is not None:
            pool.close()


def run_simulation_batches(function: Callable[[_Batch], _Result], batches: Iterable[_Batch]) -> list[_Result]:
    pool = _ACTIVE_POOL.get()
    if pool is None:
        results = []
        for batch in batches:
            check_cancelled()
            results.append(function(batch))
        return results
    return pool.run(function, batches)
