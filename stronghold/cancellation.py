"""Cooperative cancellation shared by an answer and its local tool threads."""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import os
import signal
from threading import Event, Lock


class Cancellation:
    def __init__(self):
        self._stop = Event()
        self._lock = Lock()
        self._workers = set()

    @property
    def stopped(self):
        return self._stop.is_set()

    def cancel(self):
        # Only isolated children created with start_new_session=True belong here.
        with self._lock:
            self._stop.set()
            for worker in self._workers:
                self._terminate(worker)

    @staticmethod
    def _terminate(worker):
        if worker.poll() is None:
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def register(self, worker):
        with self._lock:
            if self.stopped:
                self._terminate(worker)
            else:
                self._workers.add(worker)

    def unregister(self, worker):
        with self._lock:
            self._workers.discard(worker)


_current = ContextVar("answer_cancellation", default=None)


@contextmanager
def cancellation_scope(stop):
    token = _current.set(stop)
    try:
        yield
    finally:
        _current.reset(token)


def check_cancelled():
    stop = _current.get()
    if stop and stop.stopped:
        raise asyncio.CancelledError


@contextmanager
def isolated_child(worker):
    stop = _current.get()
    if stop:
        stop.register(worker)
    try:
        yield
    finally:
        if stop:
            stop.unregister(worker)
            check_cancelled()
