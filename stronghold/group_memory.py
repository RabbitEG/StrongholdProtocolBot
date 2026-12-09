"""Durable QQ group dialogue and contributed reference notes."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from .store import ALIASES, index_tokens, normalize


DEFAULT_GROUP_MEMORY_DB = Path(__file__).resolve().parent.parent / "data" / "group_memory.sqlite3"
MAX_NOTE_INPUT = 2500
_URL = re.compile(r'https?://[^\s<>"，。！？；、]+', re.IGNORECASE)
_NOTE_ID = re.compile(r"#([0-9]{1,18})")
_FILLER = re.compile(r"卫戍协议|问题|一下|上次|前面|之前|什么|多少|怎么|能不能|帮我|分别|如果")
_ALIASES = re.compile("|".join(re.escape(key) for key in sorted(ALIASES, key=len, reverse=True)))
_SCHEMA = """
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
"""


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tokens(text: str) -> list[str]:
    expanded = _ALIASES.sub(lambda found: f" {ALIASES[found[0]]} {found[0]} ", normalize(text))
    return index_tokens(_FILLER.sub(" ", expanded))


def _match(query: str) -> str:
    keys = list(dict.fromkeys(token for token in _tokens(query[:500]) if len(token) >= 2 and not token.isdigit()))
    return " OR ".join(f'"{key}"' for key in keys[:60])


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

    def prompt_data(self) -> dict:
        return {"记录": self.id, "问题": self.question[:480], "当时回复": self.answer[:1000]}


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

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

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
    ) -> None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "INSERT INTO exchanges (group_id, context_number, author_id, created_at, topic, question, answer) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (group_id, context_number, author_id, _timestamp(), topic, question, answer),
            )
            connection.execute("INSERT INTO exchange_search(rowid, question_terms, answer_terms) VALUES (?, ?, ?)", (
                row.lastrowid, " ".join(_tokens(question)), " ".join(_tokens(answer)),
            ))

    def recent_exchanges(self, group_id: str, context_number: int, limit: int = 3) -> list[Exchange]:
        with closing(self._connect()) as connection:
            rows = list(connection.execute(
                "SELECT id, topic, question, answer, author_id FROM exchanges WHERE group_id = ? AND context_number = ? "
                "ORDER BY id DESC LIMIT ?", (group_id, context_number, min(max(limit, 0), 20)),
            ))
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
