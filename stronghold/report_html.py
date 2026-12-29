"""Build offline HTML pages from the bot's typed numeric reply components."""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from math import ceil, floor, isfinite, log10
import re
from unicodedata import east_asian_width

from .report_image import Chart, _axis_limits, _horizontal_ticks, _tick_labels, _validate_chart, render_chart_plot
from .report_theme import SERIES_COLORS, TERMINAL_STYLE, choose_closure_avatar
from .source_display import source_link
from .avatars import ROLE_ICONS, avatar_bytes, resolve


PAGE_WIDTH = 650
_PAGE_HEIGHT = 1650
_COMPACT_PAGE_HEIGHT = 1300
_MAX_SECTIONS = 100_000
_MAX_TEXT = 2800
_PLOT_WIDTH = 540
_PLOT_LEFT = 68
_PLOT_RIGHT = 520
_PLOT_TOP = 16
_PLOT_BOTTOM = 204
_INLINE = re.compile(
    r"\*\*(?P<strong>[^*\n]+)\*\*|`(?P<code>[^`\n]+)`|"
    r"\[(?P<label>[^\[\]\n]+)\]\((?P<target>https?://[^\s<>()]+(?:\([^\s<>()]*\)[^\s<>()]*)*)\)|"
    r"<(?P<autolink>https?://[^\s<>]+)>|"
    r"(?P<bare>https?://[^\s<>()\[\]\"'`，。！？、；：）】》』]+)",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"[+−-]?\d[\d,.]*\s*(?:%|万|亿|秒|次|层)?")

_STYLE = """
:root { color-scheme: light; }
*, *::before, *::after { box-sizing: border-box; }
html, body, h1, h2, h3, p, dl, ul, figure { margin: 0; }
body {
  font-family: 'Noto Sans CJK SC', 'Source Han Sans SC', sans-serif;
  overflow-wrap: anywhere;
}
main { width: min(650px, 100%); }
.content { display: grid; }
.body { white-space: pre-wrap; }
.body strong { font-weight: 750; color: var(--cobalt); }
a { color: var(--cobalt); }
code {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  color: var(--cobalt);
  background: var(--selected);
  padding: 1px 4px;
}
.metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(213px, 100%), 1fr));
}
.table-shell { background: var(--surface); overflow: hidden; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
th, td { text-align: left; vertical-align: top; border-bottom: 1px solid var(--rule); }
thead th { font-weight: 700; }
tbody th { font-weight: 625; }
tbody tr:last-child > * { border-bottom: 0; }
th.number, td.number { text-align: right; }
td.number { overflow-wrap: break-word; }
.legend { list-style: none; display: flex; flex-wrap: wrap; line-height: 1.4; }
.legend li { display: inline-flex; align-items: baseline; gap: 5px; }
.legend svg { width: 16px; height: 16px; flex: 0 0 16px; align-self: center; }
.axis-label { line-height: 1.4; }
.axis-x { text-align: center; }
.plot { display: block; width: 100%; height: auto; font-variant-numeric: tabular-nums; }
.category-key { margin: 4px 0; padding-left: 20px; font-size: 14px; }
.caption { margin-top: 7px; line-height: 1.48; }
.formula p { font-variant-numeric: tabular-nums; white-space: pre-wrap; line-height: 1.52; }
.conditions li + li, .formula p + p, .notice p + p { margin-top: 4px; }
.conditions ul { padding-left: 22px; }
.sources ul { list-style: none; padding: 0; line-height: 1.48; }
.sources li + li { margin-top: 6px; }
.source-label { font-weight: 630; }
.source-url { display: block; }
footer { white-space: pre-wrap; }
"""


class ReportHTMLError(ValueError):
    """A component is invalid or exceeds the bounds of a readable report."""


@dataclass(frozen=True)
class _Block:
    markup: str
    height: int
    lead: bool = False
    # Keep fragments of one component together visually, even if they were
    # split for height estimation. A new component always starts a fresh run.
    panel: str = ""
    title: str = ""
    continuation: bool = False

    def height_on_page(self, *, first: bool) -> int:
        if self.continuation and not first:
            return self.height
        if self.panel == "derivation":
            return self.height + 15 + 23 + 33 * _lines(self.page_title(), 51)
        if self.panel == "conclusion":
            return self.height + 15 + 52
        return self.height + 15

    def page_title(self) -> str:
        return self.title + ("（续）" if self.continuation and self.title else "")


def _text(value: object, limit: int = _MAX_TEXT) -> str:
    if not isinstance(value, str):
        raise ReportHTMLError(f"报告文字需要字符串，实际为 {type(value).__name__}")
    if len(value) > limit:
        raise ReportHTMLError(f"报告文字为 {len(value)} 字，组件上限 {limit} 字")
    return value.strip()


def _items(value: object, limit: int) -> Sequence:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ReportHTMLError(f"报告组件需要列表，实际为 {type(value).__name__}")
    if len(value) > limit:
        raise ReportHTMLError(f"报告列表有 {len(value)} 项，组件上限 {limit} 项")
    return value


def _inline(text: str) -> str:
    chunks = []
    start = 0
    for match in _INLINE.finditer(text):
        chunks.append(escape(text[start:match.start()]))
        if match["strong"] is not None:
            chunks.append(f'<strong>{_inline(match["strong"])}</strong>')
        elif match["code"] is not None:
            code = match["code"]
            source = source_link(code)
            chunks.append(f"<code>{escape(source[0] if source else code)}</code>")
        else:
            url = match["target"] or match["autolink"] or match["bare"]
            destination = url.rstrip(".,;:!?") if match["bare"] else url
            label = match["label"]
            source = source_link(destination)
            if source is None:
                chunks.append(escape(label or match[0]))
            else:
                shown, href = source
                if label and not label.lower().startswith(("https://", "http://")):
                    shown = label
                chunks.append(f'<a href="{escape(href, quote=True)}">{escape(shown)}</a>')
                chunks.append(escape(url[len(destination):]))
        start = match.end()
    chunks.append(escape(text[start:]))
    return "".join(chunks)


def _columns(text: str) -> int:
    return sum(2 if east_asian_width(char) in "WF" else 1 for char in text)


def _lines(text: str, width: int = 63) -> int:
    return sum(max(1, ceil(_columns(line) / width)) for line in text.split("\n"))


def _text_segments(text: str):
    """Keep ordinary paragraphs intact and break long blocks at natural boundaries."""
    chunk = ""
    for part in re.findall(r"[^。！？!?\n]{1,420}[。！？!?\n]?|[。！？!?\n]", text):
        if chunk and _lines(chunk + part, 52) > 22:
            yield chunk
            chunk = ""
        chunk += part
    if chunk:
        yield chunk


def _title(title: str, operator: str = "") -> str:
    mark = _operator_mark(operator) if operator else ""
    return f'<h2 class="component-title">{mark}{_inline(title)}</h2>' if title else ""


def _operator_mark(name: str, char_id: str | None = None, *, profession: str | None = None,
                   native_profession: str | None = None) -> str:
    """Render one verified identity only. The adjacent name remains text."""
    identity = resolve(name, char_id)
    if not identity:
        return ""
    if native_profession and native_profession not in (identity.profession, "无", "—"):
        if char_id is None:
            # Only the three named Amiya forms have an explicit profession
            # suffix in the identity directory. A transfer is handled separately.
            form_name = (f"阿米娅({native_profession})"
                         if name.strip() == "阿米娅" and native_profession in ("近卫", "医疗") else name)
            alternate = resolve(form_name, pool=False)
            if not alternate or alternate.profession != native_profession:
                return ""
            identity = alternate
        # A character ID is authoritative, but an inconsistent role should
        # not result in a misleading fallback label.
    data = avatar_bytes(identity)
    if data:
        encoded = base64.b64encode(data).decode("ascii")
        return f'<img class="operator-mark" src="data:image/png;base64,{encoded}" alt="">'
    # An explicit transformed profession overrides the character's base job.
    job = identity.profession
    if (job not in ROLE_ICONS
            or (native_profession and native_profession not in (job, "无", "—"))
            or (profession and profession not in (job, "无", "未转职", "—"))):
        return ""
    color, path = ROLE_ICONS[job]
    return (f'<svg class="operator-job" viewBox="-5 -5 34 34" role="img" aria-label="{escape(job)}">'
            f'<path d="{path}" stroke="{color}" stroke-width="2" fill="none" '
            'stroke-linejoin="round" stroke-linecap="round"/></svg>')


def _metrics(items: Sequence, title: str) -> _Block:
    cards, heights = [], []
    thirds = len(items) == 3
    for item in items:
        if not isinstance(item, dict):
            raise ReportHTMLError("指标卡格式无效")
        label = _text(item.get("label"), 100)
        value = _text(item.get("value"), 140)
        detail = _text(item.get("detail") or "", 240)
        caption = f'<dd class="detail">{_inline(detail)}</dd>' if detail else ""
        cards.append(f'<dl class="metric"><dt>{_inline(label)}</dt><dd>{_inline(value)}</dd>{caption}</dl>')
        heights.append(29 + 20 * _lines(label, 22 if thirds else 33) + 33 * _lines(value, 13 if thirds else 20)
                       + (20 * _lines(detail, 25 if thirds else 38) if detail else 0))
    if not cards:
        return _Block("", 0)
    columns = 3 if thirds else 2
    height = sum(max(heights[i:i + columns]) + 10 for i in range(0, len(heights), columns)) + (38 if title else 0)
    grid_class = "metrics three" if thirds else "metrics"
    return _Block(f'<section class="metric-panel">{_title(title)}<div class="{grid_class}">{"".join(cards)}</div></section>', height)


def _table(title: str, headers: Sequence[str], rows: Sequence[Sequence[str]], heights: Sequence[int], note: str = "",
           operators: dict[str, str] | None = None, title_operator: str = "",
           contexts: Sequence[tuple[str | None, str | None]] = ()) -> _Block:
    numeric = [False] + [
        all(not row[index] or _NUMBER.fullmatch(row[index]) for row in rows)
        for index in range(1, len(headers))
    ]
    cells = []
    for header, is_numeric in zip(headers, numeric, strict=True):
        number_class = ' class="number"' if is_numeric else ""
        cells.append(f'<th scope="col"{number_class}>{_inline(header)}</th>')
    body = []
    for row, (native, transfer) in zip(rows, contexts, strict=True):
        name = (operators or {}).get(row[0], row[0] if headers[0] == "干员" else "")
        mark = _operator_mark(name, profession=transfer, native_profession=native) if name else ""
        first = f'<th scope="row">{mark}{_inline(row[0])}</th>'
        values = []
        for value, is_numeric in zip(row[1:], numeric[1:], strict=True):
            number_class = ' class="number"' if is_numeric else ""
            values.append(f'<td{number_class}>{_inline(value)}</td>')
        body.append(f'<tr>{first}{"".join(values)}</tr>')
    caption = f'<p class="caption">{_inline(note)}</p>' if note else ""
    markup = (f'<section class="table-panel">{_title(title, title_operator)}<div class="table-shell"><table><thead><tr>{"".join(cells)}</tr></thead>'
              f'<tbody>{"".join(body)}</tbody></table></div>{caption}</section>')
    width = max(8, 58 // len(headers))
    header_wrap_height = 25 * (max(_lines(value, width) for value in headers) - 1)
    title_height = 29 * _lines(title, 48 if title_operator else 53) if title else 0
    caption_height = 9 + 23 * _lines(note, 69) if note else 0
    return _Block(markup, 66 + header_wrap_height + title_height + sum(heights) + caption_height)


def _lane_map(section: dict, title: str) -> _Block:
    """One cell per engine coordinate. All class names and positions are local."""
    facing = {"RIGHT": "→", "LEFT": "←", "UP": "↑", "DOWN": "↓"}
    board = _items(section["board"], 8)
    move = section.get("move")
    turns = section.get("turns")
    cells, legend, legend_html = {}, [], []
    for i, u in enumerate(board, 1):
        arrow = facing[u["dir"]]
        name = _text(u["name"], 32)
        legend.append(f"{i} {name}")
        legend_html.append(f'<span class="lane-person">{_operator_mark(name)}{i} {escape(name)}</span>')
        moving = move and name == move["name"]
        cells[u["row"], u["col"]] = ("origin" if moving else "occupied", f"{i}{arrow}")
        if turns and name in turns:
            cells[u["row"], u["col"]] = ("destination", f"{i}{facing[turns[name]]}")
        if moving:
            cells[move["row"], move["col"]] = ("destination", f"{i}{arrow}")
    columns = range(1, 10) if turns is not None else range(2, 11)
    top = "".join(f"<th>{col}</th>" for col in columns)
    lines = []
    for row in range(12, 8, -1):
        tiles = []
        for col in range(2, 11):
            default = ("vacant", "·") if f"{row},{col}" in section["tiles"] else ("outside", "")
            style, label = cells.get((row, col), default)
            tiles.append(f'<td class="{style}">{label}</td>')
        label = "ABCD"[12 - row] if turns is not None else row
        lines.append(f'<tr><th>{label}</th>{"".join(tiles)}</tr>')
    caption = ("虚线为原位，黄色为落点。方向不变。" if move else "无需换位。") + "数字对应干员，箭头是朝向。"
    if turns is not None:
        caption = ("黄色为需要转身的干员，箭头是转好后的朝向。" if turns else "保持原方向。") + "数字对应干员，位置不变。"
    names = "　".join(legend)
    markup = (f'<section class="table-panel">{_title(title)}<table class="lane-board">'
              f'<thead><tr><th>行/列</th>{top}</tr></thead><tbody>{"".join(lines)}</tbody></table>'
              f'<p class="lane-roster">{"　".join(legend_html)}</p><p class="caption">{caption}</p></section>')
    return _Block(markup, 318 + 36 * _lines(names, 39) + 29 * _lines(title, 53))


def _table_blocks(section: dict, title: str,
                  contexts: Sequence[tuple[str | None, str | None]] | None = None) -> list[_Block]:
    headers = [_text(value, 100) for value in _items(section.get("headers"), 128)]
    note = _text(section.get("note") or "", 800)
    if not headers:
        return []
    all_rows = [[_text(value, 240) for value in _items(row, 128)] for row in _items(section.get("rows"), 100_000)]
    operators = section.get("operators") or {}
    title_operator = _text(section.get("title_operator") or "", 64)
    if not isinstance(operators, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                               for k, v in operators.items()):
        raise ReportHTMLError("报告干员身份格式无效")
    if any(len(row) != len(headers) for row in all_rows):
        raise ReportHTMLError("报告表格的列数不一致")
    if contexts is None:
        contexts = [(next((row[i] for i, heading in enumerate(headers) if heading == "职业"), None),
                     next((row[i] for i, heading in enumerate(headers) if heading == "转职"), None))
                    for row in all_rows]
    # Keep plan identifiers visible on every page. If the same two plans
    # are best throughout, the headers can carry them without repeating
    # a separate identifier and winner on every row.
    if section.get("id") == "measured-distribution" and len(headers) == 5 and all_rows:
        labels = {(row[1].partition("｜")[0],row[2].partition("｜")[0],row[3]) for row in all_rows}
        if len(labels) == 1:
            left,right,winner = next(iter(labels))
            if (left.isdigit() and right.isdigit() and winner in ("集中","分开")
                    and all("｜" in v for row in all_rows for v in row[1:3])):
                headers = [headers[0], f"集中 {left}号", f"分开 {right}号", "增幅"]
                note = f"各状态均为{winner}佩戴胜出，编号见装备分配表。增幅以另一类最佳伤害为分母。"
                all_rows = [[row[0],row[1].partition("｜")[2],row[2].partition("｜")[2],row[4]] for row in all_rows]
    # Five short values fit beside a short label, with up to two header lines.
    compact = (len(headers) == 6 and max(map(_columns, headers)) <= 18
               and sum(map(_columns, headers)) <= 76
               and all(_columns(row[0]) <= 12 and all(
                   _columns(v) <= 7 and (_NUMBER.fullmatch(v) or v in ("—", "不适用"))
                   for v in row[1:]) for row in all_rows))
    if len(headers) > 5 and not compact:
        # With repeated first-column values, preserve the smallest prefix
        # identifying each row. Otherwise number rows consistently across panels.
        keys = 1
        if len({row[0] for row in all_rows}) < len(all_rows):
            keys = next((k for k in (2, 3) if len({tuple(r[:k]) for r in all_rows}) == len(all_rows)), 1)
            if keys == 1:
                # Numbering is a presentation detail. Keep each explicit identity
                # associated with the same row in every horizontally split panel.
                operators = {**operators, **{
                    f"第{i}行 · {row[0]}": operators.get(row[0], row[0])
                    for i, row in enumerate(all_rows, 1)
                    if row[0] in operators or headers[0] == "干员"
                }}
                all_rows = [[f"第{i}行 · {r[0]}", *r[1:]] for i, r in enumerate(all_rows, 1)]
        step = 5 - keys
        blocks = []
        for start in range(keys, len(headers), step):
            sub_headers = headers[:keys] + headers[start:start + step]
            sub_rows = [row[:keys] + row[start:start + step] for row in all_rows]
            blocks.extend(_table_blocks({"headers": sub_headers, "rows": sub_rows,
                                         "operators": operators,
                                         "title_operator": title_operator,
                                         "note": note if start + step >= len(headers) else ""}, title, contexts))
        return blocks
    width = max(8, 58 // len(headers))
    blocks, rows, heights, row_contexts = [], [], [], []
    for row, context in zip(all_rows, contexts, strict=True):
        marked = bool(operators.get(row[0]) or headers[0] == "干员")
        row_widths = [max(6, width - 4) if marked else width, *([width] * (len(row)-1))]
        height = max(44 if marked else 0, 16 + 25 * max(_lines(value, w) for value, w in zip(row, row_widths)))
        if rows and (len(rows) >= 12 or sum(heights) + height > 750):
            blocks.append(_table(title, headers, rows, heights, operators=operators,
                                 title_operator=title_operator, contexts=row_contexts))
            rows, heights, row_contexts = [], [], []
        rows.append(row)
        heights.append(height)
        row_contexts.append(context)
    if rows:
        blocks.append(_table(title, headers, rows, heights, note, operators, title_operator, row_contexts))
    return blocks


def _list_block(kind: str, title: str, items: Sequence) -> _Block:
    if kind == "sources":
        entries = []
        height = 36 if title else 8
        for item in items:
            if isinstance(item, dict):
                label = _text(item.get("label") or item.get("title") or "", 240)
                url = _text(item.get("url") or "", 400)
            else:
                label, url = _text(item, 400), ""
            source = source_link(url)
            url_text = ""
            if source is not None:
                shown, href = source
                url_text = f'<a class="source-url" href="{escape(href, quote=True)}">{escape(shown)}</a>'
            if not label and not url_text:
                continue
            entries.append(f'<li><span class="source-label">{_inline(label)}</span>{url_text}</li>')
            height += 19 * _lines(label, 74) + (18 * _lines(source[0], 86) if source else 0) + 8
        if not entries:
            return _Block("", 0)
        return _Block(f'<section class="sources">{_title(title)}<ul>{"".join(entries)}</ul></section>', height)

    lines = [_text(item) for item in items]
    tag = "li" if kind == "conditions" else "p"
    content = "".join(f'<{tag}>{_inline(line)}</{tag}>' for line in lines)
    if kind == "conditions":
        content = f"<ul>{content}</ul>"
    height = 28 + (39 if title else 0) + sum(28 * _lines(line, 59) + 4 for line in lines)
    return _Block(f'<section class="{kind}">{_title(title)}{content}</section>', height)


def _axis_ticks(low: float, high: float, target: int) -> list[float]:
    rough = (high - low) / target
    if rough <= 0 or not isfinite(rough):
        return [low, high]
    power = 10 ** max(-300, floor(log10(rough)))
    step = next((power * scale for scale in (1, 2, 2.5, 5, 10) if power * scale >= rough), power * 10)
    return [index * step for index in range(ceil(low / step), floor(high / step) + 1)]


def _marker(index: int, x: float, y: float, size: float) -> str:
    common = f'fill="none" stroke="{SERIES_COLORS[index]}" stroke-width="1.8"'
    if index == 0:
        return f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{size:.2f}" {common}/>'
    if index == 1:
        return f'<rect x="{x-size:.2f}" y="{y-size:.2f}" width="{size*2:.2f}" height="{size*2:.2f}" {common}/>'
    if index in {2, 4}:
        direction = 1 if index == 2 else -1
        points = ((x, y-size*direction), (x-size, y+size*direction), (x+size, y+size*direction))
    elif index == 3:
        points = ((x, y-size), (x+size, y), (x, y+size), (x-size, y))
    else:
        return (f'<path d="M{x-size:.2f} {y-size:.2f}L{x+size:.2f} {y+size:.2f}'
                f'M{x+size:.2f} {y-size:.2f}L{x-size:.2f} {y+size:.2f}" {common}/>')
    polygon = " ".join(f"{px:.2f},{py:.2f}" for px, py in points)
    return f'<polygon points="{polygon}" {common}/>'


def _wrap_label(text: str, width: int) -> list[str]:
    lines, current = [], ""
    for char in text:
        if current and _columns(current + char) > width:
            lines.append(current)
            current = ""
        current += char
    if current:
        lines.append(current)
    return lines


def _sampled_time(chart: Chart) -> bool:
    return not chart.category_labels and "开战后时间" in chart.x_label


def _chart_svg(chart: Chart) -> tuple[str, str, int]:
    # Coordinate bounds are shared with the original point renderer.
    visible = _validate_chart(chart)
    (x0, x1), (y0, y1) = _axis_limits(chart, visible)
    if not all(isfinite(bound) and abs(bound) < 1e16 for bound in (x0, x1, y0, y1)) or not (x0 < x1 and y0 < y1):
        raise ReportHTMLError("报告图表坐标范围无效")

    def px(x: float) -> float:
        return _PLOT_LEFT + (x - x0) / (x1 - x0) * (_PLOT_RIGHT - _PLOT_LEFT)

    def py(y: float) -> float:
        return _PLOT_BOTTOM - (y - y0) / (y1 - y0) * (_PLOT_BOTTOM - _PLOT_TOP)

    marks = []
    yticks = _axis_ticks(y0, y1, 4)
    for value, text in zip(yticks, _tick_labels(yticks), strict=True):
        y = py(value)
        marks.append(f'<line x1="{_PLOT_LEFT}" y1="{y:.2f}" x2="{_PLOT_RIGHT}" y2="{y:.2f}" stroke="#dbe5ee"/>')
        fit = ' textLength="58" lengthAdjust="spacingAndGlyphs"' if len(text) > 7 else ""
        marks.append(f'<text x="{_PLOT_LEFT-8}" y="{y+5:.2f}" text-anchor="end"{fit}>{text}</text>')
    marks.append(f'<path d="M{_PLOT_LEFT} {_PLOT_TOP}V{_PLOT_BOTTOM}H{_PLOT_RIGHT}" fill="none" stroke="#8da6b9"/>')
    category_key = ""
    height = 232
    if chart.category_labels:
        categories = sorted(chart.category_labels)
        pitch = min((px(right) - px(left) for (left, _), (right, _) in zip(categories, categories[1:])), default=200)
        width = max(4, int((pitch - 7) / 7))
        labels = [_wrap_label(label, width) for _, label in categories]
        if max(map(len, labels)) > 3:
            labels = [[str(index)] for index in range(1, len(categories) + 1)]
            label_items = "".join(f'<li>{escape(label)}</li>' for _, label in categories)
            category_key = f'<ol class="category-key">{label_items}</ol>'
        height = 215 + 16 * max(map(len, labels))
        for (x, _), lines in zip(categories, labels, strict=True):
            for index, line in enumerate(lines):
                marks.append(f'<text class="category" x="{px(x):.2f}" y="{221+16*index}" text-anchor="middle">{escape(line)}</text>')
    else:
        xticks = _horizontal_ticks(chart, (x0, x1), _axis_ticks(x0, x1, 6))
        right = 0
        for value, text in zip(xticks, _tick_labels(xticks), strict=True):
            width = len(text) * 9
            x = min(px(value), _PLOT_WIDTH - width / 2)
            if x - width / 2 >= right:
                marks.append(f'<text x="{x:.2f}" y="225" text-anchor="middle">{text}</text>')
                right = x + width / 2 + 5
    for index, series in enumerate(chart.series):
        if _sampled_time(chart):
            path = "".join(f"M{px(x):.2f},{py(y):.2f}L{px(other_x):.2f},{py(other_y):.2f}"
                           for (x, y), (other_x, other_y) in zip(series.points, series.points[1:])
                           if y is not None and other_y is not None and x < other_x)
            if path:
                marks.append(f'<path d="{path}" fill="none" stroke="{SERIES_COLORS[index]}" '
                             'stroke-dasharray="3 3" stroke-opacity=".8" stroke-width="1.4"/>')
        marks.extend(_marker(index, px(x), py(y), 4.2) for x, y in series.points if y is not None)
    label = escape(f"{chart.title}。横轴 {chart.x_label}，纵轴 {chart.y_label}", quote=True)
    svg = (f'<svg class="plot" viewBox="0 0 {_PLOT_WIDTH} {height}" role="img" aria-label="{label}">'
           f'{"".join(marks)}</svg>')
    return svg, category_key, height + (20 * len(chart.category_labels) if category_key else 0)


def _chart(chart: Chart) -> _Block:
    title = _text(chart.title, 180)
    x_label, y_label = _text(chart.x_label, 100), _text(chart.y_label, 100)
    if chart.connect_points:
        png, width, height = render_chart_plot(chart)
        encoded = base64.b64encode(png).decode("ascii")
        label = escape(f"{title}。横轴 {x_label}，纵轴 {y_label}", quote=True)
        plot = f'<img class="plot" src="data:image/png;base64,{encoded}" alt="{label}">'
        category_key, plot_height = "", ceil(height * _PLOT_WIDTH / width)
    else:
        plot, category_key, plot_height = _chart_svg(chart)
    legend = []
    legend_width = sum(_columns(series.label) + 8 for series in chart.series)
    for index, series in enumerate(chart.series):
        symbol = f'<svg viewBox="0 0 16 16" aria-hidden="true">{_marker(index, 8, 8, 4.2)}</svg>'
        legend.append(f'<li>{symbol}{escape(_text(series.label, 150))}</li>')
    note = _text(chart.note, 600) if chart.note else ""
    if _sampled_time(chart):
        note = (note + " 虚线连接相邻实算点。").strip()
    caption = f'<p class="caption">{_inline(note)}</p>' if note else ""
    markup = (f'<figure class="chart"><figcaption>{escape(title)}</figcaption>'
              f'<ul class="legend">{"".join(legend)}</ul><p class="axis-label">{escape(y_label)}</p>'
              f'{plot}{category_key}<p class="axis-label axis-x">{escape(x_label)}</p>{caption}</figure>')
    height = 126 + plot_height + 26 * ceil(legend_width / 63) + (21 * _lines(note, 75) if note else 0)
    return _Block(markup, height)


def _derivation(section, title):
    blocks = []
    lines = []
    height = 0

    def emit():
        blocks.append(_Block("".join(lines), height, panel="derivation", title=title,
                             continuation=bool(blocks)))

    for i, (label, expr, highlight) in enumerate(_items(section["steps"], 40), 1):
        label, expr = _text(label, 256), _text(expr, 512)
        size = 21 + 26 * _lines(label, 60) + 33 * _lines(expr, 47)
        if lines and height + size > 445:
            emit()
            lines = []
            height = 0
        cls = "step key-step" if highlight else "step"
        lines.append(f'<div class="{cls}"><span class="ordinal">{i:02d}</span>'
                     f'<div><p>{escape(label)}</p><div class="equation">{escape(expr)}</div></div></div>')
        height += size
    if lines:
        emit()
    return blocks


def _decision_blocks(section, title):
    blocks, nodes, height = [], [], 0

    def emit():
        body = "".join(nodes)
        blocks.append(_Block(f'<section class="decision-map">{_title(title)}{body}</section>', height + 61))

    for i, node in enumerate(_items(section["nodes"], 6), 1):
        question = _text(node["when"], 80)
        after = _text(node.get("after", ""), 90)
        choices = _items(node["choices"], 2)
        if len(choices) != 2:
            raise ReportHTMLError("决策节点需要两个分支")
        arms, sizes = [], []
        for label, action in choices:
            label, action = _text(label, 28), _text(action, 80)
            arms.append(f'<div class="decision-arm"><strong>{escape(label)}</strong><p>{escape(action)}</p></div>')
            sizes.append(30 * _lines(label, 27) + 27 * _lines(action, 25))
        size = 73 + 31 * _lines(question, 45) + max(sizes) + (26 * _lines(after, 57) if after else 0)
        if nodes and height + size > 845:
            emit()
            nodes, height = [], 0
        nodes.append(f'<div class="decision-node"><div class="decision-test"><b>{i:02d}</b>{escape(question)}</div>'
                     f'<div class="decision-fork"><i></i>{"".join(arms)}<i></i></div>'
                     f'<p class="decision-join">{escape(after)}</p></div>')
        height += size
    if nodes:
        emit()
    return blocks


def _blocks(sections: Sequence[dict]) -> list[_Block]:
    blocks = []
    for section in _items(sections, _MAX_SECTIONS):
        if not isinstance(section, dict):
            raise ReportHTMLError("报告组件格式无效")
        kind = section.get("kind") or section.get("type")
        title = _text(section.get("title") or "", 180)
        if kind in ("heading", "paragraph"):
            text = _text(section.get("text") or title, 30_000)
            if text:
                if kind == "heading":
                    blocks.append(_Block(f'<h2 class="heading">{_inline(text)}</h2>', 31 * _lines(text, 49), lead=True))
                else:
                    for part in _text_segments(text):
                        blocks.append(_Block(f'<p class="body">{_inline(part)}</p>', 29 * _lines(part)))
        elif kind == "decision_tree":
            blocks.extend(_decision_blocks(section, title))
        elif kind == "derivation":
            blocks.extend(_derivation(section, title))
        elif kind == "metrics":
            blocks.append(_metrics(_items(section.get("items"), 12), title))
        elif kind == "lane_map":
            blocks.append(_lane_map(section, title))
        elif kind == "table":
            blocks.extend(_table_blocks(section, title))
        elif kind == "chart" and isinstance(section.get("chart"), Chart):
            blocks.append(_chart(section["chart"]))
        elif kind in ("conditions", "assumptions", "formula", "notice", "sources", "references"):
            kind = {"assumptions": "conditions", "references": "sources"}.get(kind, kind)
            content = section.get("items") if kind == "sources" else section.get("lines", section.get("items"))
            if content is None and "text" in section:
                content = [_text(section["text"])]
            items = _items(content, 128)
            if kind != "sources":
                items = [part for item in items for part in _text_segments(_text(item, 30_000))]
            chunk = []
            for item in items:
                if chunk and _list_block(kind, title, [*chunk, item]).height > 850:
                    blocks.append(_list_block(kind, title, chunk))
                    chunk = []
                chunk.append(item)
            if chunk:
                blocks.append(_list_block(kind, title, chunk))
        else:
            raise ReportHTMLError("报告组件类型无效")
    return [block for block in blocks if block.markup]


def _header_markup(title: str, metadata: str = "", *, avatar: bytes = b"") -> str:
    note = f'<p class="metadata">{_inline(metadata)}</p>' if metadata else ""
    portrait = ""
    if avatar:
        encoded = base64.b64encode(avatar).decode("ascii")
        portrait = f'<img class="closure-avatar" src="data:image/png;base64,{encoded}" alt="">'
    return (
        '<header><div class="window-bar"><div class="window-brand">'
        '<p class="report-brand-name">卫戍协议数值计算</p></div>'
        '<div class="window-identity"><p class="report-brand-credit">made by 光绫</p>'
        '<span class="window-pixels" aria-hidden="true"></span></div></div>'
        f'<div class="window-deck"><div class="window-title"><h1>{_inline(title)}</h1>{note}</div>{portrait}</div></header>'
    )


def _report_blocks(conclusion: str, sections: Sequence[dict]) -> list[_Block]:
    conditions, analysis, appendix, spotlight = [], [], [], []
    for section in _items(sections, _MAX_SECTIONS):
        if not isinstance(section, dict):
            raise ReportHTMLError("报告组件格式无效")
        kind = section.get("kind") or section.get("type")
        if kind in ("conditions", "assumptions"):
            if section.get("title") in ("模拟条件", "仿真条件"):
                section = {**section, "title": ""}
            conditions.append(section)
        elif section.get("appendix") or kind in ("sources", "references"):
            appendix.append(section)
        elif section.get("spotlight") and kind in ("metrics", "chart", "table", "decision_tree"):
            spotlight.append(section)
        else:
            analysis.append(section)

    ordered = []
    for index, part in enumerate(_text_segments(conclusion)):
        ordered.append(_Block(f'<p class="body">{_inline(part)}</p>', 35 * _lines(part, 52),
                              panel="conclusion", title="结论", continuation=index > 0))
    spotlight.sort(key=lambda s: s["kind"] == "chart")
    ordered.extend(_blocks(spotlight))
    for label, items in (("模拟条件", conditions), ("完整分析", analysis), ("附录", appendix)):
        if items:
            ordered.extend(_blocks([{"kind": "heading", "text": label}]) + _blocks(items))
    return ordered


def _page_markup(blocks: Sequence[_Block]) -> str:
    """One panel per logical component per page, regardless of split points."""
    markup = []
    start = 0
    while start < len(blocks):
        block = blocks[start]
        end = start + 1
        while end < len(blocks) and blocks[end].continuation:
            end += 1
        body = "".join(item.markup for item in blocks[start:end])
        if block.panel == "derivation":
            body = f'<section class="derivation">{_title(block.page_title())}{body}</section>'
        elif block.panel == "conclusion":
            body = f'<div class="conclusion"><h2 class="conclusion-label">{block.page_title()}</h2>{body}</div>'
        markup.append(body)
        start = end
    return "".join(markup)


def _document(
    title: str, blocks: Sequence[_Block], footer: str, *,
    continued: bool, metadata: str,
) -> str:
    footer_lines = "".join(f'<p>{_inline(line)}</p>' for line in footer.splitlines() if line)
    footer_note = f'<footer>{footer_lines}</footer>' if footer_lines else ""
    role = ' class="numeric-report continued"' if continued else ' class="numeric-report"'
    content = _page_markup(blocks)
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            'style-src \'unsafe-inline\'; img-src data:\">'
            f'<title>{escape(title)}</title><style>{_STYLE}{TERMINAL_STYLE}</style></head><body><main{role}>'
            f'{_header_markup(title, metadata, avatar=b"" if continued else choose_closure_avatar())}'
            f'<div class="content">{content}</div>'
            f'{footer_note}</main></body></html>')


def build_report_html(title: str, conclusion: str, sections: Sequence[dict], footer: str, *, metadata: str = "") -> str:
    """Build one offline HTML document from strictly typed, escaped components."""
    return _document(_text(title, 180), _report_blocks(_text(conclusion, 30_000), sections), _text(footer, 1000),
                     continued=False, metadata=_text(metadata, 180))


def report_html_pages(title: str, conclusion: str, sections: Sequence[dict], footer: str, *,
                      metadata: str = "", compact: bool = False) -> list[str]:
    """Keep section headings with their first block and put usage on the final page."""
    title, conclusion, footer = _text(title, 180), _text(conclusion, 30_000), _text(footer, 1000)
    metadata = _text(metadata, 180)
    page_height_limit = _COMPACT_PAGE_HEIGHT if compact else _PAGE_HEIGHT
    groups, leading = [], []
    for block in _report_blocks(conclusion, sections):
        if block.lead:
            leading.append(block)
        else:
            groups.append([*leading, block])
            leading.clear()
    if leading:
        groups.append(leading)

    pages: list[list[_Block]] = [[]]
    page_label = "第 1 / 1 页"
    header_metadata = f"{metadata} · {page_label}" if metadata else page_label
    overhead = 166 + _lines(title, 34) * 43 + 10 + 16 * _lines(header_metadata, 73)
    continued_overhead = 183 + _lines(title, 50) * 30
    footer_height = 45 + _lines(footer, 70) * 21 if footer else 0
    height = overhead
    for group in groups:
        group_height = sum(block.height_on_page(first=not pages[-1]) for block in group)
        if height + group_height + footer_height > page_height_limit:
            if not pages[-1]:
                raise ReportHTMLError("报告首个区块与标题无法放在同一页")
            # The new page needs its own header, including the continuation label.
            group_height = sum(block.height_on_page(first=True) for block in group)
            if continued_overhead + group_height + footer_height > page_height_limit:
                raise ReportHTMLError("单个报告区块超出图片高度")
            pages.append([])
            height = continued_overhead
        pages[-1].extend(group)
        height += group_height

    if height + footer_height > page_height_limit:
        raise ReportHTMLError("报告开头或页脚超出图片高度")
    documents = []
    for index, page in enumerate(pages):
        label = f"第 {index + 1} / {len(pages)} 页"
        subtitle = f"{metadata} · {label}" if index == 0 and metadata else label
        documents.append(_document(title, page, footer if index == len(pages) - 1 else "",
                                   continued=index > 0, metadata=subtitle if len(pages) > 1 else metadata))
    return documents
