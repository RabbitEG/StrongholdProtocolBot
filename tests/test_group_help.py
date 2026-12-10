import unittest

from stronghold.group_commands import COMMAND_REGISTRY, COMMAND_SCHEMES, HELP_TOPICS, parse_group_command
from stronghold.group_help import help_card, help_text
from stronghold.runtime_config import CONFIG_OPTIONS


class GroupHelpTest(unittest.TestCase):
    def test_quick_card_prioritizes_examples_and_player_commands_in_all_schemes(self):
        player_commands = ("/ask", "/feedback", "/memory", "/memory -list", "/status")
        for scheme in COMMAND_SCHEMES.values():
            with self.subTest(scheme=scheme.name):
                title, intro, blocks = help_card(scheme)
                self.assertEqual(title, "快速入门")
                self.assertEqual(bool(intro), scheme.requires_mention)
                self.assertEqual([block["kind"] for block in blocks], ["hero", "examples", "commands", "navigation", "meta"])
                self.assertEqual([row["command"] for row in blocks[2]["rows"]], [scheme.render(key) for key in player_commands])
                self.assertEqual(len(blocks[1]["rows"]), 4)
                for row in blocks[1]["rows"]:
                    example = parse_group_command(row["command"].removeprefix("@Bot "), scheme)
                    self.assertEqual(example.name, "ask")
                    self.assertTrue(example.argument)
                for row in blocks[3]["rows"]:
                    link = parse_group_command(row["command"].removeprefix("@Bot "), scheme)
                    self.assertEqual(link.name, "help")
                    self.assertIn(link.argument, HELP_TOPICS)
                plain = help_text(scheme)
                self.assertIn(f"{scheme.prefix}aliasset", plain)
                self.assertIn("规程序列Ⅰ · 终极模拟 · 满练度", plain)
                self.assertNotIn(scheme.render("/config"), plain)
                self.assertNotIn(scheme.render("/new"), plain)

    def test_alias_guide_exposes_scopes_and_supported_commands(self):
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme, topic="alias")
            for command in (
                "/aliasset 简称 目标名称", "/aliasset -group 简称 目标名称",
                "/alias -set 简称 目标名称", "/alias -set -group 简称 目标名称",
                "/alias -del 简称", "/alias -del -group 简称",
            ):
                self.assertIn(scheme.render(command), guide)
            self.assertIn("设置全局别名", guide)
            self.assertIn("本群别名优先", guide)

    def test_topic_pages_use_the_commands_and_permissions_of_their_section(self):
        scheme = COMMAND_SCHEMES["hash_mention"]
        for topic, title in HELP_TOPICS.items():
            with self.subTest(topic=topic):
                page_title, _, blocks = help_card(scheme, topic=topic)
                self.assertEqual(page_title, title)
                self.assertEqual(blocks[-1]["rows"][0]["command"], scheme.render("/help"))
                self.assertFalse(any(block.get("title") == page_title for block in blocks))
                plain = help_text(scheme, topic=topic)
                for spec in COMMAND_REGISTRY.values():
                    if topic != "all" and spec.topic != topic:
                        continue
                    for syntax in spec.forms:
                        self.assertIn(scheme.render(syntax), plain)
                    if spec.permission:
                        self.assertIn(spec.permission, plain)

    def test_full_reference_and_admin_page_use_same_config_registry(self):
        for scheme in COMMAND_SCHEMES.values():
            admin = help_text(scheme, topic="admin")
            full = help_text(scheme, topic="all")
            self.assertIn(f"{scheme.name}（当前）", admin)
            for option_name, option in CONFIG_OPTIONS.items():
                with self.subTest(scheme=scheme.name, option=option_name):
                    command = scheme.render(f"/config -{option_name} {option.example}")
                    for guide in (admin, full):
                        self.assertIn(command, guide)
                        self.assertIn(option.value_hint, guide)
                        self.assertIn(option.default, guide)
            for name in COMMAND_SCHEMES:
                self.assertIn(name, admin)
                self.assertIn(name, full)
