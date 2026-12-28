import base64
from io import BytesIO
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from stronghold.report_browser import (
    REPORT_MAX_PAGES, ReportBrowserError, ReportPageTooTall,
    _merge_pdf_files, _page_batches, render_report_pages, render_report_pdf,
)


class ReportBrowserTests(unittest.TestCase):
    def test_invalid_or_empty_template_is_rejected(self):
        with self.assertRaisesRegex(ReportBrowserError, "至少"):
            render_report_pages([])
        with self.assertRaisesRegex(ReportBrowserError, "HTML head"):
            render_report_pages(["<body>无页头</body>"])

    def test_long_report_is_divided_into_bounded_batches_in_order(self):
        pages = [f"<head></head><body>第 {i} 页</body>" for i in range(REPORT_MAX_PAGES * 2 + 1)]
        batches = list(_page_batches(pages))
        self.assertEqual([len(batch) for batch in batches], [REPORT_MAX_PAGES, REPORT_MAX_PAGES, 1])
        for index, page in enumerate(item for batch in batches for item in batch):
            self.assertIn(f"第 {index} 页", page)
            self.assertIn("default-src 'none'", page)

    def test_multiple_browser_contexts_return_all_screenshots(self):
        pages = [f'<head></head><body>{index}</body>' for index in range(3)]
        manager = MagicMock()
        browser = manager.return_value.__enter__.return_value.chromium.launch.return_value
        first_context, second_context = MagicMock(), MagicMock()
        browser.new_context.side_effect = [first_context, second_context]
        first_page, second_page = first_context.new_page.return_value, second_context.new_page.return_value
        first_page.evaluate.return_value = second_page.evaluate.return_value = (650, 300)
        first_page.screenshot.side_effect = [b"page-1", b"page-2"]
        second_page.screenshot.return_value = b"page-3"
        with patch("playwright.sync_api.sync_playwright", manager), patch("stronghold.report_browser.REPORT_MAX_PAGES", 2):
            self.assertEqual(render_report_pages(pages), [b"page-1", b"page-2", b"page-3"])
        self.assertEqual(browser.new_context.call_count, 2)
        first_context.close.assert_called_once()
        second_context.close.assert_called_once()

    def test_pdf_batches_keep_order_use_page_heights_and_private_files(self):
        pages = [f'<head></head><body>item-{index}</body>' for index in range(3)]
        manager = MagicMock()
        browser = manager.return_value.__enter__.return_value.chromium.launch.return_value
        first_context, second_context = MagicMock(), MagicMock()
        browser.new_context.side_effect = [first_context, second_context]
        first_page, second_page = first_context.new_page.return_value, second_context.new_page.return_value
        first_page.evaluate.side_effect = [(650, 300), (650, 500)]
        second_page.evaluate.return_value = (650, 700)
        first_page.pdf.side_effect = [b"%PDF-one", b"%PDF-two"]
        second_page.pdf.return_value = b"%PDF-three"
        input_paths = []

        def merge(arguments, **kwargs):
            sources, output = [Path(item) for item in arguments[1:-1]], Path(arguments[-1])
            input_paths.extend(sources)
            self.assertEqual(stat.S_IMODE(output.parent.stat().st_mode), 0o700)
            self.assertTrue(all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in sources))
            output.write_bytes(b"%PDF-merged:" + b"|".join(path.read_bytes() for path in sources))
            return SimpleNamespace(returncode=0)

        with patch("playwright.sync_api.sync_playwright", manager), \
             patch("stronghold.report_browser.REPORT_MAX_PAGES", 2), \
             patch("stronghold.report_browser.subprocess.run", side_effect=merge):
            result = render_report_pdf(pages)
        self.assertEqual(result, b"%PDF-merged:%PDF-merged:%PDF-one|%PDF-two|%PDF-three")
        self.assertTrue(all(not path.exists() for path in input_paths))
        self.assertEqual(first_page.pdf.call_args_list[0].kwargs["height"], "302px")
        self.assertEqual(first_page.pdf.call_args_list[1].kwargs["height"], "502px")
        self.assertEqual(second_page.pdf.call_args.kwargs["height"], "702px")
        self.assertTrue(first_page.pdf.call_args.kwargs["print_background"])
        self.assertEqual(first_page.pdf.call_args.kwargs["margin"],
                         {"top": "0", "bottom": "0", "left": "0", "right": "0"})
        first_page.emulate_media.assert_called_once_with(media="screen")
        self.assertTrue(all("default-src 'none'" in call.args[0] for call in first_page.set_content.call_args_list))
        first_context.close.assert_called_once()
        second_context.close.assert_called_once()

    def test_single_page_pdf_does_not_require_pdfunite(self):
        manager = MagicMock()
        page = manager.return_value.__enter__.return_value.chromium.launch.return_value.new_context.return_value.new_page.return_value
        page.evaluate.return_value = (650, 300)
        page.pdf.return_value = b"%PDF-single"
        with patch("playwright.sync_api.sync_playwright", manager), \
             patch("stronghold.report_browser.subprocess.run") as merge:
            self.assertEqual(render_report_pdf(["<head></head><body>内容</body>"]), b"%PDF-single")
        merge.assert_not_called()

    def test_pdf_reports_missing_merger_and_too_tall_page(self):
        manager = MagicMock()
        page = manager.return_value.__enter__.return_value.chromium.launch.return_value.new_context.return_value.new_page.return_value
        page.evaluate.return_value = (650, 300)
        page.pdf.return_value = b"%PDF-page"
        with patch("playwright.sync_api.sync_playwright", manager), \
             patch("stronghold.report_browser.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ReportBrowserError, "没有 pdfunite"):
                render_report_pdf(["<head></head>", "<head></head>"])
        page.evaluate.return_value = (650, 2701)
        with patch("playwright.sync_api.sync_playwright", manager):
            with self.assertRaises(ReportPageTooTall):
                render_report_pdf(["<head></head>"])

    def test_native_pdfunite_merges_all_pages(self):
        if not Path("/usr/bin/pdfunite").is_file() or not shutil.which("pdfinfo"):
            self.skipTest("pdfunite or pdfinfo is unavailable")
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            files = []
            for index in range(3):
                path = directory / f"part-{index}.pdf"
                Image.new("RGB", (20, 10 + 10 * index), "white").save(path, "PDF")
                files.append(path)
            output = directory / "output.pdf"
            with patch("stronghold.report_browser.REPORT_MAX_PAGES", 2):
                output.write_bytes(_merge_pdf_files(files, directory))
            info = subprocess.run(["pdfinfo", str(output)], check=True, capture_output=True, text=True).stdout
        self.assertRegex(info, r"(?m)^Pages:\s+3\s*$")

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
