"""Browser integration on a project subpath. Set WEB_RUNTIME_TEST=1 to use the Pyodide CDN."""
from functools import partial
from hashlib import sha256
from io import BytesIO

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from PIL import Image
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

    def test_optional_avatars_on_subpath(self):
        p = self.page
        self.assertFalse(p.evaluate("performance.getEntriesByType('resource').some(e => /checksums|\\.png$/.test(e.name))"))
        p.fill("#search", "鲨鲨")
        match = p.locator(".operator-result").filter(has_text="幽灵鲨").first
        self.assertEqual(match.locator(".op-avatar").get_attribute("data-operator"), "char_143_ghost")
        self.assertEqual(match.locator("svg").first.get_attribute("viewBox"), "0 0 24 24")
        match.click()
        p.wait_for_selector(".roster-detail .op-avatar")
        p.get_by_label("搜索干员").fill("空弦")
        self.assertNotIn("幽灵鲨", p.inner_text(".roster-detail"))
        card = p.locator(".roster-card").first
        card.press("Enter")
        self.assertEqual(card.get_attribute("aria-pressed"), "true")
        self.assertTrue(card.evaluate("el => document.activeElement === el"))
        p.get_by_role("button", name="☆ 收藏").click()
        p.get_by_placeholder("给这位干员起个本地别名").fill("弓手甲")
        p.get_by_role("button", name="保存别名").click()
        p.get_by_label("搜索干员").fill("弓手甲")
        self.assertEqual(card.locator(".op-avatar").get_attribute("data-operator"), "char_332_archet")
        self.assertEqual(card.locator(".op-avatar").get_attribute("aria-hidden"), "true")
        self.assertIn("空弦", card.inner_text())

        # Replace only the test server's checksum response. No game art is shipped.
        stream = BytesIO()
        Image.new("RGB", (180, 180), "#702c8c").save(stream, format="PNG")
        content = stream.getvalue()
        hashes = {"char_332_archet": sha256(content).hexdigest(), "char_430_fartth": "0" * 64}
        p.route(self.url + "data/avatar-checksums.json", lambda route: route.fulfill(json=hashes))
        p.get_by_role("button", name="本地头像").click()
        upload = p.locator(".avatar-pack input")
        def png(name, data):
            return {"name": name + ".png", "mimeType": "image/png", "buffer": data}
        upload.set_input_files([png("char_332_archet", content), png("char_430_fartth", content),
                                png("char_113_cqbw", b"x" * 131073), png("unlisted", b"bad")])
        p.get_by_text("已加载 1 张。3 个文件", exact=False).wait_for()
        p.keyboard.press("Escape")
        p.wait_for_selector(".roster-card img.ready")
        self.assertTrue(card.locator("img").get_attribute("src").startswith("blob:"))
        self.assertEqual(card.locator("img").get_attribute("loading"), "lazy")
        p.get_by_label("搜索干员").fill("远牙")
        self.assertEqual(card.locator("img").count(), 0)
        self.assertEqual(card.locator(".op-avatar svg").count(), 1)
        p.get_by_label("搜索干员").fill("空弦")
        p.wait_for_selector(".roster-card img.ready")
        p.evaluate("document.querySelector('.roster-card img').dispatchEvent(new Event('error'))")
        self.assertEqual(card.locator("img").count(), 0)
        self.assertEqual(card.locator(".op-avatar svg").count(), 1)
        p.click("#guide")
        url = self.url + "data/avatar-checksums.json"
        p.route(url, lambda route: route.abort(), times=1)
        upload.set_input_files(png("char_332_archet", content))
        p.get_by_text("已加载 1 张。未能核验", exact=False).wait_for()
        # Reopen while hashing. Clear must also cancel the old import.
        p.evaluate("""() => {
            const digest = crypto.subtle.digest.bind(crypto.subtle)
            crypto.subtle.digest = (...args) => new Promise(done => {
                window.finishDigest = async () => done(await digest(...args))
            })
        }""")
        upload.set_input_files(png("char_332_archet", content))
        p.wait_for_function("typeof window.finishDigest === 'function'")
        p.keyboard.press("Escape")
        p.click("#guide")
        self.assertIn("正在核对", p.inner_text(".avatar-pack [role=status]"))
        p.locator(".avatar-pack button").last.click()
        p.evaluate("finishDigest()")
        self.assertIn("当前使用职业图标", p.inner_text(".avatar-pack [role=status]"))
        p.keyboard.press("Escape")
        self.assertEqual(p.locator(".op-avatar img").count(), 0)

    def test_keyboard_focus_after_roster_changes(self):
        page, url = self.page, self.url
        page.goto(url + '#operators', wait_until='networkidle')
        page.locator('.roster-card').first.press('Enter')
        page.get_by_role('button', name='☆ 收藏').press('Enter')
        self.assertTrue(page.get_by_role('button', name='★ 已收藏').evaluate('(e) => document.activeElement === e'))
        page.get_by_text('只看收藏', exact=True).click()
        page.get_by_role('button', name='★ 已收藏').press('Enter')
        self.assertTrue(page.get_by_label('搜索干员').evaluate('(e) => document.activeElement === e'))

        page.goto(url + '#teams')
        for team in ('甲队', '乙队'):
            page.get_by_label('队伍名称').fill(team)
            page.get_by_label('添加干员').fill('空弦')
            page.get_by_label('添加干员').press('Enter')
            page.get_by_role('button', name='保存队伍').click()
            page.get_by_role('button', name='新建', exact=True).click()
        page.get_by_role('button', name='甲队 · 1 人').press('Enter')
        self.assertTrue(page.get_by_role('button', name='甲队 · 1 人').evaluate('(e) => document.activeElement === e'))
        page.locator('.roster-team-entry').first.get_by_role('button', name='删除').press('Enter')
        self.assertTrue(page.get_by_role('button', name='乙队 · 1 人').evaluate('(e) => document.activeElement === e'))
        page.locator('.roster-team-entry').first.get_by_role('button', name='删除').press('Enter')
        self.assertTrue(page.get_by_role('button', name='新建', exact=True).evaluate('(e) => document.activeElement === e'))

    def test_identities_and_ambiguous_fields(self):
        ids = self.page.evaluate("""async () => {
          const { avatar } = await import('./avatars.js')
          const id = (name, opts) => avatar(name, 28, opts).dataset?.operator ?? null
          return [id('空弦'), id('远牙'), id('W'), id('鲨鲨'), id('归鲨'), id('异拉'), id('拉狗'),
                  id('阿米娅'), id('阿米娅', {pool:false}), id('剑兔'), id('Sharp'),
                  id('Sharp', {charId:'char_508_aguard'}), id('W', {charId:'../bad'}),
                  id('<img src=x onerror=alert(1)>'), id('想用空弦和远牙')]
        }""")
        self.assertEqual(ids[:3], ["char_332_archet", "char_430_fartth", "char_113_cqbw"])
        self.assertEqual(len(set(ids[:10])), 10)
        self.assertEqual(ids[7:10], ["char_1037_amiya3", "char_002_amiya", "char_1001_amiya2"])
        self.assertEqual(ids[10:], [None, "char_508_aguard", None, None, None])

    def test_mobile_and_desktop_team_ban_shop(self):
        p = self.page
        p.goto(self.url + "#teams")
        p.get_by_label("队伍名称").fill("本地队伍")
        for name in ("空弦", "远牙", "W"):
            p.get_by_label("添加干员").fill(name)
            p.get_by_label("添加干员").press("Enter")
        p.get_by_role("button", name="移除W", exact=True).click()
        self.assertIn("狙击 2 人", p.inner_text(".roster-team-summary"))
        p.get_by_role("button", name="保存队伍").click()
        p.reload()
        p.get_by_role("button", name="移除空弦", exact=True).wait_for()
        self.assertEqual(p.locator(".roster-selected .op-avatar").count(), 2)
        p.emulate_media(media="print")
        self.assertTrue(p.locator(".roster-selected .op-avatar").first.is_visible())
        p.emulate_media(media="screen")
        for width in (320, 390, 1440):
            p.set_viewport_size({"width": width, "height": 880})
            p.goto(self.url + "#ban")
            p.fill("#ban-code-input", "MATK")
            p.press("#ban-code-input", "Enter")
            p.select_option("[data-tier]", "4")
            self.assertEqual(p.locator(".ban-roster-list .op-avatar").count(), 14)
            self.assertLessEqual(p.evaluate("document.body.scrollWidth"), width)
            p.goto(self.url + "#shop")
            p.wait_for_selector(".shop-metrics")
            self.assertIn("59.53%", p.inner_text(".shop-metrics"))
            p.select_option('[data-shop="operator"]', label="远牙")
            self.assertEqual(p.locator(".shop-target .op-avatar").get_attribute("data-operator"), "char_430_fartth")
            self.assertIn("55.21%", p.inner_text(".shop-metrics"))
            self.assertEqual(p.locator(".shop-income dt").all_text_contents(),
                             [f"{i} 轮" for i in range(1, 8)] + ["8–15 轮"])
            self.assertEqual(p.locator(".shop-income dd").all_text_contents(), list(map(str, range(4, 12))))
            self.assertTrue(p.locator(".shop-income").evaluate("el => el.scrollWidth <= el.clientWidth"))
            self.assertLessEqual(p.evaluate("document.body.scrollWidth"), width)
            self.assertTrue(p.evaluate("""Array.from(document.querySelectorAll('.shop-metrics strong'))
                                        .every(e => e.scrollWidth <= e.parentElement.clientWidth)"""))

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
