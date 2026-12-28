import unittest

from stronghold.group_commands import COMMAND_REGISTRY, COMMAND_SCHEMES, HELP_TOPICS, parse_group_command
from stronghold.group_help import help_card, help_text
from stronghold.runtime_config import CONFIG_OPTIONS, MODEL_PRESETS
from stronghold.usage import model_display_name


class GroupHelpTest(unittest.TestCase):
    def test_ask_guide_explains_automatic_and_manual_progress(self):
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme, topic="ask")
            self.assertIn(scheme.render("/status -task T82"), guide)
            self.assertIn(scheme.render("/cancel T82"), guide)
            self.assertIn("按消息发送时间排队", guide)
            self.assertIn("排队时先收到排队提示，不再另发开始确认", guide)
            self.assertIn("引用原提问或确认消息", guide)
            self.assertIn("群内戳一戳 Bot", guide)
            self.assertIn("每 3 分钟自动报告一次进度", guide)
            self.assertIn("没有自己的任务时可查看共享题目、进度与已知开销", guide)
            self.assertIn("没有在途任务时提示空闲", guide)
            self.assertNotIn("生成进度摘要", guide)

    def test_task_page_and_aliases_are_discoverable_and_executable(self):
        for scheme in COMMAND_SCHEMES.values():
            home = help_text(scheme)
            for syntax in ("/cancel", "/help -task", "/help -ask", "/help -feedback"):
                self.assertIn(scheme.render(syntax), home)
            for alias in ("cancel", "-cancel", "task", "-task", "queue", "status", "resend"):
                cmd = parse_group_command(f"{scheme.prefix}help {alias}", scheme)
                self.assertEqual((cmd.name, cmd.argument), ("help", "task"))
            title, intro, blocks = help_card(scheme, topic="task")
            self.assertIn("消息发送时间", intro)
            self.assertIn("指定账号", help_card(scheme, topic="task", restricted=True)[1])
            for row in blocks[0]["rows"]:
                cmd = parse_group_command(row["command"].removeprefix("@Bot "), scheme)
                self.assertNotEqual(cmd.name, "invalid")
            self.assertIn(scheme.render("/cancel T82"), help_text(scheme, topic="task"))

    def test_task_help_uses_each_scheme_and_explains_reply_lookup(self):
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme, topic="session")
            for syntax in ("/status -task", "/status -task T82", "/resume -task", "/resume -task T82",
                           "/resend -task", "/resend -task T82"):
                self.assertIn(scheme.render(syntax), guide)
            self.assertIn("引用任务的提问、开始处理消息或答复", guide)
            self.assertIn("本人任务", guide)

    def test_quick_card_prioritizes_examples_and_player_commands_in_all_schemes(self):
        player_commands = ("/ban", "/feedback", "/memory", "/memory -list", "/status", "/cancel")
        for scheme in COMMAND_SCHEMES.values():
            with self.subTest(scheme=scheme.name):
                title, intro, blocks = help_card(scheme)
                self.assertEqual(title, "快速入门")
                self.assertEqual(bool(intro), scheme.requires_mention)
                self.assertEqual([block["kind"] for block in blocks], ["hero", "examples", "commands", "navigation", "meta"])
                self.assertEqual([row["command"] for row in blocks[2]["rows"]], [scheme.render(key) for key in player_commands])
                self.assertEqual(len(blocks[1]["rows"]), 4)
                self.assertIn("国服干员卡", [r["category"] for r in blocks[1]["rows"]])
                self.assertIn("练度对比", help_text(scheme, topic="ask"))
                for row in blocks[1]["rows"]:
                    example = parse_group_command(row["command"].removeprefix("@Bot "), scheme)
                    self.assertEqual(example.name, "ask")
                    self.assertTrue(example.argument)
                for row in blocks[3]["rows"]:
                    link = parse_group_command(row["command"].removeprefix("@Bot "), scheme)
                    self.assertEqual(link.name, "help")
                    self.assertIn(link.argument, HELP_TOPICS)
                plain = help_text(scheme)
                self.assertIn(f"{scheme.prefix}follow", plain)
                self.assertIn(f"{scheme.prefix}ask -new", plain)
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

    def test_config_guide_has_preset_names_and_save_instructions(self):
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme, topic="config")
            self.assertIn(scheme.render("/help -config"), help_text(scheme))
            for phrase in (scheme.render("/config model"), scheme.render("/help -admin"), "返回", "取消", "保存"):
                self.assertIn(phrase, guide)
            for choices in MODEL_PRESETS.values():
                for model in choices:
                    self.assertIn(model, guide)
                    self.assertIn(model_display_name(model), guide)

    def test_full_reference_and_admin_page_use_same_config_registry(self):
        for scheme in COMMAND_SCHEMES.values():
            admin = help_text(scheme, topic="admin")
            full = help_text(scheme, topic="all")
            for guide in (admin, full):
                self.assertIn(scheme.render("/config openai/gpt/6.2/sol/high"), guide)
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
            self.assertIn(scheme.render("/config -image_limit 2"), admin)
            self.assertIn("超过这个页数或图片合计超过 4 MiB 时发 PDF 群文件", admin)
