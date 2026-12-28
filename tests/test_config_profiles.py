import json
import unittest
from pathlib import Path

from stronghold.config_profiles import PROFILES, config_prompt, export_settings, model_profile, parse_config_json, resolve_settings
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command
from stronghold.group_help import help_text
from stronghold.runtime_config import CONFIG_OPTIONS, ConfigError


class ProfileTest(unittest.TestCase):
    def test_readable_prompt_and_help_agree_with_parser(self):
        prompt = config_prompt()
        self.assertEqual(prompt, (Path(__file__).parents[1] / "docs/config-prompt.txt").read_text().strip())
        self.assertIn("使用所选主模型分流", prompt)
        self.assertNotIn("分流和提示", prompt)
        for key in CONFIG_OPTIONS:
            self.assertIn(key, prompt)
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme, topic="config")
            self.assertIn("主模型分流", guide)
            self.assertNotIn("分流和生成提示", guide)
            self.assertNotIn("进度提示跟随供应商", help_text(scheme, topic="admin"))
            for key in PROFILES:
                command = scheme.render(f"/config preset {key}")
                self.assertIn(command, guide)
                self.assertEqual(parse_group_command(command.removeprefix("@Bot "), scheme).name, "config_preset")
            for action in ("export", "import", "apply", "prompt"):
                self.assertIn(scheme.render("/config " + action), guide)
            self.assertIn("-model", help_text(scheme, topic="ask"))
            for topic in ("ask", "config", "admin", "all"):
                page = help_text(scheme, topic=topic)
                self.assertIn("GPT-6.3 Astra High", page)
                self.assertNotIn("luxury", page)
                self.assertNotIn("奢侈", page)
                self.assertIn("astra", page)
                if topic != "ask":
                    self.assertIn(scheme.render("/config astra"), page)
                    self.assertIn(scheme.render("/config personal"), page)

    def test_json_is_order_independent_and_never_accepts_secrets(self):
        raw = '{"thinking":false,"workers":4,"citations":true,"provider":"deepseek","model":"flash"}'
        result = parse_config_json('```json\n' + raw + '\n```', "openai")
        self.assertEqual(result, dict(provider="deepseek", model="deepseek-flash", workers="4",
                                      citations="on", thinking="off"))
        self.assertEqual(result, json.loads(export_settings(dict(result, OPENAI_API_KEY="private", jev_status="private"))))
        for bad in ('[]', '{}', 'null', '{"preset":"openai","thinking":"on"}', '{"model":"bogus"}',
                    '{"citations":"off","citations":"on"}', '{"workers":false}', '{"mode":"private"}',
                    '{"workers":66}', '{"thinking":[]}', '{"OPENAI_API_KEY":"private"}', '{"model":"private"}',
                    '{"preset":"openai","model":"flash"}', '{"provider":"deepseek","reasoning":"low"}'):
            with self.subTest(bad=bad), self.assertRaises(ConfigError) as error:
                parse_config_json(bad, "openai")
            self.assertNotIn("private", str(error.exception))

    def test_model_profiles_and_legacy_json(self):
        self.assertEqual(tuple(PROFILES), ("sol", "deepseek", "astra", "personal"))
        for label in ("astra", "Astra 模式", "luxury", "奢侈", "奢侈模式", "高配"):
            astra = resolve_settings({"preset": label}, "deepseek", ask=True)
            self.assertEqual(astra, dict(provider="openai", model="gpt-6.3-astra", reasoning="high",
                                          tier="default", jev="model", jev_skill_intent="off"))
            self.assertEqual(model_profile(astra), "Astra 模式")
            self.assertEqual(parse_config_json(export_settings(astra), "deepseek"), astra)
        explicit = resolve_settings({"preset": "astra", "reasoning": "max"}, "deepseek", ask=True)
        self.assertEqual(explicit["reasoning"], "max")
        self.assertEqual(resolve_settings({"model":"astra"}, "deepseek")["model"], "gpt-6.3-astra")
        for label in ("sol", "Sol 模式", "openai", "standard"):
            result = parse_config_json(json.dumps({"preset": label}), "deepseek")
            self.assertEqual(result, dict(provider="openai", model="gpt-6.2-sol", reasoning="high", tier="default",
                                          jev="model", jev_skill_intent="off"))
            self.assertEqual(model_profile(result), "Sol 模式")
            self.assertEqual(resolve_settings({"preset": label}, "openai", ask=True), result)
        for label in ("ds", "DeepSeek", "全 DeepSeek", "deepseek全家桶"):
            ds = resolve_settings({"preset": label}, "openai", ask=True)
            self.assertEqual(ds, dict(provider="deepseek", model="deepseek-flash", reasoning="high", thinking="on",
                                      jev="model", jev_skill_intent="off"))
            self.assertEqual(model_profile(ds), "全 DeepSeek")
        self.assertEqual(resolve_settings({"model":"luna"}, "deepseek")["model"], "gpt-6-luna")
        self.assertEqual(model_profile(dict(result, tier="fast")), "自定义")

    def test_personal_preset_uses_astra_high_from_every_provider(self):
        expected = dict(resolve_settings({"preset": "astra"}, "openai"), provider="personal")
        for current in ("openai", "deepseek", "personal"):
            with self.subTest(current=current):
                for name in ("personal", "个人模型"):
                    result = resolve_settings({"preset": name}, current)
                    self.assertEqual(result, expected)
                    self.assertEqual(model_profile(result), "个人模型")
                    self.assertEqual(parse_config_json(export_settings(result), current), expected)
                for scheme in COMMAND_SCHEMES.values():
                    text = scheme.render("/ask -preset personal 问题").removeprefix("@Bot ")
                    command = parse_group_command(text, scheme)
                    self.assertEqual(resolve_settings(dict(command.ask_options), current, ask=True), expected)
                overrides = dict(preset="personal", reasoning="max", tier="fast", model="sol")
                self.assertEqual(resolve_settings(overrides, current, ask=True),
                                 dict(expected, reasoning="max", tier="fast", model="gpt-6.2-sol"))

    def test_explicit_override_after_preset_and_ask_allowlist(self):
        sol = resolve_settings({"preset":"sol","reasoning":"max"}, "openai", ask=True)
        self.assertEqual((sol["model"], sol["reasoning"], sol["tier"]), ("gpt-6.2-sol","max","default"))
        ds = resolve_settings({"reasoning":"max","preset":"ds"}, "openai", ask=True)
        self.assertEqual((ds["provider"], ds["thinking"], ds["reasoning"]), ("deepseek","on","max"))
        for key in ("workers","mode","command_scheme","jev","jev_skill_intent","image_limit"):
            with self.assertRaises(ConfigError):
                resolve_settings({key: CONFIG_OPTIONS[key].example}, "openai", ask=True)
        self.assertEqual(resolve_settings({"model":"terra"}, "deepseek", ask=True)["provider"], "openai")

    def test_single_question_flags_do_not_consume_a_literal_suffix_or_question(self):
        cmd = parse_group_command("/ask -preset openai 空弦\n伤害如何 -model terra --reason=high -- -tier fast")
        self.assertEqual(cmd.argument, "空弦\n伤害如何 -tier fast")
        self.assertEqual(dict(cmd.ask_options), dict(preset="openai", model="terra"))
        self.assertEqual(cmd.reasoning_effort, "high")
        for text in ("/ask -model sol", "/ask 问题 -model", "/ask -tier -reason high 问题",
                     "/ask -model sol 问题 --model=terra"):
            self.assertEqual(parse_group_command(text).name, "invalid")
