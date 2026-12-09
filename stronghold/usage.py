"""Collect model API usage separately for each group reply."""

from asyncio import CancelledError
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal

from openai import APIConnectionError, APIStatusError, APITimeoutError


_REQUEST_INTERRUPTED = "等待模型时中断，未收到用量"
_REQUEST_TIMED_OUT = "等待模型超时，未收到用量"


@dataclass
class _UsageMeter:
    calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    models: set[str] = field(default_factory=set)
    priced_calls: int = 0
    cost_usd: Decimal = Decimal(0)
    cache_details_missing: bool = False
    missing_usage: Counter[str] = field(default_factory=Counter)
    unpriced_usage_calls: int = 0

    def record_response(
        self, *, model: str, effort: str | None = None, input_tokens: int | None = None,
        output_tokens: int | None = None, reasoning_tokens: int | None = None, has_rate: bool = False,
    ) -> None:
        if model:
            self.models.add(f"{model}/{effort}" if effort else model)
        if input_tokens is not None:
            self.input_tokens = (self.input_tokens or 0) + input_tokens
        if output_tokens is not None:
            self.output_tokens = (self.output_tokens or 0) + output_tokens
        if reasoning_tokens is not None:
            self.reasoning_tokens = (self.reasoning_tokens or 0) + reasoning_tokens
        if input_tokens is None or output_tokens is None:
            self.missing_usage["API 响应缺少用量"] += 1
        elif not has_rate:
            self.unpriced_usage_calls += 1

    def record_openai(self, report: dict) -> None:
        has_rate = report["model"] == "gpt-6.2-sol" and report["served_tier"] == "default"
        self.record_response(
            model=report["model"], effort=report["served_reasoning_effort"], input_tokens=report["input_tokens"],
            output_tokens=report["output_tokens"], reasoning_tokens=report["reasoning_tokens"], has_rate=has_rate,
        )
        if not has_rate or report["input_tokens"] is None or report["output_tokens"] is None:
            return

        input_tokens, output_tokens = report["input_tokens"], report["output_tokens"]
        cached, written = report["cached_input_tokens"], report["cache_write_tokens"]
        ordinary_input = input_tokens - (cached or 0) - (written or 0)
        if min(ordinary_input, output_tokens, cached or 0, written or 0) < 0:
            self.missing_usage["API 用量数据异常"] += 1
            return

        # Standard gpt-6.2-sol rates per million tokens with the default 30-minute cache write TTL.
        # https://developers.openai.com/api/docs/models/gpt-6.2-sol
        input_cost = ordinary_input * 2 + (cached or 0) * Decimal("0.10") + (written or 0) * Decimal("2.50")
        output_cost = output_tokens * 10
        if input_tokens > 272_000:
            input_cost *= 2
            output_cost *= Decimal("1.5")
        self.cost_usd += (input_cost + output_cost) / 1_000_000
        self.priced_calls += 1
        self.cache_details_missing |= cached is None or written is None

    def footer(self, elapsed_seconds: float) -> str:
        header = f"本次处理｜耗时 {elapsed_seconds:.1f} 秒 · 模型 API {self.calls} 次"
        if not self.calls:
            return header + " · 费用 US$0"
        if self.models:
            header += " · " + "、".join(sorted(self.models))

        tokens = []
        if self.input_tokens is not None:
            tokens.append(f"输入 {self.input_tokens:,}")
        if self.output_tokens is not None:
            output = f"输出 {self.output_tokens:,}"
            if self.reasoning_tokens is not None:
                output += f"（含推理 {self.reasoning_tokens:,}）"
            tokens.append(output)
        if not self.priced_calls:
            expense = "费用暂无法估算"
        else:
            amount = "少于 US$0.0001" if 0 < self.cost_usd < Decimal("0.0001") else f"US${self.cost_usd:.4f}"
            expense = f"模型费用估算 {amount}"
            if self.priced_calls < self.calls:
                expense += f"（仅计 {self.priced_calls}/{self.calls} 次）"
            if self.cache_details_missing:
                expense += "（缓存明细不全）"
        token_text = "Token " + " / ".join(tokens) if tokens else "Token 用量未知"
        notes = [f"{reason}（{count} 次）" for reason, count in self.missing_usage.items() if count]
        if self.unpriced_usage_calls:
            notes.append(f"模型或档位的费率暂未配置（{self.unpriced_usage_calls} 次）")
        footer = header + "\n" + token_text + " · " + expense
        return footer + "\n" + " · ".join(notes) if notes else footer


_CURRENT_USAGE: ContextVar[_UsageMeter | None] = ContextVar("stronghold_message_usage", default=None)


@contextmanager
def measure_usage() -> Iterator[_UsageMeter]:
    usage = _UsageMeter()
    previous = _CURRENT_USAGE.set(usage)
    try:
        yield usage
    finally:
        _CURRENT_USAGE.reset(previous)


@contextmanager
def track_api_call() -> Iterator[_UsageMeter | None]:
    usage = _CURRENT_USAGE.get()
    if usage is not None:
        usage.calls += 1
    try:
        yield usage
    except (APITimeoutError, TimeoutError):
        if usage is not None:
            usage.missing_usage[_REQUEST_TIMED_OUT] += 1
        raise
    except CancelledError:
        if usage is not None:
            usage.missing_usage[_REQUEST_INTERRUPTED] += 1
        raise
    except APIStatusError as exc:
        if usage is not None:
            usage.missing_usage[f"API 返回 HTTP {exc.status_code}，未收到用量"] += 1
        raise
    except APIConnectionError:
        if usage is not None:
            usage.missing_usage["模型 API 连接失败，未收到用量"] += 1
        raise
    except Exception:
        if usage is not None:
            usage.missing_usage["模型 API 请求异常，未收到用量"] += 1
        raise


def mark_model_timeout() -> None:
    """Identify a request interruption caused by the assistant's model deadline."""
    usage = _CURRENT_USAGE.get()
    if usage is not None and usage.missing_usage[_REQUEST_INTERRUPTED] > 0:
        usage.missing_usage[_REQUEST_INTERRUPTED] -= 1
        usage.missing_usage[_REQUEST_TIMED_OUT] += 1
