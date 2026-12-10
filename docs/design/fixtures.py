"""Render offline report and Help examples from synthetic inputs."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
import sys
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from stronghold.calculator import clementia_agility_examples
from stronghold.group_commands import command_scheme
from stronghold.group_help import help_card
from stronghold.help_html import help_html_pages
from stronghold.report_browser import render_report_pages
from stronghold.report_data import capture_charts, record_calculation
from stronghold.report_html import report_html_pages
from stronghold.report_layout import accept_report_answer, capture_report, compose_report, record_report_version


@dataclass(frozen=True)
class ReportFixture:
    title: str
    conclusion: str
    sections: list[dict]
    footer: str
    metadata: str


def make_report_fixture() -> ReportFixture:
    """Use observed values, the production component catalog and normal layout selection."""
    trials, duration = 500, 120
    result = clementia_agility_examples((300, 500), trials=trials, battle_duration_s=duration)
    first_open = result["skill_start_s"]
    normal, elite = first_open["A"], first_open["B"]
    title = "克莱门莎先升精锐，还是凑到 40 层灵巧？"
    conclusion = (
        f"想在开战前段打出伤害，优先升精锐。精锐第 {elite:g} 秒开 S3，比普通提前 {normal - elite:g} 秒。"
        "能持续命中时，再按阿戈尔层数和原有灵巧覆盖，比较两边在同一时刻的累计伤害。"
    )
    layout = [
        {"id": "first-open"},
        {"id": "comparison-300"},
        {"id": "chart-300", "note": "短时间先看精锐提前开技的优势。战斗拉长后，再看普通在 40 层灵巧覆盖下能追到多少。"},
        {"id": "comparison-500"},
        {"id": "chart-500", "note": "两张图使用同一纵轴。比较同一个开战时刻，可直接读出每套配置的伤害差。"},
        {"id": "crossings"},
        {"id": "assumptions"},
        {"id": "formulas"},
    ]
    footer = f"本次处理｜本地仿真 · 模型 API 0 次\n每种配置 {trials} 次仿真 · 种子 {result['seed']}"
    with capture_report(True, show_citations=False) as report, capture_charts() as charts:
        assert report is not None
        record_report_version("1.0.1")
        record_calculation("clementia_agility_examples", result)
        response = accept_report_answer(json.dumps(
            {"title": title, "conclusion": conclusion, "blocks": layout}, ensure_ascii=False,
        ), charts)
        rendered_title, rendered_conclusion, sections = compose_report(report, title, response, charts)
        return ReportFixture(rendered_title, rendered_conclusion, sections, footer, report.metadata)


def document_fixtures(scheme: str = "slash_direct") -> Iterator[tuple[str, list[str]]]:
    """Produce the QQ documents without optional locally installed artwork."""
    fixture = make_report_fixture()
    commands = command_scheme(scheme)
    with (
        patch("stronghold.report_html.choose_closure_avatar", return_value=b""),
        patch("stronghold.help_html.choose_closure_avatar", return_value=b""),
    ):
        documents = [("report", report_html_pages(
            fixture.title, fixture.conclusion, fixture.sections, fixture.footer, metadata=fixture.metadata,
        ))]
        for name, topic in (("help", ""), ("admin", "admin")):
            documents.append((name, help_html_pages(*help_card(commands, topic=topic), topic=topic)))
    yield from documents


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "data" / "render-preview" / "production")
    parser.add_argument("--css", type=Path, help="Append CSS to the generated fixture documents")
    parser.add_argument("--scheme", default="slash_direct")
    parser.add_argument("--html-only", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    extra_css = args.css.read_text(encoding="utf-8") if args.css else ""
    for name, pages in document_fixtures(args.scheme):
        if extra_css:
            pages = [document.replace("</head>", f"<style>{extra_css}</style></head>", 1) for document in pages]
        for index, document in enumerate(pages, 1):
            (args.output / f"{name}-{index}.html").write_text(document, encoding="utf-8")
        if not args.html_only:
            for index, image in enumerate(render_report_pages(pages), 1):
                (args.output / f"{name}-{index}.png").write_bytes(image)
        print(f"{name}: {len(pages)} page(s)")


if __name__ == "__main__":
    main()
