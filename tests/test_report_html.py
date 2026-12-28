import re
import unittest
from dataclasses import replace
from unittest.mock import patch
from urllib.parse import quote

from stronghold.report_html import ReportHTMLError, build_report_html, report_html_pages
from stronghold.report_image import Chart, Series


class ReportHTMLTest(unittest.TestCase):
    def test_sparse_numeric_ticks_match_sampled_values_in_svg(self):
        for xs in ((3, 6, 9), (1000000, 1000006, 1000012)):
            chart = Chart("抽取试算", "次数", "累计概率（%）",
                          (Series("条件", tuple((x, n * 1e-7) for n, x in enumerate(xs, 1))),))
            document = build_report_html("试算", "见实算点", [{"kind": "chart", "chart": chart}], "")
            self.assertEqual(re.findall(r'y="225" text-anchor="middle">([^<]+)</text>', document),
                             list(map(str, xs)))

    def test_explicit_line_chart_embeds_a_python_generated_png(self):
        chart = Chart("伤害比较", "寒冷覆盖率（%）", "单次伤害", (
            Series("谢拉格", ((0, 5), (50, 10), (100, 15))),
            Series("维多利亚", ((0, 10), (50, 10), (100, 10))),
        ), connect_points=True)
        document = build_report_html("两种方案", "50% 时伤害相同", [{"kind": "chart", "chart": chart}], "")
        self.assertIn('<img class="plot" src="data:image/png;base64,iVBORw0KGgo', document)
        self.assertIn('alt="伤害比较。横轴 寒冷覆盖率（%），纵轴 单次伤害"', document)

    def test_terminal_header_embeds_the_selected_local_avatar(self):
        with patch("stronghold.report_html.choose_closure_avatar", side_effect=(b"one", b"two", b"three", b"")):
            documents = [build_report_html("查数值", "结果", [], "") for _ in range(4)]
        for document, encoded in zip(documents[:3], ("b25l", "dHdv", "dGhyZWU="), strict=True):
            self.assertIn(f'<img class="closure-avatar" src="data:image/png;base64,{encoded}" alt="">', document)
        self.assertNotIn("<img ", documents[3])
        document = documents[0]
        self.assertIn('<div class="window-bar">', document)
        self.assertIn("img-src data:", document)
        self.assertIn("default-src 'none'", document)
        self.assertNotIn("url(", document)
        self.assertIn("header::before", document)
        self.assertIn("repeating-linear-gradient", document)
        self.assertIn("<h1>查数值</h1>", document)

    def test_component_content_is_escaped_in_the_offline_document(self):
        html = build_report_html(
            "<img src=x>", "结果 **可核对**", [
                {"kind": "paragraph", "text": "<script>网络请求</script> `DPS`"},
                {"kind": "sources", "title": "资料", "items": [{"label": "原值", "url": "https://example.test/?a=<壳>"}]},
            ],
            "费用",
            metadata="版本 1.0.1",
        )
        self.assertNotIn("<img src=x>", html)
        self.assertIn("&lt;img src=x&gt;", html)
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
        with patch("stronghold.report_html.choose_closure_avatar", return_value=b"one") as choose_avatar:
            pages = report_html_pages("计算答复", "先读结论", sections, "本次费用", metadata="当前补丁")
        choose_avatar.assert_called_once_with()
        self.assertGreater(len(pages), 1)
        for index, page in enumerate(pages, 1):
            self.assertIn(f"第 {index} / {len(pages)} 页", page)
        self.assertIn("先读结论", pages[0])
        self.assertIn("当前补丁", pages[0])
        self.assertIn('<img class="closure-avatar"', pages[0])
        self.assertTrue(all('<img class="closure-avatar"' not in page for page in pages[1:]))
        self.assertTrue(all("先读结论" not in page and "当前补丁" not in page for page in pages[1:]))
        self.assertTrue(all("本次费用" not in page for page in pages[:-1]))
        self.assertIn("<footer><p>本次费用</p></footer>", pages[-1])
        self.assertEqual("".join(pages).count("全表使用相同口径。"), 1)
        self.assertTrue(any("模型前提" in page and "固定单体" in page for page in pages))
        self.assertTrue(all("样本编号" in page for page in pages if "<table>" in page))
        for page in pages:
            header = page.split("<header>", 1)[1].split("</header>", 1)[0]
            self.assertEqual(header.count("卫戍协议数值计算"), 1)
            self.assertEqual(header.count("made by 光绫"), 1)
            self.assertLess(header.index("卫戍协议数值计算"), header.index("made by 光绫"))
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

    def test_short_numeric_levels_stay_together_and_long_values_still_split(self):
        grid = dict(kind='table', headers=['层数','0','10','50','100','300'],
                    rows=[['乙 400','0','3','5','6','10']])
        self.assertEqual(build_report_html('比较', '', [grid], '').count('<table>'), 1)
        grid['rows'][0][3] = '1,300,550.15'
        self.assertEqual(build_report_html('比较', '', [grid], '').count('<table>'), 2)

    def test_consistent_allocation_labels_keep_numbers_but_never_hide_reversal(self):
        grid = dict(kind='table', id='measured-distribution', headers=['目标','集中最佳','分开最佳','胜出','多出'],
                    rows=[['甲','1｜1,055.0','3｜1,000.0','集中','5.5%']])
        page = build_report_html('比较', '', [grid], '')
        for token in ('集中 1号','分开 3号','集中佩戴胜出','1,055.0','5.5%'):
            self.assertIn(token,page)
        grid['rows'].append(['乙','1｜1,000.0','3｜1,055.0','分开','5.5%'])
        self.assertIn('分开最佳',build_report_html('比较', '', [grid], ''))

    def test_wide_table_keeps_occupancy_and_result_on_the_same_row(self):
        table = dict(kind="table", headers=["目标占用", "同阶其他", "留池概率", "下排命中（混合）",
                                          "后 30 排（混合）", "后 30 排（已留池）"],
                     rows=[["0", "0", "41.29%", "4.17%", "39.59%", "95.89%"],
                           ["0", "12", "40.87%", "4.16%", "39.23%", "95.98%"]])
        def panels():
            return re.findall(r"<table>(.*?)</table>", build_report_html("比较", "", [table], ""), re.S)
        self.assertEqual(len(panels()), 1)
        table["headers"].append("补充")
        table["rows"][0].append("甲")
        table["rows"][1].append("乙")
        first, last = panels()
        for block in (first, last):
            self.assertIn("同阶其他", block)
            self.assertIn(">12<", block)
        self.assertIn("95.98%", last)
        # A group with no unique prefix needs explicit row numbers on both panels.
        table["rows"][1][:3] = table["rows"][0][:3]
        for block in panels():
            self.assertIn("第1行 · 0", block)
            self.assertIn("第2行 · 0", block)

    def test_long_multi_scenario_report_paginates_wide_tables_and_long_prose(self):
        sections = [{"kind": "table", "title": f"第 {i} 档", "headers": ["目标", *(f"方案{k}" for k in range(6))],
                     "rows": [[f"状态{j}", *(f"{i}-{j}-{k}" for k in range(6))] for j in range(12)]}
                    for i in range(7)]
        sections.append({"kind": "paragraph", "text": "完整战斗窗口均为120秒。" * 320 + "正文结束"})
        pages = report_html_pages("技能比较", "逐头对照。", sections, "费用统计")
        self.assertGreater(len(pages), 5)
        whole = "".join(pages)
        self.assertEqual(whole.count(">6-11-5<"), 1)
        self.assertIn("正文结束", pages[-1])
        self.assertIn("费用统计", pages[-1])

    def test_report_above_forty_pages_keeps_all_rows_and_last_footer(self):
        rows = [[f"第{i:04d}项", f"{i} 万"] for i in range(1500)]
        pages = report_html_pages("装备排名", "先看结论", [
            {"kind": "table", "title": "完整排名", "headers": ["组合", "伤害"], "rows": rows},
        ], "本次费用")
        self.assertGreater(len(pages), 40)
        body = "".join(pages)
        for index in range(len(rows)):
            self.assertEqual(body.count(f">第{index:04d}项<"), 1)
        self.assertIn("先看结论", pages[0])
        self.assertIn(f"第 {len(pages)} / {len(pages)} 页", pages[-1])
        self.assertIn("第1499项", pages[-1])
        self.assertIn("本次费用", pages[-1])
        self.assertTrue(all("本次费用" not in page for page in pages[:-1]))

    def test_conclusion_appears_on_first_page_even_when_conditions_span_multiple_pages(self):
        sections = [{"kind": "conditions", "lines": ["很长的仿真条件。" * 25 for _ in range(22)]}]
        pages = report_html_pages("伤害比较", "先看结论", sections, "本次处理记录")
        self.assertGreater(len(pages), 1)
        self.assertIn("先看结论", pages[0])
        report = "".join(pages)
        self.assertLess(report.index("先看结论"), report.index("模拟条件"))
        self.assertTrue(all("本次处理记录" not in page for page in pages[:-1]))
        self.assertIn("本次处理记录", pages[-1])


if __name__ == "__main__":
    unittest.main()
