"""Allowlisted runtime settings for the serialized QQ command queue."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from copy import copy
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
# 「“全能的”可露希尔」终端主题普通话语音「模拟开始2」
ASK_OPENING_NOTICE = "协议运行正常，我们开始吧！"
_WORKERS_KEY = "STRONGHOLD_SIM_WORKERS"
_SAFE_MODE_KEY = "STRONGHOLD_SAFE_MODE"
_CITATIONS_KEY = "STRONGHOLD_SHOW_CITATIONS"
_COMMAND_SCHEME_KEY = "QQ_COMMAND_SCHEME"
_IMAGE_LIMIT_KEY = "QQ_REPORT_IMAGE_LIMIT"
DEFAULT_REPORT_IMAGE_LIMIT = 2
_PROVIDER_KEY = "MODEL_PROVIDER"
_PROVIDERS = MODEL_PROVIDERS
PROVIDER_LABELS = {"openai": "OpenAI", "deepseek": "DeepSeek", "personal": "个人模型"}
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


def _image_limit_value(value: str, provider: str) -> str:
    if value not in ("1", "2", "3", "4", "5", "6"):
        raise ConfigError("image_limit 需要 1–6 的整数。")
    return value


MODEL_PRESETS = {
    "openai": ("gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna", "gpt-6.3-astra"),
    "deepseek": ("deepseek-flash", "deepseek-v4-pro"),
}
# The session uses the same model family and reasoning choices as the API.
_REASONING["personal"] = _REASONING["openai"]
_MODEL_IDS["personal"] = _MODEL_IDS["openai"]
MODEL_PRESETS["personal"] = MODEL_PRESETS["openai"]
_MODEL_HINT = "可按菜单选型号，也能填写自定义 ID。OpenAI 和个人模型使用 gpt- 或 o 系列，DeepSeek 使用 deepseek- 系列。"


def preset_model(provider: str, value: str) -> str | None:
    """Accept the displayed model name or its compact spelling."""
    def compact(text: str) -> str:
        return re.sub(r"[-_ /]+", "", text.lower())

    for model in MODEL_PRESETS[provider]:
        if compact(value) in (compact(model), compact(model_display_name(model))):
            return model
    return None


def _model_value(value: str, provider: str) -> str:
    if model := preset_model(provider, value):
        return model
    if not _MODEL_IDS[provider].fullmatch(value):
        raise ConfigError("用 /config model 按编号选型号。常用 ID 有 " + "、".join(MODEL_PRESETS[provider]) + "。")
    return value


def _provider_defaults(key: str) -> str:
    return " · ".join(f"{label} {DEFAULT_MODEL_SETTINGS[f'{provider.upper()}_{key}']}"
                      for provider, label in PROVIDER_LABELS.items() if provider != "personal") + " · 个人模型沿用 OpenAI"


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

    def supports(self, provider: str) -> bool:
        family = "openai" if provider == "personal" else provider
        return self.only_provider is None or family == self.only_provider

    @property
    def value_hint(self) -> str:
        if self.choices_by_provider is not None:
            return "。".join(f"{PROVIDER_LABELS[provider]} {' / '.join(choices)}"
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
    "tier": ConfigOption("{prefix}_SERVICE_TIER", "服务档位", "模型与推理", "用于 OpenAI 和个人模型。账号和模型需要支持所选档位。",
                         "default", DEFAULT_MODEL_SETTINGS["OPENAI_SERVICE_TIER"], _TIERS, only_provider="openai"),
    "thinking": ConfigOption("DEEPSEEK_THINKING", "思考开关", "模型与推理", "仅用于 DeepSeek。",
                             "on", "on" if DEFAULT_DEEPSEEK_THINKING else "off", tuple(_SWITCH),
                             only_provider="deepseek", stored_values=_SWITCH),
    "workers": ConfigOption(_WORKERS_KEY, "仿真进程数", "计算与检索", "1 为串行，实际进程数受服务器 CPU 配额限制。",
                            "32", SIM_WORKERS_DEFAULT, parse=_worker_value, input_hint=f"1–{SIM_WORKERS_MAX}"),
    "mode": ConfigOption(_SAFE_MODE_KEY, "资料模式", "计算与检索", "使用本地资料，或启用部署允许的网页检索。",
                          "local", "local" if DEFAULT_SAFE_MODE else "online", tuple(_SEARCH_MODE), stored_values=_SEARCH_MODE),
    "jev": ConfigOption("JEV_MODE", "问题分流", "计算与检索", "model 主模型判断，local 本地判断，shadow 用 Jev 对照本地结果，jev 优先采用 Jev。",
                         "model", DEFAULT_ROUTING_MODE.value, _JEV),
    "jev_skill_intent": ConfigOption(
        JEV_SKILL_INTENT_KEY, "Jev 技能识别", "计算与检索", "允许 Jev 辅助判断玩家在本次提问中指定的技能。",
        "on", "on" if DEFAULT_JEV_SKILL_INTENT else "off", tuple(_SWITCH), stored_values=_SWITCH,
    ),
    "citations": ConfigOption(_CITATIONS_KEY, "引用展示", "群内使用", "在答复底部显示或隐藏资料引用。",
                               "on", "on" if _DEFAULT_CITATIONS else "off", tuple(_SWITCH), stored_values=_SWITCH),
    "image_limit": ConfigOption(_IMAGE_LIMIT_KEY, "每条消息图片数量", "群内使用", "超过这个页数或图片合计超过 4 MiB 时发 PDF 群文件。",
                                "2", str(DEFAULT_REPORT_IMAGE_LIMIT), parse=_image_limit_value, input_hint="1–6"),
    "command_scheme": ConfigOption(_COMMAND_SCHEME_KEY, "指令方案", "群内使用", "切换输入方式，保存后使用新方案。",
                                    "hash_direct", DEFAULT_COMMAND_SCHEME, tuple(COMMAND_SCHEMES)),
}


_RUNTIME_KEYS = frozenset(
    spec.key.format(prefix=provider.upper()) for spec in CONFIG_OPTIONS.values() for provider in MODEL_PROVIDERS
)


def _setting_change(option: str, value: str, provider: str) -> tuple[str, str]:
    option, value = option.strip().lower(), value.strip().lower()
    spec = CONFIG_OPTIONS.get(option)
    if spec is None:
        raise ConfigError("没有这个群内设置。用 /config 查看可调整项。")
    if not spec.supports(provider):
        raise ConfigError(f"{option} 用于 {PROVIDER_LABELS[spec.only_provider]}。")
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
        group_prefix: str = "", group_defaults: Mapping[str, str] | None = None,
    ):
        self._factory = build_assistant
        self._path = Path(path)
        self._base_env = dict(os.environ if base_env is None else base_env)
        self._prefix = group_prefix
        self._defaults = dict(group_defaults or {})
        if self._prefix and not re.fullmatch(r"QQ_GROUP_[1-9][0-9]{0,19}_", self._prefix):
            raise ValueError("群配置前缀无效")
        self._values = self._read_settings()
        _image_limit_value(self._values.get(_IMAGE_LIMIT_KEY, str(DEFAULT_REPORT_IMAGE_LIMIT)).strip(), "")
        self._command_scheme = self._get_command_scheme(self._values)
        self._workers = configured_worker_count(self._values.get(_WORKERS_KEY, SIM_WORKERS_DEFAULT))
        self.assistant = self._factory(self._values)
        self._pool = open_simulation_pool(self._workers)
        self._lock = asyncio.Lock()
        self._borrowed = 0
        self._retired = []

    def _read_settings(self) -> dict[str, str]:
        disk = dotenv_values(self._path, interpolate=False, encoding="utf-8-sig")
        values = {**{key: value for key, value in disk.items() if value is not None}, **self._base_env}
        if self._prefix:
            # Share deployment credentials, never inherit mutable switches from another group.
            for key in _RUNTIME_KEYS:
                values.pop(key, None)
                if self._prefix + key in values:
                    values[key] = values[self._prefix + key]
                elif key in self._defaults:
                    values[key] = self._defaults[key]
        return values

    @property
    def show_citations(self) -> bool:
        return option_bool(_CITATIONS_KEY, _DEFAULT_CITATIONS, values=self._values)

    @property
    def image_limit(self) -> int:
        value = self._values.get(_IMAGE_LIMIT_KEY, str(DEFAULT_REPORT_IMAGE_LIMIT)).strip()
        return int(_image_limit_value(value, ""))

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
            "image_limit": str(self.image_limit),
            "command_scheme": self.command_scheme.name,
        }
        if router.skill_intent:
            info["jev_skill_intent_status"] = "Jev 已配置" if router.enabled else "未配置 Jev 密钥，使用本地解析"
        if provider_name in ("openai", "personal"):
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
        return f"{ASK_OPENING_NOTICE}（{model} {effort} · {settings}）"

    async def set(self, option: str, value: str) -> dict[str, str]:
        return await self.set_many({option: value})

    async def set_model(self, provider: str, model: str, reasoning: str) -> dict[str, str]:
        """Activate a complete selection with one client swap and one atomic write."""
        choices = {"provider": provider, "model": model, "reasoning": reasoning}
        if provider == "deepseek":
            choices["thinking"] = "on"
        return await self.set_many(choices)

    def _changes(self, choices: Mapping[str, str]) -> dict[str, str]:
        provider = _provider(self._values)
        changes = {}
        for option in sorted(choices, key=lambda name: name.lower() != "provider"):
            key, normalized = _setting_change(option, choices[option], provider)
            if key == _PROVIDER_KEY:
                provider = normalized
            if self._prefix + key in self._base_env:
                if self._base_env[self._prefix + key] != normalized:
                    raise ConfigError("这项由启动环境固定。请在服务器的启动配置中修改。")
            else:
                changes[key] = normalized
        return changes

    async def _with_credentials(self, values: dict[str, str]) -> None:
        disk = await asyncio.to_thread(self._read_settings)
        for setting in _CONNECTION_KEYS:
            values.pop(setting, None)
            if setting in disk:
                values[setting] = disk[setting]

    async def _drain_retired(self):
        retired, self._retired = self._retired, []
        for assistant, pool in retired:
            if assistant is not None:
                await _close_assistant(assistant)
            if pool is not None:
                await asyncio.to_thread(pool.close)

    @asynccontextmanager
    async def _borrow(self):
        # Pin the current client and simulation pool, without blocking configuration writes.
        async with self._lock:
            scoped = copy(self)
            scoped._lock = asyncio.Lock()
            scoped._borrowed = 0
            scoped._retired = []
            self._borrowed += 1
        try:
            yield scoped
        finally:
            self._borrowed -= 1
            if not self._borrowed:
                await self._drain_retired()

    @asynccontextmanager
    async def for_request(self, choices: Mapping[str, str]):
        """Borrow the pool and conversation state, keeping the active configuration untouched."""
        if set(choices) - {"provider", "model", "reasoning", "thinking", "tier", "citations", "jev", "jev_skill_intent"}:
            raise ConfigError("这项设置不能用于单次提问。")
        async with self._borrow() as scoped:
            original = scoped.assistant
            scoped._values = {**scoped._values, **scoped._changes(choices)}
            if set(choices) - {"citations"}:
                try:
                    await scoped._with_credentials(scoped._values)
                    scoped.assistant = scoped._factory(scoped._values)
                except (OSError, RuntimeError, TypeError, ValueError):
                    raise ConfigError("无法启用本次模型设置，请检查供应商凭据。") from None
            try:
                if hasattr(original, "conversations"):
                    scoped.assistant.conversations = original.conversations
                yield scoped
            finally:
                if scoped.assistant is not original:
                    await _close_assistant(scoped.assistant)

    async def set_many(self, choices: Mapping[str, str]) -> dict[str, str]:
        async with self._lock:
            changes = self._changes(choices)
            if not changes:
                return self.status()
            replacement = None
            replacement_workers = int(changes.get(_WORKERS_KEY, self._workers))
            replacement_pool = self._pool
            values = {**self._values, **changes}
            rebuild = changes.keys() - {_WORKERS_KEY, _CITATIONS_KEY, _COMMAND_SCHEME_KEY, _IMAGE_LIMIT_KEY}
            try:
                if rebuild:
                    await self._with_credentials(values)
                if replacement_workers != self._workers:
                    replacement_pool = open_simulation_pool(replacement_workers)
                if rebuild:
                    replacement = self._factory(values)
            except (OSError, RuntimeError, TypeError, ValueError) as error:
                if replacement_pool is not self._pool and replacement_pool is not None:
                    await asyncio.to_thread(replacement_pool.close)
                LOGGER.warning("Could not initialize a new runtime configuration (%s)", type(error).__name__)
                raise ConfigError("新设置无法启用。请检查服务器上的运行配置及供应商凭据。") from None

            # Complete an in-flight atomic write even if the queue begins shutting down.
            persisted = {self._prefix + key: value for key, value in changes.items()}
            write = asyncio.create_task(asyncio.to_thread(save_config, persisted, self._path))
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
            old, old_pool = self.assistant, self._pool
            if replacement is not None:
                self.assistant = replacement
            self._pool, self._workers = replacement_pool, replacement_workers
            if old is not self.assistant or old_pool is not self._pool:
                self._retired.append((old if old is not self.assistant else None,
                                      old_pool if old_pool is not self._pool else None))
                if not self._borrowed:
                    await self._drain_retired()
            if cancelled:
                raise asyncio.CancelledError
            return self.status()

    async def answer(
        self, question: str, group_id: str, user_id: str, *, reasoning_effort: str | None = None,
        reply_message_id: str | None = None, context_mode: str = "auto",
    ) -> str:
        async with self._borrow() as scoped:
            with use_simulation_pool(scoped._pool):
                options = {}
                if context_mode != "auto":
                    options["context_mode"] = context_mode
                if reasoning_effort is not None:
                    options["reasoning_effort"] = scoped._request_reasoning(reasoning_effort)
                if reply_message_id is not None:
                    options["reply_message_id"] = reply_message_id
                return await scoped.assistant.answer(question, group_id, user_id, **options)

    async def aclose(self) -> None:
        async with self._lock:
            await _close_assistant(self.assistant)
            if self._pool is not None:
                await asyncio.to_thread(self._pool.close)
