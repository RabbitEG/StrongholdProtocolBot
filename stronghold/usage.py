"""Collect model API usage and format per-reply and per-group estimates."""

from asyncio import CancelledError
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import wraps
import logging
from time import time
from zoneinfo import ZoneInfo

from chinese_calendar import is_holiday
from httpx import Request
from openai import APIConnectionError, APIStatusError, APITimeoutError

from . import billing


_REQUEST_INTERRUPTED = "等待模型时中断，未收到用量"
_REQUEST_TIMED_OUT = "等待模型超时，未收到用量"
_NANOS_PER_UNIT = 1_000_000_000
# CFETS USD/CNY central parity on 2026-12-10, used for display estimates.
_CNY_PER_USD = Decimal("6.7053")
_CENT = Decimal("0.01")
_BEIJING = ZoneInfo("Asia/Shanghai")
_LOG = logging.getLogger(__name__)
OPENAI_LONG_CONTEXT_TOKENS = 272_000
_MODEL_LABELS = {
    "gpt-6.3-astra": "GPT-6.3 Astra",
    "gpt-6.2-astra": "GPT-6.2 Astra",
    "gpt-6.2-sol": "GPT-6.2 Sol",
    "gpt-6.1-terra": "GPT-6.1 Terra",
    "gpt-6-luna": "GPT-6 Luna",
    "deepseek-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
}
# Dollars per million tokens for Standard (30-minute cache write pricing).
_OPENAI_STANDARD_RATES = {
    "gpt-6.3-astra": (8, Decimal("0.40"), 10, 40),
    "gpt-6.2-sol": (2, Decimal("0.10"), Decimal("2.50"), 10),
    "gpt-6.1-terra": (1, Decimal("0.05"), Decimal("1.25"), 5),
    "gpt-6-luna": (Decimal("0.10"), Decimal("0.01"), Decimal("0.125"), Decimal("0.50")),
}
# Fast pricing (including its legacy response label).
_OPENAI_FAST_RATES = {
    "gpt-6.3-astra": (16, Decimal("0.80"), 20, 80),
    "gpt-6.2-sol": (4, Decimal("0.20"), 5, 20),
    "gpt-6.1-terra": (2, Decimal("0.10"), Decimal("2.50"), 10),
    "gpt-6-luna": (Decimal("0.20"), Decimal("0.02"), Decimal("0.25"), 1),
}
_ULTRAFAST_BASE = {"gpt-6.2-astra": _OPENAI_STANDARD_RATES["gpt-6.3-astra"],
                   "gpt-6.2-sol": _OPENAI_STANDARD_RATES["gpt-6.2-sol"]}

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
    "deepseek-v4.1-flash-1214": "deepseek-flash",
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
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    jev_input_tokens: int = 0
    jev_output_tokens: int = 0
    peak_input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    api_retries: int = 0
    prior_pending: int = 0

    def group_footer(self) -> str:
        dollars = Decimal(self.cost_nanos) / _NANOS_PER_UNIT
        deepseek = (Decimal(self.deepseek_cost_cny_nanos) / _NANOS_PER_UNIT).quantize(_CENT, rounding=ROUND_HALF_UP)
        result = f"本群累计 OpenAI ${dollars:.4f} · DeepSeek ￥{deepseek:.2f}"
        if self.jev_cost_nanos:
            result += f" · Jev ${Decimal(self.jev_cost_nanos) / _NANOS_PER_UNIT:.6f}"
        if self.cache_details_missing:
            result += "（含缓存估算）"
        pending = self.calls - self.priced_calls + self.jev_calls - self.jev_priced_calls
        prior = min(self.prior_pending, pending)
        if pending > prior:
            result += f" · 本期待核 {pending - prior} 次"
        if prior:
            result += f" · 往期待核 {prior} 次"
        return result


def _token_count(count: int | None) -> str:
    return f"{count:,}" if count is not None else "?"


def _priced_response(method):
    """Capture only this synchronous update, even if other requests are in flight."""
    @wraps(method)
    def wrapper(self, report, **kwargs):
        before = self.totals()
        method(self, report, **kwargs)
        billing.record(before, self.totals(), {**report, **kwargs})
    return wrapper


def _record_change(method):
    """Publish one complete snapshot after nested response updates finish."""
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        self._mutation_depth += 1
        try:
            return method(self, *args, **kwargs)
        finally:
            self._mutation_depth -= 1
            if not self._mutation_depth:
                self._notify()
    return wrapper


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
    peak_input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    api_retries: int = 0

    _on_change: Callable[[UsageTotals], None] | None = field(default=None, repr=False)
    _last_snapshot: UsageTotals = field(default_factory=UsageTotals, repr=False)
    _mutation_depth: int = field(default=0, repr=False)

    _group: bool = field(default=False, repr=False)
    _paired: int = field(default=0, repr=False)

    def _notify(self) -> None:
        if self._on_change is None or self._paired:
            return
        snapshot = self.totals()
        if snapshot == self._last_snapshot:
            return
        try:
            self._on_change(snapshot)
        except Exception:
            # A failed persistence callback must not turn a successful model call into a retry.
            _LOG.exception("Could not persist model usage snapshot")
        else:
            self._last_snapshot = snapshot

    @_record_change
    def record_response(
        self, *, model: str, effort: str | None = None, input_tokens: int | None = None,
        output_tokens: int | None = None, reasoning_tokens: int | None = None, has_rate: bool = False,
    ) -> None:
        if model:
            label = model_display_name(model)
            self.models.add(f"{label}/{effort.capitalize()}" if effort else label)
        if input_tokens is not None:
            self.peak_input_tokens = max(self.peak_input_tokens, input_tokens)
            self.input_tokens = (self.input_tokens or 0) + input_tokens
        if output_tokens is not None:
            self.output_tokens = (self.output_tokens or 0) + output_tokens
        if reasoning_tokens is not None:
            self.reasoning_tokens = (self.reasoning_tokens or 0) + reasoning_tokens
        if input_tokens is None or output_tokens is None:
            self.missing_usage["API 响应缺少用量"] += 1
        elif not has_rate:
            self.unpriced_usage_calls += 1

    @_record_change
    @_priced_response
    def record_openai(self, report: dict) -> None:
        tier = report["served_tier"] or report.get("requested_tier")
        # Built-in searches are charged in addition to tokens.
        self.cost_usd += report.get("web_search_calls", 0) * Decimal("0.01")
        prices = (_OPENAI_STANDARD_RATES if tier == "default" else
                  _OPENAI_FAST_RATES if tier in {"fast", "priority"} else {})
        rates = prices.get(report["model"])
        if tier == "ultrafast" and report["model"] in _ULTRAFAST_BASE:
            when = datetime.fromtimestamp(report.get("created_at") or time(), ZoneInfo("America/Los_Angeles"))
            factor = 3 if (when.year, when.month) < (2027, 3) else 6
            rates = tuple(factor * rate for rate in _ULTRAFAST_BASE[report["model"]])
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

        self.cached_input_tokens += cached or 0
        self.cache_write_tokens += written or 0
        input_rate, cache_rate, write_rate, output_rate = rates
        input_cost = ordinary_input * input_rate + (cached or 0) * cache_rate + (written or 0) * write_rate
        output_cost = output_tokens * output_rate
        if input_tokens > OPENAI_LONG_CONTEXT_TOKENS:
            input_cost *= 2
            output_cost *= Decimal("1.5")
        self.cost_usd += (input_cost + output_cost) / 1_000_000
        self.priced_calls += 1
        self.cache_details_missing |= cached is None or written is None

    @_record_change
    @_priced_response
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

        self.cached_input_tokens += hit
        billed_at = datetime.fromtimestamp(report.get("created_at") or time(), _BEIJING)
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

    @_record_change
    @_priced_response
    def record_search(self, report: dict, *, currency: str) -> None:
        rates = {"CNY": Decimal("0.005"), "USD": Decimal("0.00075") * _CNY_PER_USD}
        if currency not in rates:
            self.unpriced_usage_calls += 1
            return
        self.deepseek_cost_cny += rates[currency]
        self.priced_calls += 1

    @_record_change
    @_priced_response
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
        if provider == "openrouter" and type(reported) in (int, float, str):
            try:
                cost = Decimal(str(reported))
            except InvalidOperation:
                cost = Decimal("NaN")
            if cost.is_finite() and 0 <= cost < 1_000_000_000:
                self.jev_cost_usd += cost
                self.jev_priced_calls += 1
                return
        name = model.removeprefix("typesafe/")
        rate = _JEV_INPUT_RATES.get(name)
        if name in {"jev-1.16", "jev-1.16.0"}:
            stamp = report.get("created_at")
            when = datetime.fromtimestamp(stamp if type(stamp) is int and 0 < stamp < 10**10 else time(), timezone.utc)
            rate = Decimal("0.021" if when.year < 2027 else "0.042")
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
            peak_input_tokens=self.peak_input_tokens,
            cached_input_tokens=self.cached_input_tokens,
            cache_write_tokens=self.cache_write_tokens,
            api_retries=self.api_retries,
            input_tokens=self.input_tokens or 0, output_tokens=self.output_tokens or 0,
            reasoning_tokens=self.reasoning_tokens or 0,
            jev_input_tokens=self.jev_input_tokens or 0, jev_output_tokens=self.jev_output_tokens or 0,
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
def measure_usage(on_change: Callable[[UsageTotals], None] | None = None, *, group: bool = False) -> Iterator[_UsageMeter]:
    """Measure one task, optionally publishing cumulative immutable snapshots."""
    usage = _UsageMeter(_on_change=on_change, _group=group)
    previous = _CURRENT_USAGE.set(usage)
    try:
        yield usage
    finally:
        # Retry the last snapshot once if its previous persistence attempt failed.
        usage._notify()
        _CURRENT_USAGE.reset(previous)


@contextmanager
def bill_attempt(path, provider, model):
    current = _CURRENT_USAGE.get()
    scope = "group" if current and current._group else "external"
    with (measure_usage() if path and current is None else nullcontext()), billing.attempt(path, scope, provider, model):
        yield


@asynccontextmanager
async def provider_call(path=None, provider="", model=""):
    async with _checkpoint_call() as meter:
        with bill_attempt(path, provider, model):
            yield meter or _CURRENT_USAGE.get()


@asynccontextmanager
async def _checkpoint_call():
    """Persist calls and in-flight status together, then usage and completion together."""
    from .task_context import current_run
    from .cancellation import check_cancelled
    check_cancelled()
    run, usage = current_run(), _CURRENT_USAGE.get()
    if not run or usage is None:
        with track_api_call() as meter:
            yield meter
        return
    usage._paired += 1
    try:
        with track_api_call(paired=True):
            try:
                await run.checkpoint(usage, 1)
            except Exception:
                usage.calls -= 1  # No request was sent.
                raise
            try:
                yield usage
            finally:
                try:
                    await run.checkpoint(usage, -1)
                except Exception:
                    # Preserve the response. Leave the durable in-flight flag conservative
                    # until the next checkpoint rather than replaying a paid request.
                    run.inflight = max(0, run.inflight - 1)
                    run.storage_problem = True
                    _LOG.exception("Could not persist model completion")
    finally:
        usage._paired -= 1


@contextmanager
def track_api_call(*, paired=False) -> Iterator[_UsageMeter | None]:
    from .task_context import current_run
    run = None if paired else current_run()
    if run:
        run.model(True)
    usage = _CURRENT_USAGE.get()
    if usage is not None:
        usage.calls += 1
        usage._notify()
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
    finally:
        if run:
            run.model(False)


async def record_model_retry(request: Request) -> None:
    """Account for the previous SDK attempt when it starts a retry."""
    if request.url.path.endswith("/responses/input_tokens"):
        return
    usage = _CURRENT_USAGE.get()
    if usage is not None and request.headers.get("x-stainless-retry-count", "0") != "0":
        usage.calls += 1
        billing.retry()
        usage.api_retries += 1
        usage.missing_usage["API 自动重试，前次未收到用量"] += 1
        if usage._paired:
            from .task_context import current_run
            try:
                await current_run().checkpoint(usage)
            except Exception:
                # Never let a ledger failure inside the HTTP hook trigger an SDK retry.
                _LOG.exception("Retry snapshot deferred until the response")
        else:
            usage._notify()


def mark_jev_call() -> None:
    usage = _CURRENT_USAGE.get()
    if usage is not None:
        usage.jev_calls += 1
        usage._notify()


def record_jev_usage(payload: object, *, provider: str, requested_model: str) -> None:
    usage = _CURRENT_USAGE.get()
    if usage is not None and isinstance(payload, dict):
        report = payload.get("usage")
        if isinstance(report, dict):
            model = payload.get("model")
            normalized = dict(report)
            for key, alias in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
                if key not in normalized and alias in normalized:
                    normalized[key] = normalized[alias]
            usage.record_jev(normalized, provider=provider, model=model if isinstance(model, str) else requested_model)


def mark_model_timeout() -> None:
    """Identify a request interruption caused by the assistant's model deadline."""
    usage = _CURRENT_USAGE.get()
    if usage is not None and usage.missing_usage[_REQUEST_INTERRUPTED] > 0:
        usage.missing_usage[_REQUEST_INTERRUPTED] -= 1
        usage.missing_usage[_REQUEST_TIMED_OUT] += 1
