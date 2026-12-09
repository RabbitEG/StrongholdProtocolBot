"""Publish reply-local progress without coupling the assistant to QQ."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar


_PROGRESS: ContextVar[Callable[[str], Awaitable[None]] | None] = ContextVar("reply_progress", default=None)


@contextmanager
def capture_progress(callback: Callable[[str], Awaitable[None]]) -> Iterator[None]:
    token = _PROGRESS.set(callback)
    try:
        yield
    finally:
        _PROGRESS.reset(token)


async def notify_progress(stage: str) -> None:
    callback = _PROGRESS.get()
    if callback is not None:
        await callback(stage)
