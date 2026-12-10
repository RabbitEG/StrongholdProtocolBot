import json
import unittest

from stronghold.report_html import build_report_html
from stronghold.report_image import Chart, Series
from stronghold.reply_citations import without_citations
from stronghold.report_layout import (
    accept_report_answer, capture_report, citations_visible, compose_report, layout_instructions, text_report,
)


class ReportLayoutTest(unittest.TestCase):
    def test_condition_review_is_visible_once_in_structured_reply(self):
        why = "用户指定了固定窗口和覆盖率，阈值取该区间的实测值。"
        for notes in ([], [{"note": why}]):
            with self.subTest(notes=notes), capture_report(True):
                raw = json.dumps({"title": "固定窗口", "conclusion": "给出该窗口的比较结果。",
                                  "condition_review": why, "blocks": notes})
                self.assertEqual(accept_report_answer(raw, ()).count(why), 1)

    def test_suppressed_citations_keep_model_values_and_hide_verified_source_sections(self):
        url = "https://prts.wiki/w/%E5%85%8B%E8%8E%B1%E9%97%A8%E8%8E%8E"
        source = {"id": "sources", "kind": "sources", "title": "数值资料",
                  "items": [{"label": "PRTS", "url": url}]}
        raw = json.dumps({
            "title": "克莱门莎伤害对照",
            "conclusion": f"按[固定窗口]({url})，首轮 93.99 万。\ue200cite\ue202turn0search1\ue201",
            "blocks": [
                {"id": "result", "note": f"仿真用种子 42。\n\n**资料来源：**\n- [PRTS]({url})"},
                {"id": "sources", "note": f"引用：{url}"},
            ],
        }, ensure_ascii=False)
        with capture_report(True, show_citations=False) as report:
            self.assertFalse(citations_visible())
            report.components.update({
                "sources": source,
                "references": {**source, "id": "references", "kind": "references"},
                "result": {"id": "result", "kind": "metrics", "title": "计时",
                           "items": [{"label": "首开", "value": "17 秒"}]},
            })
            layout = layout_instructions(())
            self.assertNotIn('"sources"', layout)
            self.assertNotIn('"references"', layout)
            answer = accept_report_answer(raw, ())
            title, conclusion, sections = compose_report(report, "问题", answer, ())
        self.assertTrue(citations_visible())
        self.assertEqual(conclusion, "按固定窗口，首轮 93.99 万。")
        self.assertEqual([section["kind"] for section in sections], ["metrics", "paragraph"])
        self.assertEqual(sections[-1]["text"], "仿真用种子 42。")
        html = build_report_html(title, conclusion, sections, "本次费用 US$0")
        self.assertNotIn(url, html)
        self.assertNotIn("资料来源", html)
        self.assertIn("17 秒", text_report(report, answer))

    def test_citation_flag_covers_text_fallback_and_restores_previous_scope(self):
        answer = "比较结果 120.5 万。\n\n参考资料：\nhttps://prts.wiki/index.php?oldid=453271"
        with capture_report(False, show_citations=False):
            self.assertFalse(citations_visible())
            self.assertEqual(accept_report_answer(answer, ()), "比较结果 120.5 万。")
            with capture_report(True) as report:
                self.assertTrue(citations_visible())
                self.assertEqual(accept_report_answer(answer, ()), answer)
                self.assertEqual(text_report(report, answer), answer)
            self.assertFalse(citations_visible())
        self.assertTrue(citations_visible())

    def test_plain_sanitizer_keeps_adjacent_punctuation_and_numerical_labels(self):
        raw = (
            "倍率看[固定窗口](https://example.org/Window_(math))，总伤 21.5 万。\n"
            "对照（https://example.org/%E5%85%8B），攻速 113。【16†Wiki】\n"
            "来源：队友的追加伤害 1234 点。\n"
            "剩余 3.2 秒[^a]。\n\n"
            "[^a]: https://prts.wiki/index.php?oldid=345"
        )
        self.assertEqual(without_citations(raw),
                         "倍率看固定窗口，总伤 21.5 万。\n对照，攻速 113。\n来源：队友的追加伤害 1234 点。\n剩余 3.2 秒。")

    def test_model_can_order_measured_components_but_cannot_assign_their_values(self):
        chart = Chart("300 层阿戈尔｜窗口伤害", "时间（秒）", "伤害（万）", (Series("A", ((0, 0), (60, 93.99))),))
        with capture_report(True) as report:
            report.components.update({
                "first-open": {"id": "first-open", "kind": "metrics", "title": "开技",
                               "items": [{"label": "普通", "value": "31 秒"}]},
                "comparison-300": {"id": "comparison-300", "kind": "table", "title": "300 层",
                                   "headers": ["配置", "累计"], "rows": [["普通", "93.99 万"]]},
            })
            self.assertIn("chart-300", layout_instructions((chart,)))
            reply = accept_report_answer(json.dumps({
                "title": "克莱门莎比较",
                "conclusion": "精锐短窗领先。",
                "blocks": [
                    {"id": "chart-300", "value": "999 秒", "note": "<img src='https://example.invalid/pixel'>"},
                    {"id": "invented-component", "value": "888 万"},
                    {"id": "comparison-300"},
                ],
            }, ensure_ascii=False), (chart,))
            title, conclusion, sections = compose_report(report, "问题", reply, (chart,))

        self.assertEqual([section.get("id") for section in sections],
                         ["chart-300", None, "comparison-300", "first-open"])
        self.assertTrue(reply.startswith("精锐短窗领先。"))
        self.assertNotIn("blocks", reply)
        html = build_report_html(title, conclusion, sections, "本次费用 US$0")
        self.assertIn("31 秒", html)
        self.assertIn("93.99 万", html)
        self.assertIn("&lt;img src", html)
        self.assertNotRegex(html, r"""<img\b[^>]*\bsrc=["']https?://""")
        self.assertNotIn("999 秒", html)
        self.assertNotIn("888 万", html)

    def test_plain_response_and_layout_outside_group_report_are_unchanged(self):
        raw = '{"title":"旧格式", "conclusion":"结果", "blocks":[]}'
        with capture_report(False):
            self.assertEqual(accept_report_answer(raw, ()), raw)
            self.assertEqual(layout_instructions(()), "")
        with capture_report(True) as report:
            accepted = accept_report_answer("结果。\n\n条件。", ())
            title, conclusion, sections = compose_report(report, "题目", accepted, ())
        self.assertEqual((title, conclusion, sections), ("题目", "结果。", [{"kind": "paragraph", "text": "条件。"}]))

    def test_round15_detail_stays_in_main_body_and_auxiliary_chart_in_appendix(self):
        series = (Series("A", ((0, 0), (60, 7))),)
        charts = (Chart("六头领袖等权均值｜300 层阿戈尔", "时间", "伤害", series),
                  Chart("附录｜辅助图", "时间", "伤害", series))
        with capture_report(True) as report:
            report.components.update({
                "round15-mean": {"id": "round15-mean", "kind": "table", "title": "六头领袖等权均值"},
                "round15-bosses-300": {"id": "round15-bosses-300", "kind": "table", "title": "逐领袖输出"},
            })
            reply = accept_report_answer(json.dumps({"title": "领袖比较", "conclusion": "按六头计算。", "blocks": [
                {"id": "chart-extra-2"}, {"id": "round15-bosses-300", "note": "逐头备注"},
                {"id": "round15-mean"}, {"id": "chart-extra-1"},
            ]}), charts)
            _, _, sections = compose_report(report, "题目", reply, charts)

        self.assertEqual([section.get("id") for section in sections],
                         ["round15-bosses-300", None, "round15-mean", "chart-extra-1", "chart-extra-2"])
        self.assertEqual(sections[1]["text"], "逐头备注")
