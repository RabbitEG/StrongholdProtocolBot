"""Build offline HTML pages from the bot's typed numeric reply components."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from math import ceil, floor, isfinite, log10
import re
from unicodedata import east_asian_width

from .report_image import Chart, _axis_limits, _validate_chart
from .source_display import source_link


PAGE_WIDTH = 650
_PAGE_HEIGHT = 1650
_MAX_PAGES = 5
_MAX_SECTIONS = 64
_MAX_TEXT = 2800
_PLOT_WIDTH = 540
_PLOT_LEFT = 68
_PLOT_RIGHT = 520
_PLOT_TOP = 16
_PLOT_BOTTOM = 204
_SERIES_COLORS = ("#1462a2", "#aa4f04", "#007c66", "#7543a3", "#a64168", "#446335")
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
html, body { margin: 0; background: #eef2f6; }
body { color: #152333; font-family: 'Noto Sans CJK SC', 'Source Han Sans SC', sans-serif;
  font-size: 17px; line-height: 1.64; overflow-wrap: anywhere; }
main { width: min(650px, 100%); padding: 29px 30px 26px; background: #fff; margin: 0 auto; }
header { padding: 14px 0 0; border-top: 5px solid #174d79; margin: 0 0 21px; }
h1, h2, h3, p, dl, ul, figure { margin: 0; }
.report-brand { margin: 0 0 18px; color: #173c60; }
.report-brand-name { font-size: 19px; font-weight: 760; line-height: 1.35; }
.report-brand-credit { color: #47617a; font-size: 12px; line-height: 1.5; margin-top: 3px; }
h1 { font-size: 32px; font-weight: 760; line-height: 1.3; letter-spacing: -.025em; }
.metadata { margin-top: 6px; color: #435b70; font-size: 13px; line-height: 1.45; }
.continued h1 { font-size: 21px; letter-spacing: 0; }
.continued header { padding-top: 10px; margin-bottom: 17px; border-top-width: 3px; }
.continued .report-brand { margin-bottom: 12px; }
.conclusion { border-left: 4px solid #27669c; background: #edf5fc; color: #183650;
  padding: 13px 16px; margin: 0 0 19px; font-weight: 570; border-radius: 0 8px 8px 0; }
.content { display: grid; gap: 15px; }
.component-title { color: #163453; font-size: 19px; line-height: 1.45; font-weight: 710;
  margin: 0 0 9px; }
.heading { font-size: 23px; font-weight: 735; line-height: 1.38; color: #153452; }
.heading + * { margin-top: -8px; }
.body { white-space: pre-wrap; }
.body strong, .conclusion strong { font-weight: 750; color: #142f4a; }
a { color: #245c8e; }
code { font-family: inherit; font-variant-numeric: tabular-nums;
  background: #edf2f7; padding: 1px 4px; border-radius: 3px; }
.metrics { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(213px,100%),1fr)); gap: 10px; }
.metrics.three { grid-template-columns: repeat(3,minmax(0,1fr)); }
.metric { margin: 0; padding: 11px 13px 12px; border: 1px solid #cddde9;
  border-radius: 9px; background: #f5f9fd; }
.metric dt { color: #405970; font-size: 14px; font-weight: 620; line-height: 1.45; }
.metric dd { margin: 3px 0 0; color: #164d7c; font-weight: 740; font-size: 25px;
  line-height: 1.22; font-variant-numeric: tabular-nums; }
.metric .detail { margin-top: 4px; color: #42596e; font-size: 13px; font-weight: 430; line-height: 1.48; }
.table-shell { border: 1px solid #cfdae5; border-radius: 8px; overflow: hidden; }
table { border-collapse: collapse; width: 100%; table-layout: auto; font-size: 14px;
  line-height: 1.5; font-variant-numeric: tabular-nums; }
thead { color: #173c60; background: #e9f1f9; }
th, td { text-align: left; vertical-align: top; padding: 8px 8px; border-bottom: 1px solid #e0e8f0; }
thead th { font-weight: 700; }
tbody th { color: #16344e; font-weight: 625; }
tbody tr:nth-child(even) { background: #f6f8fb; }
tbody tr:last-child > * { border-bottom: 0; }
th.number, td.number { text-align: right; }
.chart { border: 1px solid #cfdae5; border-radius: 10px; background: #f9fbfd; padding: 13px 14px 12px; }
.chart figcaption { font-weight: 720; font-size: 19px; color: #183b5c; line-height: 1.4; }
.legend { list-style: none; display: flex; flex-wrap: wrap; gap: 4px 17px; padding: 0;
  margin: 7px 0 8px; color: #344e65; line-height: 1.4; font-size: 14px; }
.legend li { display: inline-flex; align-items: baseline; gap: 5px; }
.legend svg { width: 16px; height: 16px; flex: 0 0 16px; align-self: center; }
.axis-label { color: #2e4b64; font-size: 14px; font-weight: 650; line-height: 1.4; }
.axis-x { text-align: center; }
.plot { display: block; width: 100%; height: auto; font-variant-numeric: tabular-nums; }
.plot text { fill: #34536c; font-size: 14px; }
.plot .category { font-size: 13px; }
.category-key { margin: 4px 0; padding-left: 20px; font-size: 13px; }
.caption { font-size: 13px; color: #435b70; margin-top: 7px; line-height: 1.48; }
.conditions, .formula, .notice { border: 1px solid #d6e1ea; border-radius: 8px;
  padding: 11px 14px; background: #f7f9fc; }
.notice { background: #fdf7ea; border-color: #e9d9af; color: #4d360d; }
.notice .component-title { color: #785009; }
.formula { border-left: 4px solid #3b709c; }
.formula p { font-variant-numeric: tabular-nums; white-space: pre-wrap; line-height: 1.52; }
.conditions li + li, .formula p + p, .notice p + p { margin-top: 4px; }
.conditions ul { padding-left: 22px; }
.sources { padding-top: 9px; border-top: 1px solid #e1e9f0; }
.sources ul { list-style: none; padding: 0; font-size: 14px; line-height: 1.48; }
.sources li + li { margin-top: 6px; }
.source-label { color: #1c4161; font-weight: 630; }
.source-url { display: block; font-size: 12px; color: #476683; }
footer { margin-top: 21px; padding-top: 10px; border-top: 1px solid #d5e0e9;
  font-size: 13px; color: #465c70; line-height: 1.5; white-space: pre-wrap; }
@media (max-width: 520px) {
  main { padding-inline: 17px; }
  h1 { font-size: 26px; }
  .metrics.three { grid-template-columns: repeat(2,minmax(0,1fr)); }
  td, th { padding-inline: 5px; }
}
"""


class ReportHTMLError(ValueError):
    """A component is invalid or exceeds the bounds of a readable report."""


@dataclass(frozen=True)
class _Block:
    markup: str
    height: int
    lead: bool = False


def _text(value: object, limit: int = _MAX_TEXT) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ReportHTMLError("报告文字超出组件限制或格式无效")
    return value.strip()


def _items(value: object, limit: int) -> Sequence:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) > limit:
        raise ReportHTMLError("报告列表超出组件限制或格式无效")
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


def _title(title: str) -> str:
    return f'<h2 class="component-title">{_inline(title)}</h2>' if title else ""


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
    return _Block(f'<section>{_title(title)}<div class="{grid_class}">{"".join(cards)}</div></section>', height)


def _table(title: str, headers: Sequence[str], rows: Sequence[Sequence[str]], heights: Sequence[int], note: str = "") -> _Block:
    numeric = [False] + [
        all(not row[index] or _NUMBER.fullmatch(row[index]) for row in rows)
        for index in range(1, len(headers))
    ]
    cells = []
    for header, is_numeric in zip(headers, numeric, strict=True):
        number_class = ' class="number"' if is_numeric else ""
        cells.append(f'<th scope="col"{number_class}>{_inline(header)}</th>')
    body = []
    for row in rows:
        first = f'<th scope="row">{_inline(row[0])}</th>'
        values = []
        for value, is_numeric in zip(row[1:], numeric[1:], strict=True):
            number_class = ' class="number"' if is_numeric else ""
            values.append(f'<td{number_class}>{_inline(value)}</td>')
        body.append(f'<tr>{first}{"".join(values)}</tr>')
    caption = f'<p class="caption">{_inline(note)}</p>' if note else ""
    markup = (f'<section>{_title(title)}<div class="table-shell"><table><thead><tr>{"".join(cells)}</tr></thead>'
              f'<tbody>{"".join(body)}</tbody></table></div>{caption}</section>')
    return _Block(markup, 66 + (30 if title else 0) + sum(heights) + (9 + 21 * _lines(note, 75) if note else 0))


def _table_blocks(section: dict, title: str) -> list[_Block]:
    headers = [_text(value, 100) for value in _items(section.get("headers"), 9)]
    note = _text(section.get("note") or "", 800)
    if not headers:
        return []
    width = max(9, 70 // len(headers))
    blocks, rows, heights = [], [], []
    for item in _items(section.get("rows"), 100):
        row = [_text(value, 240) for value in _items(item, 9)]
        if len(headers) != len(row):
            raise ReportHTMLError("报告表格的列数不一致")
        height = 19 + 22 * max(_lines(value, width) for value in row)
        if rows and (len(rows) >= 12 or sum(heights) + height > 750):
            blocks.append(_table(title, headers, rows, heights))
            rows, heights = [], []
        rows.append(row)
        heights.append(height)
    if rows:
        blocks.append(_table(title, headers, rows, heights, note))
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
    common = f'fill="none" stroke="{_SERIES_COLORS[index]}" stroke-width="1.8"'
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
    for value in _axis_ticks(y0, y1, 4):
        y = py(value)
        marks.append(f'<line x1="{_PLOT_LEFT}" y1="{y:.2f}" x2="{_PLOT_RIGHT}" y2="{y:.2f}" stroke="#dbe5ee"/>')
        marks.append(f'<text x="{_PLOT_LEFT-8}" y="{y+5:.2f}" text-anchor="end">{value:.4g}</text>')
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
        for value in _axis_ticks(x0, x1, 6):
            marks.append(f'<text x="{px(value):.2f}" y="225" text-anchor="middle">{value:.4g}</text>')
    for index, series in enumerate(chart.series):
        if _sampled_time(chart):
            path = "".join(f"M{px(x):.2f},{py(y):.2f}L{px(other_x):.2f},{py(other_y):.2f}"
                           for (x, y), (other_x, other_y) in zip(series.points, series.points[1:])
                           if y is not None and other_y is not None and x < other_x)
            if path:
                marks.append(f'<path d="{path}" fill="none" stroke="{_SERIES_COLORS[index]}" '
                             'stroke-dasharray="3 3" stroke-opacity=".8" stroke-width="1.4"/>')
        marks.extend(_marker(index, px(x), py(y), 4.2) for x, y in series.points if y is not None)
    label = escape(f"{chart.title}。横轴 {chart.x_label}，纵轴 {chart.y_label}", quote=True)
    svg = (f'<svg class="plot" viewBox="0 0 {_PLOT_WIDTH} {height}" role="img" aria-label="{label}">'
           f'{"".join(marks)}</svg>')
    return svg, category_key, height + (20 * len(chart.category_labels) if category_key else 0)


def _chart(chart: Chart) -> _Block:
    title = _text(chart.title, 180)
    x_label, y_label = _text(chart.x_label, 100), _text(chart.y_label, 100)
    svg, category_key, plot_height = _chart_svg(chart)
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
              f'{svg}{category_key}<p class="axis-label axis-x">{escape(x_label)}</p>{caption}</figure>')
    height = 126 + plot_height + 26 * ceil(legend_width / 63) + (21 * _lines(note, 75) if note else 0)
    return _Block(markup, height)


def _blocks(sections: Sequence[dict]) -> list[_Block]:
    blocks = []
    for section in _items(sections, _MAX_SECTIONS):
        if not isinstance(section, dict):
            raise ReportHTMLError("报告组件格式无效")
        kind = section.get("kind") or section.get("type")
        title = _text(section.get("title") or "", 180)
        if kind in ("heading", "paragraph"):
            text = _text(section.get("text") or title)
            if text:
                if kind == "heading":
                    blocks.append(_Block(f'<h2 class="heading">{_inline(text)}</h2>', 31 * _lines(text, 49), lead=True))
                else:
                    blocks.append(_Block(f'<p class="body">{_inline(text)}</p>', 29 * _lines(text)))
        elif kind == "metrics":
            blocks.append(_metrics(_items(section.get("items"), 12), title))
        elif kind == "table":
            blocks.extend(_table_blocks(section, title))
        elif kind == "chart" and isinstance(section.get("chart"), Chart):
            blocks.append(_chart(section["chart"]))
        elif kind in ("conditions", "assumptions", "formula", "notice", "sources", "references"):
            kind = {"assumptions": "conditions", "references": "sources"}.get(kind, kind)
            content = section.get("items") if kind == "sources" else section.get("lines", section.get("items"))
            if content is None and "text" in section:
                content = [_text(section["text"])]
            blocks.append(_list_block(kind, title, _items(content, 32)))
        else:
            raise ReportHTMLError("报告组件类型无效")
    return [block for block in blocks if block.markup]


def _document(title: str, conclusion: str, blocks: Sequence[_Block], footer: str, *, continued: bool, metadata: str) -> str:
    intro = f'<div class="conclusion body">{_inline(conclusion)}</div>' if conclusion else ""
    header_note = f'<p class="metadata">{_inline(metadata)}</p>' if metadata else ""
    footer_note = f'<footer>{_inline(footer)}</footer>' if footer else ""
    role = ' class="continued"' if continued else ""
    content = "".join(block.markup for block in blocks)
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            f'<title>{escape(title)}</title><style>{_STYLE}</style></head><body><main{role}>'
            '<header><div class="report-brand"><p class="report-brand-name">卫戍协议数值计算bot</p>'
            '<p class="report-brand-credit">made by 光绫</p></div>'
            f'<h1>{_inline(title)}</h1>{header_note}</header>{intro}<div class="content">{content}</div>'
            f'{footer_note}</main></body></html>')


def build_report_html(title: str, conclusion: str, sections: Sequence[dict], footer: str, *, metadata: str = "") -> str:
    """Build one offline HTML document from strictly typed, escaped components."""
    return _document(_text(title, 180), _text(conclusion), _blocks(sections), _text(footer, 1000),
                     continued=False, metadata=_text(metadata, 180))


def report_html_pages(title: str, conclusion: str, sections: Sequence[dict], footer: str, *, metadata: str = "") -> list[str]:
    """Paginate complete elements. The conclusion opens the report and the usage closes it."""
    title, conclusion, footer = _text(title, 180), _text(conclusion), _text(footer, 1000)
    metadata = _text(metadata, 180)
    groups, leading = [], []
    for block in _blocks(sections):
        if block.lead:
            leading.append(block)
        else:
            groups.append([*leading, block])
            leading.clear()
    if leading:
        groups.append(leading)

    pages: list[list[_Block]] = [[]]
    overhead = (166 + _lines(title, 34) * 43 + (48 + _lines(conclusion, 60) * 28 if conclusion else 0)
                + (10 + 16 * _lines(metadata, 73) if metadata else 0))
    continued_overhead = 157 + _lines(title, 50) * 30
    footer_height = 35 + _lines(footer, 78) * 21 if footer else 0
    height = overhead
    for group in groups:
        group_height = sum(block.height + 15 for block in group)
        if continued_overhead + group_height + footer_height > _PAGE_HEIGHT:
            raise ReportHTMLError("单个报告区块超出图片高度")
        if height + group_height + footer_height > _PAGE_HEIGHT:
            pages.append([])
            height = continued_overhead
        if len(pages) > _MAX_PAGES:
            raise ReportHTMLError("报告页数超出图片上限")
        pages[-1].extend(group)
        height += group_height

    if height + footer_height > _PAGE_HEIGHT:
        raise ReportHTMLError("报告开头或页脚超出图片高度")
    return [
        _document(title, conclusion if index == 0 else "", page, footer if index == len(pages) - 1 else "",
                  continued=index > 0, metadata=metadata if index == 0 else "")
        for index, page in enumerate(pages)
    ]
