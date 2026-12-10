import unittest

from stronghold.group_commands import (
    COMMAND_REGISTRY, COMMAND_SCHEMES, COMMAND_USAGE, HELP_TOPICS, CommandAccess,
    GroupCommand, command_scheme, parse_group_command, usage_for,
)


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

    def test_feedback_preserves_the_comment_and_accepts_an_optional_answer_id(self):
        self.assertEqual(parse_group_command("/feedback 少算了普攻\n也没比较三个目标"),
                         GroupCommand("feedback", "少算了普攻\n也没比较三个目标"))
        self.assertEqual(parse_group_command("/feedback #002 需要补充对照组"),
                         GroupCommand("feedback", "需要补充对照组", 2))
        for text in ("/feedback", "/feedback #5", "/feedback #0 评价", "/feedback #２ 评价"):
            with self.subTest(text=text):
                self.assertEqual(parse_group_command(text), GroupCommand("invalid", "/feedback"))

    def test_scheme_parses_only_its_prefix_and_preserves_id_arguments(self):
        for scheme in COMMAND_SCHEMES.values():
            with self.subTest(scheme=scheme.name):
                prefix = scheme.prefix
                other = "/" if prefix == "#" else "#"
                self.assertIsNone(parse_group_command(f"{other}ask 帮我算一下", scheme))
                self.assertIsNone(parse_group_command(f"今天有人问 {prefix}ask 是什么", scheme))
                self.assertEqual(
                    parse_group_command(f"{prefix}ASK 帮我算一下", scheme), GroupCommand("ask", "帮我算一下"),
                )
                self.assertEqual(
                    parse_group_command(f"{prefix}feedback #7 少算了普攻", scheme), GroupCommand("feedback", "少算了普攻", 7),
                )
                self.assertEqual(
                    parse_group_command(f"{prefix}memory forget #12", scheme), GroupCommand("memory_forget", "12"),
                )
                self.assertEqual(
                    parse_group_command(f"{prefix}sessions #3", scheme), GroupCommand("sessions", "3"),
                )

    def test_scheme_used_in_usage_preserves_feedback_validation(self):
        scheme = command_scheme("HASH_DIRECT")
        command = parse_group_command("#feedback #7", scheme)
        self.assertTrue(command.is_feedback)
        self.assertIn("#feedback -id 答复编号 评价内容", usage_for(command.argument, scheme))
        self.assertNotIn("@Bot", usage_for(command.argument, scheme))
        mention_scheme = command_scheme("hash_mention")
        self.assertEqual(mention_scheme.render("/memory forget #12"), "@Bot #memory forget #12")
        with self.assertRaisesRegex(ValueError, "slash_direct"):
            command_scheme("typo")

    def test_help_topic_syntax_comes_from_the_registry_for_all_schemes(self):
        self.assertEqual(COMMAND_USAGE["/help"], ("/help", *(f"/help -{topic}" for topic in HELP_TOPICS)))
        for scheme in COMMAND_SCHEMES.values():
            for topic in ("", *HELP_TOPICS):
                with self.subTest(scheme=scheme.name, topic=topic):
                    command = parse_group_command(f"{scheme.prefix}HELP {topic.upper()}", scheme)
                    self.assertEqual(command, GroupCommand("help", topic))
                    self.assertTrue(command.is_help)
                    if topic:
                        self.assertEqual(parse_group_command(f"{scheme.prefix}help -{topic}", scheme), command)
            invalid = parse_group_command(f"{scheme.prefix}help admin extra", scheme)
            self.assertEqual(invalid, GroupCommand("invalid", "/help"))
            self.assertTrue(invalid.is_help)
            for syntax in COMMAND_USAGE["/help"]:
                self.assertIn(scheme.render(syntax), usage_for("/help", scheme))

    def test_ask_strips_only_the_explicit_reasoning_option(self):
        expected = GroupCommand("ask", "雅雅 S3\n再比较 S2", reasoning_effort="high")
        for text in ("/ask -reason high 雅雅 S3\n再比较 S2", "/ask 雅雅 S3\n再比较 S2 --reasoning=HIGH"):
            self.assertEqual(parse_group_command(text), expected)
        self.assertEqual(parse_group_command("/ask -- 怎样使用 -reason high？").argument, "怎样使用 -reason high？")
        for text in ("/ask 雅雅 -reason", "/ask -reason high", "/ask -reason high 雅雅 -reason max"):
            self.assertEqual(parse_group_command(text), GroupCommand("invalid", "/ask"))

    def test_named_management_flags_and_alias_commands(self):
        commands = {
            "/config -reasoning high": GroupCommand("config_set", "reasoning high"),
            "/memory -list -id 42": GroupCommand("memory_list", "#42"),
            "/sessions -before 7": GroupCommand("sessions", "7"),
            "/resume -id #2": GroupCommand("resume", "2"),
            "/feedback 少算了普攻 -id 7": GroupCommand("feedback", "少算了普攻", 7),
            "/alias 雅雅": GroupCommand("alias_list", "雅雅"),
            "/alias -set 雅雅 霍尔海雅": GroupCommand("alias_set", "雅雅 霍尔海雅"),
            "/aliasset 雅雅 霍尔海雅": GroupCommand("alias_set", "雅雅 霍尔海雅"),
            "/aliasset -group 雅雅 霍尔海雅": GroupCommand("alias_group_set", "雅雅 霍尔海雅"),
            "/alias -set -group 雅雅 霍尔海雅": GroupCommand("alias_group_set", "雅雅 霍尔海雅"),
            "/alias -del -group 雅雅": GroupCommand("alias_group_delete", "雅雅"),
            "/alias 雅雅 -set 霍尔海雅": GroupCommand("alias_set", "雅雅 霍尔海雅"),
            "/alias -del 雅雅": GroupCommand("alias_delete", "雅雅"),
            "/yes": GroupCommand("alias_confirm"),
            "/yes 2": GroupCommand("alias_confirm", "2"),
            "/no": GroupCommand("alias_cancel"),
        }
        for scheme in COMMAND_SCHEMES.values():
            for command, expected in commands.items():
                self.assertEqual(parse_group_command(scheme.prefix + command[1:], scheme), expected)

    def test_management_commands_have_separate_access_labels(self):
        self.assertEqual(COMMAND_REGISTRY["/ask"].access, CommandAccess.PLAYER)
        self.assertEqual(COMMAND_REGISTRY["/config"].access, CommandAccess.CONFIG)
        self.assertEqual(COMMAND_REGISTRY["/new"].access, CommandAccess.SESSION)
        self.assertEqual(COMMAND_REGISTRY["/resume"].access, CommandAccess.SESSION)
        self.assertEqual(COMMAND_REGISTRY["/memory forget"].access, CommandAccess.NOTE)
        self.assertIn("群友均可查看", COMMAND_REGISTRY["/config"].permission)
        self.assertIn("投稿人", COMMAND_REGISTRY["/memory forget"].permission)
