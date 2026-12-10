"""Collect model API usage and format per-reply and per-group estimates."""

from asyncio import CancelledError
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from chinese_calendar import is_holiday
from httpx import Request
from openai import APIConnectionError, APIStatusError, APITimeoutError


_REQUEST_INTERRUPTED = "等待模型时中断，未收到用量"
_REQUEST_TIMED_OUT = "等待模型超时，未收到用量"
_NANOS_PER_UNIT = 1_000_000_000
# CFETS USD/CNY central parity on 2026-12-10, used for display estimates.
_CNY_PER_USD = Decimal("6.7053")
_CENT = Decimal("0.01")
_BEIJING = ZoneInfo("Asia/Shanghai")
OPENAI_LONG_CONTEXT_TOKENS = 272_000
_MODEL_LABELS = {
    "gpt-6.2-sol": "GPT-6.2 Sol",
    "gpt-6.1-terra": "GPT-6.1 Terra",
    "deepseek-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
}
# Dollars per million tokens for Standard (30-minute cache write pricing).
_OPENAI_STANDARD_RATES = {
    "gpt-6.2-sol": (2, Decimal("0.10"), Decimal("2.50"), 10),
    "gpt-6.1-terra": (1, Decimal("0.05"), Decimal("1.25"), 5),
}
# Off-peak rates per million tokens, in order: cache hit, cache miss, output.
_DEEPSEEK_OFF_PEAK_RATES = {
    "USD": {
        "deepseek-flash": (Decimal("0.003"), Decimal("0.15"), Decimal("0.60")),
        "deepseek-v4-pro": (Decimal("0.022"), Decimal("0.66"), Decimal("1.98")),
    },
    "CNY": {
        "deepseek-flash": (Decimal("0.02"), Decimal(1), Decimal(4)),
        "deepseek-v4-pro": (Decimal("0.15"), Decimal("4.5"), Decimal("13.5")),
    },
}
_DEEPSEEK_MODEL_ALIASES = {
    "deepseek-v4.1-flash": "deepseek-flash",
    "deepseek-v4.1-flash-1017": "deepseek-flash",
    "deepseek-v4-flash": "deepseek-flash",
    "deepseek-v4-flash-vision-exp": "deepseek-flash",
    "deepseek-v4-pro-0813": "deepseek-v4-pro",
}
# USD per million billable input tokens. Jev output is free at these rates.
_JEV_INPUT_RATES = dict.fromkeys(
    ("jev-1.13", "jev-1.13.0", "jev-1.14", "jev-1.14.0", "jev-1.14-20261014"), Decimal("0.042"),
)


def model_display_name(model: str) -> str:
    return _MODEL_LABELS.get(_DEEPSEEK_MODEL_ALIASES.get(model, model), model)


def _cost_text(amount: Decimal) -> str:
    usd = amount.quantize(_CENT, rounding=ROUND_HALF_UP)
    cny = (amount * _CNY_PER_USD).quantize(_CENT, rounding=ROUND_HALF_UP)
    return f"${usd:.2f}（约 ¥{cny:.2f}）"


def _cost_summary(amount: Decimal, priced: int, calls: int) -> str:
    cost = _cost_text(amount) if priced or not calls else "费用未知"
    return f"{cost} · 已计价 {priced}/{calls}" if 0 < priced < calls else cost


@dataclass(frozen=True)
class UsageTotals:
    cost_nanos: int = 0
    calls: int = 0
    priced_calls: int = 0
    jev_calls: int = 0
    cache_details_missing: bool = False
    since: datetime | None = None
    jev_cost_nanos: int = 0
    jev_priced_calls: int = 0
    deepseek_cost_cny_nanos: int = 0

    def group_footer(self) -> str:
        openai = (Decimal(self.cost_nanos) / _NANOS_PER_UNIT).quantize(_CENT, rounding=ROUND_HALF_UP)
        deepseek = (Decimal(self.deepseek_cost_cny_nanos) / _NANOS_PER_UNIT).quantize(_CENT, rounding=ROUND_HALF_UP)
        return f"本群累计 ${openai:.2f} + ￥{deepseek:.2f}"


def _token_count(count: int | None) -> str:
    return f"{count:,}" if count is not None else "?"


@dataclass
class _UsageMeter:
    calls: int = 0
    jev_calls: int = 0
    jev_input_tokens: int | None = None
    jev_output_tokens: int | None = None
    jev_calls_with_complete_usage: int = 0
    jev_priced_calls: int = 0
    jev_cost_usd: Decimal = Decimal(0)
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    models: set[str] = field(default_factory=set)
    priced_calls: int = 0
    cost_usd: Decimal = Decimal(0)
    deepseek_cost_cny: Decimal = Decimal(0)
    cache_details_missing: bool = False
    missing_usage: Counter[str] = field(default_factory=Counter)
    unpriced_usage_calls: int = 0

    def record_response(
        self, *, model: str, effort: str | None = None, input_tokens: int | None = None,
        output_tokens: int | None = None, reasoning_tokens: int | None = None, has_rate: bool = False,
    ) -> None:
        if model:
            label = model_display_name(model)
            self.models.add(f"{label}/{effort.capitalize()}" if effort else label)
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
        rates = _OPENAI_STANDARD_RATES.get(report["model"]) if report["served_tier"] == "default" else None
        self.record_response(
            model=report["model"], effort=report["served_reasoning_effort"], input_tokens=report["input_tokens"],
            output_tokens=report["output_tokens"], reasoning_tokens=report["reasoning_tokens"], has_rate=rates is not None,
        )
        if rates is None or report["input_tokens"] is None or report["output_tokens"] is None:
            return

        input_tokens, output_tokens = report["input_tokens"], report["output_tokens"]
        cached, written = report["cached_input_tokens"], report["cache_write_tokens"]
        ordinary_input = input_tokens - (cached or 0) - (written or 0)
        if min(ordinary_input, output_tokens, cached or 0, written or 0) < 0:
            self.missing_usage["API 用量数据异常"] += 1
            return

        input_rate, cache_rate, write_rate, output_rate = rates
        input_cost = ordinary_input * input_rate + (cached or 0) * cache_rate + (written or 0) * write_rate
        output_cost = output_tokens * output_rate
        if input_tokens > OPENAI_LONG_CONTEXT_TOKENS:
            input_cost *= 2
            output_cost *= Decimal("1.5")
        self.cost_usd += (input_cost + output_cost) / 1_000_000
        self.priced_calls += 1
        self.cache_details_missing |= cached is None or written is None

    def record_deepseek(self, report: dict, *, currency: str) -> None:
        model = report["model"]
        rated_model = _DEEPSEEK_MODEL_ALIASES.get(model, model)
        rates = _DEEPSEEK_OFF_PEAK_RATES.get(currency, {}).get(rated_model)
        input_tokens, output_tokens = report["input_tokens"], report["output_tokens"]
        self.record_response(model=model, effort=report["effort"], input_tokens=input_tokens,
                             output_tokens=output_tokens, reasoning_tokens=report["reasoning_tokens"],
                             has_rate=rates is not None)
        if rates is None or input_tokens is None or output_tokens is None:
            return

        hit, miss = report["cached_input_tokens"], report["uncached_input_tokens"]
        if hit is None and miss is None:
            self.cache_details_missing = True
            hit = 0
        if hit is None:
            hit = input_tokens - miss
        if miss is None:
            miss = input_tokens - hit
        if min(hit, miss, output_tokens) < 0 or hit + miss != input_tokens:
            self.missing_usage["API 用量数据异常"] += 1
            return

        billed_at = datetime.fromtimestamp(report["created_at"], _BEIJING)
        peak = billed_at.weekday() < 5 and (9 <= billed_at.hour < 12 or 14 <= billed_at.hour < 18)
        if peak:
            try:
                peak = not is_holiday(billed_at.date())
            except NotImplementedError:
                self.missing_usage["DS 节假日日历未覆盖，按高峰估算"] += 1

        cache_rate, input_rate, output_rate = rates
        cost = (hit * cache_rate + miss * input_rate + output_tokens * output_rate) / 1_000_000
        if peak:
            cost *= 2
        self.deepseek_cost_cny += cost if currency == "CNY" else cost * _CNY_PER_USD
        self.priced_calls += 1

    def record_jev(self, report: dict, *, provider: str, model: str) -> None:
        input_tokens = report.get("input_tokens")
        output_tokens = report.get("output_tokens")
        has_input = type(input_tokens) is int and input_tokens >= 0
        has_output = type(output_tokens) is int and output_tokens >= 0
        if has_input:
            self.jev_input_tokens = (self.jev_input_tokens or 0) + input_tokens
        if has_output:
            self.jev_output_tokens = (self.jev_output_tokens or 0) + output_tokens
        if has_input and has_output:
            self.jev_calls_with_complete_usage += 1

        reported = report.get("cost")
        if provider == "openrouter" and type(reported) in (int, float):
            cost = Decimal(str(reported))
            if cost.is_finite() and cost >= 0:
                self.jev_cost_usd += cost
                self.jev_priced_calls += 1
                return
        rate = _JEV_INPUT_RATES.get(model.removeprefix("typesafe/"))
        if has_input and rate is not None:
            self.jev_cost_usd += input_tokens * rate / 1_000_000
            self.jev_priced_calls += 1

    def _token_summary(self) -> str:
        counts = []
        for main, jev, label in (
            (self.input_tokens, self.jev_input_tokens, "in"), (self.output_tokens, self.jev_output_tokens, "out"),
        ):
            values = []
            if self.calls:
                values.append(_token_count(main))
            if self.jev_calls:
                values.append(_token_count(jev))
            counts.append(f"{'+'.join(values)} {label}")
        return "Token " + " / ".join(counts)

    def totals(self) -> UsageTotals:
        return UsageTotals(
            cost_nanos=round(self.cost_usd * _NANOS_PER_UNIT), calls=self.calls,
            priced_calls=self.priced_calls, jev_calls=self.jev_calls, cache_details_missing=self.cache_details_missing,
            jev_cost_nanos=round(self.jev_cost_usd * _NANOS_PER_UNIT), jev_priced_calls=self.jev_priced_calls,
            deepseek_cost_cny_nanos=round(self.deepseek_cost_cny * _NANOS_PER_UNIT),
        )

    def footer(self, elapsed_seconds: float, *, exchange_id: int | None = None, queue_seconds: float = 0) -> str:
        calls = self.calls + self.jev_calls
        models = sorted(self.models) or (["主模型"] if self.calls else [])
        if self.jev_calls:
            models.append("Jev")
        header = [f"Response#{exchange_id}" if exchange_id is not None else "处理记录"]
        if models:
            header.append(" + ".join(models))
        header += [f"{elapsed_seconds:.1f}s", f"API {calls} 次"]
        amount = self.cost_usd + self.jev_cost_usd + self.deepseek_cost_cny / _CNY_PER_USD
        expense = _cost_summary(amount, self.priced_calls + self.jev_priced_calls, calls)
        metrics = f"{self._token_summary()} · {expense}" if calls else expense
        notes = [f"{reason}（{count} 次）" for reason, count in self.missing_usage.items() if count]
        if self.unpriced_usage_calls:
            notes.append(f"费率未配置（{self.unpriced_usage_calls} 次）")
        if self.jev_calls_with_complete_usage < self.jev_calls:
            notes.append("Jev 用量不全")
        if self.cache_details_missing:
            notes.append("缓存明细不全")
        if queue_seconds >= 0.5:
            notes.append(f"排队 {queue_seconds:.1f}s")
        lines = [" · ".join(header), metrics] if calls else [" · ".join([*header, metrics])]
        if notes:
            lines.append(" · ".join(notes))
        return "\n".join(lines)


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


async def record_model_retry(request: Request) -> None:
    """Account for the previous SDK attempt when it starts a retry."""
    if request.url.path.endswith("/responses/input_tokens"):
        return
    usage = _CURRENT_USAGE.get()
    if usage is not None and request.headers.get("x-stainless-retry-count", "0") != "0":
        usage.calls += 1
        usage.missing_usage["API 自动重试，前次未收到用量"] += 1


def mark_jev_call() -> None:
    usage = _CURRENT_USAGE.get()
    if usage is not None:
        usage.jev_calls += 1


def record_jev_usage(payload: object, *, provider: str, requested_model: str) -> None:
    usage = _CURRENT_USAGE.get()
    if usage is not None and isinstance(payload, dict):
        report = payload.get("usage")
        if isinstance(report, dict):
            model = payload.get("model")
            usage.record_jev(report, provider=provider, model=model if isinstance(model, str) else requested_model)


def mark_model_timeout() -> None:
    """Identify a request interruption caused by the assistant's model deadline."""
    usage = _CURRENT_USAGE.get()
    if usage is not None and usage.missing_usage[_REQUEST_INTERRUPTED] > 0:
        usage.missing_usage[_REQUEST_INTERRUPTED] -= 1
        usage.missing_usage[_REQUEST_TIMED_OUT] += 1
