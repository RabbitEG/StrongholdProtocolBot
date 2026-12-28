"""Refresh the PRTS reference database from public MediaWiki articles."""

import argparse
import json
import re
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import dataclass

from .knowledge_versions import activate, identity
from datetime import datetime
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from lxml import html

from .reinforcements import REINFORCEMENTS
from .store import DEFAULT_DATABASE, ROSTER_SCHEMA, SCHEMA, index_tokens, insert_roster_entry


WIKI = "https://prts.wiki"
SEASON = "卫戍协议·规程"
LOG = f"{SEASON}/更新记录"
REPORTS = f"{SEASON}/PRTS盟约记录"
ROSTER = f"{REPORTS}/干员数据库"
RULES_BASELINE = "1.0.1"
CHUNK_SIZE = 1550
OPERATOR_SECTIONS = {"特性", "属性", "攻击范围", "天赋", "潜能提升", "技能", "召唤物信息", "模组"}
BASIC_SECTIONS = {"干员信赖", "属性", "基本公式"}
MECHANICS_PAGES = (
    "单位碰撞面积", "可选性", "命中率", "攻击范围", "生命值", "生命回复", "阻挡",
    "待部署区", "技能", "视野范围", "部署费用", "结构性原理(敌方)", "结构性原理",
    "传送免疫", "失衡位移机制", "推与拉", "敌人移动", "诱发移动", "追踪移动", "弹道",
    "代理运行与判定机制", "受击闪红", "红字概论", "致命伤害", "随机数", "仇恨",
    "信赖值", "单位属性", "基本公式", "干员等级", "事件", "伤害分类", "元素", "异常效果",
    "检查点", "波次", "状态机", "职业", "行动方式", "Buff", "地块", "符文", "选择器",
    "定点数与浮点数", "就近取整", "数值范围", "Buff的持续时间衰减率",
)
BASE_PAGES = {
    SEASON: "season",
    LOG: "patch",
    "卫戍协议": "overview",
    "卫戍协议/帮助v2": "mode_rule",
    REPORTS: "guide",
    f"{REPORTS}/盟约报告": "alliance",
    f"{REPORTS}/策略报告": "strategy",
    ROSTER: "roster",
    f"{REPORTS}/装备数据库": "equipment",
    f"{REPORTS}/机变阶段": "event",
    f"{REPORTS}/敌方资料": "enemy_report",
    f"{SEASON}/战场一览": "battlefield",
    "游戏数据基础": "game_rule",
    "作战机制": "game_rule",
    "特殊机制": "game_rule",
    "术语释义": "glossary",
}
EXAMPLE_OPERATORS = (
    "克莱门莎", "浊心斯卡蒂", "斯卡蒂", "乌尔比安", "深巡", "水月", "归溟幽灵鲨",
    "魔王", "荒芜拉普兰德", "贝洛内", "佩佩", "斥罪", "铃兰", "忍冬",
)
REINFORCEMENT_PAGES = {
    **dict.fromkeys(REINFORCEMENTS, "operator"),
    **{summon: "summon" for row in REINFORCEMENTS.values() for summon in row["summons"]},
}
HIDDEN_BOSSES = tuple(f"假想敌：{name}" for name in "胄铳管械茧鳍")
OTHER_BOSSES = ("盐风主教昆图斯", "阿利斯泰尔，帝国余晖", "“萨米的意志”", "矩兽")
BOSSES = HIDDEN_BOSSES + OTHER_BOSSES
SKIP_TAGS = {"style", "script", "link", "input", "button", "noscript"}
SKIP_CLASSES = {
    "toc", "navigation-not-searchable", "mw-empty-elt", "mw-editsection",
    "navbox", "nodesktop", "prts-enemy-level-card", "mw-collapsible-toggle",
    "tabber__header", "mjx-assistive-mml",
}
OPERATOR_QUALITIES = {"限", "兑", "限兑", "限兑兑", "兑兑"}
ROSTER_TIERS = {label: tier for tier, label in enumerate("ⅠⅡⅢⅣⅤⅥ", start=1)}
TRAIT_DIVIDER = "〔初始精锐分隔〕"


@dataclass(frozen=True)
class Source:
    title: str
    kind: str
    revision: int
    body: html.HtmlElement

    @property
    def url(self) -> str:
        return f"{WIKI}/w/{quote(self.title.replace(' ', '_'), safe='/')}"


@dataclass(frozen=True)
class Passage:
    section: str
    anchor: str
    subject: str
    text: str
    roster: dict | None = None


class SourceUnavailable(RuntimeError):
    pass


class Wiki:
    def __init__(self, delay: float):
        self.delay = delay
        self.last_request = 0.0

    def fetch(self, title: str, kind: str) -> Source:
        params = urlencode({
            "action": "parse",
            "page": title,
            "prop": "text|revid",
            "disableeditsection": 1,
            "redirects": 1,
            "formatversion": 2,
            "format": "json",
            "maxlag": 5,
        })
        request = Request(f"{WIKI}/api.php?{params}", headers={
            "User-Agent": "StrongholdProtocolBot/0.1 (low-rate private reference index)",
            "Accept": "application/json",
        })
        for attempt in range(3):
            time.sleep(max(0.0, self.delay - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            try:
                with urlopen(request, timeout=30) as response:
                    payload = json.load(response)
                if payload.get("error", {}).get("code") == "maxlag":
                    time.sleep(5 * (attempt + 1))
                    continue
                break
            except (URLError, TimeoutError, IncompleteRead) as error:
                if isinstance(error, HTTPError) and error.code not in {429, 500, 502, 503, 504}:
                    raise
                if attempt == 2:
                    raise
                retry_after = error.headers.get("Retry-After", "") if isinstance(error, HTTPError) else ""
                time.sleep(int(retry_after) if retry_after.isdigit() else 2 ** (attempt + 1))
        else:
            raise SourceUnavailable(f"PRTS reported server lag while reading {title!r}")

        parsed = payload.get("parse")
        if not parsed:
            reason = payload.get("error", {}).get("info", "unrecognized response")
            raise SourceUnavailable(f"PRTS could not read {title!r}: {reason}")
        root = html.fromstring(parsed["text"])
        containers = root.xpath("descendant-or-self::div[contains(concat(' ',normalize-space(@class),' '),' mw-parser-output ')]")
        if len(containers) != 1 or not parsed.get("revid"):
            raise SourceUnavailable(f"Unrecognized PRTS article format: {title}")
        return Source(parsed["title"], kind, int(parsed["revid"]), containers[0])


def _node_text(node: html.HtmlElement, *, keep_old: bool = False) -> str:
    tag = node.tag
    if not isinstance(tag, str) or tag in SKIP_TAGS:
        return ""
    classes = set(node.get("class", "").split())
    if classes & SKIP_CLASSES or (node.get("aria-hidden") == "true" and tag != "img"):
        return ""
    style = node.get("style", "").replace(" ", "")
    if style.startswith("display:none") and node.get("data-size"):
        return ""
    if tag == "br":
        return "\n"
    if tag == "img":
        alt = node.get("alt", "")
        if re.search(r"^(?:精英|等级|专精|Rank|Stage|攻击范围)", alt):
            return alt
        filename = unquote(node.get("src", "").split("?", 1)[0].rsplit("/", 1)[-1])
        stage = re.search(r"精英_([012])\.png$", filename)
        return f"精英{stage.group(1)} " if stage else ""
    if tag == "math":
        return node.get("alttext", "") or node.text_content()
    if tag == "span" and "mwe-math-element" in classes:
        math = node.xpath(".//math")
        if math:
            return math[0].get("alttext", "") or math[0].text_content()
    if tag in {"s", "strike", "del"}:
        return f"（旧值或撤销项：{node.text_content()}）" if keep_old else ""
    if tag == "tr":
        columns = [
            " / ".join(" ".join(line.split()) for line in _node_text(cell, keep_old=keep_old).splitlines()
                       if line.strip())
            for cell in node if cell.tag in {"td", "th"}
        ]
        return "\n" + " │ ".join(columns) + "\n"
    inside = (node.text or "") + "".join(
        _node_text(child, keep_old=keep_old) + (child.tail or "") for child in node
    )
    if tag == "a":
        title = node.get("title", "")
        compact = re.sub(r"\s+", "", inside)
        displayed = compact.rstrip("ⅠⅡⅢⅣⅤⅥ")
        if title and ":" not in title.replace("：", "") and (not compact or displayed in OPERATOR_QUALITIES):
            return " " + title + compact[len(displayed):] + " "
    if tag in {"p", "ul", "ol", "li", "dl", "dt", "dd", "blockquote", "hr"}:
        return "\n" + inside + "\n"
    if tag == "div" and inside.strip():
        return "\n" + inside + "\n"
    return inside


def visible_text(node: html.HtmlElement, *, keep_old: bool = False) -> str:
    text = _node_text(node, keep_old=keep_old)
    cleaned = (" ".join(line.split()).strip(" │") for line in text.splitlines())
    lines = [line for line in cleaned if line and not line.startswith("加载中")]
    return "\n".join(lines)


def _heading(node: html.HtmlElement) -> html.HtmlElement | None:
    if not isinstance(node.tag, str):
        return None
    if re.fullmatch(r"h[2-6]", node.tag):
        return node
    if "mw-heading" in node.get("class", "").split():
        return next(iter(node), None)
    return None


def _page_sections(source: Source):
    headings: list[tuple[int, str]] = []
    section = ""
    anchor = ""
    blocks = []
    for node in source.body:
        heading = _heading(node)
        if heading is None:
            blocks.append(node)
            continue
        yield section, anchor, blocks
        level = int(heading.tag[1:])
        name = " ".join(heading.text_content().split())
        headings = [(entry_level, entry) for entry_level, entry in headings if entry_level < level]
        headings.append((level, name))
        section = " / ".join(name for _, name in headings)
        anchor = heading.get("id") or next(iter(heading.xpath(".//*[@id]/@id")), "")
        blocks = []
    yield section, anchor, blocks


def _split(text: str) -> list[str]:
    if len(text) <= CHUNK_SIZE:
        return [text] if text else []
    pieces = []
    pending = ""
    for line in text.splitlines(keepends=True):
        if len(pending) + len(line) > CHUNK_SIZE and pending:
            pieces.append(pending.strip())
            pending = ""
        while len(line) > CHUNK_SIZE:
            boundary = max(line.rfind(char, CHUNK_SIZE // 2, CHUNK_SIZE)
                           for char in "。；、， ")
            boundary = boundary + 1 if boundary >= 0 else CHUNK_SIZE
            pieces.append(line[:boundary].strip())
            line = line[boundary:]
        pending += line
    if pending.strip():
        pieces.append(pending.strip())
    return pieces


def _roster_rows(table: html.HtmlElement):
    for row in table.xpath("./tr|./tbody/tr"):
        cells = row.xpath("./td")
        if len(cells) != 3:
            continue
        names = []
        for link in cells[0].xpath(".//a[@title][starts-with(@href, '/w/')]"):
            name = link.get("title")
            if ":" not in name and name not in names:
                names.append(name)
        if names:
            yield names, cells


def roster_operators(source: Source) -> list[str]:
    return list(dict.fromkeys(
        name for table in source.body.xpath("./table")
        for names, _ in _roster_rows(table) for name in names
    ))


def _roster_trait(cell: html.HtmlElement) -> dict:
    category_nodes = cell.xpath("./div[1]")
    if not category_nodes or cell[0] is not category_nodes[0]:
        return {
            "trait_category": None, "initial_trait": None, "elite_trait": None,
            "trait_status": "unsplit",
        }

    copy = deepcopy(cell)
    category_node = copy[0]
    category = visible_text(category_node)
    copy.text = (copy.text or "") + (category_node.tail or "")
    copy.remove(category_node)
    arrows = copy.xpath('./*[contains(concat(" ", normalize-space(@class), " "), " mdi-arrow-right ")]')
    initial = elite = None
    if len(arrows) == 1:
        arrows[0].text = TRAIT_DIVIDER
        left, _, right = visible_text(copy).partition(TRAIT_DIVIDER)
        initial, elite = left.strip() or None, right.strip() or None
    elif not arrows:
        # PRTS allows the elite column to be omitted. Preserve the supplied initial trait.
        initial = visible_text(copy) or None
    return {
        "trait_category": category or None, "initial_trait": initial, "elite_trait": elite,
        "trait_status": "split" if initial and elite else "unsplit",
    }


def _roster_passages(table: html.HtmlElement, section: str, anchor: str) -> list[Passage]:
    result = []
    tier_label = section.split(" / ")[-1]
    tier = ROSTER_TIERS.get(tier_label.removesuffix("阶干员"))
    for names, cells in _roster_rows(table):
        covenants = visible_text(cells[1]).splitlines()
        trait = _roster_trait(cells[2])
        lines = [f"干员：{' / '.join(names)}", f"等阶：{tier_label}", f"盟约：{'、'.join(covenants)}"]
        if trait["trait_category"]:
            lines.append(f"特质类别：{trait['trait_category']}")
        if trait["initial_trait"]:
            lines.append(f"初始特质：{trait['initial_trait']}")
        lines.append(f"精锐特质：{trait['elite_trait'] or 'PRTS 未单列'}")
        if not trait["initial_trait"] and not trait["elite_trait"]:
            lines.append(f"原表特质：{visible_text(cells[2])}")

        roster = {"tier": tier, "names": names, "covenants": covenants, **trait} if tier else None
        result.append(Passage(section, anchor, names[0], "\n".join(lines), roster))
    return result


def _mode_table_passage(source: Source, table: html.HtmlElement, section: str, anchor: str,
                        previous_id: str) -> Passage:
    if source.kind == "equipment":
        subject = previous_id
    elif source.kind == "strategy":
        subject = visible_text(table.xpath('(.//tr)[1]')[0]).split(' / ')[0]
    else:
        subjects = table.xpath("(.//tr)[1]//b[1]")
        subject = visible_text(subjects[0]) if subjects else ""
    return Passage(section, previous_id or anchor, subject, visible_text(table))


def _operator_skill_label(table: html.HtmlElement, number: int) -> str:
    if "wikitable" not in table.get("class", "").split():
        return ""
    first_row = table.xpath("(.//tr)[1]")
    if not first_row:
        return ""
    caption = visible_text(first_row[0]).split(" │ ")
    first_label = caption[0][:40] if caption else ""
    return f"技能{number} / S{number}" + (f" / {first_label}" if first_label else "")


def _enemy_health(table: html.HtmlElement):
    rows = table.xpath("./tr|./tbody/tr")
    if len(rows) < 4 or not visible_text(rows[0]).startswith("领袖属性"):
        return
    mode_first = visible_text(rows[1][0]) == "模式"
    headers = [visible_text(cell).splitlines()[-1] for cell in rows[1]]
    for row in rows[3:]:
        label = visible_text(row[0]).splitlines()[-1]
        for header, cell in zip(headers[1:], list(row)[1:], strict=True):
            difficulty, boss = (label, header) if mode_first else (header, label)
            all_values = re.findall(r"\d[\d,]*", visible_text(cell))
            hidden = cell.xpath('.//span[contains(@style, "#ff9a9a")]')
            if not all_values:
                continue
            normal_health = int(all_values[0].replace(",", ""))
            hidden_health = int(visible_text(hidden[0]).replace(",", "")) if hidden else None
            yield difficulty, boss, normal_health, hidden_health


def _enemy_health_passages(table: html.HtmlElement, section: str, anchor: str) -> list[Passage]:
    result = []
    for difficulty, boss, normal, hidden in _enemy_health(table):
        content = f"{difficulty}，{boss}：普通领袖生命值 {normal:,}"
        if hidden is not None:
            content += f"，隐秘核心第15回合领袖生命值 {hidden:,}"
        result.append(Passage(f"{section} / {difficulty}", anchor, boss, content))
    return result


def _include(source: Source, section: str) -> bool:
    top = section.split(" / ")[0]
    if source.kind == "operator":
        return top in OPERATOR_SECTIONS
    if source.kind == "boss":
        return top.startswith("级别")
    if source.kind == "battlefield":
        return "关卡内剧情" not in section
    if source.title == "游戏数据基础":
        return top in BASIC_SECTIONS
    if source.kind == "overview":
        return top in {"卫戍协议简述", "开放期间"}
    if source.kind == "season":
        return top not in {"关键目标", "功勋兑换处限时兑换", "蚀刻章套组", "音乐鉴赏"}
    return True


def extract(source: Source) -> list[Passage]:
    result = []
    for section, anchor, blocks in _page_sections(source):
        if not _include(source, section):
            continue
        pending = []
        previous_id = ""
        skill_number = 0
        subject = source.title if source.kind in {"operator", "summon", "boss", "mechanics"} else ""
        for block in blocks:
            if source.kind == "glossary" and block.tag == "p":
                names = block.xpath("./b[1]/span")
                if names and visible_text(names[0]):
                    if pending:
                        result.extend(Passage(section or "正文", anchor, subject, part)
                                      for part in _split("\n".join(pending)))
                        pending = []
                    subject = visible_text(names[0])
            if block.tag == "p" and block.get("id"):
                previous_id = block.get("id")
            if block.tag == "table":
                if source.kind == "roster":
                    result.extend(_roster_passages(block, section, anchor))
                    continue
                if source.kind in {"alliance", "strategy", "equipment"}:
                    item = _mode_table_passage(source, block, section, anchor, previous_id)
                    result.extend(Passage(item.section, item.anchor, item.subject, part)
                                  for part in _split(item.text))
                    previous_id = ""
                    continue
                if source.kind == "enemy_report" and section.endswith(" / 领袖"):
                    health = _enemy_health_passages(block, section, anchor)
                    if health:
                        result.extend(health)
                        continue
                if source.kind == "operator" and section == "技能":
                    if "nodesktop" in block.get("class", "").split():
                        continue
                    skill_number += 1
                    label = _operator_skill_label(block, skill_number)
                    result.extend(Passage(label, anchor, subject, part)
                                  for part in _split(visible_text(block)))
                    continue
            text = visible_text(block, keep_old=source.kind == "patch")
            if text:
                pending.append(text)
        result.extend(Passage(section or "正文", anchor, subject, part)
                      for part in _split("\n".join(pending)))
    return result


def _insert_source(connection: sqlite3.Connection, source: Source) -> int:
    passages = extract(source)
    if not passages:
        raise SourceUnavailable(f"No indexed text for {source.title} (revision {source.revision})")
    source_id = connection.execute(
        "INSERT INTO sources(title, kind, url, revision) VALUES(?, ?, ?, ?)",
        (source.title, source.kind, source.url, source.revision),
    ).lastrowid
    for passage in passages:
        passage_id = connection.execute(
            "INSERT INTO passages(source_id, section, anchor, subject, text) VALUES(?, ?, ?, ?, ?)",
            (source_id, passage.section, passage.anchor, passage.subject, passage.text),
        ).lastrowid
        heading = " ".join((source.title.rsplit("/", 1)[-1], passage.section, passage.subject))
        connection.execute(
            "INSERT INTO passage_search(rowid, heading, content) VALUES(?, ?, ?)",
            (passage_id, " ".join(index_tokens(heading)), " ".join(index_tokens(passage.text))),
        )
        if passage.roster is not None:
            insert_roster_entry(connection, passage_id, passage.roster)
    return len(passages)


def _save_metadata(connection: sqlite3.Connection, source: Source, all_operators: bool) -> None:
    log_text = visible_text(source.body, keep_old=True)
    patch = re.search(r"(\d{4}/\d\d/\d\d)\s*调整\s*(\d+(?:\.\d+){1,3})", log_text)
    sequence = re.search(r"序列\s*([ⅠⅡⅢⅣIV]+)", log_text)
    if not patch or not sequence:
        raise RuntimeError(f"Version header changed in PRTS revision {source.revision}. Keep the previous database.")
    version = {
        "season": SEASON,
        "sequence": sequence.group(1),
        "patch": patch.group(2),
        "patch_date": patch.group(1).replace("/", "-"),
        "patch_source": source.url,
        "official_launch_url": "https://ak.hypergryph.com/news/0787",
        "calculator_baseline": RULES_BASELINE,
        "calculator_baseline_matches": patch.group(2) == RULES_BASELINE and sequence.group(1) in {"Ⅰ", "I"},
        "fetched_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
        "operator_coverage": "roster" if all_operators else "selected",
        "attribution": "PRTS Wiki 及各条目编辑者。提取正文并按章节重排。",
        "license_url": f"{WIKI}/w/PRTS:%E4%BD%BF%E7%94%A8%E5%B8%AE%E5%8A%A9",
    }
    if version["calculator_baseline_matches"]:
        version["official_patch_url"] = "https://ak.hypergryph.com/news/6239"
    connection.executemany(
        "INSERT INTO metadata(key, value) VALUES(?, ?)",
        [(key, json.dumps(value, ensure_ascii=False)) for key, value in version.items()],
    )


def _index_mechanics(connection: sqlite3.Connection, wiki: Wiki) -> None:
    indexed = set()
    omitted = {}
    for title in MECHANICS_PAGES:
        try:
            source = wiki.fetch(title, "mechanics")
            if source.title in indexed:
                continue
            existing = connection.execute(
                "SELECT id, kind, revision FROM sources WHERE title = ?", (source.title,),
            ).fetchone()
            if existing and existing[1] != "mechanics":
                continue  # This navigation link redirects to a reference page already maintained separately.
            if existing and existing[2] == source.revision:
                indexed.add(source.title)
                continue
            with connection:
                if existing:
                    source_id = existing[0]
                    connection.execute("DELETE FROM passage_search WHERE rowid IN (SELECT id FROM passages WHERE source_id = ?)", (source_id,))
                    connection.execute("DELETE FROM passages WHERE source_id = ?", (source_id,))
                    connection.execute("DELETE FROM sources WHERE id = ?", (source_id,))
                count = _insert_source(connection, source)
            indexed.add(source.title)
            print(f"{source.revision}  {count:>3}  {source.title}", flush=True)
        except (SourceUnavailable, URLError, TimeoutError) as error:
            omitted[title] = str(error)
            print(f"Skipped {title}: {error}", flush=True)
    connection.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES('mechanics_refresh', ?)", (json.dumps({
        "fetched_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
        "indexed_articles": len(indexed),
        "omitted": omitted,
    }, ensure_ascii=False),))


def _validate_snapshot_replacement(connection: sqlite3.Connection, database: Path) -> None:
    """Do not silently replace an existing snapshot with reduced source coverage."""
    if not database.is_file():
        return
    try:
        with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as previous:
            old_sources = set(previous.execute("SELECT kind, title FROM sources"))
            new_sources = set(connection.execute("SELECT kind, title FROM sources"))
            missing = sorted(old_sources - new_sources)

            def coverage(db: sqlite3.Connection) -> str | None:
                row = db.execute("SELECT value FROM metadata WHERE key = 'operator_coverage'").fetchone()
                return json.loads(row[0]) if row else None

            old_coverage, new_coverage = coverage(previous), coverage(connection)
            if old_coverage == "roster" and new_coverage != "roster":
                missing.append(("coverage", f"干员覆盖由 roster 降为 {new_coverage}"))
            has_roster = lambda db: db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='roster_entries' AND type='table'"
            ).fetchone() is not None
            if has_roster(previous) and has_roster(connection):
                old_count = previous.execute("SELECT count(*) FROM roster_entries").fetchone()[0]
                new_count = connection.execute("SELECT count(*) FROM roster_entries").fetchone()[0]
                if new_count < old_count:
                    missing.append(("roster", f"结构化名册由 {old_count} 条减少为 {new_count} 条"))
    except (sqlite3.Error, ValueError, TypeError) as exc:
        raise RuntimeError("无法核对旧资料库的覆盖情况，保留原资料库。") from exc
    if missing:
        examples = "、".join(f"{kind}: {title}" for kind, title in missing[:8])
        raise RuntimeError(
            f"新资料库的覆盖比原资料库少，共 {len(missing)} 项（{examples}）。"
            "已保留原资料库；请重试完整刷新，或通过 --db 保存到新路径并核对版本变化。"
        )


def refresh(database: Path, delay: float, all_operators: bool = False) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)
    wiki = Wiki(delay)
    previous_sha = identity(database)
    with tempfile.TemporaryDirectory(prefix=".knowledge-", dir=database.parent) as directory:
        staging = Path(directory) / database.name
        connection = sqlite3.connect(staging)
        try:
            connection.executescript(SCHEMA)
            log_source = wiki.fetch(LOG, BASE_PAGES[LOG])
            _save_metadata(connection, log_source, all_operators)
            roster = None
            omitted = {}
            pages = {
                **BASE_PAGES,
                **{boss: "boss" for boss in BOSSES},
                **{operator: "operator" for operator in EXAMPLE_OPERATORS},
                **REINFORCEMENT_PAGES,
            }
            for title, kind in pages.items():
                source = log_source if title == LOG else wiki.fetch(title, kind)
                count = _insert_source(connection, source)
                print(f"{source.revision}  {count:>3}  {source.title}", flush=True)
                if title == ROSTER:
                    roster = source
            if all_operators:
                assert roster is not None
                indexed = {row[0] for row in connection.execute("SELECT title FROM sources")}
                for title in roster_operators(roster):
                    if title in indexed:
                        continue
                    try:
                        source = wiki.fetch(title, "operator")
                        if source.title in indexed:
                            continue
                        count = _insert_source(connection, source)
                    except (SourceUnavailable, URLError, TimeoutError) as error:
                        omitted[title] = str(error)
                        print(f"Skipped {title}: {error}", flush=True)
                        continue
                    indexed.add(source.title)
                    print(f"{source.revision}  {count:>3}  {source.title}", flush=True)
                if omitted:
                    connection.execute("UPDATE metadata SET value=? WHERE key='operator_coverage'",
                                       (json.dumps("partial_roster"),))
            connection.execute("INSERT INTO metadata(key, value) VALUES('omitted_operators', ?)",
                               (json.dumps(omitted, ensure_ascii=False),))
            _index_mechanics(connection, wiki)
            connection.execute("INSERT INTO passage_search(passage_search) VALUES ('optimize')")
            connection.commit()
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("SQLite integrity check failed. Keep the previous database.")
            _validate_snapshot_replacement(connection, database)
        finally:
            connection.close()
        activate(database, staging, previous_sha)


@contextmanager
def _upgrade_snapshot(database: Path):
    if not database.is_file():
        raise RuntimeError("Missing knowledge database. Run a full refresh first.")
    previous_sha = identity(database)
    with tempfile.TemporaryDirectory(prefix=".knowledge-", dir=database.parent) as directory:
        staging = Path(directory) / database.name
        with closing(sqlite3.connect(staging)) as connection:
            with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as previous:
                previous.backup(connection)
            yield connection
            connection.execute("INSERT INTO passage_search(passage_search) VALUES ('optimize')")
            connection.commit()
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("SQLite integrity check failed. Keep the previous database.")
            _validate_snapshot_replacement(connection, database)
        activate(database, staging, previous_sha)


def _snapshot_source_id(connection: sqlite3.Connection, source: Source) -> int:
    existing = connection.execute(
        "SELECT id, revision FROM sources WHERE title = ?", (source.title,),
    ).fetchone()
    if existing is None or existing[1] != source.revision:
        raise RuntimeError(f"PRTS revision for {source.title!r} changed. Run the full refresh with --all-operators.")
    return existing[0]


def refresh_roster(database: Path, delay: float) -> None:
    """Re-extract the same roster revision and add structured fields to an existing snapshot."""
    source = Wiki(delay).fetch(ROSTER, "roster")
    roster = {(item.section, item.subject): item for item in extract(source) if item.roster is not None}
    with _upgrade_snapshot(database) as connection:
        source_id = _snapshot_source_id(connection, source)
        stored = {
            (section, subject): passage_id for passage_id, section, subject in connection.execute(
                "SELECT id, section, subject FROM passages WHERE source_id = ? AND section LIKE '%阶干员'",
                (source_id,),
            )
        }
        if not roster or roster.keys() != stored.keys():
            raise RuntimeError("PRTS roster rows differ from the snapshot. Run a full refresh.")
        connection.executescript(ROSTER_SCHEMA)
        connection.execute("DELETE FROM roster_entries WHERE passage_id IN "
                           "(SELECT id FROM passages WHERE source_id = ?)", (source_id,))
        for key, passage in roster.items():
            passage_id = stored[key]
            connection.execute("UPDATE passages SET text = ? WHERE id = ?", (passage.text, passage_id))
            connection.execute("UPDATE passage_search SET content = ? WHERE rowid = ?",
                               (" ".join(index_tokens(passage.text)), passage_id))
            insert_roster_entry(connection, passage_id, passage.roster)
    print(f"{source.revision}  {len(roster)} structured roster rows", flush=True)


def refresh_leaders(database: Path, delay: float) -> None:
    """Add leader base articles referenced by the existing enemy report revision."""
    wiki = Wiki(delay)
    report = wiki.fetch(f"{REPORTS}/敌方资料", "enemy_report")
    with _upgrade_snapshot(database) as connection:
        _snapshot_source_id(connection, report)
        present = {row[0] for row in connection.execute("SELECT title FROM sources WHERE kind = 'boss'")}
        for title in BOSSES:
            if title not in present:
                source = wiki.fetch(title, "boss")
                count = _insert_source(connection, source)
                print(f"{source.revision}  {count:>3}  {source.title}", flush=True)


def refresh_reinforcements(database: Path, delay: float) -> None:
    """Refresh the self-selected operators and their summons in the existing snapshot."""
    wiki = Wiki(delay)
    sources = [wiki.fetch(title, kind) for title, kind in REINFORCEMENT_PAGES.items()]
    with _upgrade_snapshot(database) as connection:
        for source in sources:
            existing = connection.execute("SELECT id, kind, revision FROM sources WHERE title = ?", (source.title,)).fetchone()
            if existing:
                source_id, kind, revision = existing
                if kind != source.kind:
                    raise RuntimeError(f"Unexpected kind for {source.title}: {kind}")
                if revision == source.revision:
                    continue
                connection.execute("DELETE FROM passage_search WHERE rowid IN (SELECT id FROM passages WHERE source_id = ?)",
                                   (source_id,))
                connection.execute("DELETE FROM passages WHERE source_id = ?", (source_id,))
                connection.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            count = _insert_source(connection, source)
            print(f"{source.revision}  {count:>3}  {source.title}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE, help="Path to the output SQLite database")
    parser.add_argument("--delay", type=float, default=1, help="Minimum seconds between PRTS requests")
    parser.add_argument("--all-operators", action="store_true", help="Index base game pages of the entire mode roster")
    incremental = parser.add_mutually_exclusive_group()
    incremental.add_argument("--refresh-roster", action="store_true", help="Add structured fields to the existing roster revision")
    incremental.add_argument("--refresh-leaders", action="store_true", help="Add leader articles to the existing enemy report revision")
    incremental.add_argument("--refresh-mechanics", action="store_true", help="Update the split PRTS mechanics articles in an existing snapshot")
    incremental.add_argument("--refresh-reinforcements", action="store_true", help="Update the self-selected operators and their summons")
    arguments = parser.parse_args()
    if arguments.delay < 0.5:
        parser.error("--delay must be at least 0.5 seconds")
    if arguments.all_operators and any((arguments.refresh_roster, arguments.refresh_leaders, arguments.refresh_mechanics,
                                       arguments.refresh_reinforcements)):
        parser.error("Incremental refresh and --all-operators are separate operations")
    if arguments.refresh_roster:
        refresh_roster(arguments.db.resolve(), arguments.delay)
    elif arguments.refresh_leaders:
        refresh_leaders(arguments.db.resolve(), arguments.delay)
    elif arguments.refresh_mechanics:
        with _upgrade_snapshot(arguments.db.resolve()) as connection:
            _index_mechanics(connection, Wiki(arguments.delay))
    elif arguments.refresh_reinforcements:
        refresh_reinforcements(arguments.db.resolve(), arguments.delay)
    else:
        refresh(arguments.db.resolve(), arguments.delay, arguments.all_operators)


if __name__ == "__main__":
    main()
