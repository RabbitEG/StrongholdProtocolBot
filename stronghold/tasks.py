"""Private per-question state. A QQ webhook is acknowledged only after admission commits."""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, fields
from decimal import Decimal
import asyncio
import fcntl
import json
import os
from time import time

from .group_memory import GroupMemory
from .repair_notify import notify
from .question_edits import linked_question, linked_snapshot
from .usage import UsageTotals


_SCHEMA = """
CREATE TABLE IF NOT EXISTS personal_discussions(
    id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, group_id TEXT NOT NULL,
    author TEXT NOT NULL, active INTEGER NOT NULL, UNIQUE(account,group_id,author)
);
CREATE TABLE IF NOT EXISTS research_links(
    task INTEGER PRIMARY KEY, parent INTEGER NOT NULL, conditions TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS answer_tasks(
    id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, group_id TEXT NOT NULL,
    source TEXT NOT NULL, author TEXT NOT NULL, question TEXT NOT NULL, quoted TEXT, effort TEXT,
    overrides TEXT NOT NULL DEFAULT '{}',
    context_mode TEXT NOT NULL DEFAULT 'auto', ban_code TEXT NOT NULL DEFAULT '',
    pause_revision TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
    sent_at REAL, arrived REAL,
    stage TEXT NOT NULL DEFAULT 'queued', operation TEXT NOT NULL DEFAULT 'answer',
    attempt INTEGER NOT NULL DEFAULT 0, generation INTEGER NOT NULL DEFAULT 0,
    context_number INTEGER, before_exchange INTEGER, settings TEXT, plan TEXT, version TEXT,
    note TEXT NOT NULL DEFAULT '', usage TEXT NOT NULL DEFAULT '{}', inflight INTEGER NOT NULL DEFAULT 0,
    UNIQUE(account,group_id,source)
);
CREATE TABLE IF NOT EXISTS task_messages(
    account TEXT NOT NULL, group_id TEXT NOT NULL, message TEXT NOT NULL,
    task_id INTEGER NOT NULL, PRIMARY KEY(account,group_id,message)
);
CREATE TABLE IF NOT EXISTS appendix_replies(
    account TEXT NOT NULL, group_id TEXT NOT NULL, message TEXT NOT NULL,
    task_id INTEGER NOT NULL, generation INTEGER NOT NULL,
    PRIMARY KEY(account,group_id,message)
);
CREATE TABLE IF NOT EXISTS task_attempts(
    task_id INTEGER NOT NULL, attempt INTEGER NOT NULL, usage TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(task_id,attempt)
);
CREATE TABLE IF NOT EXISTS task_corrections(
    original INTEGER PRIMARY KEY, replacement INTEGER NOT NULL, stamp REAL NOT NULL,
    CHECK(original < replacement)
);
CREATE INDEX IF NOT EXISTS linked_reports ON task_corrections(replacement);
CREATE TABLE IF NOT EXISTS task_reviews(
    task_id INTEGER NOT NULL, generation INTEGER NOT NULL, verdict TEXT NOT NULL, stamp REAL NOT NULL,
    PRIMARY KEY(task_id,generation)
);
CREATE TABLE IF NOT EXISTS method_reviews(
    account TEXT NOT NULL, group_id TEXT NOT NULL, digest TEXT NOT NULL, decision TEXT NOT NULL,
    stamp REAL NOT NULL, PRIMARY KEY(account,group_id,digest)
);
CREATE TABLE IF NOT EXISTS task_runs(
    task_id INTEGER NOT NULL, attempt INTEGER NOT NULL, started REAL NOT NULL, settings TEXT NOT NULL,
    finished REAL, detail TEXT, PRIMARY KEY(task_id,attempt)
);
CREATE TABLE IF NOT EXISTS task_reports(
    task_id INTEGER NOT NULL, generation INTEGER NOT NULL, exchange_id INTEGER, complete INTEGER NOT NULL,
    snapshot TEXT NOT NULL, manifest TEXT, PRIMARY KEY(task_id,generation)
);
CREATE TABLE IF NOT EXISTS task_outbox(
    task_id INTEGER NOT NULL, generation INTEGER NOT NULL, slot TEXT NOT NULL,
    state TEXT NOT NULL, message_id TEXT, stamp REAL NOT NULL,
    PRIMARY KEY(task_id,generation,slot)
);
"""
_ACTIVE = ('queued', 'running', 'publishing')
_STAGE = dict(queued='排队中', running='处理中', publishing='报告已存，正在发送', paused='已暂停',
              cancelled='已取消',
              complete='已交付', partial='部分完成', interrupted='已中断', uncertain='送达待核实',
              rejected='发送失败', accepted='QQ 已受理，未能读回全部内容')
_COUNTS = tuple(f.name for f in fields(UsageTotals) if f.name not in ('since', 'cache_details_missing', 'prior_pending'))


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def task_cost(data):
    usd = data.get('cost_nanos', 0) + data.get('jev_cost_nanos', 0)
    cny = data.get('deepseek_cost_cny_nanos', 0)
    unknown = data.get('calls', 0) + data.get('jev_calls', 0) - data.get('priced_calls', 0) - data.get('jev_priced_calls', 0)
    price = f"${Decimal(usd) / 10**9:.4f}"
    if cny:
        price += f" + ￥{Decimal(cny) / 10**9:.4f}"
    return price + (f"（另有 {unknown} 次未计价）" if unknown else "")


@dataclass(frozen=True)
class Ticket:
    id: int
    source: str
    author: str
    question: str
    quoted: str | None
    effort: str | None
    overrides: dict
    pause_revision: tuple[int, int]
    stage: str
    operation: str
    attempt: int
    generation: int
    note: str
    usage: dict
    context_number: int | None
    before_exchange: int | None
    sent_at: float | None
    arrived: float | None
    created: float
    updated: float
    settings: dict
    version: str | None
    plan: dict
    context_mode: str = "auto"
    ban_code: str = ""

    @classmethod
    def from_row(cls, row):
        attrs = {f.name: row[f.name] for f in fields(cls)}
        for key in ("usage", "settings", "plan", "overrides"):
            attrs[key] = json.loads(attrs[key] or '{}')
        attrs["pause_revision"] = tuple(json.loads(row["pause_revision"]))
        return cls(**attrs)

    @property
    def active(self):
        return self.stage in _ACTIVE

    def describe(self, *, live: str | None = None):
        seconds = int((time() if self.active else self.updated) - self.created)
        lines = [f"T{self.id} · {_STAGE[self.stage]} · 第 {self.attempt} 次处理 · 距提交 {max(0, seconds)} 秒"]
        if self.ban_code:
            lines.append(f"本局 Ban 代号 {self.ban_code}")
        if live or self.note:
            lines.append(live or self.note)
        if self.plan.get('progress'):
            lines.append(("最近存档 · " if live else "") + self.plan['progress'])
        if self.stage not in ('complete','accepted') and self.plan.get("pending"):
            pending = list(self.plan["pending"])
            lines.append("待核对 · " + "、".join(str(x)[:60] for x in pending[:4])
                         + (f" 等 {len(pending)} 项" if len(pending) > 4 else ""))
        research = self.plan.get("research") or {}
        if research.get("plan"):
            lines.append(research.get("depth","") + " · " + research["plan"][:165])
        lines.append("任务累计估算 " + task_cost(self.usage) if self.usage.get("calls") else "暂未取得模型用量")
        return "\n".join(lines)


async def commit_in_thread(func, *args, **kwargs):
    """Wait for the write even on cancellation, before recovery or a later write can run."""
    pending = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        await asyncio.gather(pending, return_exceptions=True)
        raise


class ReplacementUnavailable(Exception):
    """The selected task can no longer be replaced in this discussion."""


class TaskStore:
    """All external lookups are scoped to the instance's bot account and allowed group."""

    def __init__(self, memory: GroupMemory, account: str, group: str):
        self.memory, self.account, self.group = memory, account, group
        self.root = memory.path.parent / (memory.path.name + '.tasks')
        self.root.mkdir(mode=0o700, exist_ok=True)
        with closing(memory._connect()) as db, db:
            from .proposals import SCHEMA
            db.executescript(_SCHEMA + SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            columns = {column[1] for column in db.execute("PRAGMA table_info(answer_tasks)")}
            for name in ("sent_at", "arrived"):
                if name not in columns:
                    db.execute(f"ALTER TABLE answer_tasks ADD COLUMN {name} REAL")
            if "overrides" not in columns:
                db.execute("ALTER TABLE answer_tasks ADD COLUMN overrides TEXT NOT NULL DEFAULT '{}'")
            if "ban_code" not in columns:
                db.execute("ALTER TABLE answer_tasks ADD COLUMN ban_code TEXT NOT NULL DEFAULT ''")
            if "context_mode" not in columns:
                db.execute("ALTER TABLE answer_tasks ADD COLUMN context_mode TEXT NOT NULL DEFAULT 'auto'")

    @contextmanager
    def worker_lock(self):
        # A single group worker owns all recovery. The OS releases the lock on crash.
        fd = os.open(self.root / f'{self.account}-{self.group}.lock', os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Keep the WAL open across short transactions. This connection never
            # begins a transaction, so checkpoints can advance normally.
            with closing(self.memory._connect()) as anchor:
                anchor.execute("SELECT 1 FROM answer_tasks LIMIT 1").fetchone()
                yield
        finally:
            os.close(fd)

    @contextmanager
    def write(self):
        with closing(self.memory._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _get(self, db, task_id):
        row = db.execute("SELECT * FROM answer_tasks WHERE account=? AND group_id=? AND id=?",
                         (self.account, self.group, task_id)).fetchone()
        return Ticket.from_row(row) if row else None

    def get(self, task_id):
        with closing(self.memory._connect()) as db:
            return self._get(db, task_id)

    def _discussion(self, db, author):
        row = db.execute("SELECT id FROM personal_discussions WHERE account=? AND group_id=? AND author=? AND active",
                         (self.account, self.group, author)).fetchone()
        return -row[0] if row else self.memory._current(db, self.group)

    def discussion(self, author, switch=None):
        if switch is None:
            with closing(self.memory._connect()) as db:
                return self._discussion(db,author)
        with self.write() as db:
            if switch is not None:
                db.execute("""INSERT INTO personal_discussions(account,group_id,author,active) VALUES (?,?,?,?)
                    ON CONFLICT(account,group_id,author) DO UPDATE SET active=excluded.active""",
                    (self.account,self.group,author,int(switch)))
            return self._discussion(db, author)

    def candidates(self, ticket):
        with closing(self.memory._connect()) as db:
            return [Ticket.from_row(row) for row in db.execute("""SELECT * FROM answer_tasks
                WHERE account=? AND group_id=? AND context_number=? AND id<? AND operation='answer'
                AND stage IN ('queued','running') ORDER BY id DESC LIMIT 12""",
                (self.account,self.group,ticket.context_number,ticket.id))]

    def inherited(self, ticket):
        with closing(self.memory._connect()) as db:
            row = db.execute("""SELECT conditions FROM research_links JOIN answer_tasks ON task=id
                WHERE task=? AND account=? AND group_id=?""", (ticket.id,self.account,self.group)).fetchone()
            return row[0] if row else ""

    def link(self, ticket, parent):
        parent = self.get(parent.id)
        ticket = self.get(ticket.id)
        if not ticket or not parent or parent.id >= ticket.id or parent.context_number != ticket.context_number:
            raise ValueError("无法跨讨论接续任务")
        conditions = self.inherited(parent)
        # A running parent's analysis already embeds its linked ancestry.
        # Queued parents without a plan still have their own question.
        snapshot = parent.plan.get("analysis") or (
            linked_question(conditions, parent.question) if conditions else parent.question)
        research = parent.plan.get("research") or {}
        conditions = linked_snapshot(snapshot, research.get("plan"), research.get("preview"))
        with self.write() as db:
            db.execute("INSERT OR IGNORE INTO research_links VALUES(?,?,?)",(ticket.id,parent.id,conditions))
        return self.inherited(ticket)

    def superseded_tasks(self, task_id):
        with closing(self.memory._connect()) as db:
            return [r[0] for r in db.execute("""
                SELECT original FROM task_corrections c JOIN answer_tasks t ON t.id=c.original
                WHERE replacement=? AND t.account=? AND t.group_id=? ORDER BY original""",
                (task_id,self.account,self.group))]

    def resolve(self, number, reply_id, author, admin, *, follow_corrections=True):
        with closing(self.memory._connect()) as db:
            if number:
                task = self._get(db, int(number[1:]))
            elif reply_id:
                row = db.execute("SELECT task_id FROM task_messages WHERE account=? AND group_id=? AND message=?",
                                 (self.account, self.group, str(reply_id))).fetchone()
                task = self._get(db, row[0]) if row else None
            else:
                return None
            if not task or (task.author != author and (not admin or (task.context_number or 0) < 0)):
                return None
            if not follow_corrections:
                return task
            link = db.execute("SELECT replacement FROM task_corrections WHERE original=?", (task.id,)).fetchone()
            if link:
                latest = self._get(db,link[0])
                return latest if latest and latest.context_number == task.context_number and (latest.author==author or admin) else None
            return task

    def _bind(self, db, task_id, message):
        db.execute("INSERT OR IGNORE INTO task_messages VALUES(?,?,?,?)",
                   (self.account, self.group, str(message), task_id))

    def bind(self, task_id, message):
        if message not in (None, '', '0'):
            with self.write() as db:
                self._bind(db, task_id, message)

    def _pin_pending_follow(self, db, task_id, author, number, question):
        """Pin the preceding request at admission, before either worker can finish."""
        from .discussions import _NUMBER
        from .routing import answer_references
        if _NUMBER.search(question) or answer_references(question):
            return
        row = db.execute("""SELECT * FROM answer_tasks WHERE account=? AND group_id=?
            AND context_number=? AND author=? AND id<? ORDER BY id DESC LIMIT 1""",
            (self.account,self.group,number,author,task_id)).fetchone()
        if not row or row["stage"] not in _ACTIVE or row["operation"] not in ("answer", "send"):
            return
        parent = Ticket.from_row(row)
        analysis = parent.plan.get("analysis")
        if not analysis:
            linked = db.execute("SELECT conditions FROM research_links WHERE task=?", (parent.id,)).fetchone()
            analysis = linked_question(linked[0], parent.question) if linked else parent.question
            if not linked and parent.context_mode == "follow" and parent.before_exchange and not parent.quoted:
                previous = db.execute("""SELECT id FROM exchanges WHERE group_id=? AND context_number=?
                    AND author_id=? AND id<? ORDER BY id DESC LIMIT 1""",
                    (self.group,number,author,parent.before_exchange)).fetchone()
                if previous and not (_NUMBER.search(parent.question) or answer_references(parent.question)):
                    chain = self.memory.parent_questions(self.group,number,previous[0],before_id=parent.before_exchange)
                    if chain:
                        analysis = linked_question("；".join(chain), parent.question)
        # A pending answer is not evidence. Pin questions only, never previews.
        snapshot = linked_snapshot(analysis, None, None)
        db.execute("INSERT INTO research_links VALUES(?,?,?)", (task_id,parent.id,snapshot))

    def admit(self, job, *, replacing: Ticket | None = None):
        now = time()
        with self.write() as db:
            if db.execute("SELECT 1 FROM task_messages WHERE account=? AND group_id=? AND message=?",
                          (self.account, self.group, str(job.message_id))).fetchone():
                return None
            mode = getattr(job.command, "context_mode", "auto")
            number = self._discussion(db, job.user_id)
            cutoff = None
            if replacing is not None:
                # A duplicate, failed insert or context switch must leave the old work intact.
                old = self._get(db, replacing.id)
                # begin() and publish() can commit just before the worker sees their
                # return value. Only a new admission or resume changes arrival time.
                if (not old or old.author != job.user_id or old.context_number != number
                        or (old.sent_at, old.arrived) != (replacing.sent_at, replacing.arrived)
                        or not self._cancel(db, old.id, before_delivery=True)):
                    raise ReplacementUnavailable
                cutoff = old.before_exchange
            elif mode == "follow" and job.reply_message_id is None:
                # A later answer arriving while this request queues must not become its parent.
                cutoff = db.execute("SELECT coalesce(max(id),0)+1 FROM exchanges WHERE group_id=? AND context_number=?",
                                    (self.group, number)).fetchone()[0]
            cur = db.execute("""INSERT INTO answer_tasks
                (account,group_id,source,author,question,quoted,effort,overrides,pause_revision,created,updated,
                 context_number,sent_at,arrived,context_mode,before_exchange,ban_code)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (self.account, self.group, str(job.message_id), job.user_id,
                job.command.argument, job.reply_message_id, job.command.reasoning_effort,
                encode(dict(getattr(job.command, "ask_options", ()))), encode(job.pause_revision), now, now,
                number, getattr(job, "sent_at", now), getattr(job, "arrived", now), mode, cutoff, getattr(job.command, "ban_code", "")))
            self._bind(db, cur.lastrowid, job.message_id)
            if replacing is None and mode == "follow" and job.reply_message_id is None:
                self._pin_pending_follow(db, cur.lastrowid, job.user_id, number, job.command.argument)
            if replacing is not None:
                # Reuse the selected parent and its original snapshot, never the
                # cancelled task's provisional answer or a newer, unrelated reply.
                db.execute("""INSERT INTO research_links(task, parent, conditions)
                    SELECT ?, l.parent, l.conditions FROM research_links l
                    JOIN answer_tasks p ON p.id=l.parent
                    WHERE l.task=? AND p.account=? AND p.group_id=? AND p.context_number=?""",
                    (cur.lastrowid, replacing.id, self.account, self.group, number))
            return self._get(db, cur.lastrowid)

    def schedule(self, task_id, message, operation, revision, *, sent_at=None, arrived=None):
        with self.write() as db:
            task = self._get(db, task_id)
            if not task or task.active:
                return None
            if db.execute("SELECT 1 FROM task_messages WHERE account=? AND group_id=? AND message=?",
                          (self.account, self.group, str(message))).fetchone():
                return None
            self._bind(db, task.id, message)
            db.execute("""UPDATE answer_tasks SET stage='queued', operation=?, note='', updated=?,
                         pause_revision=?, sent_at=?, arrived=? WHERE id=?""",
                       (operation, time(), encode(revision), sent_at or time(), arrived or time(), task.id))
            return self._get(db, task.id)

    def begin(self, task_id, settings):
        with self.write() as db:
            t = self._get(db, task_id)
            if not t or t.stage != 'queued':
                return None
            if t.operation == 'answer':
                db.execute("""UPDATE answer_tasks SET stage='running', attempt=attempt+1, inflight=0,
                     settings=?, updated=?, note='正在核对资料' WHERE id=?""", (encode(settings), time(), t.id))
                db.execute("INSERT INTO task_runs(task_id,attempt,started,settings) VALUES(?,?,?,?)",
                           (t.id,t.attempt+1,time(),encode(settings)))
                db.execute("INSERT INTO task_attempts(task_id,attempt) VALUES(?,?)", (t.id, t.attempt + 1))
            else:
                db.execute("UPDATE answer_tasks SET stage='publishing',updated=? WHERE id=?", (time(), t.id))
            return self._get(db, t.id)

    def update(self, task_id, **changes):
        if not changes.keys() <= {'stage','note','inflight','context_number','before_exchange','plan','version','operation'}:
            raise ValueError('invalid task field')
        changes['updated'] = time()
        with self.write() as db:
            changed = db.execute("UPDATE answer_tasks SET " + ",".join(key + "=?" for key in changes)
                       + " WHERE id=? AND account=? AND group_id=? AND stage!='cancelled'", (*changes.values(), task_id, self.account, self.group)).rowcount
        if changed and changes.get("stage") in ("partial", "interrupted", "rejected", "uncertain"):
            notify(self.memory.path)

    def cancel(self, task_id, *, before_delivery=False):
        """Persist the stop before acknowledging it. Recovery must never restart this attempt."""
        with self.write() as db:
            return self._cancel(db, task_id, before_delivery=before_delivery)

    def _cancel(self, db, task_id, *, before_delivery):
        result = db.execute("""UPDATE answer_tasks SET stage='cancelled',updated=?,inflight=0,
            note='已取消，保留已存结果。' WHERE id=? AND account=? AND group_id=?
            AND ((operation='answer' AND stage IN ('queued','running')) OR
            (? AND stage='publishing' AND operation='send' AND NOT EXISTS (
                SELECT 1 FROM task_outbox WHERE task_id=answer_tasks.id AND generation=answer_tasks.generation)))""",
            (time(), task_id, self.account, self.group, int(before_delivery)))
        return result.rowcount == 1

    def interrupted(self):
        """Called only while holding the account lock. Never auto-bill ambiguous in-flight requests."""
        with self.write() as db:
            rows = db.execute("""SELECT * FROM answer_tasks WHERE account=? AND group_id=?
                              AND stage IN ('queued','running','publishing')
                              ORDER BY coalesce(sent_at,created), coalesce(arrived,created), id""",
                              (self.account, self.group)).fetchall()
            work = []
            for row in rows:
                t = Ticket.from_row(row)
                if t.stage == 'running' and (row['inflight'] or t.attempt >= 3):
                    note = '中断时模型请求的费用未确认，请手动续算。' if row['inflight'] else '多次中断，请手动续算。'
                    db.execute("UPDATE answer_tasks SET stage='interrupted', note=?,updated=? WHERE id=?", (note,time(),t.id))
                    continue
                db.execute("UPDATE answer_tasks SET stage='queued',updated=? WHERE id=?", (time(), t.id))
                work.append(self._get(db,t.id))
        if len(work) < len(rows):
            notify(self.memory.path)
        return work

    def meter(self, ticket, totals: UsageTotals, *, inflight=None, note=None, plan=None):
        """Persist attempt, lifetime and group counters in one atomic update, even on a duplicate callback."""
        new = asdict(totals)
        new.pop('since')
        new.pop('prior_pending')
        with self.write() as db:
            t = self._get(db, ticket.id)
            if not t or t.attempt != ticket.attempt:
                return
            old = json.loads(db.execute("SELECT usage FROM task_attempts WHERE task_id=? AND attempt=?",
                                        (ticket.id, ticket.attempt)).fetchone()[0])
            delta = {k: new[k] - old.get(k, 0) for k in _COUNTS}
            if any(v < 0 for v in delta.values()):
                return
            if t.stage != 'cancelled' and (inflight is not None or note is not None or plan is not None):
                db.execute("""UPDATE answer_tasks SET inflight=coalesce(?,inflight),note=coalesce(?,note),
                              plan=coalesce(?,plan),updated=? WHERE id=?""",
                           (inflight, note, plan, time(), t.id))
            if new == old:
                return self.memory.add_usage(db, self.group, UsageTotals())
            cumulative = {k: t.usage.get(k, 0) + v for k,v in delta.items()}
            cumulative['peak_input_tokens'] = max(t.usage.get('peak_input_tokens',0),totals.peak_input_tokens)
            cumulative['cache_details_missing'] = t.usage.get('cache_details_missing', False) or totals.cache_details_missing
            db.execute("UPDATE task_attempts SET usage=? WHERE task_id=? AND attempt=?",
                       (encode(new), t.id, t.attempt))
            db.execute("UPDATE answer_tasks SET usage=?,updated=? WHERE id=?", (encode(cumulative), time(), t.id))
            return self.memory.add_usage(db, self.group, UsageTotals(**delta, cache_details_missing=totals.cache_details_missing))

    def publish(self, task_id, exchange_id, complete, snapshot):
        data = encode(snapshot)
        with self.write() as db:
            t = self._get(db, task_id)
            if not t or t.stage == "cancelled":
                raise asyncio.CancelledError()
            if t.operation == "copy":
                db.execute("""INSERT INTO task_reviews SELECT task_id, generation+1, verdict, stamp
                              FROM task_reviews WHERE task_id=? AND generation=?""",(t.id,t.generation))
            db.execute("INSERT INTO task_reports(task_id,generation,exchange_id,complete,snapshot) VALUES(?,?,?,?,?)",
                       (t.id, t.generation + 1, exchange_id, int(complete), data))
            # A queue or opening receipt may itself be quoted after completion.
            if exchange_id and complete:
                db.execute("""INSERT OR IGNORE INTO exchange_replies(group_id,message_id,exchange_id)
                    SELECT m.group_id,m.message,e.id FROM task_messages m
                    JOIN exchanges e ON e.id=? AND e.group_id=m.group_id
                    WHERE m.task_id=? AND m.account=? AND m.group_id=?""",
                    (exchange_id, t.id, self.account, self.group))
            db.execute("""UPDATE answer_tasks SET stage='publishing', generation=generation+1,
                        operation='send', inflight=0, note='',updated=? WHERE id=?""", (time(), task_id))
            return self._get(db, task_id)

    def expose(self, ticket, exchange_id):
        # Context zero is staging only. A cancelled draft never joins a conversation.
        with self.write() as db:
            live = self._get(db,ticket.id)
            if not live or live.stage != "publishing" or live.generation != ticket.generation:
                return False
            if exchange_id:
                db.execute("""UPDATE exchanges SET context_number=? WHERE id=? AND group_id=?
                            AND author_id=? AND context_number=0""",
                           (ticket.context_number,exchange_id,self.group,ticket.author))
            return True

    def report_edition(self, ticket, reply_id):
        if reply_id:
            with closing(self.memory._connect()) as db:
                row = db.execute("SELECT generation FROM task_outbox WHERE task_id=? AND message_id=?",
                                 (ticket.id,str(reply_id))).fetchone()
                if row:
                    return row[0]
        return ticket.generation

    def bind_appendix(self, task_id, generation, message):
        """A delivered appendix is a read-only reference, never a task control or an answer."""
        if not message or message == "0":
            return
        with self.write() as db:
            db.execute("""INSERT OR IGNORE INTO appendix_replies
                SELECT t.account, t.group_id, ?, t.id, r.generation
                FROM task_reports r JOIN answer_tasks t ON t.id=r.task_id
                WHERE t.account=? AND t.group_id=? AND t.id=? AND r.generation=?""",
                       (message, self.account, self.group, task_id, generation))

    def resolve_reference(self, number, reply_id, author):
        """Shared reading only. Follow-up questions use the task, lookups also use its quoted edition."""
        version = None
        if reply_id:
            with closing(self.memory._connect()) as db:
                ref = db.execute("""SELECT task_id, generation FROM appendix_replies
                    WHERE account=? AND group_id=? AND message=?""",
                                 (self.account, self.group, str(reply_id))).fetchone()
            if ref and (not number or number == f"T{ref[0]}"):
                number, version = f"T{ref[0]}", ref[1]
        ticket = self.resolve(number, reply_id, author, True, follow_corrections=False)
        if not ticket:
            return None, None
        return ticket, version

    def report_exchange_id(self, ticket):
        """Get only the reference, without decoding a potentially large report."""
        with closing(self.memory._connect()) as db:
            row = db.execute("""SELECT r.exchange_id FROM task_reports r
                JOIN answer_tasks t ON t.id=r.task_id
                WHERE t.account=? AND t.group_id=? AND r.task_id=? AND r.generation=?""",
                (self.account, self.group, ticket.id, ticket.generation)).fetchone()
            return row[0] if row else None

    def prior_match(self, context_number, exchange_ids, *, linked_task=None):
        """Only explicit -ban options on the selected branch, never the group's latest game."""
        if not exchange_ids and linked_task is None:
            return None
        marks = ",".join("?" for _ in exchange_ids) or "NULL"
        scope = self.account, self.group, context_number
        # A follow-up can finish before its parent. Such edges live in
        # research_links even after both answers have been delivered.
        with closing(self.memory._connect()) as db:
            row = db.execute(f"""WITH RECURSIVE roots(task,origin) AS (
                    SELECT task_id,exchange_id FROM task_reports WHERE exchange_id IN ({marks})
                    UNION SELECT ?,0
                ), chain(task,origin,depth,code) AS (
                    SELECT t.id,r.origin,0,t.ban_code FROM roots r JOIN answer_tasks t ON t.id=r.task
                    WHERE t.account=? AND t.group_id=? AND t.context_number=?
                    UNION ALL
                    SELECT p.id,c.origin,c.depth+1,p.ban_code FROM chain c
                    JOIN research_links l ON l.task=c.task JOIN answer_tasks p ON p.id=l.parent
                    WHERE p.account=? AND p.group_id=? AND p.context_number=?
                    AND p.id<c.task AND c.depth<64 AND c.code=''
                ) SELECT origin,code,depth FROM chain WHERE code!=''
                ORDER BY origin DESC,depth LIMIT 1""", (*exchange_ids,linked_task,*scope,*scope)).fetchone()
        if row:
            from .ban_codes import decode
            try:
                match = decode(row[1])
            except ValueError:
                return None
            source = f"第 {exchange_ids.index(row[0])+1} 条题干" if row[0] else "本题"
            if row[2]:
                source += "所承接的原题"
            return (f"{source}指定的前题 Ban 代号 {match.code}。"
                    f"按后续改动和本题判断是否沿用。\n{match.description()}")

    def report(self, ticket):
        with closing(self.memory._connect()) as db:
            row = db.execute("SELECT * FROM task_reports WHERE task_id=? AND generation=?",
                             (ticket.id, ticket.generation)).fetchone()
            if not row:
                return None
            return {**dict(row), 'snapshot': json.loads(row['snapshot']), 'manifest': json.loads(row['manifest'] or 'null')}

    def manifest(self, ticket, data):
        with self.write() as db:
            db.execute("UPDATE task_reports SET manifest=? WHERE task_id=? AND generation=?",
                       (encode(data), ticket.id, ticket.generation))

    def baseline(self, exchange_id, question=""):
        """Only share measured conditions from an explicitly anchored exchange, never an answer cache."""
        with closing(self.memory._connect()) as db:
            row = db.execute("""
                SELECT t.plan FROM answer_tasks t JOIN task_reports r ON r.task_id=t.id
                WHERE t.account=? AND t.group_id=? AND r.exchange_id=?
                AND EXISTS (SELECT 1 FROM task_reports latest WHERE latest.task_id=t.id
                            AND latest.generation=t.generation AND latest.complete=1)
                ORDER BY t.id DESC LIMIT 1""", (self.account,self.group,exchange_id)).fetchone()
        from .task_baseline import resolve
        return resolve(json.loads(row[0]), question) if row and row[0] else None

    def delivery(self, ticket, slot):
        with closing(self.memory._connect()) as db:
            return db.execute("SELECT * FROM task_outbox WHERE task_id=? AND generation=? AND slot=?",
                              (ticket.id, ticket.generation, slot)).fetchone()

    def available_receipt(self, ticket, mid, slot):
        with closing(self.memory._connect()) as db:
            return not db.execute("""
                SELECT 1 FROM task_outbox o JOIN answer_tasks t ON t.id=o.task_id
                WHERE t.account=? AND t.group_id=? AND o.message_id=?
                  AND NOT (o.task_id=? AND o.generation=? AND o.slot=?)
                UNION ALL
                SELECT 1 FROM task_messages WHERE account=? AND group_id=? AND message=? AND task_id<>?
                LIMIT 1""", (self.account,self.group,mid,ticket.id,ticket.generation,slot,
                             self.account,self.group,mid,ticket.id)).fetchone()

    def pending_receipts(self):
        with closing(self.memory._connect()) as db:
            return [r[0] for r in db.execute("""
                SELECT id FROM answer_tasks t WHERE account=? AND group_id=?
                AND stage IN ('accepted','uncertain','partial') AND EXISTS (
                    SELECT 1 FROM task_outbox o WHERE o.task_id=t.id AND o.generation=t.generation
                    AND o.state IN ('accepted','sending'))
                ORDER BY id DESC LIMIT 32""", (self.account, self.group))]

    def confirm_receipts(self, ticket, receipts):
        """Commit late receipts and reply links together, without reopening a newer generation."""
        if not receipts or len(set(receipts.values())) != len(receipts):
            return False
        with self.write() as db:
            live = self._get(db, ticket.id)
            if (not live or live.generation != ticket.generation or live.stage != ticket.stage
                    or live.stage not in ('accepted', 'uncertain', 'partial')):
                return False
            key = (live.id, live.generation)
            report = db.execute("SELECT exchange_id,complete FROM task_reports WHERE task_id=? AND generation=?", key).fetchone()
            if not report:
                return False
            waiting = {r['slot']: r['message_id'] for r in db.execute(
                "SELECT * FROM task_outbox WHERE task_id=? AND generation=? AND state IN ('accepted','sending')", key)}
            if waiting.keys() != receipts.keys():
                return False
            exchange = report['exchange_id']
            for slot, mid in receipts.items():
                if waiting[slot] not in (None, mid):
                    return False
                if db.execute("SELECT 1 FROM task_messages WHERE account=? AND group_id=? AND message=? AND task_id<>?",
                              (self.account, self.group, mid, live.id)).fetchone():
                    return False
                if db.execute("SELECT 1 FROM task_outbox WHERE task_id=? AND generation<>? AND message_id=?",
                              (*key, mid)).fetchone():
                    return False
                if exchange and db.execute("SELECT 1 FROM exchange_replies WHERE group_id=? AND message_id=? AND exchange_id<>?",
                                           (self.group, mid, exchange)).fetchone():
                    return False
            for slot, mid in receipts.items():
                db.execute("UPDATE task_outbox SET state='confirmed',message_id=? WHERE task_id=? AND generation=? AND slot=?",
                           (mid, *key, slot))
                self._bind(db, live.id, mid)
                if exchange:
                    db.execute("""INSERT OR IGNORE INTO exchange_replies(group_id,message_id,exchange_id)
                                  SELECT group_id,?,id FROM exchanges WHERE group_id=? AND id=?""",
                               (mid, self.group, exchange))
            # Delivery may be confirmed hours later. Preserve the original elapsed time.
            if live.stage != 'partial':
                stage, op = ('complete','send') if report['complete'] else ('partial','answer')
                db.execute("UPDATE answer_tasks SET stage=?,operation=?,note='' WHERE id=?", (stage, op, live.id))
        if live.stage != 'partial' and stage == 'partial':
            notify(self.memory.path)
        return True

    def sent(self, ticket, slot, state, message_id=None):
        with self.write() as db:
            db.execute("""INSERT INTO task_outbox VALUES(?,?,?,?,?,?)
                       ON CONFLICT(task_id,generation,slot) DO UPDATE SET state=excluded.state,
                       message_id=excluded.message_id,
                       stamp=CASE WHEN excluded.state='sending' THEN excluded.stamp ELSE task_outbox.stamp END""",
                       (ticket.id, ticket.generation, slot, state, message_id, time()))
            if message_id not in (None, '', '0'):
                self._bind(db, ticket.id, message_id)
