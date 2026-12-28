import unittest

from stronghold.group_commands import (
    COMMAND_REGISTRY, COMMAND_SCHEMES, COMMAND_USAGE, HELP_TOPICS, CommandAccess,
    GroupCommand, command_scheme, parse_group_command, usage_for,
)


class GroupCommandsTest(unittest.TestCase):
    def test_appendix_page_is_scoped_to_an_edition_or_reply(self):
        self.assertEqual(parse_group_command("/appendix -task t28 -v 1 -p 2"),
                         GroupCommand("task_appendix", "T28", 1, appendix_page=2))
        self.assertEqual(parse_group_command("#appendix -p 3", command_scheme("hash_direct")),
                         GroupCommand("task_appendix", appendix_page=3))
        self.assertEqual(parse_group_command("/appendix -v 2"), GroupCommand("task_appendix", "", 2))
        for bad in ("0", "-1", "1.5", "2 -p 1", "1000000000"):
            self.assertEqual(parse_group_command("/appendix -p " + bad), GroupCommand("invalid", "/appendix"))

    def test_cancel_targets_and_invalid_ids(self):
        self.assertEqual(parse_group_command("/cancel"), GroupCommand("task_cancel"))
        for text in ("/cancel t82", "/cancel -task T82", "/cancel --task T082"):
            self.assertEqual(parse_group_command(text), GroupCommand("task_cancel", "T82"))
        for text in ("/cancel T0", "/cancel all", "/cancel T1 T2", "/cancel T9999999999999999999"):
            self.assertEqual(parse_group_command(text), GroupCommand("invalid", "/cancel"))

    def test_only_an_explicit_leading_command_is_accepted(self):
        for text in ("", "帮我算伤害", "问的时候要打 /ask", "/unknown"):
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
        self.assertEqual(parse_group_command("/config model"), GroupCommand("config_choice", "model"))
        self.assertEqual(parse_group_command("/config -reasoning"), GroupCommand("config_choice", "reasoning"))
        self.assertEqual(parse_group_command("/config 1"), GroupCommand("config_choice", "1"))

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

    def test_explicit_question_modes(self):
        for scheme in COMMAND_SCHEMES.values():
            def parse(t):
                return parse_group_command(scheme.prefix + t, scheme)
            for text in ("follow 那换成 400 呢", "follow那换成 400 呢"):
                self.assertEqual(parse(text + " -reason high"),
                                 GroupCommand("ask", "那换成 400 呢", reasoning_effort="high", context_mode="follow"))
            self.assertEqual(parse("ask -new 雪猎 -citations off"),
                             GroupCommand("ask", "雪猎", ask_options=(("citations","off"),), context_mode="fresh"))
            self.assertEqual(parse("ask -- -new 雪猎"), GroupCommand("ask", "-new 雪猎"))
            for invalid in ("follow", "follow -new 问题", "ask -new", "ask -new -new 问题"):
                self.assertEqual(parse(invalid).name, "invalid")

    def test_ask_strips_only_the_explicit_reasoning_option(self):
        expected = GroupCommand("ask", "雅雅 S3\n再比较 S2", reasoning_effort="high")
        for text in ("/ask -reason high 雅雅 S3\n再比较 S2", "/ask 雅雅 S3\n再比较 S2 --reasoning=HIGH"):
            self.assertEqual(parse_group_command(text), expected)
        self.assertEqual(parse_group_command("/ask -- 怎样使用 -reason high？").argument, "怎样使用 -reason high？")
        for text in ("/ask 雅雅 -reason", "/ask -reason high", "/ask -reason high 雅雅 -reason max"):
            self.assertEqual(parse_group_command(text), GroupCommand("invalid", "/ask"))

    def test_ask_accepts_chinese_without_a_separator_for_every_scheme(self):
        question = "假设华法琳开技能后叠几层？\n还要比较上限"
        for scheme in COMMAND_SCHEMES.values():
            with self.subTest(scheme=scheme.name):
                prefix = scheme.prefix
                self.assertEqual(parse_group_command(f"{prefix}ask{question}", scheme), GroupCommand("ask", question))
                self.assertEqual(parse_group_command(f"　{prefix}ASK伤害 -reason HIGH", scheme),
                                 GroupCommand("ask", "伤害", reasoning_effort="high"))
                for suffix in ("abc", "1", "_hello", "-reason high 问题"):
                    self.assertIsNone(parse_group_command(f"{prefix}ask{suffix}", scheme))
                for command in ("help帮助", "config修改", "feedback反馈", "memory内容", "new讨论"):
                    self.assertIsNone(parse_group_command(f"{prefix}{command}", scheme))
                self.assertEqual(scheme.requires_mention, scheme.name.endswith("_mention"))

    def test_named_management_flags_and_alias_commands(self):
        commands = {
            "/config -reasoning high": GroupCommand("config_set", "reasoning high"),
            "/config -image_limit 2": GroupCommand("config_set", "image_limit 2"),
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

    def test_task_commands_are_distinct_from_discussion_commands_for_every_scheme(self):
        for scheme in COMMAND_SCHEMES.values():
            for command, name in (("status", "task_status"), ("resume", "task_resume"),
                                  ("resend", "task_resend")):
                for flag in ("-task", "--task"):
                    with self.subTest(scheme=scheme.name, command=command, flag=flag):
                        self.assertEqual(parse_group_command(f"{scheme.prefix}{command} {flag}", scheme),
                                         GroupCommand(name))
                        self.assertEqual(parse_group_command(f"{scheme.prefix}{command} {flag} t82", scheme),
                                         GroupCommand(name, "T82"))
                        self.assertEqual(parse_group_command(
                            f"{scheme.prefix}{command} {flag} T9223372036854775807", scheme),
                            GroupCommand(name, "T9223372036854775807"))
                        for bad in ("T0", "T9223372036854775808", "T82 extra", "82", "T-1"):
                            self.assertEqual(parse_group_command(f"{scheme.prefix}{command} {flag} {bad}", scheme),
                                             GroupCommand("invalid", f"/{command}" + (" task" if command != "resend" else "")))
            self.assertEqual(parse_group_command(f"{scheme.prefix}resume -id 2", scheme), GroupCommand("resume", "2"))
            self.assertEqual(parse_group_command(f"{scheme.prefix}status", scheme), GroupCommand("status"))
            self.assertEqual(parse_group_command(f"{scheme.prefix}resend", scheme), GroupCommand("invalid", "/resend"))

    def test_management_commands_have_separate_access_labels(self):
        self.assertEqual(COMMAND_REGISTRY["/ask"].access, CommandAccess.PLAYER)
        self.assertEqual(COMMAND_REGISTRY["/config"].access, CommandAccess.CONFIG)
        self.assertEqual(COMMAND_REGISTRY["/new"].access, CommandAccess.SESSION)
        self.assertEqual(COMMAND_REGISTRY["/resume"].access, CommandAccess.SESSION)
        self.assertEqual(COMMAND_REGISTRY["/memory forget"].access, CommandAccess.NOTE)
        self.assertIn("群友均可查看", COMMAND_REGISTRY["/config"].permission)
        self.assertIn("投稿人", COMMAND_REGISTRY["/memory forget"].permission)
