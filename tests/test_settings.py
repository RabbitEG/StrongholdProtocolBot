import asyncio
import os
import tempfile
import unittest
from getpass import GetPassWarning
from pathlib import Path
from stat import S_IMODE
from unittest.mock import patch
from warnings import warn

from openai import DefaultAsyncHttpxClient

from stronghold.routing import RoutingMode
from stronghold.settings import (
    apply_bridge_secrets, bridge_launch_settings, jev_config, load_config, make_provider, make_topic_router,
    prompt_and_save_secret, qq_account, save_config,
)


class SettingsTests(unittest.TestCase):
    def test_central_config_updates_values_in_place_and_preserves_literal_passwords(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "# Deployment\nMODEL_PROVIDER=openai\n\nQQ_PASSWORD=old\nQQ_PASSWORD=duplicate\n"
                "OPENAI_API_KEY_FILE=/local/previous.txt\n", encoding="utf-8",
            )
            password = " ${MODEL_PROVIDER}#中文\\it's-literal "
            save_config({"QQ_PASSWORD": password, "JEV_API_KEY": "synthetic-test-key", "OPENAI_API_KEY_FILE": None}, path)
            text = path.read_text(encoding="utf-8")
            self.assertIn("# Deployment\nMODEL_PROVIDER=openai", text)
            self.assertEqual(text.count("QQ_PASSWORD="), 1)
            self.assertNotIn("OPENAI_API_KEY_FILE", text)
            self.assertEqual(S_IMODE(path.stat().st_mode), 0o600)
            with patch.dict(os.environ, {}, clear=True):
                self.assertTrue(load_config(path))
                self.assertEqual(os.environ["QQ_PASSWORD"], password)
                self.assertEqual(jev_config(), {
                    "api_key": "synthetic-test-key", "provider": "typesafe", "model": None, "proxy_url": None,
                })

    def test_hidden_prompt_stores_secret_and_keeps_config_if_echo_cannot_be_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            with patch("stronghold.settings.getpass", return_value="synthetic-key"):
                self.assertTrue(prompt_and_save_secret("JEV_API_KEY", path))

            def echo_warning(_prompt):
                warn("echo would be enabled", GetPassWarning)

            with patch("stronghold.settings.getpass", side_effect=echo_warning):
                with self.assertRaisesRegex(ValueError, "交互式终端"):
                    prompt_and_save_secret("JEV_API_KEY", path)
            with patch.dict(os.environ, {}, clear=True):
                load_config(path)
                self.assertEqual(os.environ["JEV_API_KEY"], "synthetic-key")

    def test_interrupting_hidden_input_cancels_without_editing_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            original = b"JEV_API_KEY=synthetic-existing-key\n"
            path.write_bytes(original)

            with patch("stronghold.settings.getpass", side_effect=KeyboardInterrupt):
                self.assertFalse(prompt_and_save_secret("JEV_API_KEY", path))

            self.assertEqual(path.read_bytes(), original)

    def test_jev_provider_uses_the_native_typesafe_key_and_rejects_unknown_providers(self):
        settings = {
            "JEV_PROVIDER": "typesafe", "JEV_API_KEY": "test-jev", "JEV_MODEL": "test-model",
            "JEV_PROXY_URL": " http://127.0.0.1:17890 ",
            "OPENROUTER_API_KEY": "test-openrouter-key",
        }
        with patch.dict(os.environ, settings, clear=True):
            self.assertEqual(jev_config(), {
                "api_key": "test-jev", "provider": "typesafe", "model": "test-model",
                "proxy_url": "http://127.0.0.1:17890",
            })
            os.environ["JEV_PROVIDER"] = "external"
            with self.assertRaisesRegex(ValueError, "typesafe"):
                jev_config()

    def test_openrouter_jev_uses_only_the_openrouter_credential(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "openrouter-api.txt"
            path.write_text("test-openrouter-file-key\n", encoding="utf-8")
            values = {
                "JEV_PROVIDER": "openrouter",
                "JEV_API_KEY": "test-typesafe-key",
                "OPENROUTER_API_KEY_FILE": str(path),
            }
            self.assertEqual(jev_config(values=values), {
                "api_key": "test-openrouter-file-key", "provider": "openrouter", "model": None, "proxy_url": None,
            })
            self.assertEqual(jev_config(values={**values, "OPENROUTER_API_KEY": "test-openrouter-env-key"})["api_key"],
                             "test-openrouter-env-key")
            del values["OPENROUTER_API_KEY_FILE"]
            self.assertIsNone(jev_config(values=values)["api_key"])

    def test_jev_mode_is_explicit_and_independent_of_reference_search_controls(self):
        with patch.dict(os.environ, {
            "JEV_API_KEY": "sample-key",
            "STRONGHOLD_SAFE_MODE": "true",
            "PRTS_LIVE_SEARCH": "false",
            "MODEL_PUBLIC_SEARCH": "false",
        }, clear=True):
            router = make_topic_router()
            self.assertEqual(router.mode, RoutingMode.MODEL)
            self.assertFalse(router.enabled)
            asyncio.run(router.aclose())
            os.environ["JEV_MODE"] = "local"
            with patch("stronghold.settings.jev_config", side_effect=AssertionError("local must not read credentials")):
                router = make_topic_router()
                self.assertEqual(router.mode, RoutingMode.LOCAL)
                self.assertFalse(router.enabled)
                self.assertFalse(router.skill_intent)
                asyncio.run(router.aclose())
            for value in ("shadow", "jev"):
                os.environ["JEV_MODE"] = value
                router = make_topic_router()
                self.assertEqual(router.mode, RoutingMode(value))
                self.assertTrue(router.enabled)
                asyncio.run(router.aclose())
            os.environ["JEV_MODE"] = "external"
            with self.assertRaisesRegex(ValueError, "JEV_MODE"):
                make_topic_router()

    def test_jev_skill_intent_loads_credentials_with_local_topic_routing(self):
        values = {
            "JEV_MODE": "local", "JEV_SKILL_INTENT": "true", "JEV_API_KEY": "sample-key",
            "OPENAI_API_KEY": "sk-fake-openai-key-for-settings-test",
        }
        provider = make_provider(values=values)
        self.addCleanup(lambda: asyncio.run(provider.client.close()))
        router = make_topic_router(values=values, model_provider=provider)
        self.addCleanup(lambda: asyncio.run(router.aclose()))

        self.assertEqual(router.mode, RoutingMode.LOCAL)
        self.assertTrue(router.skill_intent)
        self.assertTrue(router.enabled)
        self.assertIsNone(router._model_fallback)
        with self.assertRaisesRegex(ValueError, "JEV_SKILL_INTENT"):
            make_topic_router(values={**values, "JEV_SKILL_INTENT": "maybe"})

    def test_bridge_database_mount_requires_existing_private_state(self):
        from stronghold.__main__ import bridge_database_mount
        from tempfile import TemporaryDirectory
        self.assertEqual(bridge_database_mount(""), [])
        with TemporaryDirectory() as directory:
            path = Path(directory)
            with self.assertRaises(ValueError):
                bridge_database_mount(directory)
            (path / "account.v3.db").write_bytes(b"SQLite format 3"+bytes(1))
            option, mount = bridge_database_mount(directory)
            self.assertEqual(option, "--mount")
            self.assertEqual(mount, f"type=bind,source={path.resolve()},target=/llbot/data/plugin-data/@luckylillia-dev+plugin-nt-protocol/database")

    def test_bridge_receives_only_explicit_local_settings(self):
        settings = {
            "QQ_PASSWORD": "test-unused-qq-password", "LUCKYLILLIA_AUTH_TOKEN": "test-auth-token",
            "LUCKYLILLIA_WEBUI_PASSWORD": "test-webui-password", "ONEBOT_API_TOKEN": "test-http-token",
            "ONEBOT_POST_SECRET": "test-http-secret", "OPENAI_API_KEY": "test-openai-secret",
            "ONEBOT_API_URL": "http://127.0.0.1:3100",
        }
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, settings, clear=True):
            path = Path(directory)
            launch = bridge_launch_settings(8090)
            self.assertEqual(launch["ONEBOT_HTTP_PORT"], "3100")
            self.assertEqual(launch["ONEBOT_HTTP_POST_URL"], "http://127.0.0.1:8090/onebot/v11/events")
            self.assertNotIn(settings["QQ_PASSWORD"], launch.values())
            self.assertNotIn(settings["OPENAI_API_KEY"], launch.values())
            names = apply_bridge_secrets(path)
            self.assertEqual(set(names), {"LUCKYLILLIA_WEBUI_PASSWORD", "LUCKYLILLIA_AUTH_TOKEN"})
            auth = path / "plugin-data/@luckylillia-dev+plugin-nt-protocol/auth_token.txt"
            webui = path / "webui_token.txt"
            self.assertEqual(auth.read_text(encoding="utf-8"), "test-auth-token\n")
            self.assertEqual(webui.read_text(encoding="utf-8"), "test-webui-password\n")
            self.assertEqual(S_IMODE(auth.stat().st_mode), 0o600)
            self.assertEqual(S_IMODE(webui.stat().st_mode), 0o600)
            os.environ["LUCKYLILLIA_AUTH_TOKEN"] = ""
            self.assertNotIn("LUCKYLILLIA_AUTH_TOKEN", apply_bridge_secrets(path))
            self.assertEqual(auth.read_text(encoding="utf-8"), "test-auth-token\n")

    def test_qq_labeled_number_does_not_use_later_digits(self):
        with tempfile.TemporaryDirectory() as directory:
            account_file = Path(directory) / "account.txt"
            account_file.write_text("qq 1234567890 附注 678901\n", encoding="utf-8")
            with patch.dict(os.environ, {"QQ_BOT_ID_FILE": str(account_file)}, clear=True):
                self.assertEqual(qq_account(), "1234567890")

    def test_explicit_openai_proxy_applies_only_to_openai_transport(self):
        values = {
            "OPENAI_API_KEY": "sk-sample-openai-key-for-settings-test",
            "DEEPSEEK_API_KEY": "sk-sample-deepseek-key-for-settings-test",
            "OPENAI_PROXY_URL": "http://test-user:test-password@127.0.0.1:17892",
        }
        with patch("stronghold.settings.DefaultAsyncHttpxClient", wraps=DefaultAsyncHttpxClient) as create_client:
            first = make_provider(values=values)
            second = make_provider(values={**values, "MODEL_PROVIDER": "deepseek"})
        try:
            options = create_client.call_args_list[0].kwargs
            self.assertEqual(options["proxy"].url.host, "127.0.0.1")
            self.assertEqual(options["proxy"].auth, ("test-user", "test-password"))
            self.assertIn("request", options["event_hooks"])
            self.assertNotIn("proxy", create_client.call_args_list[1].kwargs)
        finally:
            asyncio.run(first.client.close())
            asyncio.run(second.client.close())

    def test_provider_selection_keeps_credentials_and_hosts_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            openai_file = Path(directory) / "openai.txt"
            deepseek_file = Path(directory) / "deepseek.txt"
            openai_file.write_text("sk-sample-openai-key-for-settings-test\n", encoding="utf-8")
            deepseek_file.write_text("sk-sample-deepseek-key-for-settings-test\n", encoding="utf-8")
            settings = {
                "OPENAI_API_KEY_FILE": str(openai_file),
                "DEEPSEEK_API_KEY_FILE": str(deepseek_file),
                "OPENAI_BASE_URL": "https://unrelated.example.test",
            }
            with patch.dict(os.environ, settings, clear=True):
                first = make_provider()
                os.environ["MODEL_PROVIDER"] = "deepseek"
                second = make_provider()
                try:
                    self.assertEqual(first.client.base_url.host, "api.openai.com")
                    self.assertEqual(second.client.base_url.host, "api.deepseek.com")
                    self.assertEqual(first.client.api_key, openai_file.read_text().strip())
                    self.assertEqual(second.client.api_key, deepseek_file.read_text().strip())
                    self.assertEqual(first.client.timeout.read, 1800.0)
                    self.assertEqual(second.client.timeout.read, 1800.0)
                    self.assertEqual(first.client.timeout.connect, 8.0)
                    self.assertEqual(second.client.timeout.connect, 8.0)
                finally:
                    asyncio.run(first.client.close())
                    asyncio.run(second.client.close())
