"""Render a QQ answer and its measured data as one offline PNG."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from math import isfinite
from pathlib import Path
from threading import Lock

from .report_theme import CHASSIS, COBALT, CYAN, INK, MUTED, PAPER, RULE, SERIES_COLORS, YELLOW, choose_closure_avatar

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = ImageDraw = ImageFont = None


_WIDTH = 960
_MAX_HEIGHT = 7200
_MAX_PNG_BYTES = 3 * 1024 * 1024
_MARGIN = 56
_GAP = 24
_PANEL_PAD = 24
_TEXT_PAD = 24
_CONTENT = _WIDTH - 2 * _MARGIN
_PLOT_WIDTH = _CONTENT - 2 * _PANEL_PAD
_PLOT_HEIGHT = 272
_PLOT_LEFT = .115
_PLOT_RIGHT = .975
_PANEL = "#fcfcfe"
_SHELL = "#211853"
_INSTRUMENT = "#181233"
_EDGE = "#6b53ca"
_LAVENDER = "#ded8f6"
_ON_DARK = "#f5f2ff"
_PINK = "#f47ac3"
_MARKERS = ("o", "s", "^", "D", "v", "X")
_TOKEN = re.compile(
    r"[+-]?\d[\d,]*(?:\.\d+)?[ \t]*(?:个百分点|万|亿|秒|层|次|阿|灵|%)"
    r"|[A-Za-z0-9@%_./:+~#=,\-]+|[ \t]+|."
)
_LINE_END_PUNCTUATION = frozenset("，。！？：；、）》」】）％")
_RENDER_LOCK = Lock()


@dataclass(frozen=True)
class Series:
    label: str
    points: tuple[tuple[float, float | None], ...]


@dataclass(frozen=True)
class Chart:
    title: str
    x_label: str
    y_label: str
    series: tuple[Series, ...]
    after_paragraph: int = 1
    note: str = ""
    category_labels: tuple[tuple[float, str], ...] = ()
    y_limits: tuple[float, float] | None = None
    anchor: tuple[str, ...] = ()
    connect_points: bool = False
    fixed_timeline: bool = False


class ReportImageError(ValueError):
    """The reply could not fit a readable, bounded PNG."""


@lru_cache(maxsize=4)
def _font_path(bold: bool, monospace: bool = False) -> tuple[str, int]:
    style = "Bold" if bold else "Regular"
    for folder in ("/usr/share/fonts/google-noto-cjk", "/usr/share/fonts/opentype/noto"):
        path = Path(folder) / f"NotoSansCJK-{style}.ttc"
        if not monospace and path.is_file():
            return str(path), 2

    try:
        family = "Noto Sans Mono CJK SC" if monospace else "sans-serif"
        output = subprocess.check_output(
            ["fc-match", "-f", "%{file}\t%{index}\t%{lang}", f"{family}:lang=zh-cn:style={style}"],
            text=True, timeout=2,
        )
        path, index, languages = output.split("\t")
        if "zh-cn" in languages.split("|") and Path(path).is_file():
            return path, int(index)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if monospace:
        return _font_path(bold)
    raise ReportImageError("找不到支持简体中文的字体")


@lru_cache(maxsize=10)
def _font(size: int, bold: bool = False, *, monospace: bool = False) -> ImageFont.FreeTypeFont:
    path, index = _font_path(bold, monospace)
    return ImageFont.truetype(path, size, index=index)


def _wrap(line: str, font: ImageFont.FreeTypeFont, width: float) -> list[str]:
    output = []
    current = ""
    for token in _TOKEN.findall(line):
        if font.getlength(current + token) <= width:
            current += token.lstrip() if not current else token
            continue
        if current and token in _LINE_END_PUNCTUATION and len(current) > 1:
            # A closing mark starts the new line together with the preceding glyph.
            end = _TOKEN.findall(current.rstrip())[-1:]
            if end and len(end[0]) < len(current.rstrip()) and font.getlength(end[0] + token) <= width:
                output.append(current.rstrip()[:-len(end[0])].rstrip())
                current = end[0] + token
                continue
        if current:
            output.append(current.rstrip())
        current = token.lstrip()
        if font.getlength(current) > width:
            fragment = ""
            for glyph in current:
                if fragment and font.getlength(fragment + glyph) > width:
                    output.append(fragment)
                    fragment = ""
                fragment += glyph
            current = fragment
    if current:
        output.append(current.rstrip())
    return output


def _plain(text: str) -> str:
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r"\1 （\2）", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*|`([^`\n]+)`", lambda match: match[1] or match[2], text)
    text = re.sub(r"\\(?:mathbf|text)\{([^{}]*)\}", r"\1", text)
    return re.sub(r"\\[()\[\]]", "", text)


def _paragraphs(text: str) -> list[str]:
    text = re.sub(r"(?m)^```[^\n]*\n?", "", text.replace("\r\n", "\n"))
    text = re.sub(r"(?m)^[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*$", "", text)
    return [block.strip() for block in re.split(r"\n[ \t]*\n+|\n(?=#{1,6}\s)", text.strip()) if block.strip()]


def _window_bar() -> Image.Image:
    height = 72
    end = _CONTENT - 1
    bar_end = end - 113
    image = Image.new("RGB", (_CONTENT, height), _SHELL)
    draw = ImageDraw.Draw(image)
    shoulder = round(_CONTENT * .63)
    draw.polygon(((0, 0), (shoulder, 0), (shoulder, 7), (end, 7), (end, 68), (end - 18, 68),
                  (end - 18, height - 1), (0, height - 1)), fill=_INSTRUMENT, outline=_EDGE, width=2)
    draw.rectangle((8, 11, bar_end, 42), fill=COBALT)
    draw.line((8, 43, bar_end, 43), fill=_LAVENDER, width=2)
    draw.text((20, 15), "卫戍协议数值计算", font=_font(27, True), fill=_ON_DARK, anchor="lt")
    draw.text((bar_end, 48), "made by 光绫", font=_font(18), fill=_LAVENDER, anchor="rt")
    draw.rectangle((end - 17, 19, end - 12, 23), fill=_PINK)
    draw.rectangle((end - 17, 26, end - 12, 30), fill=CYAN)
    avatar = choose_closure_avatar()
    if avatar:
        with Image.open(BytesIO(avatar)) as source:
            portrait = source.convert("RGBA")
        portrait.thumbnail((80, 62), Image.Resampling.LANCZOS)
        image.paste(portrait, (end - 65 - portrait.width // 2, (height - portrait.height) // 2), portrait)
    return image


def _text_block(block: str, *, lead: bool = False) -> Image.Image:
    rows = []
    width = _CONTENT - 2 * _TEXT_PAD
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped or re.fullmatch(r"[| :\-]+", stripped):
            continue
        title = re.match(r"^#{1,6}\s+", stripped)
        full_bold = re.fullmatch(r"\*\*([^*]+)\*\*", stripped)
        is_title = bool(title or full_bold)
        text = _plain(stripped[title.end():] if title else stripped)
        if text.startswith("|") and text.endswith("|"):
            text = "  ·  ".join(part.strip() for part in text[1:-1].split("|"))
        text = re.sub(r"^[-*]\s+", "• ", text)
        font = _font(34, bold=True) if is_title else _font(30)
        advance = 48 if is_title else 44
        rows.extend((row, font, advance, is_title) for row in _wrap(text, font, width))
    height = 2 * _TEXT_PAD + sum(row[2] for row in rows)
    if not rows or height > _MAX_HEIGHT:
        raise ReportImageError("答复正文超出图片版面或为空")
    image = Image.new("RGB", (_CONTENT, height), _SHELL)
    draw = ImageDraw.Draw(image)
    draw.polygon(((0, 0), (_CONTENT - 12, 0), (_CONTENT - 1, 11),
                  (_CONTENT - 1, height - 1), (0, height - 1)),
                 fill=_PANEL if lead else PAPER, outline=_EDGE, width=2)
    draw.rectangle((2, 2, 7, height - 3), fill=COBALT)
    if lead:
        draw.polygon(((8, 2), (162, 2), (153, 11), (8, 11)), fill=YELLOW)
    y = _TEXT_PAD
    for line, font, advance, is_title in rows:
        if is_title:
            end = max(180, round(font.getlength(line)) + _TEXT_PAD + 16)
            draw.polygon(((8, y - 4), (end, y - 4), (end, y + advance - 13),
                          (end - 11, y + advance - 3), (8, y + advance - 3)), fill=COBALT)
        draw.text((_TEXT_PAD, y), line, font=font, fill=_ON_DARK if is_title else INK, anchor="lt")
        y += advance
    return image


def _validate_chart(chart: Chart) -> list[tuple[float, float]]:
    if not chart.title.strip() or not chart.x_label.strip() or not chart.y_label.strip():
        raise ReportImageError("图表需要标题和坐标轴单位")
    if not 1 <= len(chart.series) <= len(SERIES_COLORS) or len(chart.category_labels) > 12:
        raise ReportImageError("图表序列或类目数量超出图片版面")
    visible = []
    for series in chart.series:
        if not series.label.strip() or not 1 <= len(series.points) <= 2000:
            raise ReportImageError("数据序列缺少标签或采样点数超出上限")
        for x, y in series.points:
            if not isfinite(x) or abs(x) > 1e15 or (y is not None and (not isfinite(y) or abs(y) > 1e15)):
                raise ReportImageError("图表坐标超出可用范围")
            if y is not None:
                visible.append((x, y))
    if not visible:
        raise ReportImageError("图表没有可绘制的数值")
    if chart.category_labels:
        labels = dict(chart.category_labels)
        if (len(labels) != len(chart.category_labels) or any(x not in labels for x, _ in visible)
                or any(not isfinite(x) or abs(x) > 1e15 or not label.strip() for x, label in labels.items())):
            raise ReportImageError("图表类目与采样坐标不匹配")
    return visible


def _axis_limits(chart: Chart, visible: list[tuple[float, float]]) -> tuple[tuple[float, float], tuple[float, float]]:
    x_values = [x for series in chart.series for x, _ in series.points]
    y_values = [y for _, y in visible]
    x_left, x_right = min(x_values), max(x_values)
    if chart.category_labels:
        category_x = sorted(x for x, _ in chart.category_labels)
        x_left, x_right = category_x[0], category_x[-1]
        x_low_margin = (category_x[1] - x_left) / 2 if len(category_x) > 1 else 1
        x_high_margin = (x_right - category_x[-2]) / 2 if len(category_x) > 1 else 1
    else:
        x_low_margin = x_high_margin = (x_right - x_left) * .04 or 1
    x_limits = x_left - x_low_margin, x_right + x_high_margin
    y_bottom, y_top = min(0, min(y_values)), max(0, max(y_values))
    y_margin = (y_top - y_bottom) * .10 or 1
    if chart.y_limits is None:
        # The zero baseline remains a plotted tick, slightly above the frame edge.
        return x_limits, (y_bottom - .25 * y_margin, y_top + y_margin)
    low, high = chart.y_limits
    if not isfinite(low) or not isfinite(high) or low >= high or low > min(y_values) or high < max(y_values):
        raise ReportImageError("图表纵轴范围会裁掉采样点")
    spacing = (high - low) * .04
    return x_limits, (low - spacing, high + spacing)


def _tick_labels(ticks):
    """Keep adjacent ticks distinct, including small non-zero probabilities."""
    spacing = min((b - a for a, b in zip(ticks, ticks[1:])), default=float("inf"))
    for precision in range(4, 18):
        labels = []
        for value in ticks:
            if abs(value) < 1e7 and value == int(value):
                labels.append(str(int(value)))
                continue
            text = format(value, f".{precision}g")
            if len(text) > 7 and "e" not in text and abs(value) < .001:
                text = format(value, f".{precision - 1}e")
                base, exponent = text.split("e")
                text = base.rstrip("0").rstrip(".") + "e" + exponent
            labels.append(re.sub(r"e\+?(-?)0*", r"e\1", text))
        if all(abs(float(label) - value) <= spacing * .005 for label, value in zip(labels, ticks)):
            return labels
    return labels


def _horizontal_ticks(chart, limits, automatic):
    """Label the actual samples in a small, well-spaced comparison."""
    low, high = limits
    samples = sorted({x for series in chart.series for x, _ in series.points})
    if 2 <= len(samples) <= 7 and all(b - a >= (high-low) * .14 for a, b in zip(samples, samples[1:])):
        return samples
    return sorted({x for x in automatic if low <= x <= high})


def _chart_plot(chart: Chart, x_limits: tuple[float, float], y_limits: tuple[float, float]) -> Image.Image:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.ticker import MaxNLocator

    figure = Figure(figsize=(_PLOT_WIDTH / 100, _PLOT_HEIGHT / 100), dpi=100, facecolor=_PANEL)
    canvas = FigureCanvasAgg(figure)
    axes = figure.add_axes((_PLOT_LEFT, .15, _PLOT_RIGHT - _PLOT_LEFT, .8), facecolor=_PANEL)
    axes.set(xlim=x_limits, ylim=y_limits, axisbelow=True)
    axes.grid(axis="y", color=RULE, linewidth=.8)
    axes.tick_params(colors=MUTED, labelsize=14, length=0, pad=6)
    steps = [1, 2, 2.5, 5, 10]
    yticks = MaxNLocator(nbins=4, steps=steps, prune="both").tick_values(*y_limits)
    yticks = sorted({y for y in yticks if y_limits[0] <= y <= y_limits[1]})
    axes.set_yticks(yticks, _tick_labels(yticks))
    renderer = canvas.get_renderer()
    for label in axes.get_yticklabels():
        box = label.get_window_extent(renderer)
        if box.x0 < 0:
            label.set_fontsize(14 * (box.x1 - 2) / box.width)
    if chart.category_labels:
        axes.set_xticks([position for position, _ in chart.category_labels])
        axes.tick_params(axis="x", length=3, labelbottom=False)
        axes.set_xlim(x_limits)
    else:
        automatic = MaxNLocator(nbins=6, steps=steps).tick_values(*x_limits)
        xticks = _horizontal_ticks(chart, x_limits, automatic)
        axes.set_xticks(xticks, _tick_labels(xticks))
        # Some large, closely spaced coordinates need many significant digits.
        # Leave the data on its original scale and thin only overlapping labels.
        right = 0
        for label in axes.get_xticklabels():
            box = label.get_window_extent(renderer)
            if box.x1 > _PLOT_WIDTH:
                label.set_ha("right")
                box = label.get_window_extent(renderer)
            if box.x0 < right:
                label.set_visible(False)
            else:
                right = box.x1 + 6
    for name, spine in axes.spines.items():
        spine.set_visible(name in {"bottom", "left"})
        spine.set_color("#9CAFC0")
    for index, series in enumerate(chart.series):
        connected = chart.connect_points and len(series.points) > 1
        if connected:
            x, y = zip(*series.points)
            axes.plot(x, tuple(float("nan") if value is None else value for value in y),
                      color=SERIES_COLORS[index], linestyle=("-", "--", "-.", ":")[index % 4], linewidth=2.8)
        visible = [(x, y) for x, y in series.points if y is not None]
        if visible:
            if connected and len(visible) > 12:
                visible = [visible[0], visible[-1]]
            x, y = zip(*visible)
            axes.scatter(x, y, marker=_MARKERS[index], s=100 if chart.connect_points and not connected else 80,
                         facecolor=_PANEL if chart.connect_points else "none", edgecolor=SERIES_COLORS[index],
                         linewidth=2.2, clip_on=False, zorder=3)
    canvas.draw()
    rgba = Image.frombuffer("RGBA", canvas.get_width_height(), canvas.buffer_rgba(), "raw", "RGBA", 0, 1)
    return rgba.convert("RGB")


def render_chart_plot(chart: Chart) -> tuple[bytes, int, int]:
    """Render a labelled numeric plot's central axes with Python."""
    visible = _validate_chart(chart)
    with _RENDER_LOCK:
        plot = _chart_plot(chart, *_axis_limits(chart, visible))
    stream = BytesIO()
    plot.save(stream, format="PNG")
    return stream.getvalue(), plot.width, plot.height


def _draw_marker(draw: ImageDraw.ImageDraw, x: float, y: float, index: int) -> None:
    color = SERIES_COLORS[index]
    if index == 0:
        draw.ellipse((x-7, y-7, x+7, y+7), outline=color, width=3)
    elif index == 1:
        draw.rectangle((x-7, y-7, x+7, y+7), outline=color, width=3)
    elif index in (2, 4):
        side = 1 if index == 2 else -1
        draw.polygon([(x, y-8*side), (x-8, y+7*side), (x+8, y+7*side)], outline=color, width=3)
    elif index == 3:
        draw.polygon([(x, y-9), (x+8, y), (x, y+9), (x-8, y)], outline=color, width=3)
    else:
        draw.line((x-7, y-7, x+7, y+7), fill=color, width=3)
        draw.line((x+7, y-7, x-7, y+7), fill=color, width=3)


def _chart_block(chart: Chart) -> Image.Image:
    visible = _validate_chart(chart)
    x_limits, y_limits = _axis_limits(chart, visible)
    title_font, legend_font, axis_font, note_font = _font(29, True), _font(23), _font(23, True), _font(22)
    title = _wrap(chart.title, title_font, _PLOT_WIDTH)
    y_label = _wrap(chart.y_label, axis_font, _PLOT_WIDTH)
    x_label = _wrap(chart.x_label, axis_font, _PLOT_WIDTH)
    note = _wrap(chart.note or "各点为实际计算值，点间未估计。", note_font, _PLOT_WIDTH)

    legend = []
    legend_x, legend_rows = 0, 1
    for series in chart.series:
        width = legend_font.getlength(series.label) + 53
        if width > _PLOT_WIDTH:
            raise ReportImageError("图例标签过长")
        if legend_x + width > _PLOT_WIDTH:
            legend_rows += 1
            legend_x = 0
        legend.append((legend_x, legend_rows - 1))
        legend_x += width

    category_positions = [
        (_PLOT_WIDTH * (_PLOT_LEFT + (position - x_limits[0]) / (x_limits[1] - x_limits[0]) * (_PLOT_RIGHT - _PLOT_LEFT)), label)
        for position, label in sorted(chart.category_labels)
    ]
    pitch = min((right[0] - left[0] for left, right in zip(category_positions, category_positions[1:])), default=240)
    categories = [(x, _wrap(label, note_font, max(24, min(pitch - 6, 2 * x, 2 * (_PLOT_WIDTH - x)))))
                  for x, label in category_positions]
    category_height = max((len(lines) for _, lines in categories), default=0) * 28
    height = (2 * _PANEL_PAD + len(title) * 40 + legend_rows * 34 + len(y_label) * 30 + _PLOT_HEIGHT
              + category_height + len(x_label) * 32 + len(note) * 30 + 16)
    if height > _MAX_HEIGHT:
        raise ReportImageError("图表说明超出图片版面")

    image = Image.new("RGB", (_CONTENT, height), _SHELL)
    draw = ImageDraw.Draw(image)
    end = _CONTENT - 1
    draw.polygon(((0, 0), (end - 15, 0), (end, 15), (end, height - 1), (0, height - 1)),
                 fill=_INSTRUMENT, outline=_EDGE, width=2)
    banner_bottom = _PANEL_PAD + len(title) * 40 - 8
    draw.polygon(((2, 2), (end - 16, 2), (end - 2, 16), (end - 2, banner_bottom),
                  (2, banner_bottom)), fill=COBALT)
    draw.line((2, banner_bottom, end - 2, banner_bottom), fill=_EDGE, width=2)
    x, y = _PANEL_PAD, _PANEL_PAD
    for line in title:
        draw.text((x, y), line, font=title_font, fill=_ON_DARK, anchor="lt")
        y += 40
    draw.rectangle((2, y - 5, end - 2, y + legend_rows * 34 + 2), fill=_LAVENDER)
    for index, ((left, row), series) in enumerate(zip(legend, chart.series, strict=True)):
        _draw_marker(draw, x + left + 10, y + row * 34 + 13, index)
        draw.text((x + left + 27, y + row * 34), series.label, font=legend_font, fill=INK, anchor="lt")
    y += legend_rows * 34 + 8
    for line in y_label:
        draw.text((x, y), line, font=axis_font, fill=_ON_DARK, anchor="lt")
        y += 30
    image.paste(_chart_plot(chart, x_limits, y_limits), (x, y))
    y += _PLOT_HEIGHT
    for x_pos, lines in categories:
        for index, line in enumerate(lines):
            draw.text((x + x_pos, y + index * 28), line, font=note_font, fill=_ON_DARK, anchor="mt")
    y += category_height
    for line in x_label:
        draw.text((_CONTENT / 2, y), line, font=axis_font, fill=_ON_DARK, anchor="mt")
        y += 32
    y += 8
    for line in note:
        draw.text((x, y), line, font=note_font, fill=_LAVENDER, anchor="lt")
        y += 30
    return image


def _footer_block(footer: str) -> Image.Image:
    lines = []
    for index, paragraph in enumerate(footer.splitlines()):
        font = _font(20, bold=index == 0, monospace=True)
        color = "#b8e9fa" if index == 0 else _LAVENDER
        lines.extend((line, font, color) for line in _wrap(paragraph, font, _PLOT_WIDTH))
    height = 32 + 28 * len(lines)
    if height > _MAX_HEIGHT:
        raise ReportImageError("处理信息超出图片版面")
    image = Image.new("RGB", (_CONTENT, height), _INSTRUMENT)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, _CONTENT - 1, height - 1), outline=_EDGE, width=2)
    draw.line((2, 2, _CONTENT - 3, 2), fill=_LAVENDER, width=4)
    draw.rectangle((_CONTENT - 127, 3, _CONTENT - 92, 7), fill=CYAN)
    draw.rectangle((_CONTENT - 88, 3, _CONTENT - 65, 7), fill=_PINK)
    for index, (line, font, color) in enumerate(lines):
        draw.text((_PANEL_PAD, 16 + index * 28), line, font=font, fill=color, anchor="lt")
    return image


def _chart_positions(paragraphs: Sequence[str], charts: Sequence[Chart]) -> dict[int, list[Chart]]:
    def compact(text: str) -> str:
        return re.sub(r"[\s层]+", "", text)

    def pattern(anchor: str) -> re.Pattern:
        value = compact(anchor)
        return re.compile(r"(?<!\d)" + re.escape(value) + r"(?!\d)")

    anchors = [[pattern(anchor) for anchor in chart.anchor if compact(anchor)] for chart in charts]
    unique_matches: dict[int, list[int]] = {}
    for position, paragraph in enumerate(paragraphs, 1):
        simplified = compact(paragraph)
        matching = [index for index, alternatives in enumerate(anchors) if any(alias.search(simplified) for alias in alternatives)]
        if len(matching) == 1:
            unique_matches.setdefault(matching[0], []).append(position)

    pending: dict[int, list[Chart]] = {}
    last = 0
    for index, chart in enumerate(charts):
        candidates = unique_matches.get(index, [])
        if candidates:
            position = next((i for i in candidates if paragraphs[i - 1].startswith("#")), candidates[0])
        else:
            position = min(len(paragraphs), max(last + 1, chart.after_paragraph))
        pending.setdefault(position, []).append(chart)
        last = position
    return pending


def render_report(text: str, charts: Sequence[Chart], footer: str) -> bytes:
    """Compose an evidence-backed reply. Oversized replies can fall back to their original text."""
    if Image is None:
        raise ReportImageError("未安装长图渲染依赖")
    if len(text) > 8000 or len(footer) > 1000 or len(charts) > 4:
        raise ReportImageError("答复超过单张图片的内容上限")
    paragraphs = _paragraphs(text)
    if not paragraphs:
        raise ReportImageError("答复正文为空")
    with _RENDER_LOCK:
        pending = _chart_positions(paragraphs, charts)
        blocks = []
        height = 2 * _MARGIN - _GAP

        def append(block: Image.Image) -> None:
            nonlocal height
            height += block.height + _GAP
            if height > _MAX_HEIGHT:
                raise ReportImageError("长图超出可读尺寸")
            blocks.append(block)

        append(_window_bar())
        for index, paragraph in enumerate(paragraphs, 1):
            append(_text_block(paragraph, lead=index == 1))
            for chart in pending.get(index, ()):
                append(_chart_block(chart))
        if footer.strip():
            append(_footer_block(footer))

        image = Image.new("RGB", (_WIDTH, height), _SHELL)
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, _WIDTH - 1, height - 1), outline=CHASSIS, width=11)
        draw.rectangle((14, 14, _WIDTH - 15, height - 15), outline=_EDGE, width=2)
        draw.line(((20, 98), (20, 41), (37, 24), (116, 24)), fill=COBALT, width=5)
        draw.line((118, 24, 166, 24), fill=CYAN, width=3)
        y = _MARGIN
        for block in blocks:
            image.paste(block, (_MARGIN, y))
            y += block.height + _GAP
        output = BytesIO()
        image.save(output, format="PNG", compress_level=5)
        if output.tell() > _MAX_PNG_BYTES:
            raise ReportImageError("长图文件超过传输上限")
        return output.getvalue()
