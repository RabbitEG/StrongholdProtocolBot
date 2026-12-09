import unittest

from stronghold.group_commands import GroupCommand, help_card, parse_group_command, usage_for
from stronghold.report_html import report_html_pages


class GroupCommandsTest(unittest.TestCase):
    def test_only_an_explicit_leading_command_is_accepted(self):
        for text in ("", "帮我算伤害", "问的时候要打 /ask", "/ask伤害", "/unknown"):
            with self.subTest(text=text):
                self.assertIsNone(parse_group_command(text))
        self.assertEqual(parse_group_command("　/ASK　打哪一头\n先开技？ "), GroupCommand("ask", "打哪一头\n先开技？"))
        self.assertEqual(parse_group_command("/ask"), GroupCommand("invalid", "/ask"))
        self.assertEqual(parse_group_command("/status"), GroupCommand("status"))
        self.assertEqual(parse_group_command("/new"), GroupCommand("new"))
        self.assertEqual(parse_group_command("/new 另一局"), GroupCommand("invalid", "/new"))
        self.assertEqual(parse_group_command("/sessions"), GroupCommand("sessions"))
        self.assertEqual(parse_group_command("/sessions #3"), GroupCommand("sessions", "3"))
        self.assertEqual(parse_group_command("/resume #1"), GroupCommand("resume", "1"))
        self.assertEqual(parse_group_command("/resume 0"), GroupCommand("invalid", "/resume"))
        self.assertEqual(parse_group_command("/config"), GroupCommand("config"))
        self.assertEqual(parse_group_command("/config workers 32"), GroupCommand("config_set", "workers 32"))
        self.assertEqual(parse_group_command("/config model"), GroupCommand("invalid", "/config"))

    def test_memory_routes_require_exact_subcommands_and_ids(self):
        self.assertEqual(parse_group_command("/memory 精准狙击镜的实测条件"),
                         GroupCommand("memory_add", "精准狙击镜的实测条件"))
        self.assertEqual(parse_group_command("/memory list"), GroupCommand("memory_list"))
        self.assertEqual(parse_group_command("/memory list #256"), GroupCommand("memory_list", "#256"))
        self.assertEqual(parse_group_command("/memory forget 256"), GroupCommand("memory_forget", "256"))
        self.assertEqual(parse_group_command("/memory forget #256"), GroupCommand("memory_forget", "256"))
        for text in ("/memory", "/memory forget", "/memory forget ２５６", "/memory forget #0"):
            with self.subTest(text=text):
                result = parse_group_command(text)
                self.assertEqual(result.name, "invalid")
                self.assertIn("@Bot", usage_for(result.argument))

    def test_help_is_a_single_branded_html_card(self):
        [html] = report_html_pages(*help_card(), "")
        for command in ("/ask", "/memory", "/memory list", "/memory forget", "/new", "/sessions", "/resume",
                        "/config", "/status", "/help"):
            self.assertIn(command, html)
        self.assertIn("卫戍协议数值计算bot", html)
        self.assertIn("made by 光绫", html)
        self.assertIn("群内问答与保存的知识会长期存储", html)
