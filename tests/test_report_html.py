import re
import unittest
from dataclasses import replace
from urllib.parse import quote

from stronghold.report_html import ReportHTMLError, build_report_html, report_html_pages
from stronghold.report_image import Chart, Series


class ReportHTMLTest(unittest.TestCase):
    def test_component_content_is_escaped_in_the_offline_document(self):
        html = build_report_html(
            "<img src=x>", "结果 **可核对**", [
                {"kind": "paragraph", "text": "<script>网络请求</script> `DPS`"},
                {"kind": "sources", "title": "资料", "items": [{"label": "原值", "url": "https://example.test/?a=<壳>"}]},
            ],
            "费用",
            metadata="版本 1.0.1",
        )
        self.assertNotIn("<img ", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;网络请求&lt;/script&gt; <code>DPS</code>", html)
        self.assertIn("<strong>可核对</strong>", html)
        self.assertIn("https://example.test/?a=&lt;壳&gt;", html)
        self.assertIn("<p class=\"metadata\">版本 1.0.1</p>", html)
        self.assertIn("default-src 'none'", html)

    def test_visible_source_labels_use_readable_pages_and_pinned_revisions(self):
        page = "https://prts.wiki/w/" + quote("卫戍协议·规程")
        revision = "https://prts.wiki/index.php?oldid=457327"
        document = build_report_html("比较", f"资料见 {page}。", [
            {"kind": "paragraph", "text": f"核对 [盟约报告]({revision}) 和 `{page}`。"},
            {"kind": "sources", "title": "出处", "items": [
                {"label": "玩法", "url": page},
                {"label": "盟约", "url": revision},
                {"label": "无效目标", "url": "javascript:alert(1)"},
            ]},
        ], "")
        self.assertIn(f'<a href="{page}">prts.wiki · 卫戍协议·规程</a>。', document)
        self.assertIn(f'<a href="{revision}">盟约报告</a>', document)
        self.assertIn("<code>prts.wiki · 卫戍协议·规程</code>", document)
        self.assertIn(f'<a class="source-url" href="{revision}">prts.wiki · 修订 457327</a>', document)
        self.assertNotIn("%E5", re.sub(r"<[^>]*>", "", document))
        self.assertNotIn("javascript:", document)

    def test_pagination_keeps_headings_with_body_repeats_table_headers_and_finishes_with_footer(self):
        sections = [{"kind": "table", "title": "对照", "headers": ["样本编号", "伤害"],
                     "rows": [[str(index), f"{100+index} 万"] for index in range(44)], "note": "全表使用相同口径。"}]
        sections.extend(({"kind": "heading", "text": "模型前提"}, {"kind": "paragraph", "text": "固定单体"}))
        pages = report_html_pages("计算答复", "先读结论", sections, "本次费用", metadata="当前补丁")
        self.assertGreater(len(pages), 1)
        self.assertIn("先读结论", pages[0])
        self.assertIn("当前补丁", pages[0])
        self.assertTrue(all("先读结论" not in page and "当前补丁" not in page for page in pages[1:]))
        self.assertTrue(all("本次费用" not in page for page in pages[:-1]))
        self.assertIn("<footer>本次费用</footer>", pages[-1])
        self.assertEqual("".join(pages).count("全表使用相同口径。"), 1)
        self.assertTrue(any("模型前提" in page and "固定单体" in page for page in pages))
        self.assertTrue(all("样本编号" in page for page in pages if "<table>" in page))
        for page in pages:
            header = page.split("<header>", 1)[1].split("</header>", 1)[0]
            self.assertEqual(header.count("卫戍协议数值计算bot"), 1)
            self.assertEqual(header.count("made by 光绫"), 1)
            self.assertLess(header.index("卫戍协议数值计算bot"), header.index("made by 光绫"))
            self.assertLess(header.index("made by 光绫"), header.index("<h1>"))

    def test_time_charts_connect_adjacent_known_points_only(self):
        series = Series("普通克", ((0, 0), (10, 4), (20, None), (30, 11), (40, 19)))
        chart = Chart("累积伤害", "开战后时间（秒）", "累计伤害（万）", (series,))
        document = build_report_html("比较", "", [{"kind": "chart", "chart": chart}], "")
        match = re.search(r'<path d="([^"]+)"[^>]+stroke-dasharray="3 3"', document)
        self.assertIsNotNone(match)
        self.assertEqual(match[1].count("M"), 2)
        self.assertEqual(match[1].count("L"), 2)
        scalar = replace(chart, x_label="吞噬加攻")
        document = build_report_html("比较", "", [{"kind": "chart", "chart": scalar}], "")
        self.assertNotIn('stroke-dasharray=', document)

    def test_invalid_table_is_rejected_instead_of_silently_dropping_data(self):
        with self.assertRaises(ReportHTMLError):
            report_html_pages("比较", "", [{"kind": "table", "headers": ["名称", "伤害"], "rows": [["甲"]]}], "")


if __name__ == "__main__":
    unittest.main()
