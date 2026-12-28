"""Record the stored exchange or failure of the current QQ answer."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic


@dataclass
class AnswerReceipt:
    exchange_id: int | None = None
    failure: str | None = None
    started_at: float = field(default_factory=monotonic)
    trace: list[dict] = field(default_factory=list)


_receipt: ContextVar[AnswerReceipt | None] = ContextVar("answer_receipt", default=None)


@contextmanager
def capture_answer_receipt() -> Iterator[AnswerReceipt]:
    receipt = AnswerReceipt()
    token = _receipt.set(receipt)
    try:
        yield receipt
    finally:
        _receipt.reset(token)


def record_answer_exchange(exchange_id: int) -> None:
    receipt = _receipt.get()
    if receipt is not None:
        receipt.exchange_id = exchange_id


def record_answer_failure(message: str) -> str:
    receipt = _receipt.get()
    if receipt is not None:
        receipt.failure = message
    return message


def record_recovered_answer(message: str) -> str:
    """Clear a model failure after a complete local report was recovered."""
    receipt = _receipt.get()
    if receipt is not None:
        receipt.failure = None
    return message


def record_answer_event(stage: str, **metadata) -> None:
    """Record numeric or coded execution details, without question or tool payloads."""
    receipt = _receipt.get()
    if receipt is not None and len(receipt.trace) < 512:
        receipt.trace.append({"stage": stage, "elapsed_s": round(monotonic() - receipt.started_at, 3), **metadata})


def answer_incomplete() -> bool:
    receipt = _receipt.get()
    return receipt is not None and receipt.failure is not None
