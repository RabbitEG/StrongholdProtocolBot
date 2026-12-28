"""Render Help pages in the bot's terminal style."""

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape

from .report_browser import REPORT_MAX_PAGES
from .report_html import _header_markup, _lines
from .report_theme import TERMINAL_STYLE, choose_closure_avatar


# Leave room for the header, page context, and CJK font substitution.
_BODY_BUDGET = 1210
_SECTION_OVERHEAD = 52
_ICONS = {
    "ask": "?", "examples": "∿", "feedback": "+", "memory": "≡",
    "session": "↺", "admin": "⚙", "status": "◉", "navigation": "↗",
}
_STYLE = """
:root { color-scheme: light; }
*, *::before, *::after { box-sizing: border-box; }
html, body, h1, h2, p { margin: 0; }
body { font-family: 'Noto Sans CJK SC', 'Source Han Sans SC', sans-serif; font-size: 21px;
  overflow-wrap: anywhere; }
main { width: min(650px, 100%); }
.hero h2 { font-weight: 780; margin-bottom: 5px; }
.hero code { display: inline-block; }
.hero p { margin-top: 6px; }
section.panel h2 { display: flex; align-items: center; gap: 8px; }
.icon { display: inline-grid; place-items: center; font: 720 13px/1 sans-serif;
  clip-path: polygon(0 0, 100% 0, 100% calc(100% - 5px), calc(100% - 5px) 100%, 0 100%); }
code { color: var(--cobalt); background: var(--selected); padding: 1px 5px;
  font: 630 0.96em/1.42 'Noto Sans Mono CJK SC', 'Noto Sans CJK SC', monospace;
  font-variant-numeric: tabular-nums; white-space: pre-wrap; overflow-wrap: anywhere; }
.examples { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 18px; }
.example { min-width: 0; border-bottom: 1px solid; }
.example p { font-size: 17px; font-weight: 720; }
table { border-collapse: collapse; width: 100%; table-layout: fixed; }
th, td { border-bottom: 1px solid; vertical-align: top; text-align: left; }
th { width: 43%; font-weight: normal; }
th code { display: inline-block; max-width: 100%; }
th code + code { margin-top: 3px; }
.detail-title { color: var(--ink); font-weight: 700; }
.detail-line, .permission { margin-top: 4px; color: var(--muted); font-size: 18px; }
.permission { border-left: 3px solid var(--yellow); padding-left: 7px; }
.quick section.panel { margin-top: 9px; padding-bottom: 5px; }
.quick .navigation div { padding-block: 2px; }
.quick th { width: 38%; }
.quick th, .quick td { padding-block: 3px; }
.quick .navigation div { display: flex; flex-wrap: wrap; align-items: center; column-gap: 6px; }
.navigation { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 18px; }
.navigation div { min-width: 0; border-bottom: 1px solid; }
.navigation p { margin-top: 2px; color: var(--muted); }
.note p { margin-top: 7px; white-space: pre-line; }
.meta { margin-top: 17px; }
@media (max-width: 500px) { body { font-size: 17px; } }
"""


@dataclass(frozen=True)
class _Group:
    markup: str
    height: int


def _heading(title: str, icon: str) -> str:
    if not title:
        return ""
    symbol = escape(_ICONS.get(icon, "▸"))
    return f'<h2><span class="icon" aria-hidden="true">{symbol}</span>{escape(title)}</h2>'


def _forms(command: str) -> str:
    return "<br>".join(f"<code>{escape(form)}</code>" for form in command.splitlines() if form)


def _examples(rows: Sequence[dict]) -> tuple[str, int]:
    entries, heights = [], []
    for row in rows:
        category, command = row["category"], row["command"]
        entries.append(f'<div class="example"><p>{escape(category)}</p>{_forms(command)}</div>')
        heights.append(44 + 26 * _lines(command, 31))
    return '<div class="examples">' + "".join(entries) + "</div>", sum(
        max(heights[index:index + 2]) for index in range(0, len(heights), 2)
    )


def _navigation(rows: Sequence[dict]) -> tuple[str, int]:
    entries, heights = [], []
    for row in rows:
        command, description = row["command"], row["description"]
        entries.append(f'<div>{_forms(command)}<p>{escape(description)}</p></div>')
        heights.append(18 + 26 * (_lines(command, 32) + _lines(description, 32)))
    return '<nav class="navigation">' + "".join(entries) + "</nav>", sum(
        max(heights[index:index + 2]) for index in range(0, len(heights), 2)
    )


def _row_height(row: dict) -> int:
    return 18 + 30 * max(_lines(row["command"], 27), _lines(row["description"], 33))


def _description(text: str) -> str:
    summary, *details = text.splitlines() or ("",)
    if not details:
        return escape(summary)
    paragraphs = [f'<p class="detail-title">{escape(summary)}</p>']
    for line in details:
        kind = "permission" if line.startswith("权限 · ") else "detail-line"
        paragraphs.append(f'<p class="{kind}">{escape(line)}</p>')
    return "".join(paragraphs)


def _table(rows: Sequence[dict]) -> tuple[str, int]:
    entries = []
    for row in rows:
        command, description = row["command"], row["description"]
        entries.append(f'<tr><th scope="row">{_forms(command)}</th><td>{_description(description)}</td></tr>')
    return "<table><tbody>" + "".join(entries) + "</tbody></table>", sum(map(_row_height, rows))


def _group(block: dict) -> _Group:
    kind = block["kind"]
    if kind == "hero":
        title = f'<h2>{escape(block["title"])}</h2>' if block.get("title") else ""
        content = title + _forms(block["command"]) + f'<p>{escape(block["description"])}</p>'
        height = 56 + 32 * _lines(block["description"], 53)
        return _Group(f'<section class="hero">{content}</section>', height)
    if kind == "meta":
        return _Group(f'<p class="meta">{escape(block["text"])}</p>', 26 + 25 * _lines(block["text"], 63))

    heading = _heading(block.get("title", ""), block.get("icon", kind))
    classes = "panel"
    if kind == "text":
        lines = block["lines"]
        content = "".join(f"<p>{escape(line)}</p>" for line in lines)
        height = sum(7 + 31 * _lines(line, 55) for line in lines)
        classes += " note"
    elif kind == "examples":
        content, height = _examples(block["rows"])
    elif kind == "navigation":
        content, height = _navigation(block["rows"])
    elif kind in ("commands", "options"):
        content, height = _table(block["rows"])
    else:
        raise ValueError(f"未知的帮助区块 {kind}")
    return _Group(f'<section class="{classes}">{heading}{content}</section>', height + _SECTION_OVERHEAD)


def _manual_groups(blocks: Sequence[dict]) -> list[_Group]:
    groups = []
    for block in blocks:
        group = _group(block)
        if group.height <= _BODY_BUDGET or block["kind"] not in ("commands", "options"):
            groups.append(group)
            continue
        # A larger future registry can split a table between commands with its heading repeated.
        title = block["title"]
        rows, height = [], _SECTION_OVERHEAD
        for row in block["rows"]:
            row_height = _row_height(row)
            if rows and height + row_height > _BODY_BUDGET:
                groups.append(_group(dict(block, title=title, rows=rows)))
                title = f'{block["title"]}（续）'
                rows, height = [], _SECTION_OVERHEAD
            rows.append(row)
            height += row_height
        if rows:
            groups.append(_group(dict(block, title=title, rows=rows)))
    return groups


def help_html_pages(title: str, intro: str, blocks: Sequence[dict], *, topic: str = "") -> list[str]:
    """Build one quick-start card or a manual paginated at complete section boundaries."""
    groups = _manual_groups(blocks) if topic else [_group(block) for block in blocks]
    pages: list[list[_Group]] = [[]]
    height = 30 * _lines(intro, 56) if intro else 0
    for group in groups:
        if topic and pages[-1] and height + group.height > _BODY_BUDGET:
            pages.append([])
            height = 0
        if topic and group.height > _BODY_BUDGET:
            raise ValueError("单个帮助分组超出图片高度")
        pages[-1].append(group)
        height += group.height
    if len(pages) > REPORT_MAX_PAGES:
        raise ValueError("帮助页数超出图片上限")

    css = _STYLE + TERMINAL_STYLE
    intro_html = f'<p class="intro">{escape(intro)}</p>' if intro else ""
    page_class = "manual" if topic else "quick"
    avatar = choose_closure_avatar()
    return [
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'style-src \'unsafe-inline\'; img-src data:">'
        f'<title>{escape(title)}</title><style>{css}</style></head><body><main class="{page_class}">'
        + _header_markup(title, f"第 {index + 1} / {len(pages)} 页" if len(pages) > 1 else "", avatar=avatar)
        + (intro_html if index == 0 else "")
        + "".join(group.markup for group in page)
        + "</main></body></html>"
        for index, page in enumerate(pages)
    ]
