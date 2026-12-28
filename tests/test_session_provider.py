"""Exercise provider policy with a stand-in for the documented public session interface."""
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from dotenv import dotenv_values

from stronghold import __main__ as cli
from stronghold.config_dialog import ConfigDialog, model_path
from stronghold.config_profiles import export_settings, parse_config_json, resolve_settings
from stronghold.group_commands import parse_group_command
from stronghold.providers import ModelTurn, OpenAIProvider, with_reasoning_effort
from stronghold.runtime_config import CONFIG_OPTIONS, MODEL_PRESETS, RuntimeConfig
from stronghold.settings import make_provider, make_topic_router, save_config


class SessionPolicy(unittest.IsolatedAsyncioTestCase):
    def test_same_models_efforts_and_tiers(self):
        for model in MODEL_PRESETS["openai"]:
            self.assertEqual(model_path(f"personal/{model}/max"), ["model", "personal", model, "max"])
            for effort in CONFIG_OPTIONS["reasoning"].choices_by_provider["openai"]:
                for tier in CONFIG_OPTIONS["tier"].choices:
                    opts = dict(model=model, reasoning=effort, tier=tier)
                    answer = resolve_settings(opts, "personal", ask=True)
                    self.assertEqual(answer, dict(opts, provider="personal"))
                    self.assertEqual(parse_config_json(export_settings(answer), "deepseek"), answer)
        for preset in ("sol", "astra", "personal"):
            self.assertEqual(resolve_settings({"preset": preset}, "personal")["provider"], "personal")
        self.assertEqual(resolve_settings({"preset": "openai"}, "personal")["provider"], "openai")
        self.assertEqual(resolve_settings({"model": "flash"}, "personal")["provider"], "deepseek")
        self.assertEqual(resolve_settings({"model": "sol"}, "deepseek")["provider"], "openai")

    async def test_lifetime_routing_and_temporary_override(self):
        events = []

        class Stub(OpenAIProvider):
            async def request(self, instructions, history, tools, *, compact=False):
                events.append(("call", self.reasoning_effort, self.service_tier, bool(self.response_format), compact))
                return ModelTurn("ok", [], [])

            async def probe(self):
                return {"provider": "openai", "model": self.model}

        @asynccontextmanager
        async def opened(session, model, *, effort):
            events.append(("open", session.profile, model, effort))
            try:
                yield Stub(None, model, "default", effort)
            finally:
                events.append(("close", effort))

        fake = SimpleNamespace(PersonalSession=SimpleNamespace, open_personal=opened)
        values = dict(MODEL_PROVIDER="personal", PERSONAL_PROFILE="named", OPENAI_REASONING_EFFORT="high",
                      OPENAI_SERVICE_TIER="fast", OPENAI_MODEL="gpt-6.2-sol", JEV_MODE="model")
        with patch.dict(sys.modules, {"stronghold.personal": fake}), patch("stronghold.settings.AsyncOpenAI") as factory:
            provider = make_provider(values=values)
            router = make_topic_router(values=values, model_provider=provider)
            async with provider.client:
                self.assertEqual((await provider.probe())["provider"], "personal")
                await router._model_primary.request("route", [], [], compact=True)
                await with_reasoning_effort(provider, "max").request("once", [], [])
                await provider.request("normal", [], [])
            await router.aclose()
            factory.assert_not_called()
        self.assertEqual([e for e in events if e[0] == "call"], [
            ("call", "low", "fast", True, True), ("call", "max", "fast", False, False),
            ("call", "high", "fast", False, False)])
        self.assertEqual(events[0], ("open", "named", "gpt-6.2-sol", "high"))
        self.assertEqual([e[1] for e in events if e[0] == "close"], ["max", "low", "high"])

    async def test_group_configuration_and_one_turn(self):
        def build(values):
            provider = make_provider(values=values)
            return SimpleNamespace(provider=provider, router=make_topic_router(values=values, model_provider=provider))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            save_config({"MODEL_PROVIDER": "openai", "QQ_GROUP_99_MODEL_PROVIDER": "personal",
                         "QQ_GROUP_99_STRONGHOLD_SIM_WORKERS": "1"}, path)
            app = RuntimeConfig(build, path=path, base_env={}, group_prefix="QQ_GROUP_99_")
            try:
                status = await app.set_many(dict(provider="personal", model="gpt-6.2-sol",
                                                 tier="default", reasoning="high", mode="online"))
                self.assertEqual(status["mode"], "online")
                self.assertIn("personal", ConfigDialog(status, ["model"]).options())
                before = path.read_bytes()
                cmd = parse_group_command("/ask -provider personal -model astra -tier fast 示例")
                values = resolve_settings(dict(cmd.ask_options), "openai", ask=True)
                async with app.for_request(values) as once:
                    self.assertEqual(once.status()["model"], "gpt-6.3-astra")
                    self.assertEqual(once.status()["tier"], "fast")
                self.assertEqual(app.status(), status)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(dotenv_values(path)["MODEL_PROVIDER"], "openai")
                self.assertEqual(dotenv_values(path)["QQ_GROUP_99_PERSONAL_REASONING_EFFORT"], "high")
            finally:
                await app.aclose()


class SessionCLI(unittest.TestCase):
    def test_cli_shares_normal_query_entry(self):
        for command, argv in (("ask", ["题目"]), ("probe", ["--tier", "priority", "--effort", "minimal"])):
            with patch.object(sys, "argv", ["stronghold", "personal", "--profile", "demo", command, *argv]), \
                    patch.object(cli, "load_config"), patch.object(cli, "KnowledgeStore"), \
                    patch.dict("os.environ", {}, clear=True), patch.object(cli, "run_query", new_callable=AsyncMock) as run:
                cli.main()
                run.assert_awaited_once()
                options = run.await_args.args[0]
                values = run.await_args.kwargs["values"]
                self.assertEqual(options.command, command)
                self.assertEqual(values["MODEL_PROVIDER"], "personal")
                self.assertEqual(values["PERSONAL_PROFILE"], "demo")
                if command == "ask":
                    self.assertNotIn("PERSONAL_REASONING_EFFORT", values)
                else:
                    self.assertEqual(values["PERSONAL_REASONING_EFFORT"], "minimal")
                    self.assertEqual(values["PERSONAL_SERVICE_TIER"], "priority")
