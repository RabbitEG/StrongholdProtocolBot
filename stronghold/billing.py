"""Private per-attempt receipts. No prompts, keys, response bodies or group identities."""
from asyncio import CancelledError
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import sqlite3
from time import time
from uuid import uuid4

import httpx
from openai import APITimeoutError

_RECEIPT = ContextVar("billing_receipt", default=None)
_SCHEMA = """CREATE TABLE IF NOT EXISTS charges (
    id TEXT PRIMARY KEY, started REAL NOT NULL, scope TEXT NOT NULL, provider TEXT NOT NULL,
    model TEXT NOT NULL, status TEXT NOT NULL, usd_nanos INTEGER NOT NULL,
    cny_nanos INTEGER NOT NULL, detail TEXT NOT NULL
)"""
_FIELDS = ("model", "served_tier", "input_tokens", "output_tokens", "cached_input_tokens",
           "cache_write_tokens", "uncached_input_tokens", "created_at", "web_search_calls",
           "currency", "cost", "response_id")


@dataclass
class Receipt:
    path: Path
    scope: str
    provider: str
    model: str
    key: str = ""
    started: float = 0
    done: bool = False

    def begin(self):
        self.key, self.started, self.done = uuid4().hex, time(), False
        self.save("pending")

    def save(self, status, usd=0, cny=0, detail=None):
        if self.done:
            return
        self.done = status != "pending"
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self.path.exists():
                self.path.touch(mode=0o600, exist_ok=True)
            values = {k: detail[k] for k in _FIELDS if detail and k in detail}
            if self.scope == "group":
                from .task_context import current_run
                if run := current_run():
                    values.update(task=run.ticket.id, attempt=run.ticket.attempt)
            with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
                db.execute(_SCHEMA)
                db.execute("""INSERT INTO charges VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET status=excluded.status,usd_nanos=excluded.usd_nanos,
                    cny_nanos=excluded.cny_nanos,detail=excluded.detail""",
                           (self.key, self.started, self.scope, self.provider, self.model,
                            status, usd, cny, json.dumps(values, default=str)))
        except Exception:
            # Never make receipt storage errors trigger paid API retries.
            logging.getLogger(__name__).exception("Billing receipt could not be saved")


@contextmanager
def attempt(path, scope, provider, model):
    if not path:
        yield
        return
    receipt = Receipt(Path(path), scope, provider, model)
    token = _RECEIPT.set(receipt)
    receipt.begin()
    try:
        yield
    except BaseException as exc:
        code = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
        if code:
            receipt.save(f"http_{code}")
        elif isinstance(exc, CancelledError):
            receipt.save("cancelled")
        elif isinstance(exc, (TimeoutError, APITimeoutError, httpx.TimeoutException)):
            receipt.save("timeout")
        else:
            receipt.save("error")
        raise
    finally:
        receipt.save("no_usage")
        _RECEIPT.reset(token)


def retry():
    if receipt := _RECEIPT.get():
        receipt.save("retry")
        receipt.begin()


def record(before, after, detail):
    if receipt := _RECEIPT.get():
        priced = after.priced_calls + after.jev_priced_calls > before.priced_calls + before.jev_priced_calls
        status = "priced" if priced else ("no_usage" if detail.get("input_tokens") is None else "check_rate")
        receipt.save(status, after.cost_nanos - before.cost_nanos + after.jev_cost_nanos - before.jev_cost_nanos,
                     after.deepseek_cost_cny_nanos - before.deepseek_cost_cny_nanos, detail)


def summary(group_path, ledger_path):
    """Group totals already include online receipts. Add only external work."""
    from datetime import datetime
    from decimal import Decimal

    with closing(sqlite3.connect(Path(group_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        cutoff = db.execute("SELECT max(ended_at) FROM openai_usage_archive").fetchone()[0]
        usd, cny, jev, pending = db.execute("""
            SELECT coalesce(sum(cost_nanos),0), coalesce(sum(deepseek_cost_cny_nanos),0),
                   coalesce(sum(jev_cost_nanos),0), coalesce(sum(calls-priced_calls+jev_calls-jev_priced_calls),0)
            FROM group_model_usage""").fetchone()
        old = db.execute("SELECT coalesce(sum(pending),0) FROM billing_cutoffs").fetchone()[0]
    start = datetime.fromisoformat(cutoff).timestamp() if cutoff else 0
    external = [0, 0, 0]
    unconfirmed = 0
    invoices = []
    if ledger_path and Path(ledger_path).is_file():
        with closing(sqlite3.connect(Path(ledger_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
            from .invoices import invoice_summary
            invoices = invoice_summary(db, start)
            has_charges = db.execute("SELECT 1 FROM sqlite_master WHERE name='charges'").fetchone()
            for provider, amount, yuan, status in (db.execute("""
                    SELECT provider, usd_nanos, cny_nanos, status FROM charges
                    WHERE scope='external' AND (provider!='openai' OR started>=?)""", (start,)) if has_charges else ()):
                external[0 if provider == "openai" else 2] += amount
                external[1] += yuan
                unconfirmed += status != "priced"

    def money(values):
        a, b, c = (Decimal(v) / 10**9 for v in values)
        return f"OpenAI ${a:.4f} · DeepSeek ￥{b:.4f} · Jev ${c:.6f}"

    group = (usd, cny, jev)
    return "\n".join([
        f"本机估算，OpenAI 自 {cutoff or '记录起点'} 起，其他服务商按全部记录",
        "各群合计  " + money(group),
        "群外调用  " + (money(external) if ledger_path else "未启用独立账本"),
        "合计估算  " + money([a + b for a, b in zip(group, external)]),
        f"待核请求  群内本期 {pending-old} 次，往期 {old} 次，群外 {unconfirmed} 次",
        *invoices,
    ])


if __name__ == "__main__":
    import argparse
    import os
    from .group_memory import DEFAULT_GROUP_MEMORY_DB
    from .settings import load_config

    load_config()
    parser = argparse.ArgumentParser(description="本机用量与服务商日账单")
    parser.add_argument("--openai", help="OpenAI cost CSV")
    parser.add_argument("--deepseek", help="DeepSeek usage_data ZIP")
    args = parser.parse_args()
    ledger = os.getenv("STRONGHOLD_BILLING_DB")
    if args.openai or args.deepseek:
        from .invoices import import_days
        if not ledger:
            parser.error("请先配置 STRONGHOLD_BILLING_DB")
        import_days(ledger, openai=args.openai, deepseek=args.deepseek)
    print(summary(os.getenv("STRONGHOLD_GROUP_MEMORY_DB") or DEFAULT_GROUP_MEMORY_DB, ledger))
