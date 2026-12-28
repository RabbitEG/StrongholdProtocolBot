"""Durable QQ group dialogue, contributed notes, and answer feedback."""

from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from .store import ALIASES, index_tokens, normalize
from .repair_notify import notify
from .usage import UsageTotals


DEFAULT_GROUP_MEMORY_DB = Path(__file__).resolve().parent.parent / "data" / "group_memory.sqlite3"
MAX_NOTE_INPUT = 2500
MAX_FEEDBACK_INPUT = 1200
FEEDBACK_CONTEXT_HOURS = 48
ALIAS_CONFIRM_MINUTES = 5
_FEEDBACK_STATUSES = ("pending", "resolved", "dismissed")
_SQLITE_MAX_ID = 2**63 - 1
_MAX_PARENT_QUESTIONS = 64
_MAX_PARENT_QUESTION_CHARS = 48000
_URL = re.compile(r'https?://[^\s<>"，。！？；、]+', re.IGNORECASE)
_NOTE_ID = re.compile(r"#([0-9]{1,18})")
_FILLER = re.compile(r"卫戍协议|问题|一下|上次|前面|之前|什么|多少|怎么|能不能|帮我|分别|如果")
_FEEDBACK_FILLER = re.compile(
    r"技能|伤害|数值|输出|计算|对比|比较|收益|效果|查询|机制|到底|情况下|情况|还是|哪个|可以|需要"
)
_ALIASES = re.compile("|".join(re.escape(key) for key in sorted(ALIASES, key=len, reverse=True)))
_SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_releases (
    version TEXT PRIMARY KEY, account TEXT NOT NULL, group_id TEXT NOT NULL,
    entry TEXT NOT NULL, state TEXT NOT NULL, message_id TEXT,
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bot_private_releases (
    version TEXT PRIMARY KEY, account TEXT NOT NULL, user_id TEXT NOT NULL,
    entry TEXT NOT NULL, state TEXT NOT NULL, message_id TEXT,
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bot_service_switches (
    scope TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    pause_revision INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS context_starts (
    group_id TEXT NOT NULL,
    context_number INTEGER NOT NULL,
    author_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (group_id, context_number)
);
CREATE TABLE IF NOT EXISTS active_contexts (
    group_id TEXT NOT NULL PRIMARY KEY,
    context_number INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS group_operator_aliases (
    group_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    operator TEXT NOT NULL,
    PRIMARY KEY (group_id, alias)
);
CREATE TABLE IF NOT EXISTS migrated_operator_aliases (
    group_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    operator TEXT NOT NULL,
    PRIMARY KEY (group_id, alias)
);
CREATE TABLE IF NOT EXISTS pending_alias_updates (
    group_id TEXT NOT NULL,
    author_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    options TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (group_id, author_id)
);
CREATE TABLE IF NOT EXISTS group_skill_preferences (
    group_id TEXT NOT NULL,
    operator TEXT NOT NULL,
    skills TEXT NOT NULL,
    PRIMARY KEY (group_id, operator)
);
CREATE TABLE IF NOT EXISTS match_bans (
    account TEXT NOT NULL, group_id TEXT NOT NULL, code TEXT NOT NULL, seen REAL NOT NULL,
    mapping_version TEXT NOT NULL DEFAULT '1.0',
    PRIMARY KEY (account, group_id, code)
);
CREATE TABLE IF NOT EXISTS player_teams (
    account TEXT NOT NULL, group_id TEXT NOT NULL, author TEXT NOT NULL,
    label TEXT NOT NULL, members TEXT NOT NULL,
    PRIMARY KEY (account, group_id, author, label)
);
CREATE TABLE IF NOT EXISTS player_matches (
    account TEXT NOT NULL, group_id TEXT NOT NULL, author TEXT NOT NULL, code TEXT NOT NULL,
    PRIMARY KEY (account, group_id, author)
);
CREATE TABLE IF NOT EXISTS match_reports (
    account TEXT NOT NULL, group_id TEXT NOT NULL, message_id TEXT NOT NULL, code TEXT NOT NULL,
    PRIMARY KEY (account, group_id, message_id)
);
CREATE TABLE IF NOT EXISTS group_model_usage (
    group_id TEXT NOT NULL PRIMARY KEY,
    started_at TEXT NOT NULL,
    cost_nanos INTEGER NOT NULL,
    calls INTEGER NOT NULL,
    priced_calls INTEGER NOT NULL,
    jev_calls INTEGER NOT NULL,
    cache_details_missing INTEGER NOT NULL,
    jev_cost_nanos INTEGER NOT NULL DEFAULT 0,
    jev_priced_calls INTEGER NOT NULL DEFAULT 0,
    deepseek_cost_cny_nanos INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS billing_cutoffs (
    group_id TEXT PRIMARY KEY, ended_at TEXT NOT NULL, pending INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS openai_usage_archive (
    period TEXT NOT NULL, group_id TEXT NOT NULL,
    started_at TEXT NOT NULL, ended_at TEXT NOT NULL,
    cost_nanos INTEGER NOT NULL, PRIMARY KEY (period, group_id)
);
CREATE TABLE IF NOT EXISTS group_answer_traces (
    id INTEGER PRIMARY KEY,
    group_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    exchange_id INTEGER,
    saved_at TEXT NOT NULL,
    completed INTEGER NOT NULL,
    events TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS group_answer_traces_recent ON group_answer_traces (group_id, id DESC);
CREATE TABLE IF NOT EXISTS exchanges (
    id INTEGER PRIMARY KEY,
    group_id TEXT NOT NULL,
    context_number INTEGER NOT NULL,
    author_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    topic TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS exchanges_group_context
    ON exchanges (group_id, context_number, id DESC);
CREATE INDEX IF NOT EXISTS exchanges_group_context_author
    ON exchanges (group_id, context_number, author_id, id DESC);
CREATE TABLE IF NOT EXISTS exchange_lineage (
    exchange_id INTEGER PRIMARY KEY,
    parent_id INTEGER NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS exchange_search USING fts5(question_terms, answer_terms);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id TEXT NOT NULL,
    author_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    original_text TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    source_urls TEXT NOT NULL,
    organized INTEGER NOT NULL,
    UNIQUE(group_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS notes_by_group ON notes (group_id, id DESC);
CREATE VIRTUAL TABLE IF NOT EXISTS note_search USING fts5(title_terms, body_terms);
CREATE TABLE IF NOT EXISTS exchange_replies (
    group_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    exchange_id INTEGER NOT NULL,
    PRIMARY KEY (group_id, message_id)
);
CREATE TABLE IF NOT EXISTS answer_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange_id INTEGER NOT NULL,
    author_id TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'resolved', 'dismissed')),
    created_at TEXT NOT NULL,
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '',
    UNIQUE (exchange_id, author_id, text)
);
CREATE INDEX IF NOT EXISTS answer_feedback_queue ON answer_feedback (status, id DESC);
"""
_FEEDBACK_SELECT = """
SELECT f.id, e.group_id, e.context_number, f.exchange_id, f.author_id, f.text,
       f.status, f.created_at, f.reviewed_at, f.review_note, e.question, e.answer
FROM answer_feedback AS f
JOIN exchanges AS e ON e.id = f.exchange_id
"""


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tokens(text: str) -> list[str]:
    expanded = _ALIASES.sub(lambda found: f" {ALIASES[found[0]]} {found[0]} ", normalize(text))
    return index_tokens(_FILLER.sub(" ", expanded))


def _match(query: str) -> str:
    keys = list(dict.fromkeys(token for token in _tokens(query[:500]) if len(token) >= 2 and not token.isdigit()))
    return " OR ".join(f'"{key}"' for key in keys[:60])


def _feedback_terms(question: str) -> list[str]:
    return list(dict.fromkeys(
        token for token in _tokens(_FEEDBACK_FILLER.sub(" ", normalize(question[:500])))
        if len(token) >= 2 and not token.isdigit()
    ))[:60]


def _source_urls(original: str) -> tuple[str, ...]:
    urls = []
    for match in _URL.finditer(original):
        url = match[0].rstrip(".,;!?)]}）】")
        try:
            parts = urlsplit(url)
            if not parts.hostname or parts.username or parts.password or len(url) > 320:
                continue
        except ValueError:
            continue
        if url not in urls:
            urls.append(url)
        if len(urls) == 3:
            break
    return tuple(urls)


def validate_note(text: str) -> str:
    text = text.strip()
    if not text:
        raise ValueError("请在 /memory 后写要保存的卫戍协议知识。")
    if len(text) > MAX_NOTE_INPUT:
        raise ValueError(f"每条知识最多 {MAX_NOTE_INPUT} 个字。")
    if not _tokens(_URL.sub("", text)):
        raise ValueError("请写出至少一条可检索的知识内容。")
    return text


def local_note(text: str) -> tuple[str, str]:
    """Preserve all submitted wording if the model cannot curate it."""
    title = _URL.sub("", text).strip().splitlines()[0].strip()[:60]
    return title, text


def _fingerprint(text: str) -> str:
    return sha256(" ".join(normalize(text).split()).encode()).hexdigest()


@dataclass(frozen=True)
class ContextSummary:
    number: int
    first_question: str | None


@dataclass(frozen=True)
class Exchange:
    id: int
    topic: str
    question: str
    answer: str
    author_id: str = ""

    def prompt_data(self, current_author_id: str) -> dict:
        return {
            "答复编号": self.id,
            "提问者": "当前提问者" if self.author_id == current_author_id else "其他群成员",
            "问题": self.question[:480],
            "当时回复": self.answer[:1000],
        }


@dataclass(frozen=True)
class AnswerFeedback:
    id: int
    group_id: str
    context_number: int
    exchange_id: int
    author_id: str
    text: str
    status: str
    created_at: str
    reviewed_at: str | None
    review_note: str
    question: str
    answer: str

    def prompt_data(self) -> dict:
        return {
            "反馈编号": self.id, "答复编号": self.exchange_id, "原问题": self.question[:180],
            "待人工核验的反馈": self.text[:500],
        }


@dataclass(frozen=True)
class MemoryNote:
    id: int
    title: str
    body: str
    source_urls: tuple[str, ...]
    created_at: str
    author_id: str
    organized: bool
    original_text: str

    def prompt_data(self) -> dict:
        return {
            "记录": self.id, "标题": self.title, "内容": self.body[:950],
            "投稿人所给来源（未核验）": self.source_urls,
            "原文节选": self.original_text[:480] if self.organized else None,
            "状态": "群友投稿，未核验",
        }


def _note(row: sqlite3.Row) -> MemoryNote:
    return MemoryNote(
        id=row["id"], title=row["title"], body=row["body"], source_urls=tuple(json.loads(row["source_urls"])),
        created_at=row["created_at"], author_id=row["author_id"], organized=bool(row["organized"]),
        original_text=row["original_text"],
    )


def _valid_record_id(value: int) -> bool:
    return type(value) is int and 0 < value <= _SQLITE_MAX_ID


def _reply_key(message_id: str) -> str:
    if type(message_id) not in (int, str) or not re.fullmatch(r"-?[0-9]{1,19}", str(message_id)):
        raise ValueError("无法识别所引用消息的编号。")
    return str(int(message_id))


@dataclass(frozen=True)
class BotServiceState:
    bot_enabled: bool
    group_enabled: bool
    pause_revision: tuple[int, int]

    @property
    def accepting(self) -> bool:
        return self.bot_enabled and self.group_enabled

    def describe(self) -> str:
        bot = "开启" if self.bot_enabled else "暂停"
        group = "开启" if self.group_enabled else "暂停"
        effective = "接收指令" if self.accepting else "暂停接收指令"
        return f"整个 Bot · {bot}\n本群 · {group}\n当前 · {effective}"


class GroupMemory:
    """Persist current and archived group contexts independently of the PRTS snapshot."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or os.getenv("STRONGHOLD_GROUP_MEMORY_DB") or DEFAULT_GROUP_MEMORY_DB).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(_SCHEMA)
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                if "mapping_version" not in {r["name"] for r in connection.execute("PRAGMA table_info(match_bans)")}:
                    connection.execute("ALTER TABLE match_bans ADD COLUMN mapping_version TEXT NOT NULL DEFAULT '1.0'")
                # Seed once. Keep the legacy table as a rollback snapshot, never
                # reimport it on restart (especially after a /skill -del).
                if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='shared_skill_preferences'").fetchone():
                    connection.execute("CREATE TABLE shared_skill_preferences (operator TEXT PRIMARY KEY, skills TEXT NOT NULL)")
                    primary = os.getenv("QQ_GROUP_IDS", "").split(",")[0].strip()
                    connection.execute("""
                        INSERT INTO shared_skill_preferences
                        SELECT operator, coalesce(max(CASE WHEN group_id=? THEN skills END), min(skills))
                        FROM group_skill_preferences GROUP BY operator
                        HAVING count(DISTINCT skills)=1 OR max(group_id=?)=1
                    """, (primary, primary))
                usage_columns = {row["name"] for row in connection.execute("PRAGMA table_info(group_model_usage)")}
                for column in ("jev_cost_nanos", "jev_priced_calls", "deepseek_cost_cny_nanos"):
                    if column not in usage_columns:
                        connection.execute(f"ALTER TABLE group_model_usage ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
                columns = {row["name"] for row in connection.execute("PRAGMA table_info(pending_alias_updates)")}
                if "operator" in columns:
                    connection.execute("ALTER TABLE pending_alias_updates RENAME COLUMN operator TO options")
                    rows = connection.execute("SELECT group_id, author_id, options FROM pending_alias_updates").fetchall()
                    connection.executemany(
                        "UPDATE pending_alias_updates SET options = ? WHERE group_id = ? AND author_id = ?",
                        [(json.dumps([option]), group, author) for group, author, option in rows],
                    )
                if "scope" not in columns:
                    connection.execute("ALTER TABLE pending_alias_updates ADD COLUMN scope TEXT NOT NULL DEFAULT 'group'")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def bot_service_state(self, group_id: str) -> BotServiceState:
        with closing(self._connect()) as connection:
            states = {row["scope"]: (bool(row["enabled"]), row["pause_revision"]) for row in connection.execute(
                "SELECT scope, enabled, pause_revision FROM bot_service_switches WHERE scope IN ('all', ?)",
                (group_id,),
            )}
        bot, bot_revision = states.get("all", (True, 0))
        group, group_revision = states.get(group_id, (True, 0))
        return BotServiceState(bot, group, (bot_revision, group_revision))

    def set_bot_service(self, group_id: str | None, enabled: bool) -> None:
        scope = group_id if group_id is not None else "all"
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO bot_service_switches (scope, enabled, pause_revision) VALUES (?, ?, ?) "
                "ON CONFLICT(scope) DO UPDATE SET enabled = excluded.enabled, "
                "pause_revision = bot_service_switches.pause_revision + excluded.pause_revision "
                "WHERE bot_service_switches.enabled != excluded.enabled",
                (scope, enabled, int(not enabled)),
            )

    def operator_aliases(self, group_id: str) -> dict[str, str]:
        with closing(self._connect()) as connection:
            return dict(connection.execute(
                "SELECT alias, operator FROM group_operator_aliases WHERE group_id = ? ORDER BY alias", (group_id,),
            ))

    def global_operator_aliases(self) -> dict[str, str]:
        return self.operator_aliases("__global__")

    def local_operator_aliases(self, group_id: str) -> dict[str, str]:
        with closing(self._connect()) as connection:
            return dict(connection.execute(
                "SELECT g.alias, g.operator FROM group_operator_aliases g "
                "LEFT JOIN migrated_operator_aliases m ON m.group_id = g.group_id AND m.alias = g.alias "
                "WHERE g.group_id = ? AND (m.alias IS NULL OR m.operator != g.operator) ORDER BY g.alias",
                (group_id,),
            ))

    def migrate_operator_aliases(self) -> dict:
        """Promote legacy group aliases atomically while preserving conflicting group overrides."""
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT group_id, alias, operator FROM group_operator_aliases "
                "WHERE group_id != '__global__' ORDER BY alias, group_id"
            ).fetchall()
            grouped = {}
            for group, alias, target in rows:
                grouped.setdefault(alias, []).append((group, target))
            promoted, conflicts = [], {}
            for alias, entries in grouped.items():
                targets = {target for _, target in entries}
                existing = connection.execute(
                    "SELECT operator FROM group_operator_aliases WHERE group_id = '__global__' AND alias = ?",
                    (alias,),
                ).fetchone()
                if len(targets) != 1 or existing is not None and existing["operator"] not in targets:
                    conflicts[alias] = sorted(targets | ({existing["operator"]} if existing else set()))
                    continue
                target = next(iter(targets))
                if existing is None:
                    connection.execute("INSERT INTO group_operator_aliases VALUES ('__global__', ?, ?)", (alias, target))
                    promoted.append(alias)
                connection.executemany(
                    "INSERT OR IGNORE INTO migrated_operator_aliases VALUES (?, ?, ?)",
                    [(group, alias, target) for group, _ in entries],
                )
            return {"promoted": promoted, "conflicts": conflicts}

    def save_operator_alias(self, group_id: str, alias: str, operator: str) -> None:
        with closing(self._connect()) as connection, connection:
            self._write_operator_alias(connection, group_id, alias, operator)

    @staticmethod
    def _write_operator_alias(connection: sqlite3.Connection, group_id: str, alias: str, operator: str) -> None:
        connection.execute(
            "INSERT INTO group_operator_aliases VALUES (?, ?, ?) "
            "ON CONFLICT(group_id, alias) DO UPDATE SET operator = excluded.operator",
            (group_id, alias, operator),
        )
        if group_id != "__global__":
            connection.execute("DELETE FROM migrated_operator_aliases WHERE group_id = ? AND alias = ?", (group_id, alias))
        connection.execute("DELETE FROM pending_alias_updates WHERE group_id = ? AND alias = ?", (group_id, alias))

    def stage_operator_alias(self, group_id: str, author_id: str, alias: str, options: tuple[str, ...], *, scope: str = "group") -> None:
        now = datetime.now(timezone.utc)
        expires = (now + timedelta(minutes=ALIAS_CONFIRM_MINUTES)).isoformat()
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM pending_alias_updates WHERE expires_at <= ?", (now.isoformat(),))
            connection.execute(
                "INSERT INTO pending_alias_updates (group_id, author_id, alias, options, expires_at, scope) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(group_id, author_id) DO UPDATE SET alias = excluded.alias, options = excluded.options, "
                "expires_at = excluded.expires_at, scope = excluded.scope",
                (group_id, author_id, alias, json.dumps(options), expires, scope),
            )

    def clear_operator_alias_proposal(self, group_id: str, author_id: str) -> bool:
        with closing(self._connect()) as connection, connection:
            return connection.execute(
                "DELETE FROM pending_alias_updates WHERE group_id = ? AND author_id = ?",
                (group_id, author_id),
            ).rowcount > 0

    def confirm_operator_alias(self, group_id: str, author_id: str, choice: int | None = None) -> tuple[str, str, str] | None:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT alias, options, scope FROM pending_alias_updates WHERE group_id = ? AND author_id = ? AND expires_at > ?",
                (group_id, author_id, datetime.now(timezone.utc).isoformat()),
            ).fetchone()
            if row is None:
                return None
            options = json.loads(row["options"])
            if choice is None and len(options) == 1:
                choice = 1
            if choice is None or not 1 <= choice <= len(options):
                raise ValueError(f"请选择候选编号（1–{len(options)}）。")
            name = options[choice - 1]
            destination = group_id if row["scope"] == "group" else "__global__"
            self._write_operator_alias(connection, destination, row["alias"], name)
            connection.execute("DELETE FROM pending_alias_updates WHERE group_id = ? AND author_id = ?", (group_id, author_id))
            return row["alias"], name, row["scope"]

    def delete_operator_alias(self, group_id: str, alias: str) -> bool:
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM pending_alias_updates WHERE group_id = ? AND alias = ?", (group_id, alias))
            connection.execute("DELETE FROM migrated_operator_aliases WHERE group_id = ? AND alias = ?", (group_id, alias))
            return connection.execute(
                "DELETE FROM group_operator_aliases WHERE group_id = ? AND alias = ?", (group_id, alias),
            ).rowcount > 0

    def skill_preferences(self, group_id: str) -> dict[str, tuple[int, ...]]:
        with closing(self._connect()) as connection:
            return {operator: tuple(json.loads(skills)) for operator, skills in connection.execute(
                "SELECT operator, skills FROM shared_skill_preferences ORDER BY operator",
            )}

    def save_skill_preference(self, group_id: str, operator: str, skills: tuple[int, ...]) -> None:
        if not skills or len(set(skills)) != len(skills) or any(type(n) is not int or n not in (1, 2, 3) for n in skills):
            raise ValueError("技能请填 S1、S2 或 S3，每个技能只填一次。")
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO shared_skill_preferences VALUES (?, ?) "
                "ON CONFLICT(operator) DO UPDATE SET skills = excluded.skills",
                (operator, json.dumps(skills)),
            )

    def delete_skill_preference(self, group_id: str, operator: str) -> bool:
        with closing(self._connect()) as connection, connection:
            return connection.execute(
                "DELETE FROM shared_skill_preferences WHERE operator = ?", (operator,),
            ).rowcount > 0

    def archive_openai(self, period: str) -> None:
        """Close a deployment billing period once, with workers stopped. Never store credentials."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM openai_usage_archive WHERE period=?", (period,)).fetchone():
                return
            db.execute("""
                INSERT INTO openai_usage_archive(period, group_id, started_at, ended_at, cost_nanos)
                SELECT ?, g.group_id, COALESCE(
                    (SELECT MAX(a.ended_at) FROM openai_usage_archive a WHERE a.group_id=g.group_id),
                    g.started_at), ?, g.cost_nanos FROM group_model_usage g
            """, (period, _timestamp()))
            db.execute("""
                INSERT OR REPLACE INTO billing_cutoffs(group_id, ended_at, pending)
                SELECT g.group_id, a.ended_at, g.calls-g.priced_calls+g.jev_calls-g.jev_priced_calls
                FROM group_model_usage g JOIN openai_usage_archive a ON a.group_id=g.group_id
                WHERE a.period=?
            """, (period,))
            # Main call counts include DeepSeek and failed calls without provider metadata.
            # They are historical totals. Only OpenAI's cost has a new baseline.
            db.execute("UPDATE group_model_usage SET cost_nanos=0")

    def record_group_usage(self, group_id: str, usage: UsageTotals) -> UsageTotals:
        """Add completed command usage and return the group's total in the same transaction."""
        with closing(self._connect()) as connection, connection:
            return self.add_usage(connection, group_id, usage)

    @staticmethod
    def add_usage(connection: sqlite3.Connection, group_id: str, usage: UsageTotals) -> UsageTotals:
        """Apply an increment inside the caller's transaction (including a task checkpoint)."""
        if any((usage.calls, usage.jev_calls, usage.priced_calls, usage.jev_priced_calls,
                usage.cost_nanos, usage.jev_cost_nanos, usage.deepseek_cost_cny_nanos, usage.cache_details_missing)):
            connection.execute(
                """
                INSERT INTO group_model_usage
                    (group_id, started_at, cost_nanos, calls, priced_calls, jev_calls, cache_details_missing,
                     jev_cost_nanos, jev_priced_calls, deepseek_cost_cny_nanos)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(group_id) DO UPDATE SET
                    cost_nanos = cost_nanos + excluded.cost_nanos,
                    calls = calls + excluded.calls,
                    priced_calls = priced_calls + excluded.priced_calls,
                    jev_calls = jev_calls + excluded.jev_calls,
                    jev_cost_nanos = jev_cost_nanos + excluded.jev_cost_nanos,
                    jev_priced_calls = jev_priced_calls + excluded.jev_priced_calls,
                    deepseek_cost_cny_nanos = deepseek_cost_cny_nanos + excluded.deepseek_cost_cny_nanos,
                    cache_details_missing = max(cache_details_missing, excluded.cache_details_missing)
                """,
                (group_id, _timestamp(), usage.cost_nanos, usage.calls, usage.priced_calls,
                 usage.jev_calls, usage.cache_details_missing, usage.jev_cost_nanos, usage.jev_priced_calls,
                 usage.deepseek_cost_cny_nanos),
            )
        row = connection.execute("""
            SELECT g.*, COALESCE(b.pending, 0) AS prior_pending FROM group_model_usage g
            LEFT JOIN billing_cutoffs b USING (group_id) WHERE g.group_id=?
        """, (group_id,)).fetchone()
        if row is None:
            return UsageTotals()
        return UsageTotals(
            cost_nanos=row["cost_nanos"], calls=row["calls"], priced_calls=row["priced_calls"],
            jev_calls=row["jev_calls"], cache_details_missing=bool(row["cache_details_missing"]),
            since=datetime.fromisoformat(row["started_at"]), prior_pending=row["prior_pending"],
            jev_cost_nanos=row["jev_cost_nanos"], jev_priced_calls=row["jev_priced_calls"],
            deepseek_cost_cny_nanos=row["deepseek_cost_cny_nanos"],
        )

    def record_answer_trace(
        self, group_id: str, message_id: int, exchange_id: int | None, completed: bool, events: list[dict],
    ) -> None:
        """Keep the last 100 execution summaries per group in its private SQLite database."""
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO group_answer_traces (group_id, message_id, exchange_id, saved_at, completed, events) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (group_id, str(message_id), exchange_id, _timestamp(), completed,
                 json.dumps(events, ensure_ascii=False, separators=(",", ":"))),
            )
            connection.execute(
                "DELETE FROM group_answer_traces WHERE group_id = ? AND id < "
                "(SELECT id FROM group_answer_traces WHERE group_id = ? ORDER BY id DESC LIMIT 1 OFFSET 99)",
                (group_id, group_id),
            )

    @staticmethod
    def _latest(connection: sqlite3.Connection, group_id: str) -> int:
        return connection.execute(
            "SELECT coalesce(max(context_number), 1) FROM context_starts WHERE group_id = ?", (group_id,),
        ).fetchone()[0]

    def _current(self, connection: sqlite3.Connection, group_id: str) -> int:
        row = connection.execute("SELECT context_number FROM active_contexts WHERE group_id = ?", (group_id,)).fetchone()
        # Databases created before resume used the newest context automatically.
        return row["context_number"] if row is not None else self._latest(connection, group_id)

    @staticmethod
    def _activate(connection: sqlite3.Connection, group_id: str, context_number: int) -> None:
        connection.execute(
            "INSERT INTO active_contexts (group_id, context_number) VALUES (?, ?) "
            "ON CONFLICT(group_id) DO UPDATE SET context_number = excluded.context_number",
            (group_id, context_number),
        )

    def context_number(self, group_id: str) -> int:
        with closing(self._connect()) as connection:
            return self._current(connection, group_id)

    def start_context(self, group_id: str, author_id: str) -> int:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            context_number = self._latest(connection, group_id) + 1
            connection.execute(
                "INSERT INTO context_starts VALUES (?, ?, ?, ?)", (group_id, context_number, author_id, _timestamp()),
            )
            self._activate(connection, group_id, context_number)
        return context_number

    def resume_context(self, group_id: str, context_number: int) -> bool:
        """Activate one existing context within this group."""
        if type(context_number) is not int or not 0 < context_number < 2**63:
            return False
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if context_number != 1 and connection.execute(
                "SELECT 1 FROM context_starts WHERE group_id = ? AND context_number = ?", (group_id, context_number),
            ).fetchone() is None:
                return False
            self._activate(connection, group_id, context_number)
        return True

    def list_contexts(
        self, group_id: str, *, before: int | None = None, limit: int = 8,
    ) -> tuple[int, list[ContextSummary]]:
        """Read the active pointer and a page of contexts from one database snapshot."""
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN")
            current = self._current(connection, group_id)
            rows = connection.execute(
                """
                WITH contexts(number) AS (
                    SELECT context_number FROM context_starts WHERE group_id = ? AND context_number > 1
                    UNION ALL SELECT 1
                )
                SELECT number, (
                    SELECT question FROM exchanges
                    WHERE group_id = ? AND context_number = contexts.number ORDER BY id LIMIT 1
                ) AS first_question
                FROM contexts WHERE ? IS NULL OR number < ?
                ORDER BY number DESC LIMIT ?
                """,
                (group_id, group_id, before, before, min(max(limit, 0), 20)),
            ).fetchall()
        return current, [ContextSummary(**dict(row)) for row in rows]

    def add_exchange(
        self, group_id: str, context_number: int, author_id: str, topic: str, question: str, answer: str,
        *, parent_id: int | None = None, task_id: int | None = None, draft: bool = False,
    ) -> int:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if task_id is not None and not connection.execute(
                "SELECT 1 FROM answer_tasks WHERE id=? AND group_id=? AND stage='running'", (task_id, group_id),
            ).fetchone():
                raise ValueError("已停止的研究不能写入新答复。")
            if parent_id is not None:
                if not _valid_record_id(parent_id) or not connection.execute(
                    "SELECT 1 FROM exchanges WHERE id = ? AND group_id = ? AND context_number = ? AND topic = ?",
                    (parent_id, group_id, context_number, topic),
                ).fetchone():
                    raise ValueError("无法关联不同群、会话或主题的问题。")
            row = connection.execute(
                "INSERT INTO exchanges (group_id, context_number, author_id, created_at, topic, question, answer) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (group_id, 0 if draft else context_number, author_id, _timestamp(), topic, question, answer),
            )
            connection.execute("INSERT INTO exchange_search(rowid, question_terms, answer_terms) VALUES (?, ?, ?)", (
                row.lastrowid, " ".join(_tokens(question)), " ".join(_tokens(answer)),
            ))
            if parent_id is not None:
                if parent_id >= row.lastrowid:
                    raise ValueError("无法关联较新问题。")
                connection.execute("INSERT INTO exchange_lineage (exchange_id, parent_id) VALUES (?, ?)",
                                   (row.lastrowid, parent_id))
            return row.lastrowid

    def direct_parent(self, group_id: str, context_number: int, exchange_id: int) -> Exchange | None:
        """Resolve a repeated follow-up against the same earlier question."""
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT p.id, p.topic, p.question, p.answer, p.author_id FROM exchanges c "
                "JOIN exchange_lineage l ON c.id=l.exchange_id JOIN exchanges p ON p.id=l.parent_id "
                "WHERE c.group_id=? AND c.context_number=? AND c.id=? AND p.id<c.id "
                "AND c.group_id=p.group_id AND c.context_number=p.context_number AND c.topic=p.topic",
                (group_id, context_number, exchange_id),
            ).fetchone()
            return Exchange(**dict(row)) if row else None

    def parent_questions(
        self, group_id: str, context_number: int, exchange_id: int, *, before_id: int | None = None,
    ) -> tuple[str, ...]:
        chain = self.question_chain(group_id, context_number, exchange_id, before_id=before_id)
        return tuple(question for _, question in chain)

    def question_chain(
        self, group_id: str, context_number: int, exchange_id: int, *, before_id: int | None = None,
    ) -> tuple[tuple[int, str], ...]:
        """Return explicitly linked questions in chronological order from one snapshot."""
        if (not _valid_record_id(exchange_id)
                or before_id is not None and not _valid_record_id(before_id)):
            return ()
        if before_id is not None and exchange_id >= before_id:
            return ()
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN")
            topic = None
            current = exchange_id
            seen = set()
            result = []
            remaining = _MAX_PARENT_QUESTION_CHARS
            while current is not None and len(result) < _MAX_PARENT_QUESTIONS:
                if current in seen or before_id is not None and current >= before_id:
                    return ()
                seen.add(current)
                row = connection.execute(
                    "SELECT CASE WHEN length(e.question) <= ? THEN e.question END AS question, "
                    "e.topic, l.parent_id FROM exchanges e "
                    "LEFT JOIN exchange_lineage l ON l.exchange_id = e.id "
                    "WHERE e.id = ? AND e.group_id = ? AND e.context_number = ?",
                    (remaining, current, group_id, context_number),
                ).fetchone()
                if row is None or topic is not None and row["topic"] != topic:
                    return ()
                topic = row["topic"]
                if row["question"] is None:
                    break
                result.append((current, row["question"]))
                remaining -= len(row["question"])
                parent = row["parent_id"]
                if parent is not None and (not _valid_record_id(parent) or parent >= current):
                    return ()
                current = parent
        return tuple(reversed(result))

    def bind_reply(self, group_id: str, exchange_id: int, message_id: str) -> None:
        key = _reply_key(message_id)
        if not _valid_record_id(exchange_id):
            raise ValueError("无法识别答复编号。")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            exchange = connection.execute(
                "SELECT id FROM exchanges WHERE group_id = ? AND id = ?", (group_id, exchange_id),
            ).fetchone()
            if exchange is None:
                raise ValueError("本群找不到这个答复编号。")
            connection.execute(
                "INSERT INTO exchange_replies (group_id, message_id, exchange_id) VALUES (?, ?, ?) "
                "ON CONFLICT(group_id, message_id) DO NOTHING", (group_id, key, exchange_id),
            )
            saved = connection.execute(
                "SELECT exchange_id FROM exchange_replies WHERE group_id = ? AND message_id = ?", (group_id, key),
            ).fetchone()
            if saved["exchange_id"] != exchange_id:
                raise ValueError("同一条群消息已关联到另一个答复。")

    def referenced_exchange(
        self, group_id: str, context_number: int, *, exchange_id: int | None, reply_message_id: str | None,
    ) -> Exchange | None:
        query = (
            "SELECT id, topic, question, answer, author_id FROM exchanges "
            "WHERE group_id = ? AND context_number = ? AND "
        )
        with closing(self._connect()) as connection:
            if exchange_id is not None:
                row = connection.execute(query + "id = ?", (group_id, context_number, exchange_id)).fetchone()
            elif reply_message_id:
                key = _reply_key(reply_message_id)
                row = connection.execute(
                    query + "id = coalesce("
                    "(SELECT exchange_id FROM exchange_replies WHERE group_id = ? AND message_id = ?), "
                    "(SELECT exchange_id FROM group_answer_traces WHERE group_id = ? AND message_id = ? "
                    "AND exchange_id IS NOT NULL ORDER BY id DESC LIMIT 1))",
                    (group_id, context_number, group_id, key, group_id, key),
                ).fetchone()
            else:
                row = None
            # Older databases and non-QQ clients have no task tables.
            if row and connection.execute("SELECT 1 FROM sqlite_master WHERE name='task_corrections'").fetchone():
                latest = connection.execute("""
                    SELECT e.id, e.topic, e.question, e.answer, e.author_id
                    FROM task_reports origin
                    LEFT JOIN task_corrections c ON c.original=origin.task_id
                    JOIN task_reports newer ON newer.task_id=coalesce(c.replacement,origin.task_id)
                         AND (c.replacement IS NOT NULL OR newer.generation>origin.generation)
                    JOIN exchanges e ON e.id=newer.exchange_id
                    WHERE origin.exchange_id=? AND newer.complete=1
                    AND e.group_id=? AND e.context_number=? AND e.topic=?
                    ORDER BY newer.generation DESC LIMIT 1""",
                    (row['id'], group_id, context_number, row['topic'])).fetchone()
                row = latest or row
        return Exchange(**dict(row)) if row else None

    def add_feedback(
        self, group_id: str, author_id: str, text: str, *,
        exchange_id: int | None = None, reply_message_id: str | None = None,
    ) -> AnswerFeedback:
        text = text.strip()
        if not text:
            raise ValueError("请写明这次答复哪里需要修正。")
        if len(text) > MAX_FEEDBACK_INPUT:
            raise ValueError(f"每条反馈最多 {MAX_FEEDBACK_INPUT} 个字。")

        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if exchange_id is not None:
                if not _valid_record_id(exchange_id):
                    raise ValueError("无法识别答复编号。")
                target = connection.execute(
                    "SELECT id FROM exchanges WHERE group_id = ? AND id = ?", (group_id, exchange_id),
                ).fetchone()
                error = "本群找不到这个答复编号。"
            elif reply_message_id is not None:
                target = connection.execute(
                    "SELECT e.id FROM exchange_replies AS r JOIN exchanges AS e ON e.id = r.exchange_id "
                    "WHERE r.group_id = ? AND r.message_id = ? AND e.group_id = r.group_id",
                    (group_id, _reply_key(reply_message_id)),
                ).fetchone()
                error = "引用的消息没有对应的已保存答复，请使用答复编号。"
            else:
                target = connection.execute(
                    "SELECT id FROM exchanges WHERE group_id = ? AND context_number = ? AND author_id = ? "
                    "ORDER BY id DESC LIMIT 1", (group_id, self._current(connection, group_id), author_id),
                ).fetchone()
                error = "当前讨论中没有你发起的答复，请引用要反馈的答复或指定答复编号。"
            if target is None or connection.execute(
                "SELECT 1 FROM exchanges WHERE id=? AND (context_number=0 OR (context_number<0 AND author_id!=?))",
                (target["id"],author_id),
            ).fetchone():
                raise ValueError(error)

            key = (target["id"], author_id, text)
            inserted = connection.execute(
                "INSERT INTO answer_feedback (exchange_id, author_id, text, created_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(exchange_id, author_id, text) DO NOTHING", (*key, _timestamp()),
            ).rowcount
            row = connection.execute(
                _FEEDBACK_SELECT + "WHERE f.exchange_id = ? AND f.author_id = ? AND f.text = ?", key,
            ).fetchone()
        if inserted:
            notify(self.path)
        return AnswerFeedback(**dict(row))

    def context_feedback(
        self, group_id: str, context_number: int, query: str, *,
        topic: str | None = None, followup_ids: Sequence[int] = (), limit: int = 2,
    ) -> list[AnswerFeedback]:
        """Read pending feedback on the selected chain (nearest first), or search an unanchored question."""
        limit = min(max(limit, 0), 2)
        if not limit:
            return []
        query_terms = set()
        if followup_ids:
            ids = tuple(dict.fromkeys(i for i in followup_ids[:8] if _valid_record_id(i)))
            if not ids:
                return []
            # Filtering by the selected thread also prevents dismissed feedback from being
            # silently replaced with a different player's similar-looking scenario.
            condition = f"e.id IN ({', '.join('?' for _ in ids)})"
            order = "CASE e.id " + " ".join(f"WHEN ? THEN {i}" for i in range(len(ids))) + " END"
            parameters = (*ids, *ids)
        else:
            query_terms = set(_feedback_terms(query))
            if not query_terms:
                return []
            condition = "e.id IN (SELECT rowid FROM exchange_search WHERE question_terms MATCH ?)"
            order = "(e.question = ?) DESC"
            parameters = (" OR ".join(f'"{term}"' for term in sorted(query_terms)), query)

        since = (datetime.now(timezone.utc) - timedelta(hours=FEEDBACK_CONTEXT_HOURS)).isoformat(timespec="seconds")
        feedback = []
        query_key = normalize(query).strip()
        with closing(self._connect()) as connection:
            rows = connection.execute(
                _FEEDBACK_SELECT + "WHERE f.status = 'pending' AND f.created_at >= ? "
                "AND e.group_id = ? AND e.context_number = ? AND (? IS NULL OR e.topic = ?) "
                f"AND {condition} ORDER BY {order}, f.id DESC",
                (since, group_id, context_number, topic, topic, *parameters),
            )
            for row in rows:
                question = row["question"]
                if (
                    followup_ids
                    or normalize(question).strip() == query_key
                    or len(query_terms.intersection(_feedback_terms(question))) >= 2
                ):
                    feedback.append(AnswerFeedback(**dict(row)))
                    if len(feedback) == limit:
                        break
        return feedback

    def list_feedback(
        self, *, status: str | None = "pending", limit: int = 30, before: int | None = None,
        group_id: str | None = None,
    ) -> list[AnswerFeedback]:
        if status is not None and status not in _FEEDBACK_STATUSES:
            raise ValueError("请选择 pending、resolved 或 dismissed 状态。")
        if before is not None and not _valid_record_id(before):
            raise ValueError("无法识别分页所用的反馈编号。")
        conditions, parameters = [], []
        if group_id is not None:
            conditions.append("e.group_id = ?")
            parameters.append(group_id)
        if status is not None:
            conditions.append("f.status = ?")
            parameters.append(status)
        if before is not None:
            conditions.append("f.id < ?")
            parameters.append(before)
        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                _FEEDBACK_SELECT + where + " ORDER BY f.id DESC LIMIT ?", (*parameters, min(max(limit, 0), 100)),
            ).fetchall()
        return [AnswerFeedback(**dict(row)) for row in rows]

    def get_feedback(self, feedback_id: int) -> AnswerFeedback | None:
        if not _valid_record_id(feedback_id):
            raise ValueError("无法识别反馈编号。")
        with closing(self._connect()) as connection:
            row = connection.execute(_FEEDBACK_SELECT + "WHERE f.id = ?", (feedback_id,)).fetchone()
        return AnswerFeedback(**dict(row)) if row else None

    def review_feedback(self, feedback_id: int, status: str, note: str = "") -> AnswerFeedback | None:
        if not _valid_record_id(feedback_id):
            raise ValueError("无法识别反馈编号。")
        if status not in ("resolved", "dismissed"):
            raise ValueError("请选择 resolved 或 dismissed 审核结果。")
        note = note.strip()
        if len(note) > MAX_FEEDBACK_INPUT:
            raise ValueError(f"审核备注最多 {MAX_FEEDBACK_INPUT} 个字。")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(_FEEDBACK_SELECT + "WHERE f.id = ?", (feedback_id,)).fetchone()
            if row is None:
                return None
            if row["status"] == status:
                return AnswerFeedback(**dict(row))
            if row["status"] != "pending":
                raise ValueError("该反馈已有其他审核结果。")
            connection.execute(
                "UPDATE answer_feedback SET status = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                (status, _timestamp(), note, feedback_id),
            )
            row = connection.execute(_FEEDBACK_SELECT + "WHERE f.id = ?", (feedback_id,)).fetchone()
            return AnswerFeedback(**dict(row))

    def recent_exchanges(
        self, group_id: str, context_number: int, limit: int = 3, *, author_id: str | None = None, before_id: int | None = None,
    ) -> list[Exchange]:
        query = (
            "SELECT id, topic, question, answer, author_id FROM exchanges "
            "WHERE group_id = ? AND context_number = ?"
        )
        params = (group_id, context_number)
        if before_id is not None:
            query += " AND id < ?"
            params += (before_id,)
        if author_id is not None:
            query += " AND author_id = ?"
            params += (author_id,)
        with closing(self._connect()) as connection:
            rows = connection.execute(query + " ORDER BY id DESC LIMIT ?", (*params, min(max(limit, 0), 20))).fetchall()
        return [Exchange(**dict(row)) for row in reversed(rows)]

    def relevant_exchanges(
        self, group_id: str, context_number: int, query: str, topic: str, *, before_id: int, limit: int = 3,
    ) -> list[Exchange]:
        if not (match := _match(query)):
            return []
        with closing(self._connect()) as connection:
            rows = list(connection.execute(
                "SELECT e.id, e.topic, e.question, e.answer, e.author_id FROM exchange_search "
                "JOIN exchanges e ON e.id = exchange_search.rowid "
                "WHERE exchange_search MATCH ? AND e.group_id = ? AND e.context_number = ? AND e.topic = ? AND e.id < ? "
                "ORDER BY bm25(exchange_search, 4, 1), e.id DESC LIMIT ?",
                (match, group_id, context_number, topic, before_id, min(max(limit, 0), 8)),
            ))
        return [Exchange(**dict(row)) for row in rows]

    def add_note(
        self, group_id: str, author_id: str, original: str, title: str, body: str, *, organized: bool,
    ) -> MemoryNote:
        original = validate_note(original)
        fingerprint = _fingerprint(original)
        urls = json.dumps(_source_urls(original), ensure_ascii=False)
        with closing(self._connect()) as connection, connection:
            entry = connection.execute(
                "INSERT INTO notes (group_id, author_id, created_at, original_text, fingerprint, title, body, source_urls, organized) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(group_id, fingerprint) DO NOTHING",
                (group_id, author_id, _timestamp(), original, fingerprint, title, body, urls, organized),
            )
            if entry.rowcount:
                connection.execute("INSERT INTO note_search(rowid, title_terms, body_terms) VALUES (?, ?, ?)", (
                    entry.lastrowid, " ".join(_tokens(title)), " ".join(_tokens(body + " " + original)),
                ))
            row = connection.execute("SELECT * FROM notes WHERE group_id = ? AND fingerprint = ?", (group_id, fingerprint)).fetchone()
        return _note(row)

    def existing_note(self, group_id: str, original: str) -> MemoryNote | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM notes WHERE group_id = ? AND fingerprint = ?", (group_id, _fingerprint(original)),
            ).fetchone()
        return _note(row) if row else None

    def notes(self, group_id: str, query: str = "", *, limit: int = 6) -> list[MemoryNote]:
        limit = min(max(limit, 0), 20)
        query = query.strip()
        with closing(self._connect()) as connection:
            if not query:
                rows = list(connection.execute("SELECT * FROM notes WHERE group_id = ? ORDER BY id DESC LIMIT ?", (group_id, limit)))
            elif note_id := _NOTE_ID.fullmatch(query):
                rows = list(connection.execute("SELECT * FROM notes WHERE group_id = ? AND id = ?", (group_id, int(note_id[1]))))
            elif match := _match(query):
                rows = list(connection.execute(
                    "SELECT n.* FROM note_search JOIN notes n ON n.id = note_search.rowid "
                    "WHERE note_search MATCH ? AND n.group_id = ? ORDER BY bm25(note_search, 4, 1), n.id DESC LIMIT ?",
                    (match, group_id, limit),
                ))
            else:
                rows = []
        return [_note(row) for row in rows]

    def remove_note(self, group_id: str, author_id: str, note_id: int, *, admin: bool = False) -> str:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute("SELECT author_id FROM notes WHERE group_id = ? AND id = ?", (group_id, note_id)).fetchone()
            if owner is None:
                return "missing"
            if author_id != owner["author_id"] and not admin:
                return "forbidden"
            connection.execute("DELETE FROM note_search WHERE rowid = ?", (note_id,))
            connection.execute("DELETE FROM notes WHERE group_id = ? AND id = ?", (group_id, note_id))
        return "deleted"
