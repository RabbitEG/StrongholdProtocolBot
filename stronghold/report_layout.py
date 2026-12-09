"""Compose server-owned report components with optional model-written prose."""

import json
import logging
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from .reply_citations import without_citations
from .report_components import build_components
from .report_image import Chart


_LOG = logging.getLogger(__name__)
_LAYER = re.compile(r"^(\d+)\s*层阿戈尔")
_LAYER_ID = re.compile(r"^(comparison|chart)-(\d+)$")
_PATCH = re.compile(r"\d{1,4}(?:\.\d{1,4}){1,3}")
_FENCED_JSON = re.compile(r"\A```(?:json)?\s*\n(.*)\n```\s*\Z", re.I | re.S)
_MAX_COMPONENTS = 18
_MAX_BLOCKS = 18
_CITATION_KINDS = {"sources", "references"}


@dataclass
class Report:
    components: dict[str, dict] = field(default_factory=dict)
    title: str = ""
    conclusion: str = ""
    layout: list[tuple[str, str]] = field(default_factory=list)
    metadata: str = ""
    show_citations: bool = True


_ACTIVE_REPORT: ContextVar[Report | None] = ContextVar("stronghold_report", default=None)
_SHOW_CITATIONS = ContextVar("stronghold_show_citations", default=True)


@contextmanager
def capture_report(active: bool, *, show_citations: bool = True) -> Iterator[Report | None]:
    report = Report(show_citations=show_citations) if active else None
    report_token = _ACTIVE_REPORT.set(report)
    citation_token = _SHOW_CITATIONS.set(show_citations)
    try:
        yield report
    finally:
        _SHOW_CITATIONS.reset(citation_token)
        _ACTIVE_REPORT.reset(report_token)


def citations_visible() -> bool:
    return _SHOW_CITATIONS.get()


def _visible_components(report: Report) -> dict[str, dict]:
    if report.show_citations:
        return report.components
    return {key: value for key, value in report.components.items() if value["kind"] not in _CITATION_KINDS}


def record_components(name: str, result: dict) -> None:
    report = _ACTIVE_REPORT.get()
    if report is None or result.get("error"):
        return
    try:
        for component in build_components(name, result):
            if not report.show_citations and component["kind"] in _CITATION_KINDS:
                continue
            component_id = component["id"]
            if component_id in report.components or len(report.components) < _MAX_COMPONENTS:
                report.components[component_id] = component
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        _LOG.info("Could not compose report component from %s (%s)", name, type(exc).__name__)


def record_report_version(patch: object) -> None:
    report = _ACTIVE_REPORT.get()
    if report is not None and isinstance(patch, str) and _PATCH.fullmatch(patch):
        report.metadata = "规程 " + patch


def _chart_components(charts: Sequence[Chart], *, round15: bool = False) -> dict[str, dict]:
    components = {}
    for index, chart in enumerate(charts, 1):
        layer = _LAYER.match(chart.title)
        component_id = f"chart-{layer[1]}" if layer else f"chart-extra-{index}"
        if chart.title == "吞噬加攻敏感性":
            component_id = "chart-swallow"
        if component_id in components:
            component_id = f"chart-extra-{index}"
        section = {"id": component_id, "kind": "chart", "title": chart.title, "chart": chart}
        if round15 and not chart.title.startswith("六头领袖等权均值"):
            section["appendix"] = True
        components[component_id] = section
    return components


def layout_instructions(charts: Sequence[Chart]) -> str:
    report = _ACTIVE_REPORT.get()
    if report is None:
        return ""
    round15 = "round15-mean" in report.components
    catalog = {**_visible_components(report), **_chart_components(charts, round15=round15)}
    choices = {key: value["title"] for key, value in catalog.items()}
    appendix_rule = "报告末尾会统一附上逐头领袖明细和辅助图。" if round15 else ""
    return (
        '\n\n最终答复使用紧凑 JSON：{"title":"短标题","conclusion":"结论及适用条件",'
        '"blocks":[{"id":"已有组件标识","note":"可选解释"},{"note":"其余必要解释"}]}。'
        "按阅读顺序选择和排列组件。前后必要解释写在 note 中。表格和图表里的数值由程序填充，"
        "正文重点写含义、适用条件和局限，需要接续计算的关键输入或数值可以写进正文。"
        "标题须简短。给出足以独立阅读的文字结论。不要输出 HTML 或自造组件。"
        f"{appendix_rule}本轮已计算的组件标识：" + json.dumps(choices, ensure_ascii=False)
    )


def accept_report_answer(text: str, charts: Sequence[Chart]) -> str:
    """Keep only bounded prose and references into the current verified catalog."""
    report = _ACTIVE_REPORT.get()
    if report is None or len(text) > 20_000:
        return text if citations_visible() else without_citations(text)
    clean = str.strip if report.show_citations else without_citations
    fenced = _FENCED_JSON.match(text)
    try:
        data = json.loads(fenced[1] if fenced else text)
    except (ValueError, RecursionError):
        return text if report.show_citations else clean(text)
    if not isinstance(data, dict) or not isinstance(data.get("blocks"), list):
        return text if report.show_citations else clean(text)
    title, conclusion = data.get("title"), data.get("conclusion")
    if not isinstance(title, str) or not isinstance(conclusion, str) or not conclusion.strip():
        return text if report.show_citations else clean(text)
    allowed = {*_visible_components(report), *_chart_components(charts)}
    placements = []
    for block in data["blocks"][:_MAX_BLOCKS]:
        if not isinstance(block, dict):
            continue
        component_id, note = block.get("id"), block.get("note")
        key = component_id if isinstance(component_id, str) and component_id in allowed else ""
        prose = clean(note)[:900] if isinstance(note, str) else ""
        if key or prose:
            placements.append((key, prose))
    report.title = clean(title)[:80]
    report.conclusion = clean(conclusion)[:1200]
    report.layout = placements
    return "\n\n".join(part for part in (report.conclusion, *(note for _, note in placements)) if part)


def _component_order(component_id: str, component: dict) -> tuple[int, int, int]:
    if layer := _LAYER_ID.fullmatch(component_id):
        return 1, int(layer[2]), int(layer[1] == "chart")
    if "swallow" in component_id:
        return 3, 0, int(component["kind"] == "chart")
    priorities = {"metrics": 0, "conditions": 4, "formula": 4, "sources": 5}
    return priorities.get(component["kind"], 2), 0, 0


def compose_report(report: Report, question: str, answer: str, charts: Sequence[Chart]) -> tuple[str, str, list[dict]]:
    catalog = {**_visible_components(report), **_chart_components(charts, round15="round15-mean" in report.components)}
    appendix = {key: component for key, component in catalog.items() if component.get("appendix")}
    appendix_notes = {}
    clean = str.strip if report.show_citations else without_citations
    title = clean(report.title) or clean(question).replace("\n", " ")[:64] or "数值回复"
    conclusion = clean(report.conclusion)
    sections = []
    used = set()
    seen_notes = {conclusion}
    for component_id, note in report.layout:
        note = clean(note)
        if component_id in appendix:
            if note and note not in seen_notes:
                appendix_notes.setdefault(component_id, []).append(note)
                seen_notes.add(note)
            continue
        if component_id in catalog and component_id not in used:
            sections.append(catalog[component_id])
            used.add(component_id)
        if note and note not in seen_notes:
            sections.append({"kind": "paragraph", "text": note})
            seen_notes.add(note)

    if not conclusion:
        paragraphs = re.split(r"\n\s*\n", clean(answer), maxsplit=1)
        conclusion = paragraphs[0]
        if len(paragraphs) > 1:
            sections.append({"kind": "paragraph", "text": paragraphs[1]})

    sections.extend(catalog[key] for key in sorted(catalog, key=lambda key: _component_order(key, catalog[key]))
                    if key not in used and key not in appendix)
    for key, component in appendix.items():
        sections.append(component)
        sections.extend({"kind": "paragraph", "text": note} for note in appendix_notes.get(key, ()))
    return title, conclusion, sections


def text_report(report: Report | None, answer: str) -> str:
    """Retain the main measured values even if images cannot be delivered."""
    show_citations = report.show_citations if report is not None else citations_visible()
    if not show_citations:
        answer = without_citations(answer)
    if report is None or not report.conclusion:
        return answer
    lines = []
    for component in _visible_components(report).values():
        if component["kind"] == "metrics":
            lines.append(" · ".join(f"{item['label']} {item['value']}" for item in component["items"]))
        elif component["kind"] == "table":
            table = [component["headers"], *component["rows"]]
            lines.append(component["title"] + "\n" + "\n".join(" / ".join(map(str, row)) for row in table))
        elif component["kind"] == "conditions":
            lines.append(component["title"] + "\n" + "\n".join(component["lines"]))
    if not lines:
        return answer
    tables = "\n\n".join(lines)
    if not show_citations:
        tables = without_citations(tables)
    if len(tables) > 2200:
        tables = tables[:2200].rsplit("\n", 1)[0]
    return answer + "\n\n" + tables


def report_memory_text(answer: str) -> str:
    return text_report(_ACTIVE_REPORT.get(), answer)
