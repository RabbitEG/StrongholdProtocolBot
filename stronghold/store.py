"""Read the local, versioned PRTS reference database."""

import json
import os
import re
import sqlite3
from contextlib import closing
from itertools import permutations
from pathlib import Path
from urllib.parse import quote

from .operator_aliases import ALIASES, BUILTIN_ALIASES, STRATEGY_PREFIX, OperatorAliases, normalize
from .reinforcements import reinforcement_profile

DEFAULT_DATABASE = Path(__file__).resolve().parent.parent / "data" / "knowledge.sqlite3"

ROSTER_SCHEMA = """
CREATE TABLE IF NOT EXISTS roster_entries (
    passage_id INTEGER PRIMARY KEY REFERENCES passages(id) ON DELETE CASCADE,
    tier INTEGER NOT NULL CHECK(tier BETWEEN 1 AND 6),
    names TEXT NOT NULL,
    covenants TEXT NOT NULL,
    trait_category TEXT,
    initial_trait TEXT,
    elite_trait TEXT,
    trait_status TEXT NOT NULL CHECK(trait_status IN ('split', 'shared', 'unsplit'))
);
"""

SCHEMA = """
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE sources (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    url TEXT NOT NULL,
    revision INTEGER NOT NULL
);
CREATE TABLE passages (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    section TEXT NOT NULL,
    anchor TEXT NOT NULL,
    subject TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE VIRTUAL TABLE passage_search USING fts5(heading, content);
""" + ROSTER_SCHEMA

_WORD = re.compile(r"[\u3400-\u9fff]+|[a-z]+[0-9]*|[0-9]+")
_FILLER = re.compile(r"帮我|能不能|一下|分别|怎么样|怎么|什么|多少|哪个|还是|卫戍协议|来源")
_SKILL = re.compile(r"(?<![a-z\d])s\s*([123])(?!\d)|(?<!\d)([123一二三])\s*技能|技能\s*([123一二三])(?!\d)")
_SKILL_NUMBERS = str.maketrans("一二三", "123")
_ELEMENTAL_TERMS = ("神经损伤", "侵蚀损伤", "灼燃损伤", "凋亡损伤", "狂躁损伤")
_SKILL_TRIGGER = re.compile(r"(自动回复|攻击回复|受击回复)\s*(自动触发|手动触发)$")
_NUMBER = re.compile(r"\d+(?:\.\d+)?$")


def index_tokens(text: str) -> list[str]:
    """Generate Chinese bigrams for SQLite builds without the trigram tokenizer."""
    tokens = []
    for word in _WORD.findall(normalize(text)):
        if "\u3400" <= word[0] <= "\u9fff" and len(word) > 1:
            tokens.extend(word[offset:offset + 2] for offset in range(len(word) - 1))
        else:
            tokens.append(word)
    return tokens


def _query_subjects(subjects: list[str], query: str) -> list[tuple[int, int, str]]:
    matches: list[tuple[int, int, str]] = []
    for subject in sorted(subjects, key=len, reverse=True):
        for match in re.finditer(re.escape(normalize(subject)), query):
            start, end = match.span()
            if any(first <= start and end <= last for first, last, _ in matches):
                continue
            matches.append((start, end, subject))
    return sorted(matches)


def _catalog_names(name: str) -> set[str]:
    normalized = normalize(name.strip())
    return {value for value in ALIASES.get(normalized, normalized).split("/") if value}


def insert_roster_entry(connection: sqlite3.Connection, passage_id: int, entry: dict) -> None:
    connection.execute(
        """
        INSERT INTO roster_entries(
            passage_id, tier, names, covenants, trait_category, initial_trait, elite_trait, trait_status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(passage_id) DO UPDATE SET
            tier = excluded.tier, names = excluded.names, covenants = excluded.covenants,
            trait_category = excluded.trait_category, initial_trait = excluded.initial_trait,
            elite_trait = excluded.elite_trait, trait_status = excluded.trait_status
        """,
        (
            passage_id, entry["tier"], json.dumps(entry["names"], ensure_ascii=False),
            json.dumps(entry["covenants"], ensure_ascii=False), entry.get("trait_category"),
            entry.get("initial_trait"), entry.get("elite_trait"), entry["trait_status"],
        ),
    )


class KnowledgeStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or os.environ.get("STRONGHOLD_DB") or DEFAULT_DATABASE).resolve()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def status(self) -> dict:
        if not self.path.is_file():
            return {"available": False, "path": str(self.path)}
        with closing(self._connect()) as connection:
            status = {
                row["key"]: json.loads(row["value"])
                for row in connection.execute("SELECT key, value FROM metadata")
            }
            status["sources"] = [dict(row) for row in connection.execute(
                "SELECT title, kind, url, revision FROM sources ORDER BY id"
            )]
            status["source_count"] = len(status["sources"])
            status["passage_count"] = connection.execute("SELECT count(*) FROM passages").fetchone()[0]
        return {**status, "available": True, "path": str(self.path)}

    def roster(self, name: str = "") -> list[dict]:
        """Read mode roster rows, optionally by exact operator or prototype name."""
        if not self.path.is_file():
            return []
        names_wanted = _catalog_names(name)
        if name.strip() and not names_wanted:
            return []
        with closing(self._connect()) as connection:
            if not self._has_roster(connection):
                return []
            rows = connection.execute(
                """
                SELECT r.tier, r.names, r.covenants, r.trait_category, r.initial_trait,
                       r.elite_trait, r.trait_status, s.url, s.revision, p.anchor
                FROM roster_entries r
                JOIN passages p ON p.id = r.passage_id
                JOIN sources s ON s.id = p.source_id
                ORDER BY r.tier, r.passage_id
                """
            ).fetchall()
        entries = []
        for row in rows:
            entry = dict(row)
            entry["names"] = json.loads(entry["names"])
            if names_wanted and not names_wanted.intersection(normalize(value) for value in entry["names"]):
                continue
            entry["covenants"] = json.loads(entry["covenants"])
            anchor = entry.pop("anchor")
            if anchor:
                entry["url"] += "#" + quote(anchor, safe="")
            entries.append(entry)
        return entries

    def _roster_template(self, name):
        from .operator_book import catalog
        book = catalog(self.path.with_name("operators.sqlite3"))
        return book.roster_templates.get(name.strip()) if book else None

    def _template_skill(self, name, form, slot):
        """Read both ranks from one playable template, never the base actor."""
        if slot > form["slots"]:
            return []
        from .operator_book import lookup
        path = self.path.with_name("operators.sqlite3")
        profile = {"operator": name, "form": form["name"], "skill_number": slot}
        for rank in (4, 7):
            view = lookup(path, None, form["char_id"], skill=slot, rank=rank)
            skill, = view["skills"]
            profile.update(title=skill["name"], source=view["source"],
                           trigger=dict(sp_recovery=skill["recovery"], activation=skill["trigger"]))
            profile[f"rank_{rank}"] = dict(description=skill["text"], initial_sp=skill.get("initial"),
                                          sp_cost=skill.get("cost"), listed_duration_s=skill.get("duration"))
        return [profile]

    def skill_profiles(self, name: str, skill_number: int) -> list[dict]:
        """Return the reference skill rows for Rank 4 and Rank 7 with their numeric fields."""
        if type(skill_number) is not int or skill_number not in {1, 2, 3}:
            raise ValueError("技能编号必须是 1、2 或 3")
        names_wanted = _catalog_names(name)
        if not self.path.is_file() or not names_wanted:
            return []
        if form := self._roster_template(name):
            return self._template_skill(name, form, skill_number)
        with closing(self._connect()) as connection:
            titles = {
                row["title"] for row in connection.execute("SELECT title FROM sources WHERE kind = 'operator'")
                if normalize(row["title"]) in names_wanted
            }
            profiles = []
            for title in sorted(titles):
                rows = connection.execute(
                    """
                    SELECT p.text, p.section, p.anchor, s.url, s.revision
                    FROM passages p JOIN sources s ON s.id = p.source_id
                    WHERE s.kind = 'operator' AND s.title = ? AND p.section LIKE ?
                    ORDER BY p.id
                    """,
                    (title, f"技能{skill_number} / S{skill_number} / %"),
                ).fetchall()
                for section in dict.fromkeys(row["section"] for row in rows):
                    passages = [row for row in rows if row["section"] == section]
                    source = passages[0]
                    trigger = None
                    ranks = {}
                    for passage in passages:
                        for line in passage["text"].splitlines():
                            header = _SKILL_TRIGGER.search(line)
                            if header:
                                trigger = {"sp_recovery": header.group(1), "activation": header.group(2)}
                            columns = line.split(" │ ")
                            if len(columns) in {4, 5} and columns[0] in {"4", "7"}:
                                ranks[columns[0]] = {
                                    "description": columns[1],
                                    "initial_sp": float(columns[2]) if _NUMBER.fullmatch(columns[2]) else None,
                                    "sp_cost": float(columns[3]) if _NUMBER.fullmatch(columns[3]) else None,
                                    "listed_duration_s": float(columns[4]) if len(columns) == 5 and _NUMBER.fullmatch(columns[4]) else None,
                                }
                    profiles.append({
                        "operator": title,
                        "skill_number": skill_number,
                        "title": section.split(" / ", 2)[-1],
                        "trigger": trigger,
                        "rank_4": ranks.get("4"),
                        "rank_7": ranks.get("7"),
                        "url": source["url"] + ("#" + quote(source["anchor"], safe="") if source["anchor"] else ""),
                        "revision": source["revision"],
                    })
        return profiles

    def skill_titles(self, names: tuple[str, ...]) -> dict[str, dict[int, str]]:
        if not names or not self.path.is_file():
            return {}
        placeholders = ", ".join("?" for _ in names)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT DISTINCT s.title, p.section FROM passages p JOIN sources s ON p.source_id = s.id "
                f"WHERE s.kind = 'operator' AND s.title IN ({placeholders}) AND p.section LIKE '技能_ / S_ / %'",
                names,
            )
            titles: dict[str, dict[int, str]] = {}
            for name, section in rows:
                _, number, title = section.split(" / ", 2)
                if number in {"S1", "S2", "S3"}:
                    titles.setdefault(name, {})[int(number[1])] = title
        for name in names:
            if form := self._roster_template(name):
                from .operator_index import lookup
                actor = lookup(form["name"], self.path.with_name("operators.sqlite3"))
                titles[name] = dict(enumerate((actor or {}).get("skill_names", []), 1))
        return titles

    def operator_profile(self, name: str, skill_number: int | None = None) -> dict:
        """Combine mode-specific traits and base skill rows for an exact name."""
        if not name.strip():
            raise ValueError("请提供干员或原型的名称")
        result = {"roster": self.roster(name)}
        from .operator_index import lookup
        try:
            path = self.path.with_name("operators.sqlite3")
            form = self._roster_template(name) if result["roster"] else None
            main_game = lookup(form["name"] if form else name, path)
        except sqlite3.Error:
            main_game = None
        if main_game:
            result["main_game"] = main_game
            if form:
                result["卫戍对应形态"] = dict(名称=form["name"], 技能数量=form["slots"],
                                             可用技能=main_game["skill_names"])
                if skill_number is not None and type(skill_number) is int and skill_number > form["slots"]:
                    result["技能范围说明"] = ("所问编号超出本形态的技能数。不要把其他职业的技能当作本形态的，"
                                            "也不必推断其他职业有哪些技能。")
        if not result["roster"] and (reinforcement := reinforcement_profile(name)):
            result["self_selected"] = reinforcement
        if skill_number is not None:
            result["skills"] = self.skill_profiles(name, skill_number)
        elif main_game and form:
            result["skills"] = [p for i in range(1, form["slots"] + 1)
                                for p in self._template_skill(name, form, i)]
        return result

    @staticmethod
    def _has_roster(connection: sqlite3.Connection) -> bool:
        return connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'roster_entries' AND type = 'table'"
        ).fetchone() is not None

    def coverage(self) -> dict:
        """Count distinct records, avoiding duplicate passages from long tables."""
        status = self.status()
        if not status["available"]:
            return {"available": False}
        coverage = {
            key: status[key] for key in (
                "available", "season", "sequence", "patch", "patch_date", "operator_coverage",
                "calculator_baseline_matches", "mechanics_refresh",
            ) if key in status
        }
        with closing(self._connect()) as connection:
            coverage["roster_passages"] = connection.execute(
                """
                SELECT count(*) FROM passages p JOIN sources s ON s.id = p.source_id
                WHERE s.kind = 'roster' AND p.subject <> ''
                """
            ).fetchone()[0]
            coverage["operator_articles"] = connection.execute(
                "SELECT count(*) FROM sources WHERE kind = 'operator'"
            ).fetchone()[0]
            coverage["split_mechanics_articles"] = connection.execute(
                "SELECT count(*) FROM sources WHERE kind = 'mechanics'"
            ).fetchone()[0]
            skill_counts = connection.execute(
                """
                SELECT count(*), coalesce(sum(with_initial * with_elite), 0) FROM (
                    SELECT max(instr(char(10) || p.text, char(10) || '4 │ ') > 0) AS with_initial,
                           max(instr(char(10) || p.text, char(10) || '7 │ ') > 0) AS with_elite
                    FROM passages p
                    JOIN sources s ON s.id = p.source_id
                    WHERE s.kind = 'operator' AND p.section LIKE '技能_ / S%'
                    GROUP BY p.source_id, p.section
                )
                """
            ).fetchone()
            coverage["operator_skills"], coverage["skills_with_rank_4_and_7"] = skill_counts
            coverage["reference_subjects"] = dict(connection.execute(
                """
                SELECT s.kind, count(DISTINCT p.subject) FROM passages p
                JOIN sources s ON s.id = p.source_id
                WHERE s.kind IN ('alliance', 'equipment', 'strategy', 'boss') AND p.subject <> ''
                GROUP BY s.kind
                """
            ))
            coverage["structured_trait_records"] = dict(connection.execute(
                "SELECT trait_status, count(*) FROM roster_entries GROUP BY trait_status"
            )) if self._has_roster(connection) else {}
        coverage["roster_article_omissions"] = status.get("omitted_operators", {})
        return coverage

    def has_operator_mention(self, text: str) -> bool:
        return bool(self.mentioned_operators(text))

    def operator_names(self) -> set[str]:
        if not self.path.is_file():
            return set()
        with closing(self._connect()) as connection:
            names = {row["title"] for row in connection.execute("SELECT title FROM sources WHERE kind = 'operator'")}
            if self._has_roster(connection):
                names.update(name for row in connection.execute("SELECT names FROM roster_entries")
                             for name in json.loads(row["names"]))
        return names

    def game_term_names(self) -> dict[str, str]:
        if not self.path.is_file():
            return {}
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT DISTINCT p.subject, s.kind FROM passages p JOIN sources s ON s.id = p.source_id "
                "WHERE s.kind IN ('equipment', 'alliance', 'strategy') AND p.subject <> ''"
            )
            return {
                f"{STRATEGY_PREFIX}{subject}" if kind == "strategy" else subject: kind for subject, kind in rows
            }

    def strategy_titles(self) -> dict[str, str]:
        """Read each portrait's opening directive name from the strategy report."""
        if not self.path.is_file():
            return {}
        titles = {}
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT p.subject, p.text FROM passages p JOIN sources s ON p.source_id = s.id "
                "WHERE s.kind = 'strategy' AND p.subject <> '' ORDER BY p.id"
            )
            for portrait, text in rows:
                header, _, details = text.partition("\n")
                if "初始生命值" in header and (directive := re.match(r"【([^】]+)】", details)):
                    titles.setdefault(portrait, directive[1])
        return titles

    def covenant_operator_aliases(self) -> dict[str, tuple[str, ...]]:
        """Index names formed by joining a unit's covenants in either order."""
        candidates: dict[str, set[str]] = {}
        for entry in self.roster():
            if not entry["names"]:
                continue
            bonds = tuple(dict.fromkeys(entry["covenants"]))
            for count in range(2, len(bonds) + 1):
                for order in permutations(bonds, count):
                    candidates.setdefault(normalize("".join(order)), set()).add(entry["names"][0])
        return {name: tuple(sorted(operators)) for name, operators in candidates.items()}

    def single_covenant_operators(self, covenant: str) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            entry["names"][0] for entry in self.roster()
            if entry["names"] and set(entry["covenants"]) == {covenant}
        ))

    def mentioned_operators(self, text: str) -> set[str]:
        aliases = OperatorAliases(self.operator_names(), terms=self.game_term_names(),
                                  covenant_aliases=self.covenant_operator_aliases(), strategy_titles=self.strategy_titles())
        return {name for name in aliases.mentioned(text) if aliases.kind(name) == "operator"}

    def search(self, query: str, limit: int = 5, *, base_game_only: bool = False) -> list[dict]:
        limit = min(max(limit, 0), 20)
        if not limit or not self.path.is_file():
            return []
        from .ban_pool import (
            BAN_REFERENCE_QUERY, INCOME_REFERENCE_QUERY, ban_reference_passage, income_reference_passage,
        )

        query = normalize(BUILTIN_ALIASES.expand(query))[:250]
        query = re.sub(r"\bsp\b", "技力", query)
        skills = list(_SKILL.finditer(query))
        numbers = [next(group for group in match.groups() if group).translate(_SKILL_NUMBERS)
                   for match in skills]
        expanded = query + " " + " ".join(f"s{number}" for number in numbers)
        keywords = list(dict.fromkeys(index_tokens(_FILLER.sub(" ", expanded))))[:80]
        if not keywords:
            return []
        match = " OR ".join(f'"{keyword}"' for keyword in keywords)
        results = []
        with closing(self._connect()) as connection:
            if not base_game_only and (BAN_REFERENCE_QUERY.search(query) or INCOME_REFERENCE_QUERY.search(query)):
                version = {
                    row["key"]: json.loads(row["value"]) for row in connection.execute(
                        "SELECT key, value FROM metadata WHERE key IN ('season', 'sequence', 'patch')",
                    )
                }
                for passage in (income_reference_passage, ban_reference_passage):
                    if hit := passage(query, version):
                        results.append(hit)
                        if len(results) == limit:
                            return results
            candidates = connection.execute(
                "SELECT DISTINCT subject FROM passages WHERE subject <> '' "
                "AND (length(subject) >= 2 OR instr(?, ? || subject) > 0) "
                "AND instr(?, lower(replace(subject, '：', ':'))) > 0",
                (query, STRATEGY_PREFIX, query),
            )
            subjects = _query_subjects([row[0] for row in candidates], query)
            named_strategies = [entry for entry in subjects if query[:entry[0]].endswith(STRATEGY_PREFIX)]
            operators = {row[0] for row in connection.execute(
                "SELECT title FROM sources WHERE kind = 'operator'"
            )}
            names = "".join(f"|{name}|" for _, _, name in subjects)
            for term in _ELEMENTAL_TERMS:
                if f"|{term}|" in names:
                    names += f"|{term}·我方|"
            named_operators = [entry for entry in subjects if entry[2] in operators and entry not in named_strategies]
            strategy_names = {entry[2] for entry in named_strategies}
            strategy_only = strategy_names - {entry[2] for entry in named_operators}
            priority = []
            for skill, number in zip(skills, numbers, strict=True):
                prior = [entry for entry in named_operators if entry[0] < skill.start()]
                if prior:
                    start, _, name = prior[-1]
                    priority.append(f"|{name}:技能{number}|")
                    if len(prior) > 1:
                        _, earlier_end, earlier_name = prior[-2]
                        if query[earlier_end:start].strip() == "/":
                            priority.append(f"|{earlier_name}:技能{number}|")
                elif named_operators:
                    priority.append(f"|{named_operators[0][2]}:技能{number}|")
            rows = connection.execute(
                """
                SELECT sources.title, sources.kind, sources.revision, sources.url,
                       passages.section, passages.anchor, passages.subject, passages.text
                FROM passage_search
                JOIN passages ON passages.id = passage_search.rowid
                JOIN sources ON sources.id = passages.source_id
                WHERE passage_search MATCH ?
                    AND (? = 0 OR sources.kind IN ('operator', 'summon', 'game_rule', 'glossary', 'mechanics'))
                    AND NOT (sources.kind = 'operator' AND instr(?, '|' || sources.title || '|') > 0)
                ORDER BY
                    bm25(passage_search, 4, 1)
                    - CASE
                        WHEN instr(?, '|' || passages.subject || '|') > 0 AND passages.subject <> '' THEN
                            CASE WHEN sources.kind = 'strategy' AND instr(?, '|' || passages.subject || '|') > 0 THEN 85
                                 WHEN sources.kind = 'operator'
                                      AND passages.section LIKE '技能_ / S%'
                                      AND instr(?, '|' || passages.subject || ':' || substr(passages.section, 1, 3) || '|') > 0 THEN 75
                                 WHEN sources.kind IN ('glossary', 'mechanics') THEN 28
                                 ELSE 14
                            END
                        ELSE 0
                      END,
                    passages.id
                LIMIT ?
                """,
                (match, int(base_game_only), "".join(f"|{name}|" for name in sorted(strategy_only)),
                 names, "".join(f"|{name}|" for name in sorted(strategy_names)),
                 "".join(priority), limit - len(results)),
            ).fetchall()
        for row in rows:
            hit = dict(row)
            if (not base_game_only and hit["kind"] == "operator" and hit["section"].startswith("技能")
                    and self._roster_template(hit["title"])):
                # Plain-text skill passages describe the original profession.
                # The mode's actual skill data are in the template lookup.
                continue
            anchor = hit.pop("anchor")
            if anchor:
                hit["url"] += "#" + quote(anchor, safe="")
            results.append(hit)
        return results
