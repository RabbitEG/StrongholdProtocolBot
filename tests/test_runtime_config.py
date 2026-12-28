import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values

from stronghold.config_profiles import PROFILES, export_settings, parse_config_json, resolve_settings
from stronghold.runtime_config import CONFIG_OPTIONS, ConfigError, RuntimeConfig, _setting_change
from stronghold.settings import make_provider, make_topic_router, save_config
from stronghold.simulation_pool import _ACTIVE_POOL


class _Assistant:
    def __init__(self, values):
        self.provider = make_provider(values=values)
        self.router = make_topic_router(values=values, model_provider=self.provider)

    async def answer(self, question, group_id, user_id, *, reasoning_effort=None):
        pool = _ACTIVE_POOL.get()
        info = f"{self.provider.model} / {pool.workers if pool is not None else 1}"
        return f"{info} / {reasoning_effort}" if reasoning_effort else info


class RuntimeConfigTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / ".env"
        save_config({
            "OPENAI_API_KEY": "sk-fake-openai-key-for-runtime-test",
            "STRONGHOLD_SIM_WORKERS": "1",
        }, self.path)
        self.instances = []

    def runtime(self, *, base_env=None):
        def factory(values):
            instance = _Assistant(values)
            self.instances.append(instance)
            return instance

        app = RuntimeConfig(factory, path=self.path, base_env=base_env or {})
        self.addAsyncCleanup(app.aclose)
        return app

    def test_help_examples_and_choices_are_accepted_by_runtime_validation(self):
        for name, option in CONFIG_OPTIONS.items():
            provider = option.only_provider or "openai"
            with self.subTest(option=name):
                key, _ = _setting_change(name, option.example, provider)
                self.assertEqual(key, option.key.format(prefix=provider.upper()))
                self.assertTrue(option.default)
                for value in option.choices:
                    _setting_change(name, value, provider)
                for vendor, choices in (option.choices_by_provider or {}).items():
                    for value in choices:
                        _setting_change(name, value, vendor)
                if option.only_provider is not None:
                    other = "deepseek" if provider == "openai" else "openai"
                    with self.assertRaises(ConfigError):
                        _setting_change(name, option.example, other)

    async def test_hot_swap_keeps_active_request_client_alive(self):
        runtime = self.runtime()
        original = runtime.assistant
        started, release = asyncio.Event(), asyncio.Event()

        async def wait_for_answer(*args):
            started.set()
            await release.wait()
            return "完成"

        original.answer = wait_for_answer
        task = asyncio.create_task(runtime.answer("问题", "群", "用户"))
        await asyncio.wait_for(started.wait(), 2)
        try:
            await asyncio.wait_for(runtime.set("reasoning", "low"), 2)
            self.assertIsNot(original, runtime.assistant)
            self.assertFalse(original.provider.client.is_closed())
        finally:
            release.set()
            self.assertEqual(await task, "完成")
        self.assertTrue(original.provider.client.is_closed())

    async def test_hot_changes_are_persisted_without_mutating_process_environment(self):
        previous_mode = os.getenv("STRONGHOLD_SAFE_MODE")
        app = self.runtime()
        self.assertEqual(await app.answer("question", "group", "user"), "gpt-6.2-sol / 1")
        original = app.assistant
        with patch("stronghold.simulation_pool._cpu_capacity", return_value=3):
            status = await app.set("workers", "32")
        self.assertEqual(status["workers"], "32")
        self.assertEqual(status["effective_workers"], "3")
        self.assertIs(app.assistant, original)
        self.assertEqual(await app.answer("question", "group", "user"), "gpt-6.2-sol / 3")

        await app.set("mode", "online")
        await app.set("reasoning", "high")
        await app.set("jev", "shadow")
        self.assertEqual(app.status()["mode"], "online")
        self.assertEqual(app.status()["reasoning"], "high")
        self.assertIn("未配置 Jev 密钥", app.status()["jev_status"])
        self.assertTrue(original.provider.client.is_closed())
        self.assertEqual(os.getenv("STRONGHOLD_SAFE_MODE"), previous_mode)
        reopened = self.runtime()
        self.assertEqual(reopened.status()["mode"], "online")
        self.assertEqual(reopened.status()["workers"], "32")
        self.assertEqual(reopened.status()["jev"], "shadow")

    async def test_opening_shows_model_and_only_nondefault_options(self):
        app = self.runtime()
        self.assertEqual(app.opening_notice(), "协议运行正常，我们开始吧！（GPT-6.2 Sol Max · 默认模式）")
        self.assertEqual(app.status()["jev_status"], "gpt-6.2-sol 主模型分流")
        await app.set("reasoning", "xhigh")
        self.assertEqual(app.opening_notice(), "协议运行正常，我们开始吧！（GPT-6.2 Sol Xhigh · 默认模式）")
        await app.set("mode", "online")
        await app.set("jev", "local")
        self.assertEqual(app.opening_notice(), "协议运行正常，我们开始吧！（GPT-6.2 Sol Xhigh · 联网资料 · 本地分流）")

    async def test_request_reasoning_shows_in_notice_and_preserves_runtime_config(self):
        app = self.runtime()
        original = app.assistant
        before = self.path.read_bytes()
        self.assertEqual(app.opening_notice(reasoning_effort="high"), "协议运行正常，我们开始吧！（GPT-6.2 Sol High · 默认模式）")
        self.assertEqual(await app.answer("问题", "group", "user", reasoning_effort="HIGH"), "gpt-6.2-sol / 1 / high")
        self.assertEqual(await app.answer("追问", "group", "user"), "gpt-6.2-sol / 1")
        with self.assertRaisesRegex(ConfigError, "-reason"):
            await app.answer("问题", "group", "user", reasoning_effort="unsupported")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIs(app.assistant, original)
        self.assertEqual(app.status()["reasoning"], "max")

    async def test_switch_provider_uses_key_recently_saved_by_local_terminal(self):
        app = self.runtime()
        before = self.path.read_text()
        with self.assertRaisesRegex(ConfigError, "供应商凭据"):
            await app.set("provider", "deepseek")
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(app.status()["provider"], "openai")

        save_config({"DEEPSEEK_API_KEY": "sk-fake-deepseek-key-for-runtime-test"}, self.path)
        status = await app.set("provider", "deepseek")
        self.assertEqual(status["provider"], "deepseek")
        self.assertEqual(status["model"], "deepseek-flash")
        self.assertIn("DeepSeek V4.1 Flash High", app.opening_notice())
        await app.set("thinking", "off")
        self.assertEqual(app.status()["thinking"], "off")
        self.assertNotIn("sk-fake", str(app.status()))
        self.assertEqual(dotenv_values(self.path)["MODEL_PROVIDER"], "deepseek")

    async def test_presets_exclude_jev_and_can_restore_the_export(self):
        save_config({"DEEPSEEK_API_KEY": "sk-fake-deepseek-key-for-runtime-test",
                     "JEV_SKILL_INTENT":"true", "JEV_ANALYSIS_FOCUS":"true"}, self.path)
        app = self.runtime()
        saved = export_settings(app.status())
        for key in PROFILES:
            status = await app.set_many(resolve_settings({"preset":key}, app.status()["provider"]))
            self.assertEqual(status["jev"], "model")
            self.assertEqual(status["model"], PROFILES[key][1]["model"])
            self.assertIs(app.assistant.router._model_primary.client, app.assistant.provider.client)
            self.assertEqual(status["provider"], PROFILES[key][1]["provider"])
            if status["provider"] in ("openai", "personal"):
                main = app.assistant.provider
                route = app.assistant.router._model_primary
                self.assertEqual((route.model, route.reasoning_effort, route.service_tier),
                                 (main.model, "low", main.service_tier))
                self.assertEqual((main.reasoning_effort, main.service_tier),
                                 (PROFILES[key][1]["reasoning"], PROFILES[key][1]["tier"]))
                self.assertEqual(parse_config_json(export_settings(status), "openai")["model"], main.model)
            self.assertFalse(app.assistant.router.skill_intent)
            self.assertFalse(app.assistant.router.analysis_focus)
        self.assertEqual(export_settings(await app.set_many(parse_config_json(saved, "openai"))), saved)

    async def test_batch_with_pool_and_provider_rolls_back_and_commits_together(self):
        app = self.runtime()
        original = app.assistant
        before = self.path.read_bytes()
        choices = parse_config_json('{"preset":"deepseek","workers":3,"image_limit":4}', "openai")
        with patch("stronghold.runtime_config.open_simulation_pool") as pool, self.assertRaises(ConfigError):
            await app.set_many(choices)
        pool.return_value.close.assert_called_once()
        self.assertEqual(self.path.read_bytes(), before)
        save_config({"DEEPSEEK_API_KEY":"sk-fake-deepseek-key-for-runtime-test"}, self.path)
        before = self.path.read_bytes()
        with patch("stronghold.runtime_config.save_config", side_effect=OSError), self.assertRaises(ConfigError):
            await app.set_many(choices)
        self.assertIs(app.assistant, original)
        self.assertEqual(app.status()["workers"], "1")
        self.assertEqual(self.path.read_bytes(), before)
        with patch("stronghold.runtime_config.save_config", wraps=save_config) as save:
            status = await app.set_many(choices)
            save.assert_called_once()
        self.assertEqual((status["workers"], status["model"], app.image_limit), ("3", "deepseek-flash", 4))
        self.assertTrue(original.provider.client.is_closed())

    async def test_model_selection_activates_and_saves_the_entire_combination_once(self):
        app = self.runtime()
        before = self.path.read_bytes()
        with self.assertRaises(ConfigError):
            await app.set_model("deepseek", "deepseek-flash", "max")
        self.assertEqual(self.path.read_bytes(), before)
        save_config({"DEEPSEEK_API_KEY": "sk-fake-deepseek-key-for-runtime-test", "DEEPSEEK_THINKING": "false"}, self.path)
        with patch("stronghold.runtime_config.save_config", wraps=save_config) as write:
            result = await app.set_model("deepseek", "deepseek-v4-pro", "high")
        self.assertEqual(write.call_count, 1)
        self.assertEqual(result["model"], "deepseek-v4-pro")
        self.assertEqual(result["thinking"], "on")
        self.assertEqual(self.runtime().status(), result)
        before = self.path.read_bytes()
        with patch("stronghold.runtime_config.save_config", side_effect=OSError):
            with self.assertRaises(ConfigError):
                await app.set_model("openai", "gpt6.2sol", "high")
        self.assertEqual(app.status(), result)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual((await app.set_model("openai", "GPT 6.2 Sol", "high"))["model"], "gpt-6.2-sol")
        self.assertEqual((await app.set("model", "gpt6.2sol"))["model"], "gpt-6.2-sol")

    async def test_openai_proxy_saved_after_startup_is_used_on_settings_reload(self):
        app = self.runtime()
        original = app.assistant
        proxy_url = "http://127.0.0.1:17892"
        save_config({"OPENAI_PROXY_URL": proxy_url}, self.path)

        with patch(f"{__name__}.make_provider", wraps=make_provider) as build_provider:
            await app.set("reasoning", "high")

        values = build_provider.call_args.kwargs["values"]
        self.assertEqual(values.get("OPENAI_PROXY_URL"), proxy_url)
        self.assertIsNot(app.assistant, original)
        self.assertTrue(original.provider.client.is_closed())

    async def test_switching_jev_mode_loads_openrouter_key_file_saved_after_startup(self):
        app = self.runtime()
        self.assertFalse(app.assistant.router.enabled)
        key_file = self.path.with_name("openrouter-api.txt")
        key_file.write_text("test-openrouter-file-key\n", encoding="utf-8")
        save_config({"JEV_PROVIDER": "openrouter", "OPENROUTER_API_KEY_FILE": str(key_file)}, self.path)

        status = await app.set("jev", "shadow")

        self.assertTrue(app.assistant.router.enabled)
        self.assertEqual(app.assistant.router.model, "jev-1.14")
        self.assertEqual(status["jev"], "shadow")
        self.assertEqual(status["provider"], "openai")
        self.assertNotIn("test-openrouter-file-key", str(status))
        self.assertEqual(dotenv_values(self.path)["JEV_MODE"], "shadow")

    async def test_jev_skill_intent_can_be_enabled_without_changing_topic_routing(self):
        save_config({"JEV_MODE": "local"}, self.path)
        app = self.runtime()
        self.assertEqual(app.status()["jev_skill_intent"], "off")
        status = await app.set("jev_skill_intent", "on")
        self.assertEqual(status["jev"], "local")
        self.assertEqual(status["jev_skill_intent"], "on")
        self.assertIn("未配置 Jev 密钥", status["jev_skill_intent_status"])
        self.assertFalse(app.assistant.router.enabled)

        save_config({"JEV_API_KEY": "test-typesafe-key"}, self.path)
        reopened = self.runtime()
        self.assertEqual(reopened.status()["jev"], "local")
        self.assertEqual(reopened.status()["jev_skill_intent"], "on")
        self.assertEqual(reopened.status()["jev_skill_intent_status"], "Jev 已配置")
        self.assertTrue(reopened.assistant.router.enabled)

        status = await reopened.set("jev_skill_intent", "off")
        self.assertEqual(status["jev"], "local")
        self.assertEqual(status["jev_skill_intent"], "off")
        self.assertFalse(reopened.assistant.router.enabled)
        stored = dotenv_values(self.path)
        self.assertEqual(stored["JEV_MODE"], "local")
        self.assertEqual(stored["JEV_SKILL_INTENT"], "false")

    async def test_citations_default_off_and_persist_without_replacing_provider(self):
        app = self.runtime()
        original = app.assistant
        self.assertFalse(app.show_citations)
        self.assertEqual(app.status()["citations"], "off")
        self.assertEqual((await app.set("citations", "on"))["citations"], "on")
        self.assertTrue(self.runtime().show_citations)
        self.assertIs(app.assistant, original)
        self.assertEqual((await app.set("citations", "off"))["citations"], "off")
        self.assertFalse(self.runtime().show_citations)

    async def test_command_scheme_change_persists_without_replacing_the_assistant(self):
        app = self.runtime()
        original = app.assistant
        self.assertTrue(app.command_scheme.requires_mention)
        self.assertEqual((await app.set("command_scheme", "hash_direct"))["command_scheme"], "hash_direct")
        self.assertFalse(app.command_scheme.requires_mention)
        self.assertEqual(self.runtime().command_scheme.prefix, "#")
        self.assertIs(app.assistant, original)
        with self.assertRaisesRegex(ConfigError, "command_scheme"):
            await app.set("command_scheme", "arbitrary")
        self.assertEqual(app.command_scheme.name, "hash_direct")

    async def test_image_limit_defaults_validates_persists_and_keeps_the_current_assistant(self):
        app = self.runtime()
        original = app.assistant
        self.assertEqual(app.image_limit, 2)
        self.assertEqual(app.status()["image_limit"], "2")
        for value in ("1", "2", "3", "4", "5", "6"):
            self.assertEqual((await app.set("image_limit", value))["image_limit"], value)
            self.assertEqual(app.image_limit, int(value))
        self.assertEqual(dotenv_values(self.path)["QQ_REPORT_IMAGE_LIMIT"], "6")
        self.assertEqual(self.runtime().image_limit, 6)
        self.assertIs(app.assistant, original)
        before = self.path.read_bytes()
        for value in ("0", "7", "-1", "1.5", "２", "", "01"):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, "image_limit"):
                await app.set("image_limit", value)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(app.image_limit, 6)

    async def test_image_limit_respects_process_override(self):
        app = self.runtime(base_env={"QQ_REPORT_IMAGE_LIMIT": "3"})
        self.assertEqual(app.image_limit, 3)
        with self.assertRaisesRegex(ConfigError, "启动环境"):
            await app.set("image_limit", "2")
        self.assertEqual(app.image_limit, 3)

    def test_invalid_image_limit_is_rejected_at_startup(self):
        with self.assertRaisesRegex(ConfigError, "image_limit"):
            self.runtime(base_env={"QQ_REPORT_IMAGE_LIMIT": "7"})

    async def test_invalid_settings_and_failed_persistence_retain_active_client(self):
        app = self.runtime()
        original = app.assistant
        before = self.path.read_text()
        for option, value in (
            ("workers", "99"), ("model", "sk-fake-private-value"), ("model", "https://other.example"),
            ("QQ_GROUP_IDS", "1234567"), ("OPENAI_API_KEY", "sk-secret"),
        ):
            with self.subTest(option=option, value=value), self.assertRaises(ConfigError):
                await app.set(option, value)
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.instances, [original])

        with patch("stronghold.runtime_config.save_config", side_effect=OSError("filesystem details")):
            with self.assertRaisesRegex(ConfigError, "配置文件保存失败"):
                await app.set("model", "gpt-other")
        self.assertIs(app.assistant, original)
        self.assertFalse(original.provider.client.is_closed())
        self.assertTrue(self.instances[1].provider.client.is_closed())
        self.assertEqual(self.path.read_text(), before)

    async def test_externally_injected_value_cannot_be_overridden_in_dotenv(self):
        app = self.runtime(base_env={"STRONGHOLD_SIM_WORKERS": "2"})
        with self.assertRaisesRegex(ConfigError, "启动环境"):
            await app.set("workers", "3")
        self.assertEqual(app.status()["workers"], "2")
        self.assertEqual(dotenv_values(self.path)["STRONGHOLD_SIM_WORKERS"], "1")
