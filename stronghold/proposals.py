"""Local editorial decisions. Only maintainer-written notes can enter later requests."""
from contextlib import closing
import json
import re
from time import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_proposals(
 id INTEGER PRIMARY KEY, task INTEGER NOT NULL, attempt INTEGER NOT NULL, version TEXT NOT NULL,
 category TEXT NOT NULL, body TEXT NOT NULL, snapshot TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 guidance TEXT NOT NULL DEFAULT '', keywords TEXT NOT NULL DEFAULT '', created REAL NOT NULL,
 UNIQUE(task,attempt,category,body));
CREATE TABLE IF NOT EXISTS proposal_history(
 proposal INTEGER NOT NULL, action TEXT NOT NULL, note TEXT NOT NULL, keywords TEXT NOT NULL, stamp REAL NOT NULL);
"""
_SCOPE = """ FROM research_proposals p JOIN answer_tasks t ON t.id=p.task
             WHERE t.account=? AND t.group_id=? """
_ALLOWED = {"pending":{"return","reject","merge"}, "return":{"merge","reject","reopen"},
            "merge":{"rollback"}, "rollback":{"reopen"}, "reject":{"reopen"}}
_STATUS = {"pending":"待审", "return":"已退回", "reject":"已拒绝", "merge":"已合并", "rollback":"已撤回"}


def submit(store, task_id, category, body, *, origin=None, references=None):
    """Bind a model submission to its live attempt. Local editors can cite a finished task."""
    category, body = category.strip(), body.strip()
    if not category or not body or len(category) > 40 or len(body) > 1200:
        return "未归档。请填写 1 至 40 字的类别和 1 至 1200 字的提案内容。"
    # Manual submissions do not have an active TaskRun. Read the archive
    # outside the write transaction, then recheck the task generation.
    if origin is None:
        from .task_evidence import EvidenceStore
        original = store.get(task_id)
        if not original or original.stage == "cancelled" or not original.version:
            return "无法归档，请先保存本题的版本和条件。"
        evidence = EvidenceStore(store.root/"evidence", original.id, original.version)
        evidence.previous()
        references = evidence.references()
    with store.write() as db:
        ticket = store._get(db,task_id)
        if origin is not None and (not ticket or ticket.stage != "running"
                                   or origin != (ticket.attempt, ticket.version)):
            return "本轮研究已结束或条件已变，未提交旧提案。"
        if not ticket or ticket.stage == "cancelled" or not ticket.version:
            return "无法归档，请先保存本题的版本和条件。"
        if origin is None and (ticket.attempt, ticket.version) != (original.attempt, original.version):
            return "读取期间任务已变更，请重新核对条件后提交。"
        # Resume may advance the attempt while retaining exactly the same evidence version.
        # Do not silently reopen an editorial decision, or drop a genuinely new observation.
        existing = db.execute("""SELECT id,status FROM research_proposals
            WHERE task=? AND version=? AND category=? AND body=? ORDER BY id DESC LIMIT 1""",
            (ticket.id, ticket.version, category, body)).fetchone()
        if existing:
            return f"同一条件下已有提案 #{existing['id']}，目前{_STATUS[existing['status']]}，没有重复提交。"
        snapshot = dict(ticket.plan)
        if references is not None:
            snapshot["_proposal_records_v1"] = references
        saved = db.execute("""INSERT OR IGNORE INTO research_proposals
                   (task,attempt,version,category,body,snapshot,created) VALUES (?,?,?,?,?,?,?)""",
                   (ticket.id,ticket.attempt,ticket.version,category,body,
                    json.dumps(snapshot,ensure_ascii=False),time()))
        if not saved.rowcount:
            return "本轮已有同文提案，但记录的版本不同。请核对变化，未重复提交。"
        return f"提案 #{saved.lastrowid} 已交本机待审。不能视为已证实或已修复。"


def review(store, ident=None, action=None, note="", keywords="", *, record=None):
    if record is not None and (not ident or action or note or keywords):
        raise ValueError("查看计算记录须指定提案编号，请和审核决定分开。")
    scope = (store.account,store.group)
    with store.write() as db:
        if ident is None:
            return [dict(row) for row in db.execute(
                "SELECT p.id,p.task,p.category,p.status,p.created,substr(p.body,1,100) AS excerpt"+_SCOPE+
                " ORDER BY p.id DESC",scope)]
        p = db.execute("SELECT p.*,t.question"+_SCOPE+" AND p.id=?", (*scope,ident)).fetchone()
        if not p:
            raise ValueError("当前群没有这项提案。")
        if action:
            if action not in _ALLOWED[p["status"]] or not note.strip():
                raise ValueError("状态不支持这项决定，或缺少审核说明。")
            if action=="merge" and (not keywords.strip() or len(note)>500 or re.search(
                    r"\x00|```|(?:^|\n)\s*(?:def |import |from .* import |class )",note)):
                raise ValueError("合并需提供适用关键词及不含程序的简短审核结论。")
            db.execute("INSERT INTO proposal_history VALUES(?,?,?,?,?)",(ident,action,note,keywords,time()))
            status = "pending" if action=="reopen" else action
            db.execute("UPDATE research_proposals SET status=?,guidance=?,keywords=? WHERE id=?",
                       (status,note if action=='merge' else "",keywords if action=='merge' else "",ident))
            return dict(id=ident,status=status)
        out = dict(p)
        out["history"] = [dict(row) for row in db.execute(
            "SELECT * FROM proposal_history WHERE proposal=? ORDER BY rowid",(ident,))]
    from .task_evidence import EvidenceStore
    evidence = EvidenceStore(store.root/"evidence",p["task"],p["version"])
    if record is not None:
        return dict(id=p["id"], task=p["task"], version=p["version"],
                    notice="只读原计算。程序和输出需人工复核，未执行程序或改变审核状态。",
                    **evidence.inspect_record(record))
    out["evidence"] = str(evidence.directory)
    out["snapshot"] = json.loads(p["snapshot"])
    original = out["snapshot"].pop("_proposal_records_v1", None)
    out["evidence_scope"] = ("按任务和条件版本读取当前存档，可能包含提案之后的补测。"
                             "先后仅按记录保存时间区分，不能证明提交时已引用或知晓。"
                             "失败或不完整的记录最多列最近 8 项，仅供排查，不作实测依据。")
    out["measurements"], out["evidence_timeline"] = evidence.proposal_evidence(p["created"])
    if original is not None:
        known = {item["record"] for item in original}
        available = {item["record"] for item in out["evidence_timeline"]}
        for item in out["evidence_timeline"]:
            item["listed_at_submission"] = item["record"] in known
        out["unavailable_records"] = [item for item in original if item["record"] not in available]
        if out["unavailable_records"]:
            out["evidence_scope"] += "提交时登记的部分记录目前无法核验，请检查原档及依赖。"
    else:
        out["evidence_scope"] += "旧提案未登记当时的记录编号。"
    out["diagnostics"] = evidence.diagnostics()
    return out


def guidance(run, question):
    ticket = run.ticket
    if not run.evidence:
        return ""
    revision = run.evidence.version.split("-")[0]
    lines = []
    with closing(run.store.memory._connect()) as db:
        for row in db.execute("SELECT p.id,p.version,p.guidance,p.keywords,t.context_number"+_SCOPE+
                              " AND p.status='merge' ORDER BY p.id DESC",(run.store.account,run.store.group)):
            scope = row["context_number"] or 1
            if scope < 0 and scope != ticket.context_number:
                continue
            if row["version"].split("-")[0] != revision:
                continue
            if any(k in question for k in row["keywords"].split() if k):
                lines.append(f"本群维护者审核建议 #{row['id']}（核对本题条件后参考）"+row["guidance"])
                if len(lines)==3:
                    break
    return "\n".join(lines)
