"""Read provider exports locally. Store only daily totals, never identity columns."""
from collections import defaultdict
from contextlib import closing
import csv
from datetime import datetime, timezone
from decimal import Decimal
from io import TextIOWrapper
from pathlib import Path
import sqlite3
from zipfile import ZipFile


def _nanos(value):
    n = Decimal(value) * 10**9
    if not n.is_finite() or n != n.to_integral_value():
        raise ValueError("金额格式或精度不支持")
    return int(n)


def openai_days(path):
    totals = defaultdict(int)
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            start = int(row["start_time"])
            if start % 86400 or int(row["end_time"]) - start != 86400:
                raise ValueError("请导出 OpenAI 按天汇总的费用")
            if not row["amount_value"]:
                continue
            if row["amount_currency"].lower() != "usd":
                raise ValueError("OpenAI 账单需要以美元结算")
            totals[start] += _nanos(row["amount_value"])
    if not totals:
        raise ValueError("OpenAI 账单没有金额")
    return totals


def deepseek_days(path):
    totals = defaultdict(int)
    check = defaultdict(int)
    with ZipFile(path) as archive:
        if sum(i.file_size for i in archive.infolist()) > 64 * 1024**2:
            raise ValueError("请缩小账单导出日期范围")
        for entry in archive.infolist():
            if not entry.filename.lower().endswith(".csv"):
                continue
            with archive.open(entry) as data, TextIOWrapper(data, encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    day = datetime.fromisoformat(row["start_time_iso"])
                    if day.utcoffset() is None or day.utcoffset().total_seconds() != 28800 or day.hour or day.minute or day.second:
                        raise ValueError("请导出 DeepSeek 北京时间自然日费用")
                    start = int(day.timestamp())
                    if datetime.fromisoformat(row["end_time_iso"]).timestamp() != start + 86400:
                        raise ValueError("DeepSeek 账期不是完整自然日")
                    if "cost" in row:
                        if row["currency"] != "CNY":
                            raise ValueError("此导入支持 DeepSeek 人民币账单")
                        totals[start] += _nanos(row["cost"])
                    elif row["price"]:
                        check[start] += _nanos(Decimal(row["price"]) * int(row["amount"]))
    if not totals or check != totals:
        raise ValueError("DeepSeek 价格乘用量与日账单不符，未导入")
    return totals


def import_days(path, *, openai=None, deepseek=None):
    rows = []
    for provider, source, read in (("openai", openai, openai_days), ("deepseek", deepseek, deepseek_days)):
        if source:
            rows.extend((provider, day, n) for day, n in read(source).items())
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS invoices(
            provider TEXT, started INTEGER, nanos INTEGER NOT NULL, PRIMARY KEY(provider,started))""")
        db.executemany("INSERT OR REPLACE INTO invoices VALUES(?,?,?)", rows)


def invoice_summary(db, start):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='invoices'").fetchone():
        return []
    lines = []
    for provider, label, symbol, offset in (("openai", "OpenAI", "$", 0), ("deepseek", "DeepSeek", "￥", 28800)):
        # An account switch may fall within the first day of the new account's export.
        low = int(start // 86400) * 86400 if provider == "openai" else 0
        first, last, amount = db.execute("""SELECT min(started),max(started),sum(nanos) FROM invoices
                                            WHERE provider=? AND started>=?""", (provider, low)).fetchone()
        if first is not None:
            dates = [datetime.fromtimestamp(t + offset, timezone.utc).date() for t in (first,last)]
            lines.append(f"{label} 已导入账单  {dates[0]} 至 {dates[1]} 有金额记录合计 {symbol}{Decimal(amount)/10**9:.6f}")
    return lines
