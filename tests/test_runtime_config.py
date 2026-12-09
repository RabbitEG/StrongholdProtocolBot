import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values

from stronghold.runtime_config import ConfigError, RuntimeConfig
from stronghold.settings import make_provider, make_topic_router, save_config
from stronghold.simulation_pool import _ACTIVE_POOL


class _Assistant:
    def __init__(self, values):
        self.provider = make_provider(values=values)
        self.router = make_topic_router(values=values)

    async def answer(self, question, group_id, user_id):
        pool = _ACTIVE_POOL.get()
        return f"{self.provider.model} / {pool.workers if pool is not None else 1}"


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
        await app.set("thinking", "off")
        self.assertEqual(app.status()["thinking"], "off")
        self.assertNotIn("sk-fake", str(app.status()))
        self.assertEqual(dotenv_values(self.path)["MODEL_PROVIDER"], "deepseek")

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
