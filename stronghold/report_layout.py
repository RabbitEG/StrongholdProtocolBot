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
_MAX_COMPONENTS = 128
_MAX_BLOCKS = 48
_CITATION_KINDS = {"sources", "references"}
_MODE_LINE = re.compile(r"卫戍协议\s*[·・]\s*规程[^\n。！？]*序列\s*[ⅠI][^\n。！？]*模拟")


@dataclass
class Report:
    components: dict[str, dict] = field(default_factory=dict)
    title: str = ""
    conclusion: str = ""
    conditions: list[str] = field(default_factory=list)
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


def record_local_report(
    title: str, conclusion: str, conditions: list[str], analysis: list[str], appendix: list[str],
) -> None:
    report = _ACTIVE_REPORT.get()
    if report is None:
        return
    report.title = title
    report.conclusion = conclusion
    report.conditions = conditions
    if analysis:
        report.components["local-analysis"] = {"kind": "paragraph", "title": "", "text": "\n".join(analysis)}
    if appendix:
        report.components["local-appendix"] = {"kind": "paragraph", "title": "", "text": "\n".join(appendix),
                                              "appendix": True}


def _chart_components(charts: Sequence[Chart]) -> dict[str, dict]:
    components = {}
    for index, chart in enumerate(charts, 1):
        layer = _LAYER.match(chart.title)
        component_id = f"chart-{layer[1]}" if layer else f"chart-extra-{index}"
        if chart.title == "吞噬加攻敏感性":
            component_id = "chart-swallow"
        if component_id in components:
            component_id = f"chart-extra-{index}"
        section = {"id": component_id, "kind": "chart", "title": chart.title, "chart": chart}
        if chart.title.startswith("附录｜"):
            section["appendix"] = True
        components[component_id] = section
    return components


def layout_instructions(charts: Sequence[Chart]) -> str:
    report = _ACTIVE_REPORT.get()
    if report is None:
        return ""
    catalog = {**_visible_components(report), **_chart_components(charts)}
    choices = {key: value["title"] for key, value in catalog.items()}
    return (
        '\n\n最终答复使用紧凑 JSON：{"title":"问题的简要概括","conditions":["本题采用的条件"],'
        '"conclusion":"直接回答问题，给出核心结果",'
        '"blocks":[{"id":"已有组件标识","note":"可选解释"},{"note":"其余必要解释"}]}。'
        "按阅读顺序选择和排列组件。前后必要解释写在 note 中。表格和图表里的数值由程序填充，"
        "把版本、模式、仿真输入及假设放在 conditions，已有仿真条件组件时只补充遗漏的条件。"
        "在 conclusion 写实际结果或取舍，正文说明原因和适用范围。"
        "标题概括问题，不逐字复述提问。不要输出 HTML 或自造组件。"
        "本轮已计算的组件标识：" + json.dumps(choices, ensure_ascii=False)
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
    if isinstance(conditions := data.get("conditions"), list):
        report.conditions = [value for line in conditions[:8]
                             if isinstance(line, str) and (value := clean(line)[:250])]
    if isinstance(review := data.get("condition_review"), str):
        review = clean(review)[:400]
        if review and all(review not in part for part in (report.conclusion, *report.conditions, *(n for _, n in placements))):
            placements.append(("", "复核说明：" + review))
    report.layout = placements
    return "\n\n".join(part for part in (
        report.conclusion, "\n".join(report.conditions), *(note for _, note in placements),
    ) if part)


def _component_order(component_id: str, component: dict) -> tuple[int, int, int]:
    if layer := _LAYER_ID.fullmatch(component_id):
        return 1, int(layer[2]), int(layer[1] == "chart")
    if "swallow" in component_id:
        return 3, 0, int(component["kind"] == "chart")
    priorities = {"metrics": 0, "conditions": 4, "formula": 4, "sources": 5}
    return priorities.get(component["kind"], 2), 0, 0


def compose_report(report: Report, question: str, answer: str, charts: Sequence[Chart]) -> tuple[str, str, list[dict]]:
    catalog = {**_visible_components(report), **_chart_components(charts)}
    appendix = {key: component for key, component in catalog.items()
                if component.get("appendix") or component["kind"] in _CITATION_KINDS}
    appendix_notes = {}
    clean = str.strip if report.show_citations else without_citations
    title = clean(report.title) or clean(question).replace("\n", " ")[:64] or "数值回复"
    conclusion = clean(report.conclusion)
    conditions = list(report.conditions)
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
        first, _, rest = clean(answer).partition("\n")
        if _MODE_LINE.fullmatch(first):
            conditions.append(first)
            answer = rest.strip()
        conclusion, *body = re.split(r"\n\s*\n", clean(answer), maxsplit=1)
        if body:
            sections.append({"kind": "paragraph", "text": body[0]})

    sections.extend(catalog[key] for key in sorted(catalog, key=lambda key: _component_order(key, catalog[key]))
                    if key not in used and key not in appendix and not catalog[key].get("selection_required"))
    for key, component in appendix.items():
        sections.append(component)
        sections.extend({"kind": "paragraph", "text": note, "appendix": True}
                        for note in appendix_notes.get(key, ()))
    if conditions:
        sections.insert(0, {"kind": "conditions", "title": "", "lines": conditions})
    return title, conclusion, sections


def text_report(report: Report | None, answer: str) -> str:
    """Retain the main measured values even if images cannot be delivered."""
    show_citations = report.show_citations if report is not None else citations_visible()
    if not show_citations:
        answer = without_citations(answer)
    if report is None or not report.conclusion:
        return answer
    lines = []
    selected = {component_id for component_id, _ in report.layout}
    for component_id, component in _visible_components(report).items():
        if component.get("selection_required") and component_id not in selected:
            continue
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
