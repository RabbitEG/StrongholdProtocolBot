import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from stronghold.group_commands import COMMAND_SCHEMES, HELP_TOPICS
from stronghold.group_help import help_card
from stronghold.help_html import help_html_pages
from stronghold.report_browser import REPORT_WIDTH, ReportBrowserError, render_report_pages


class HelpHTMLTests(unittest.TestCase):
    def test_quick_card_is_one_offline_page_for_every_scheme(self):
        for scheme in COMMAND_SCHEMES.values():
            with self.subTest(scheme=scheme.name):
                [page] = help_html_pages(*help_card(scheme))
                self.assertIn(f"<code>{scheme.render('/ask 问题')}</code>", page)
                self.assertIn(f"<code>{scheme.render('/help -admin')}</code>", page)
                self.assertIn("made by 光绫", page)
                self.assertIn("default-src 'none'", page)
                self.assertNotIn("<footer>", page)
                self.assertNotIn("<h2>管理员配置", page)

    def test_topic_headers_and_permission_rows_are_readable(self):
        scheme = COMMAND_SCHEMES["hash_mention"]
        for topic, title in HELP_TOPICS.items():
            with self.subTest(topic=topic):
                pages = help_html_pages(*help_card(scheme, topic=topic), topic=topic)
                whole = "\n".join(pages)
                self.assertIn(f"<h1>{title}</h1>", whole)
                self.assertIn(f"<code>{scheme.render('/help')}</code>", whole)
                self.assertNotIn("<footer>", whole)
                if topic in ("memory", "session", "admin", "all"):
                    self.assertIn('<p class="permission">权限', whole)
                if topic in ("admin", "all"):
                    self.assertGreater(len(pages), 1)

    def test_alias_page_renders_scoped_commands_for_every_scheme(self):
        for scheme in COMMAND_SCHEMES.values():
            with self.subTest(scheme=scheme.name):
                pages = help_html_pages(*help_card(scheme, topic="alias"), topic="alias")
                whole = "\n".join(pages)
                for syntax in (
                    "/aliasset 简称 目标名称", "/aliasset -group 简称 目标名称",
                    "/alias -set 简称 目标名称", "/alias -set -group 简称 目标名称",
                    "/alias -del 简称", "/alias -del -group 简称",
                ):
                    self.assertIn(f"<code>{scheme.render(syntax)}</code>", whole)
                self.assertIn("本群别名优先", whole)

    def test_large_group_breaks_only_between_complete_rows(self):
        group = {
            "kind": "options", "title": "配置一览", "icon": "admin",
            "rows": [{"command": f"/config option-{index}", "description": "说明\n权限 · 群主"} for index in range(24)],
        }
        with patch("stronghold.help_html.choose_closure_avatar", return_value=b"one") as choose_avatar:
            pages = help_html_pages("配置", "", [group], topic="admin")
        choose_avatar.assert_called_once_with()
        self.assertGreater(len(pages), 1)
        for index, page in enumerate(pages, 1):
            self.assertIn('<img class="closure-avatar" src="data:image/png;base64,b25l" alt="">', page)
            self.assertIn(f"第 {index} / {len(pages)} 页", page)
        self.assertIn("配置一览（续）", pages[1])
        whole = "\n".join(pages)
        for index in range(24):
            self.assertEqual(whole.count(f"<code>/config option-{index}</code>"), 1)
        self.assertEqual(whole.count('<p class="permission">权限 · 群主</p>'), 24)

    def test_card_escapes_inserted_content(self):
        [page] = help_html_pages("<标题>", "<短介绍>", [{
            "kind": "navigation", "title": "<更多>", "rows": [
                {"command": "/help <script>alert(1)</script>", "description": "<说明>"},
            ],
        }])
        self.assertIn("&lt;标题&gt;", page)
        self.assertIn("&lt;说明&gt;", page)
        self.assertNotIn("<script>", page)

    def test_chromium_renders_compact_cards_in_every_scheme(self):
        pages = [help_html_pages(*help_card(scheme))[0] for scheme in COMMAND_SCHEMES.values()]
        try:
            screenshots = render_report_pages(pages)
        except ReportBrowserError as exc:
            cause = str(exc.__cause__ or exc)
            if "Executable doesn't exist" in cause or "未安装 Playwright" in cause:
                self.skipTest("未安装可用于离线截图的 Chromium")
            raise
        self.assertEqual(len(screenshots), len(COMMAND_SCHEMES))
        for screenshot in screenshots:
            with Image.open(BytesIO(screenshot)) as image:
                self.assertEqual(image.width, REPORT_WIDTH * 2)
                self.assertLessEqual(image.height / image.width * 390, 750)
