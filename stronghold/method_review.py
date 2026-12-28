"""Terminal-only review of private calculations. Never load candidates into prompts or run them."""

from contextlib import closing
from hashlib import sha256
import re
from time import time

from .methods import METHODS, PYTHON_NAME
from .task_evidence import EvidenceStore


def candidates(store, *, include_closed=False, inspect=None):
    # Read existing checkpoints on demand. No new write, code copy, or model
    # call belongs on the QQ request path.
    owner = (store.account, store.group)
    with closing(store.memory._connect()) as db:
        decisions = dict(db.execute("SELECT digest, decision FROM method_reviews WHERE account=? AND group_id=?", owner))
        tasks = list(db.execute("""
            SELECT t.id, t.version FROM answer_tasks t
            JOIN task_reports r ON r.task_id=t.id AND r.generation=t.generation
            LEFT JOIN task_reviews v ON v.task_id=t.id AND v.generation=t.generation
            WHERE t.account=? AND t.group_id=? AND t.stage='complete' AND r.complete=1
              AND t.version IS NOT NULL AND coalesce(v.verdict,'unknown') <> 'fail'
              AND NOT EXISTS (SELECT 1 FROM task_corrections c WHERE c.original=t.id)
            ORDER BY t.id DESC""", owner))
    index = {}
    for task_id, version in tasks:
        archive = EvidenceStore(store.root / "evidence", task_id, version)
        for args, schema in archive.for_review(PYTHON_NAME):
            code = args.get("code")
            if "method" in args or not isinstance(code, str) or not code.strip():
                continue
            digest = sha256(code.encode()).hexdigest()
            if not include_closed and digest in decisions:
                continue
            if inspect is not None and digest != inspect:
                continue
            row = index.setdefault(digest, dict(id=digest, tasks=[], executions=0, code_chars=len(code),
                                                 decision=decisions.get(digest, "pending"), uses_battle_rows=False,
                                                 legacy_unverified=0))
            row["executions"] += 1
            row["legacy_unverified"] += int(schema == 1)
            if task_id not in row["tasks"]:
                row["tasks"].append(task_id)
            row["uses_battle_rows"] |= bool(args.get("battle_result_ids"))
            if inspect:
                row["untrusted_source"] = code
    return sorted(index.values(), key=lambda r: (-len(r["tasks"]), -r["executions"], r["id"]))


def review(store, digest, decision=None):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("请从待审列表复制完整方法编号。")
    matches = candidates(store, include_closed=True, inspect=digest)
    if not matches:
        raise ValueError("当前实例没有对应的有效候选。")
    if decision is None:
        return matches[0]
    if decision not in {"skip", "pending", *(m.key for m in METHODS)}:
        raise ValueError("请填已审核方法编号、skip 或 pending。")
    with store.write() as db:
        key = store.account, store.group, digest
        if decision == "pending":
            db.execute("DELETE FROM method_reviews WHERE account=? AND group_id=? AND digest=?", key)
        else:
            db.execute("INSERT OR REPLACE INTO method_reviews VALUES(?,?,?,?,?)", (*key, decision, time()))
    return {"id": digest, "decision": decision}
