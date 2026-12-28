"""Search live PRTS articles and keep revision-pinned evidence beside the snapshot."""

import asyncio
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
from lxml import html
from lxml.etree import LxmlError

from .ingest import BASE_PAGES, REPORTS, WIKI, Source, extract
from .store import ALIASES, DEFAULT_DATABASE, index_tokens, normalize


DEFAULT_LIVE_DATABASE = DEFAULT_DATABASE.with_name("live_reference.sqlite3")
PRTS_API = f"{WIKI}/api.php"
_VERSION_SCOPE = "PRTS 实时补充资料，尚未核对适用赛季及模式覆盖值。"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS live_articles (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    revision INTEGER NOT NULL,
    page_url TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    UNIQUE(title, revision)
);
CREATE TABLE IF NOT EXISTS live_passages (
    id INTEGER PRIMARY KEY,
    article_id INTEGER NOT NULL REFERENCES live_articles(id),
    section TEXT NOT NULL,
    anchor TEXT NOT NULL,
    subject TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS live_passage_search USING fts5(heading, body);
"""
_RULE_TITLES = (
    ("游戏数据基础", ("加算", "乘算", "乘区", "攻击间隔", "攻速", "面板", "防御", "抗性", "元素伤害", "取整")),
    ("作战机制", ("索敌", "攻击动画", "弹道", "帧", "阻挡", "伤害结算", "溅射")),
    ("特殊机制", ("快照", "锁面板", "叠加", "伪随机", "召唤物")),
    ("术语释义", ("鼓舞", "脆弱", "庇护", "侵蚀", "神经损伤", "闪避", "易伤")),
    (f"{REPORTS}/盟约报告", ("盟约", "阿戈尔层数", "灵巧层数", "精准层数")),
    (f"{REPORTS}/敌方资料", ("敌方资料", "隐秘核心", "战术特训", "规程等级")),
)
_PRIVATE_QUERY = re.compile(
    r"https?://|[\x00-\x1f\x7f]|(?:sk|sess|rk|sk-proj)[-_][a-z0-9_-]{12,}|"
    r"(?:qq(?:号)?|群号)\s*[:：=]?\s*[0-9]{5,}|(?:api\s*key|密钥|口令|密码)\s*[:：=]\s*\S+|"
    r"\b[a-z0-9_.+-]+@[a-z0-9.-]+\.[a-z]{2,}\b",
    re.IGNORECASE,
)
_BAD_PAGE = re.compile(r"/(?:spine|sandbox|沙盒|en|ja|jp|ko|kr)(?:/|$)", re.IGNORECASE)
_ALIAS = re.compile("|".join(re.escape(alias) for alias in sorted(ALIASES, key=len, reverse=True)))


WEB_REFERENCE_TOOL = {
    "type": "function",
    "name": "search_web_reference",
    "description": (
        "当本地资料缺失、规则有争议或用户要求查最新资料时，在线搜索 PRTS 并读取有修订号的原文。"
        "成功取回的原文会进入独立补充资料库。只提交公开的中文干员名、装备名或规则名，"
        "优先用一到两个准确词或页面标题，不提交 QQ 号、群聊原文、联系方式、密钥或 URL。"
    ),
    "strict": True,
    "parameters": {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    },
}


class ReferenceUnavailable(RuntimeError):
    """PRTS could not provide a valid source response."""


def public_query(query: str) -> str:
    if not isinstance(query, str):
        raise ValueError("请提供公开的 PRTS 页面名或规则名")
    query = " ".join(query.split())
    if not 1 <= len(query) <= 160 or _PRIVATE_QUERY.search(normalize(query)) or re.search(r"[|@＠]|\d{6,}|[？?！!]|\[CQ:", query, re.I):
        raise ValueError("请只检索公开的名称或机制，勿带账号、凭据、链接或原始群聊")
    return _ALIAS.sub(lambda match: ALIASES[match.group()], query)


class LiveReferenceStore:
    def __init__(self, path: str | Path | None = None, *, transport: httpx.AsyncBaseTransport | None = None):
        self.path = Path(path or os.getenv("STRONGHOLD_LIVE_DB") or DEFAULT_LIVE_DATABASE).resolve()
        if self.path == Path(os.getenv("STRONGHOLD_DB") or DEFAULT_DATABASE).resolve():
            raise ValueError("实时资料库必须与固定资料库使用不同文件")
        self.transport = transport
        self._network_slots = asyncio.Semaphore(2)

    async def search_web(self, query: str, limit: int = 3) -> dict:
        """Get actual current PRTS article revisions, then retrieve passages from those revisions only."""
        query = public_query(query)
        limit = min(max(limit, 1), 6)
        sources = []
        warnings = []
        try:
            async with asyncio.timeout(15), httpx.AsyncClient(
                timeout=httpx.Timeout(6, connect=4),
                transport=self.transport,
                trust_env=False,
                headers={"User-Agent": "StrongholdProtocolBot/0.2 (on-demand PRTS reference lookup)", "Accept": "application/json"},
            ) as client:
                candidates = await self._find_pages(client, query)
                for page_id, _ in candidates[:3]:
                    try:
                        source = await self._read_page(client, page_id)
                        passages = await asyncio.to_thread(extract, source)
                    except (httpx.HTTPError, ReferenceUnavailable, LxmlError, ValueError):
                        warnings.append("一个候选页面未能读取，未写入该页面。")
                        continue
                    if passages:
                        sources.append((source, passages))
        except (httpx.HTTPError, ReferenceUnavailable, TimeoutError):
            warnings.append("本次 PRTS 在线检索未完整返回。")

        matches = []
        pages_cached = 0
        if sources:
            try:
                matches = await asyncio.to_thread(self._save_and_search, sources, query, limit)
                pages_cached = len(sources)
            except (OSError, sqlite3.Error):
                warnings.append("本次补充资料写入失败。")
                matches = self._uncached_hits(sources, query, limit)

        result = {
            "scope": "PRTS Wiki",
            "version_scope": _VERSION_SCOPE,
            "matches": matches,
            "pages_fetched": len(sources),
            "pages_cached": pages_cached,
            "warnings": list(dict.fromkeys(warnings)),
        }
        if not matches:
            result["cached_matches"] = await asyncio.to_thread(self.search_cached, query, limit)
        return result

    def search_cached(self, query: str, limit: int = 3) -> list[dict]:
        """Search stored supplemental evidence, exposing dates and only the latest saved revision per title."""
        if not self.path.is_file():
            return []
        query = _ALIAS.sub(lambda match: ALIASES[match.group()], query[:250])
        try:
            with closing(self._connect(read_only=True)) as connection:
                if not self._has_schema(connection):
                    return []
                return self._matches(connection, query, limit, provenance="prts_web_cache")
        except (OSError, sqlite3.Error):
            return []

    def status(self) -> dict:
        counts = {"unique_titles": 0, "article_revisions": 0, "passages": 0, "latest_fetch": None}
        if self.path.is_file():
            with closing(self._connect(read_only=True)) as connection:
                if self._has_schema(connection):
                    row = connection.execute(
                        "SELECT count(DISTINCT title), count(*), max(fetched_at) FROM live_articles"
                    ).fetchone()
                    counts["unique_titles"], counts["article_revisions"], counts["latest_fetch"] = row
                    counts["passages"] = connection.execute("SELECT count(*) FROM live_passages").fetchone()[0]
        return {"scope": "PRTS Wiki", "path": str(self.path), **counts}

    async def _request(self, client: httpx.AsyncClient, **parameters) -> dict:
        async with self._network_slots:
            response = await client.get(PRTS_API, params={
                **parameters, "format": "json", "formatversion": 2, "maxlag": 5,
            })
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ReferenceUnavailable("Invalid PRTS response") from exc
        if not isinstance(payload, dict) or "error" in payload:
            raise ReferenceUnavailable("PRTS API error")
        return payload

    async def _find_pages(self, client: httpx.AsyncClient, query: str) -> list[tuple[int, str]]:
        titles = [query, *query.replace("/", " ").split()[:2]] if query.count("/") < 2 else [query]
        titles.extend(title for title, keys in _RULE_TITLES if any(key in query for key in keys))
        titles = list(dict.fromkeys(titles))
        response = await self._request(
            client, action="query", prop="info", titles="|".join(titles), redirects=1,
            list="search", srsearch=query, srnamespace=0, srlimit=7, srprop="",
        )
        data = response.get("query", {})
        normalized = {item["from"]: item["to"] for item in data.get("normalized", [])}
        redirects = {item["from"]: item["to"] for item in data.get("redirects", [])}
        resolved = [redirects.get(normalized.get(title, title), normalized.get(title, title)) for title in titles]
        exact = {page.get("title"): page for page in data.get("pages", [])}
        pages = self._valid_pages([exact[title] for title in resolved if title in exact] + data.get("search", []))
        if not pages:
            full_text = await self._request(
                client, action="query", list="search", srsearch=query, srnamespace=0,
                srlimit=7, srwhat="text", srprop="",
            )
            pages = self._valid_pages(full_text.get("query", {}).get("search", []))
        return pages

    @staticmethod
    def _valid_pages(entries: list[dict]) -> list[tuple[int, str]]:
        pages = {}
        for entry in entries:
            page_id, title = entry.get("pageid"), entry.get("title")
            if (
                type(page_id) is int and page_id > 0 and entry.get("ns") == 0
                and isinstance(title, str) and not _BAD_PAGE.search(title)
            ):
                pages.setdefault(page_id, title)
        return list(pages.items())

    async def _read_page(self, client: httpx.AsyncClient, page_id: int) -> Source:
        response = await self._request(
            client, action="parse", pageid=page_id, prop="text|revid", disableeditsection=1,
        )
        parsed = response.get("parse", {})
        revision, title, fragment = parsed.get("revid"), parsed.get("title"), parsed.get("text")
        if (
            type(revision) is not int or revision <= 0 or not isinstance(title, str) or not title
            or parsed.get("pageid") != page_id or not isinstance(fragment, str) or len(fragment) > 3_500_000
        ):
            raise ReferenceUnavailable("Missing a checked PRTS revision or article body")
        root = html.fromstring(fragment)
        containers = root.xpath("descendant-or-self::div[contains(concat(' ',normalize-space(@class),' '),' mw-parser-output ')]")
        if len(containers) != 1:
            raise ReferenceUnavailable("Unexpected PRTS article markup")
        return Source(title, BASE_PAGES.get(title, "live_reference"), revision, containers[0])

    def _connect(self, *, read_only: bool = False) -> sqlite3.Connection:
        if read_only:
            connection = sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, timeout=4)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=4)
            connection.execute("PRAGMA foreign_keys = ON")
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _has_schema(connection: sqlite3.Connection) -> bool:
        return connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'live_articles' AND type = 'table'").fetchone() is not None

    def _save_and_search(self, sources, query: str, limit: int) -> list[dict]:
        with closing(self._connect()) as connection:
            connection.executescript(_SCHEMA)
            with connection:
                article_ids = self._save_sources(connection, sources)
            return self._matches(connection, query, limit, article_ids, provenance="prts_web_live")

    @staticmethod
    def _save_sources(connection: sqlite3.Connection, sources) -> list[int]:
        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        article_ids = []
        for source, passages in sources:
            insert = connection.execute(
                "INSERT OR IGNORE INTO live_articles(title, revision, page_url, fetched_at) VALUES (?, ?, ?, ?)",
                (source.title, source.revision, source.url, fetched_at),
            )
            if insert.rowcount:
                article_id = insert.lastrowid
            else:
                row = connection.execute(
                    "SELECT id FROM live_articles WHERE title = ? AND revision = ?", (source.title, source.revision),
                ).fetchone()
                article_id = row["id"]
                connection.execute("UPDATE live_articles SET fetched_at = ? WHERE id = ?", (fetched_at, article_id))
                # Rendered MediaWiki transclusions can change without advancing the article revision.
                connection.execute("DELETE FROM live_passage_search WHERE rowid IN (SELECT id FROM live_passages WHERE article_id = ?)", (article_id,))
                connection.execute("DELETE FROM live_passages WHERE article_id = ?", (article_id,))
            article_ids.append(article_id)
            for passage in passages[:400]:
                row = connection.execute(
                    "INSERT INTO live_passages(article_id, section, anchor, subject, text) VALUES (?, ?, ?, ?, ?)",
                    (article_id, passage.section, passage.anchor, passage.subject, passage.text),
                )
                heading = " ".join((source.title, passage.section, passage.subject))
                connection.execute("INSERT INTO live_passage_search(rowid, heading, body) VALUES (?, ?, ?)", (
                    row.lastrowid, " ".join(index_tokens(heading)), " ".join(index_tokens(passage.text)),
                ))
        return article_ids

    @classmethod
    def _matches(cls, connection, query, limit, article_ids=None, *, provenance):
        tokens = list(dict.fromkeys(index_tokens(query[:200])))[:60]
        if not tokens:
            return []
        match = " OR ".join(f'"{token}"' for token in tokens)
        constraints = "NOT EXISTS (SELECT 1 FROM live_articles recent WHERE recent.title = a.title AND recent.revision > a.revision)"
        parameters = [match]
        if article_ids is not None:
            constraints = "a.id IN (" + ",".join("?" for _ in article_ids) + ")"
            parameters.extend(article_ids)
        parameters.append(min(max(limit, 1), 6))
        rows = connection.execute(
            f"""
            SELECT a.title, p.section, p.anchor, p.subject, p.text, a.page_url, a.revision, a.fetched_at
            FROM live_passage_search f JOIN live_passages p ON p.id = f.rowid
            JOIN live_articles a ON a.id = p.article_id
            WHERE live_passage_search MATCH ? AND ({constraints})
            ORDER BY bm25(live_passage_search, 3, 1), p.id LIMIT ?
            """, parameters,
        )
        return [cls._hit(dict(row), provenance) for row in rows]

    @staticmethod
    def _hit(hit, provenance):
        anchor = hit.pop("anchor")
        reference = f"{WIKI}/index.php?oldid={hit['revision']}"
        hit["url"] = reference + ("#" + quote(anchor, safe="") if anchor else "")
        hit["provenance"] = provenance
        hit["version_scope"] = _VERSION_SCOPE
        return hit

    @classmethod
    def _uncached_hits(cls, sources, query, limit):
        tokens = set(index_tokens(query))
        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        candidates = []
        for source, passages in sources:
            for passage in passages:
                heading = set(index_tokens(f"{source.title} {passage.section} {passage.subject}"))
                ranking = 3 * len(tokens & heading) + len(tokens & set(index_tokens(passage.text)))
                if ranking:
                    hit = {
                        "title": source.title, "section": passage.section, "anchor": passage.anchor,
                        "subject": passage.subject, "text": passage.text, "page_url": source.url,
                        "revision": source.revision, "fetched_at": fetched_at,
                    }
                    candidates.append((ranking, cls._hit(hit, "prts_web_live_uncached")))
        return [hit for _, hit in sorted(candidates, key=lambda item: -item[0])[:limit]]
