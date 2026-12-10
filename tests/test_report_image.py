import unittest
from dataclasses import replace
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from stronghold.report_image import Chart, ReportImageError, Series, _axis_limits, _chart_positions, render_report


class ReportImageTest(unittest.TestCase):
    def setUp(self):
        self.timeline = Chart(
            "300 层阿戈尔 · 首轮 S3 累计伤害", "开战时间（秒）", "累计伤害（万）",
            (Series("普通克", ((0, 0), (60, 74.16), (120, 183.09))),
             Series("精锐克", ((0, 0), (60, 101.29), (120, 163.64)))),
            after_paragraph=2, anchor=("300 阿", "阿戈尔 300", "300 层阿戈尔"),
        )

    def test_timeline_and_category_charts_render_with_chinese_reply_and_footer(self):
        categories = Chart(
            "平均伤害对照", "方案", "累计伤害（万）",
            (Series("样本均值", ((0, 74.16), (1, 101.29))),),
            category_labels=((0, "普通克 · 40 灵巧"), (1, "精锐克 · 无覆盖")),
        )
        text = "## 结论\n短窗口里精锐更快。\n\n300 层阿戈尔的计算结果如下。\n\n详见[数据页](https://prts.wiki)。"
        footer = "本次处理｜耗时 1.2 秒 · 模型费用估算 US$0.0034"
        avatar = BytesIO()
        Image.new("RGBA", (80, 62), (190, 20, 70, 255)).save(avatar, format="PNG")
        with patch("stronghold.report_image.choose_closure_avatar", return_value=avatar.getvalue()):
            try:
                output = render_report(text, (self.timeline, categories), footer)
            except ReportImageError as exc:
                if str(exc) == "找不到支持简体中文的字体":
                    self.skipTest(str(exc))
                raise
            self.assertEqual(output, render_report(text, (self.timeline, categories), footer))
        with Image.open(BytesIO(output)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.width, 960)
            self.assertGreater(image.height, 1000)
            self.assertLessEqual(image.height, 7200)
            self.assertEqual(image.getpixel((838, 90)), (190, 20, 70))
        self.assertLess(len(output), 3 * 1024 * 1024)

    def test_anchors_follow_the_matched_sections_instead_of_the_overview(self):
        later = replace(self.timeline, anchor=("500 阿",), after_paragraph=3)
        paragraphs = (
            "先看 300 阿和 500 阿。",
            "### 500 层阿戈尔\n假设近战站位固定。",
            "### 300 阿\n对照的防御保持相同。",
        )
        self.assertEqual(_chart_positions(paragraphs, (self.timeline, later)), {2: [later], 3: [self.timeline]})

    def test_failed_numeric_endpoint_retains_the_scan_domain(self):
        chart = replace(self.timeline, series=(Series("仿真", ((20, None), (40, 3), (60, 8))),))
        x_limits, _ = _axis_limits(chart, [(40, 3), (60, 8)])
        self.assertLess(x_limits[0], 20)
        self.assertGreater(x_limits[1], 60)

    def test_oversized_images_and_missing_dependencies_have_a_readable_error(self):
        with self.assertRaises(ReportImageError):
            render_report("超" * 8001, (), "")
        with patch("stronghold.report_image.Image", None), self.assertRaises(ReportImageError):
            render_report("离线结果", (), "")


if __name__ == "__main__":
    unittest.main()
