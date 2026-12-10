"""Allowlisted runtime settings for the serialized QQ command queue."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import dotenv_values

from .group_commands import COMMAND_SCHEMES, DEFAULT_COMMAND_SCHEME, CommandScheme, command_scheme
from .routing import RoutingMode
from .settings import (
    CONFIG_PATH, DEFAULT_DEEPSEEK_THINKING, DEFAULT_JEV_SKILL_INTENT, DEFAULT_MODEL_PROVIDER, DEFAULT_MODEL_SETTINGS,
    DEFAULT_ROUTING_MODE, DEFAULT_SAFE_MODE, JEV_SKILL_INTENT_KEY, MODEL_PROVIDERS, option_bool, save_config,
)
from .simulation_pool import (
    SIM_WORKERS_DEFAULT, SIM_WORKERS_MAX, configured_worker_count, open_simulation_pool, use_simulation_pool,
)
from .usage import model_display_name

if TYPE_CHECKING:
    from .assistant import Assistant


LOGGER = logging.getLogger(__name__)
_WORKERS_KEY = "STRONGHOLD_SIM_WORKERS"
_SAFE_MODE_KEY = "STRONGHOLD_SAFE_MODE"
_CITATIONS_KEY = "STRONGHOLD_SHOW_CITATIONS"
_COMMAND_SCHEME_KEY = "QQ_COMMAND_SCHEME"
_PROVIDER_KEY = "MODEL_PROVIDER"
_PROVIDERS = MODEL_PROVIDERS
_PROVIDER_LABELS = {"openai": "OpenAI", "deepseek": "DeepSeek"}
_REASONING = {
    "openai": ("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    "deepseek": ("high", "max"),
}
_TIERS = ("default", "fast", "priority", "ultrafast")
_JEV = tuple(mode.value for mode in RoutingMode)
_DEFAULT_CITATIONS = False
_SWITCH = {"on": "true", "off": "false"}
_SEARCH_MODE = {"local": "true", "online": "false"}
_MODEL_IDS = {
    "openai": re.compile(r"(?:gpt-[a-z0-9][a-z0-9._-]{0,89}|o[0-9][a-z0-9._-]{0,89})"),
    "deepseek": re.compile(r"deepseek-[a-z0-9][a-z0-9._-]{0,89}"),
}
_CONNECTION_KEYS = (
    "OPENAI_API_KEY", "OPENAI_API_KEY_FILE", "DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY_FILE",
    "OPENAI_PROXY_URL", "OPENAI_PROXY_URL_FILE",
    "OPENAI_FALLBACK_PROXY_URL", "OPENAI_FALLBACK_PROXY_URL_FILE",
    "OPENROUTER_API_KEY", "OPENROUTER_API_KEY_FILE",
    "JEV_API_KEY", "JEV_API_KEY_FILE", "JEV_PROVIDER", "JEV_MODEL", "JEV_PROXY_URL",
)


class ConfigError(ValueError):
    """A configuration error whose message can be shown in QQ."""


def _choose(option: str, value: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ConfigError(f"{option} 可选 {'、'.join(allowed)}。")
    return value


def _provider(values: Mapping[str, str]) -> str:
    return _choose("provider", values.get(_PROVIDER_KEY, DEFAULT_MODEL_PROVIDER).strip().lower(), _PROVIDERS)


def _worker_value(value: str, provider: str) -> str:
    if (not value.isascii() or not value.isdigit() or len(value) > len(str(SIM_WORKERS_MAX))
            or not 1 <= int(value) <= SIM_WORKERS_MAX):
        raise ConfigError(f"workers 需要 1–{SIM_WORKERS_MAX} 的整数。填写 1 时串行执行。")
    return str(int(value))


_MODEL_HINT = "OpenAI 使用 gpt- 或 o 系列，DeepSeek 使用 deepseek- 系列。"


def _model_value(value: str, provider: str) -> str:
    if not _MODEL_IDS[provider].fullmatch(value):
        raise ConfigError("model 需要当前供应商的模型标识。" + _MODEL_HINT)
    return value


def _provider_defaults(key: str) -> str:
    return " · ".join(f"{label} {DEFAULT_MODEL_SETTINGS[f'{provider.upper()}_{key}']}"
                      for provider, label in _PROVIDER_LABELS.items())


@dataclass(frozen=True)
class ConfigOption:
    key: str
    title: str
    category: str
    description: str
    example: str
    default: str
    choices: tuple[str, ...] = ()
    choices_by_provider: Mapping[str, tuple[str, ...]] | None = None
    only_provider: str | None = None
    parse: Callable[[str, str], str] | None = None
    stored_values: Mapping[str, str] | None = None
    input_hint: str = ""

    @property
    def value_hint(self) -> str:
        if self.choices_by_provider is not None:
            return "。".join(f"{_PROVIDER_LABELS[provider]} {' / '.join(choices)}"
                            for provider, choices in self.choices_by_provider.items())
        return " / ".join(self.choices) if self.choices else self.input_hint


CONFIG_OPTIONS = {
    "provider": ConfigOption(_PROVIDER_KEY, "模型供应商", "模型与推理", "切换到服务器已配置凭据的主模型供应商。",
                             "openai", DEFAULT_MODEL_PROVIDER, _PROVIDERS),
    "model": ConfigOption("{prefix}_MODEL", "模型", "模型与推理", _MODEL_HINT,
                          DEFAULT_MODEL_SETTINGS["OPENAI_MODEL"], _provider_defaults("MODEL"),
                          parse=_model_value, input_hint="模型 ID"),
    "reasoning": ConfigOption("{prefix}_REASONING_EFFORT", "推理档位", "模型与推理", "修改当前供应商的推理档位。",
                              "high", _provider_defaults("REASONING_EFFORT"), choices_by_provider=_REASONING),
    "tier": ConfigOption("OPENAI_SERVICE_TIER", "服务档位", "模型与推理", "仅用于 OpenAI。账号和模型需要支持所选档位。",
                         "default", DEFAULT_MODEL_SETTINGS["OPENAI_SERVICE_TIER"], _TIERS, only_provider="openai"),
    "thinking": ConfigOption("DEEPSEEK_THINKING", "思考开关", "模型与推理", "仅用于 DeepSeek。",
                             "on", "on" if DEFAULT_DEEPSEEK_THINKING else "off", tuple(_SWITCH),
                             only_provider="deepseek", stored_values=_SWITCH),
    "workers": ConfigOption(_WORKERS_KEY, "仿真进程数", "计算与检索", "1 为串行，实际进程数受服务器 CPU 配额限制。",
                            "32", SIM_WORKERS_DEFAULT, parse=_worker_value, input_hint=f"1–{SIM_WORKERS_MAX}"),
    "mode": ConfigOption(_SAFE_MODE_KEY, "资料模式", "计算与检索", "使用本地资料，或启用部署允许的网页检索。",
                          "local", "local" if DEFAULT_SAFE_MODE else "online", tuple(_SEARCH_MODE), stored_values=_SEARCH_MODE),
    "jev": ConfigOption("JEV_MODE", "问题分流", "计算与检索", "本地分流、Jev 影子对照，或优先用 Jev，由小模型回退。",
                         "shadow", DEFAULT_ROUTING_MODE.value, _JEV),
    "jev_skill_intent": ConfigOption(
        JEV_SKILL_INTENT_KEY, "Jev 技能识别", "计算与检索", "允许 Jev 辅助判断玩家在本次提问中指定的技能。",
        "on", "on" if DEFAULT_JEV_SKILL_INTENT else "off", tuple(_SWITCH), stored_values=_SWITCH,
    ),
    "citations": ConfigOption(_CITATIONS_KEY, "引用展示", "群内使用", "在答复底部显示或隐藏资料引用。",
                               "on", "on" if _DEFAULT_CITATIONS else "off", tuple(_SWITCH), stored_values=_SWITCH),
    "command_scheme": ConfigOption(_COMMAND_SCHEME_KEY, "指令方案", "群内使用", "切换输入方式，保存后使用新方案。",
                                    "hash_direct", DEFAULT_COMMAND_SCHEME, tuple(COMMAND_SCHEMES)),
}


def _setting_change(option: str, value: str, provider: str) -> tuple[str, str]:
    option, value = option.strip().lower(), value.strip().lower()
    spec = CONFIG_OPTIONS.get(option)
    if spec is None:
        raise ConfigError("没有这个群内设置。用 /config 查看可调整项。")
    if spec.only_provider is not None and provider != spec.only_provider:
        raise ConfigError(f"{option} 用于 {_PROVIDER_LABELS[spec.only_provider]}。")
    if spec.parse is not None:
        value = spec.parse(value, provider)
    else:
        choices = spec.choices_by_provider[provider] if spec.choices_by_provider is not None else spec.choices
        value = _choose(option, value, choices)
    if spec.stored_values is not None:
        value = spec.stored_values[value]
    return spec.key.format(prefix=provider.upper()), value


async def _close_assistant(assistant: Assistant) -> None:
    results = await asyncio.gather(assistant.provider.client.close(), assistant.router.aclose(), return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            LOGGER.warning("Could not close a replaced client (%s)", type(result).__name__)


class RuntimeConfig:
    """Replace live assistants between queued requests and persist accepted settings."""

    def __init__(
        self, build_assistant: Callable[[Mapping[str, str]], Assistant], *,
        path: str | Path = CONFIG_PATH, base_env: Mapping[str, str] | None = None,
    ):
        self._factory = build_assistant
        self._path = Path(path)
        self._base_env = dict(os.environ if base_env is None else base_env)
        self._values = self._read_settings()
        self._command_scheme = self._get_command_scheme(self._values)
        self._workers = configured_worker_count(self._values.get(_WORKERS_KEY, SIM_WORKERS_DEFAULT))
        self.assistant = self._factory(self._values)
        self._pool = open_simulation_pool(self._workers)
        self._lock = asyncio.Lock()

    def _read_settings(self) -> dict[str, str]:
        disk = dotenv_values(self._path, interpolate=False, encoding="utf-8-sig")
        return {**{key: value for key, value in disk.items() if value is not None}, **self._base_env}

    @property
    def show_citations(self) -> bool:
        return option_bool(_CITATIONS_KEY, _DEFAULT_CITATIONS, values=self._values)

    @staticmethod
    def _get_command_scheme(values: Mapping[str, str]) -> CommandScheme:
        return command_scheme(values.get(_COMMAND_SCHEME_KEY, "").strip().lower() or DEFAULT_COMMAND_SCHEME)

    @property
    def command_scheme(self) -> CommandScheme:
        return self._command_scheme

    def status(self) -> dict[str, str]:
        provider_name = _provider(self._values)
        provider = self.assistant.provider
        router = self.assistant.router
        model, reasoning = provider.model, provider.reasoning_effort
        info = {
            "provider": provider_name,
            "model": model if _MODEL_IDS[provider_name].fullmatch(model) else "已在服务器配置",
            "reasoning": reasoning if reasoning in _REASONING[provider_name] else "已在服务器配置",
            "mode": "local" if option_bool(_SAFE_MODE_KEY, DEFAULT_SAFE_MODE, values=self._values) else "online",
            "jev": router.mode.value,
            "jev_status": router.status_label,
            "jev_skill_intent": "on" if router.skill_intent else "off",
            "workers": str(self._workers),
            "effective_workers": str(self._pool.workers if self._pool is not None else 1),
            "citations": "on" if self.show_citations else "off",
            "command_scheme": self.command_scheme.name,
        }
        if router.skill_intent:
            info["jev_skill_intent_status"] = "Jev 已配置" if router.enabled else "未配置 Jev 密钥，使用本地解析"
        if provider_name == "openai":
            tier = provider.service_tier
            info["tier"] = tier if tier in _TIERS else "已在服务器配置"
        else:
            info["thinking"] = "on" if provider.thinking else "off"
        return info

    def _request_reasoning(self, effort: str) -> str:
        return _choose("-reason", effort.strip().lower(), _REASONING[_provider(self._values)])

    def opening_notice(self, *, reasoning_effort: str | None = None) -> str:
        status = self.status()
        model = model_display_name(status["model"])
        effort = (self._request_reasoning(reasoning_effort) if reasoning_effort is not None else status["reasoning"]).capitalize()
        if reasoning_effort is None and status.get("thinking") == "off":
            effort = "关闭思考"
        details = []
        if status["mode"] == "online":
            details.append("联网资料")
        if status["jev"] != DEFAULT_ROUTING_MODE.value:
            details.append(status["jev_status"])
        tier = status.get("tier")
        if tier and tier != DEFAULT_MODEL_SETTINGS["OPENAI_SERVICE_TIER"]:
            details.append(f"服务档位 {tier}")
        settings = " · ".join(details) or "默认模式"
        return f"开始处理……（{model} {effort} · {settings}）"

    async def set(self, option: str, value: str) -> dict[str, str]:
        async with self._lock:
            key, normalized = _setting_change(option, value, _provider(self._values))
            if key in self._base_env and self._base_env[key] != normalized:
                raise ConfigError("这项由启动环境固定。请在服务器的启动配置中修改。")
            if key in self._base_env:
                return self.status()
            replacement = None
            replacement_workers = int(normalized) if key == _WORKERS_KEY else self._workers
            replacement_pool = self._pool
            values = {**self._values, key: normalized}
            try:
                if replacement_workers != self._workers:
                    replacement_pool = open_simulation_pool(replacement_workers)
                if key not in (_WORKERS_KEY, _CITATIONS_KEY, _COMMAND_SCHEME_KEY):
                    disk = await asyncio.to_thread(self._read_settings)
                    for setting in _CONNECTION_KEYS:
                        values.pop(setting, None)
                        if setting in disk:
                            values[setting] = disk[setting]
                    replacement = self._factory(values)
            except (OSError, RuntimeError, TypeError, ValueError) as error:
                LOGGER.warning("Could not initialize a new runtime configuration (%s)", type(error).__name__)
                raise ConfigError("新设置无法启用。请检查服务器上的运行配置及供应商凭据。") from None

            # Complete an in-flight atomic write even if the queue begins shutting down.
            write = asyncio.create_task(asyncio.to_thread(save_config, {key: normalized}, self._path))
            cancelled = False
            try:
                try:
                    await asyncio.shield(write)
                except asyncio.CancelledError:
                    cancelled = True
                    await write
            except (OSError, ValueError) as error:
                if replacement is not None:
                    await _close_assistant(replacement)
                if replacement_pool is not self._pool and replacement_pool is not None:
                    await asyncio.to_thread(replacement_pool.close)
                LOGGER.warning("Could not persist a runtime setting (%s)", type(error).__name__)
                if cancelled:
                    raise asyncio.CancelledError from None
                raise ConfigError("配置文件保存失败，当前设置照常使用。") from None

            self._values = values
            self._command_scheme = self._get_command_scheme(values)
            if replacement is not None:
                old, self.assistant = self.assistant, replacement
                await _close_assistant(old)
            elif replacement_workers != self._workers:
                old_pool, self._pool = self._pool, replacement_pool
                self._workers = replacement_workers
                if old_pool is not None:
                    await asyncio.to_thread(old_pool.close)
            if cancelled:
                raise asyncio.CancelledError
            return self.status()

    async def answer(
        self, question: str, group_id: str, user_id: str, *, reasoning_effort: str | None = None,
        reply_message_id: str | None = None,
    ) -> str:
        async with self._lock:
            with use_simulation_pool(self._pool):
                options = {}
                if reasoning_effort is not None:
                    options["reasoning_effort"] = self._request_reasoning(reasoning_effort)
                if reply_message_id is not None:
                    options["reply_message_id"] = reply_message_id
                return await self.assistant.answer(question, group_id, user_id, **options)

    async def aclose(self) -> None:
        async with self._lock:
            await _close_assistant(self.assistant)
            if self._pool is not None:
                await asyncio.to_thread(self._pool.close)
