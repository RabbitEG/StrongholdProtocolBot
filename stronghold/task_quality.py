"""Private local quality accounting. No report text, QQ identifiers or prompts in output."""

from collections import Counter, defaultdict
from contextlib import closing
import json
import math
from statistics import median
from time import time

from .tasks import encode


def finish_attempt(store, ticket, receipt, version=None):
    tools = Counter()
    failed = restored = 0
    for event in receipt.trace:
        if event["stage"] == "tool":
            tools[event.get("tool", "?")] += 1
            failed += int(event.get("success") is False)
        elif event["stage"] == "restored_calculations":
            restored += event.get("count", 0)
    plan = next((e for e in receipt.trace if e["stage"] == "plan"), {})
    final = next(
        (
            e
            for e in reversed(receipt.trace)
            if e["stage"] in ("verified_answer", "partial_answer", "recovered_answer", "direct_answer", "model_answer")
        ),
        {},
    )
    measured = final.get("cells_measured")
    detail = dict(
        version=version,
        supported=plan.get("battle_model_available"),
        measured=len(measured) if isinstance(measured, list) else measured,
        outcome=final.get("stage"),
        model_reasoning=final.get("source") == "model_reasoning" or final.get("stage") == "direct_answer",
        tools=dict(tools),
        failed=failed,
        restored=restored,
        truncated=len(receipt.trace) >= 512,
        generated=not receipt.failure,
    )
    with store.write() as db:
        db.execute(
            "UPDATE task_runs SET finished=?,detail=? WHERE task_id=? AND attempt=?",
            (time(), encode(detail), ticket.id, ticket.attempt),
        )


def review(store, task_id, generation, verdict):
    if verdict not in {"pass", "fail", "unknown"}:
        raise ValueError("评价只能为 pass、fail 或 unknown")
    with store.write() as db:
        ticket = store._get(db, task_id)
        if not ticket or ticket.active or not generation or generation != ticket.generation:
            raise ValueError("请先确认当前报告版次，正在处理的任务不能评价")
        if verdict == "pass" and ticket.stage != "complete":
            raise ValueError("未完整交付的任务暂不能计入合格答复")
        if db.execute(
            "SELECT 1 FROM task_corrections WHERE original=? OR replacement=?", (task_id, task_id)
        ).fetchone():
            raise ValueError("已有更正关联，请以新的已审核答复继续更正。")
        db.execute(
            "INSERT OR REPLACE INTO task_reviews VALUES(?,?,?,?)", (task_id, generation, verdict, time())
        )


def correct(store, original, replacement):
    """A local reviewer can link a later, verified answer without posting it again."""
    with store.write() as db:
        old, new = store._get(db, original), store._get(db, replacement)
        if (
            not old
            or not new
            or old.active
            or original >= replacement
            or new.stage != "complete"
            or old.author != new.author
        ):
            raise ValueError("更正须使用本群同一提问者后续已完成的任务")
        valid = db.execute(
            """
            SELECT 1 FROM task_reports a JOIN exchanges e ON e.id=a.exchange_id
            JOIN task_reports b ON b.task_id=? AND b.generation=?
            JOIN exchanges f ON f.id=b.exchange_id AND f.group_id=e.group_id
                AND f.context_number=e.context_number AND f.topic=e.topic
            JOIN task_reviews v ON v.task_id=b.task_id AND v.generation=b.generation AND v.verdict='pass'
            WHERE a.task_id=? AND a.generation=? AND e.group_id=? AND b.complete=1
               AND NOT EXISTS(SELECT 1 FROM task_corrections WHERE original IN (?,?))
        """,
            (new.id, new.generation, old.id, old.generation, store.group, old.id, new.id),
        ).fetchone()
        if not valid:
            raise ValueError("请核对讨论、答复版本和人工评价，只能关联同一讨论中已通过审核的新答复")
        now = time()
        db.execute(
            "UPDATE task_corrections SET replacement=?,stamp=? WHERE replacement=?", (new.id, now, old.id)
        )
        db.execute("INSERT INTO task_corrections VALUES(?,?,?)", (old.id, new.id, now))
        db.execute("INSERT OR REPLACE INTO task_reviews VALUES(?,?,'fail',?)", (old.id, old.generation, now))


def _stats(values):
    return (
        dict(median=median(values), p90=sorted(values)[math.ceil(len(values) * 0.9) - 1]) if values else None
    )


def _summary(rows):
    passed = sum(row["qualified"] for row in rows)
    result = dict(
        tasks=len(rows),
        qualified=passed,
        first_pass=sum(row["first_pass"] for row in rows),
        corrected=sum(row["replaced_by"] is not None for row in rows),
        delivered=sum(row["delivered"] for row in rows),
        unknown=sum(row["review"] == "unknown" for row in rows),
        peak_input_tokens=max((row["peak_input_tokens"] or 0 for row in rows), default=0),
        missing_peaks=sum(row["peak_input_tokens"] is None for row in rows),
    )
    eligible = [r for r in rows if r["supported"] is True]
    result.update(
        unsupported=sum(r["supported"] is False for r in rows),
        scope_unknown=sum(r["supported"] is None for r in rows),
        supported=len(eligible),
        first_pass_supported=sum(r["first_pass"] for r in eligible),
        generated=sum(r["generated"] is True for r in rows),
        resumed=sum(r["attempts"] > 1 for r in rows),
        confirmed_incomplete=sum(r["status"] == "partial" for r in rows),
    )
    for name in ("unpriced_calls", "calls", "api_retries", "input_tokens", "output_tokens"):
        result[name] = sum(row[name] for row in rows)
    for unit in ("usd", "cny"):
        total = round(math.fsum(row[unit] for row in rows), 9)
        result[unit] = total
        result[unit + "_per_verified"] = round(total / passed, 9) if passed else None
    for k in ("usd", "cny", "elapsed_s", "whole_s", "input_tokens", "output_tokens"):
        result[k + "_distribution"] = _stats([r[k] for r in rows if r[k] is not None])
    return result


def audit(store, since=1):
    rows = []
    groups = defaultdict(list)
    with closing(store.memory._connect()) as db:
        db.execute("BEGIN")
        for t in db.execute(
            """
            SELECT t.id,t.stage,t.generation,t.updated,t.created,
                (SELECT replacement FROM task_corrections WHERE original=t.id) AS replacement,
                EXISTS(SELECT 1 FROM task_corrections WHERE replacement=t.id) AS correction,t.settings,t.attempt,t.usage,t.plan,v.verdict,r.complete,
                (SELECT count(DISTINCT exchange_id) FROM task_reports WHERE task_id=t.id) AS versions
            FROM answer_tasks t LEFT JOIN task_reports r ON r.task_id=t.id AND r.generation=t.generation
            LEFT JOIN task_reviews v ON v.task_id=t.id AND v.generation=t.generation
            WHERE t.account=? AND t.group_id=? AND t.id>=? ORDER BY t.id""",
            (store.account, store.group, since),
        ):
            u = json.loads(t["usage"])
            plan = json.loads(t["plan"] or "{}")
            runs = list(db.execute("SELECT * FROM task_runs WHERE task_id=? ORDER BY attempt", (t["id"],)))
            details = [json.loads(r["detail"] or "{}") for r in runs]
            timed = len(runs) == t["attempt"] and runs and all(r["finished"] for r in runs)
            elapsed = sum(r["finished"] - r["started"] for r in runs) if timed else None
            tools = Counter()
            for detail in details:
                tools.update(detail.get("tools", {}))
            delivered = t["stage"] == "complete" and bool(t["complete"])
            passed = delivered and t["verdict"] == "pass"
            calls = u.get("calls", 0) + u.get("jev_calls", 0)
            kind = plan.get("plan") or plan.get("topic") or "unknown"
            if not isinstance(kind, str) or len(kind) > 50:
                kind = "other"
            settings = json.loads(t["settings"] or "{}")
            last = details[-1] if details else {}
            row = dict(
                supported=last.get("supported"),
                generated=last.get("generated"),
                measured=last.get("measured"),
                outcome=last.get("outcome"),
                task=t["id"],
                generation=t["generation"],
                status=t["stage"],
                attempts=t["attempt"],
                review=t["verdict"] or "unknown",
                delivered=delivered,
                qualified=passed,
                first_pass=passed and t["attempt"] == 1 and t["versions"] <= 1 and not t["correction"],
                replaced_by=t["replacement"],
                is_correction=bool(t["correction"]),
                version=last.get("version"),
                corrections=max(0, t["versions"] - 1),
                kind=kind,
                model=settings.get("model"),
                reasoning=settings.get("reasoning"),
                elapsed_s=round(elapsed, 3) if elapsed is not None else None,
                calls=calls,
                unpriced_calls=calls - u.get("priced_calls", 0) - u.get("jev_priced_calls", 0),
                usd=(u.get("cost_nanos", 0) + u.get("jev_cost_nanos", 0)) / 1e9,
                cny=u.get("deepseek_cost_cny_nanos", 0) / 1e9,
                input_tokens=u.get("input_tokens", 0) + u.get("jev_input_tokens", 0),
                output_tokens=u.get("output_tokens", 0) + u.get("jev_output_tokens", 0),
                api_retries=u.get("api_retries", 0),
                peak_input_tokens=u.get("peak_input_tokens"),
                cache_read=u.get("cached_input_tokens"),
                cache_write=u.get("cache_write_tokens"),
                whole_s=round(t["updated"] - t["created"], 3) if t["generation"] == 1 and delivered else None,
                cache_incomplete=u.get("cache_details_missing", False),
                tools=dict(tools),
                restored=sum(d.get("restored", 0) for d in details),
                failures=sum(d.get("failed", 0) for d in details),
                pending=len(plan.get("pending", [])),
                partial_trace=not timed or any(d.get("truncated") for d in details),
            )
            rows.append(row)
            groups[kind].append(row)
    result = dict(summary=_summary(rows), by_kind={k: _summary(v) for k, v in groups.items()}, tasks=rows)
    for unit in ("usd", "cny"):
        result["unresolved_" + unit] = sorted(
            (r for r in rows if not r["delivered"] or r["review"] == "fail"), key=lambda r: -r[unit]
        )[:5]
    return result
