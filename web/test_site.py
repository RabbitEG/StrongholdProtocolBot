"""Browser integration on a project subpath. Set WEB_RUNTIME_TEST=1 to use the Pyodide CDN."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from playwright.sync_api import sync_playwright


class Static(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class SiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        site = Path(work.name) / "StrongholdProtocolBot"
        subprocess.run([sys.executable, str(Path(__file__).with_name("build.py")), "--out", str(site)], check=True)
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Static, directory=work.name))
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{server.server_port}/{site.name}/"
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 390, "height": 844})
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.goto(self.url)
        self.page.wait_for_selector(".tiles")

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def test_navigation(self):
        p = self.page
        p.fill("#search", "鲨鲨")
        p.locator(".search-result").filter(has_text="幽灵鲨").first.click()
        p.wait_for_selector(".roster-detail")
        p.click(".mobile-toggle")
        p.click('nav a[href="#ban"]')
        p.fill("#ban-code-input", "MATK")
        p.press("#ban-code-input", "Enter")
        p.wait_for_selector(".ban-roster-list")
        p.select_option("[data-tier]", "4")
        self.assertEqual(p.locator(".ban-roster-list>div").count(), 14)
        p.click(".mobile-toggle")
        p.click('nav a[href="#shop"]')
        p.wait_for_selector(".shop-metrics")
        self.assertIn("MATK", p.inner_text("#page"))
        self.assertLessEqual(p.evaluate("document.body.scrollWidth"), 390)
        p.set_viewport_size({"width": 1440, "height": 950})
        p.click('nav a[href="#tools"]')
        p.check("#ready-only")
        self.assertEqual(p.locator(".tool-tile").count(), 43)
        p.click('.tool-tile .save-star >> nth=0')
        p.click('nav a[href="#record"]')
        self.assertEqual(p.locator(".tool-tile").count(), 1)

    @unittest.skipUnless(os.getenv("WEB_RUNTIME_TEST") == "1", "requires runtime CDN")
    def test_calculators(self):
        p = self.page
        p.click('a[href="#tools"].inline-link')
        p.check("#ready-only")
        routes = p.locator(".tool-tile a").evaluate_all("els => els.map(e => e.hash)")
        self.assertEqual(len(routes), 43)
        for route in routes:
            with self.subTest(route=route):
                p.goto(self.url + route)
                p.wait_for_selector(".forms-form")
                p.click(".forms-actions button[type=submit]")
                p.wait_for_selector(".forms-raw,.forms-error", timeout=120000)
                self.assertEqual(p.locator(".forms-error").all_inner_texts(), [])
                self.assertLessEqual(p.evaluate("document.body.scrollWidth"), 390)
                if route.endswith("/lookup_ban_pool"):
                    p.get_by_text("算组合概率", exact=True).click()
                    p.click(".forms-actions button[type=submit]")
                    p.wait_for_selector(".forms-summary strong")
                    self.assertIn("14616 / 116424", p.inner_text(".forms-summary"))


if __name__ == "__main__":
    unittest.main()
