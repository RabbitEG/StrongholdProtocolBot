import json
import unittest

from stronghold.report_html import build_report_html
from stronghold.report_image import Chart, Series
from stronghold.report_layout import accept_report_answer, capture_report, compose_report, layout_instructions


class ReportLayoutTest(unittest.TestCase):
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
        self.assertNotIn("<img src", html)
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

    def test_round15_detail_and_auxiliary_chart_stay_in_appendix(self):
        series = (Series("A", ((0, 0), (60, 7))),)
        charts = (Chart("六头领袖等权均值｜300 层阿戈尔", "时间", "伤害", series),
                  Chart("辅助图", "时间", "伤害", series))
        with capture_report(True) as report:
            report.components.update({
                "round15-mean": {"id": "round15-mean", "kind": "table", "title": "六头领袖等权均值"},
                "round15-bosses-300": {"id": "round15-bosses-300", "kind": "table", "title": "附录｜逐头累计伤害",
                                       "appendix": True},
            })
            reply = accept_report_answer(json.dumps({"title": "领袖比较", "conclusion": "按六头计算。", "blocks": [
                {"id": "chart-extra-2"}, {"id": "round15-bosses-300", "note": "逐头备注"},
                {"id": "round15-mean"}, {"id": "chart-extra-1"},
            ]}), charts)
            _, _, sections = compose_report(report, "题目", reply, charts)

        self.assertEqual([section.get("id") for section in sections],
                         ["round15-mean", "chart-extra-1", "round15-bosses-300", None, "chart-extra-2"])
        self.assertEqual(sections[-2]["text"], "逐头备注")
