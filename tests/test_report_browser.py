import base64
from io import BytesIO
import unittest

from PIL import Image

from stronghold.report_browser import REPORT_MAX_PAGES, ReportBrowserError, render_report_pages


class ReportBrowserTests(unittest.TestCase):
    def test_invalid_template_and_excess_pages_are_rejected(self):
        with self.assertRaisesRegex(ReportBrowserError, "1 到"):
            render_report_pages(["<head></head>"] * (REPORT_MAX_PAGES + 1))
        with self.assertRaisesRegex(ReportBrowserError, "HTML head"):
            render_report_pages(["<body>无页头</body>"])

    def test_native_screenshot_keeps_data_assets_and_disables_page_scripts(self):
        buffer = BytesIO()
        Image.new("RGB", (10, 10), "red").save(buffer, format="PNG")
        asset = base64.b64encode(buffer.getvalue()).decode("ascii")
        html = f"""<!doctype html><html lang="zh-CN"><head>
            <style>body{{margin:0;background:white}}img{{display:block}}</style>
            </head><body>
            <img src="data:image/png;base64,{asset}"><p>卫戍协议</p>
            <script>document.body.style.background = 'lime'</script>
            </body></html>"""
        try:
            [screenshot] = render_report_pages([html])
        except ReportBrowserError as exc:
            if isinstance(exc.__cause__, ImportError) or "Executable doesn't exist" in str(exc.__cause__):
                self.skipTest("Playwright Chromium is unavailable")
            raise

        with Image.open(BytesIO(screenshot)) as result:
            self.assertEqual(result.format, "PNG")
            self.assertEqual(result.width, 1300)
            self.assertEqual(result.getpixel((3, 3))[:3], (255, 0, 0))
            self.assertEqual(result.getpixel((1200, 50))[:3], (255, 255, 255))
