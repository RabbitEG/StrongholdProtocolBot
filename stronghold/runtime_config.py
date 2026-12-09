"""Allowlisted runtime settings for the serialized QQ command queue."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import dotenv_values

from .settings import CONFIG_PATH, option_bool, save_config
from .simulation_pool import configured_worker_count, open_simulation_pool, use_simulation_pool

if TYPE_CHECKING:
    from .assistant import Assistant


LOGGER = logging.getLogger(__name__)
_WORKERS_KEY = "STRONGHOLD_SIM_WORKERS"
_SAFE_MODE_KEY = "STRONGHOLD_SAFE_MODE"
_CITATIONS_KEY = "STRONGHOLD_SHOW_CITATIONS"
_PROVIDER_KEY = "MODEL_PROVIDER"
_PROVIDERS = ("openai", "deepseek")
_REASONING = {
    "openai": ("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    "deepseek": ("high", "max"),
}
_TIERS = ("default", "fast", "priority", "ultrafast")
_JEV = ("local", "shadow", "jev")
_MODEL_IDS = {
    "openai": re.compile(r"(?:gpt-[a-z0-9][a-z0-9._-]{0,89}|o[0-9][a-z0-9._-]{0,89})"),
    "deepseek": re.compile(r"deepseek-[a-z0-9][a-z0-9._-]{0,89}"),
}
_CONNECTION_KEYS = (
    "OPENAI_API_KEY", "OPENAI_API_KEY_FILE", "DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY_FILE",
    "JEV_API_KEY", "JEV_API_KEY_FILE", "JEV_PROVIDER", "JEV_MODEL", "JEV_PROXY_URL",
)


class ConfigError(ValueError):
    """A configuration error whose message can be shown in QQ."""


def _choose(option: str, value: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ConfigError(f"{option} 可选 {'、'.join(allowed)}。")
    return value


def _provider(values: Mapping[str, str]) -> str:
    return _choose("provider", values.get(_PROVIDER_KEY, "openai").strip().lower(), _PROVIDERS)


def _setting_change(option: str, value: str, provider: str) -> tuple[str, str]:
    option, value = option.strip().lower(), value.strip().lower()
    prefix = provider.upper()
    if option == "workers":
        if not value.isascii() or not value.isdigit() or len(value) > 2 or not 1 <= int(value) <= 64:
            raise ConfigError("workers 需要 1–64 的整数。填写 1 时串行执行。")
        return _WORKERS_KEY, str(int(value))
    if option == "provider":
        return _PROVIDER_KEY, _choose(option, value, _PROVIDERS)
    if option == "model":
        if not _MODEL_IDS[provider].fullmatch(value):
            raise ConfigError("model 需要当前供应商的模型标识。OpenAI 使用 gpt- 或 o 系列，DeepSeek 使用 deepseek- 系列。")
        return f"{prefix}_MODEL", value
    if option == "reasoning":
        return f"{prefix}_REASONING_EFFORT", _choose(option, value, _REASONING[provider])
    if option == "tier":
        if provider != "openai":
            raise ConfigError("tier 用于 OpenAI。")
        return "OPENAI_SERVICE_TIER", _choose(option, value, _TIERS)
    if option == "thinking":
        if provider != "deepseek":
            raise ConfigError("thinking 用于 DeepSeek。")
        return "DEEPSEEK_THINKING", "true" if _choose(option, value, ("on", "off")) == "on" else "false"
    if option == "mode":
        return _SAFE_MODE_KEY, "true" if _choose(option, value, ("local", "online")) == "local" else "false"
    if option == "jev":
        return "JEV_MODE", _choose(option, value, _JEV)
    if option == "citations":
        return _CITATIONS_KEY, "true" if _choose(option, value, ("on", "off")) == "on" else "false"
    raise ConfigError("没有这个群内设置。用 /config 查看可调整项。")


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
        self._workers = configured_worker_count(self._values.get(_WORKERS_KEY, "2"))
        self.assistant = self._factory(self._values)
        self._pool = open_simulation_pool(self._workers)
        self._lock = asyncio.Lock()

    def _read_settings(self) -> dict[str, str]:
        disk = dotenv_values(self._path, interpolate=False, encoding="utf-8-sig")
        return {**{key: value for key, value in disk.items() if value is not None}, **self._base_env}

    @property
    def show_citations(self) -> bool:
        return option_bool(_CITATIONS_KEY, False, values=self._values)

    def status(self) -> dict[str, str]:
        provider_name = _provider(self._values)
        provider = self.assistant.provider
        model, reasoning = provider.model, provider.reasoning_effort
        info = {
            "provider": provider_name,
            "model": model if _MODEL_IDS[provider_name].fullmatch(model) else "已在服务器配置",
            "reasoning": reasoning if reasoning in _REASONING[provider_name] else "已在服务器配置",
            "mode": "local" if option_bool(_SAFE_MODE_KEY, True, values=self._values) else "online",
            "jev": self.assistant.router.mode.value,
            "jev_status": self.assistant.router.status_label,
            "workers": str(self._workers),
            "effective_workers": str(self._pool.workers if self._pool is not None else 1),
            "citations": "on" if self.show_citations else "off",
        }
        if provider_name == "openai":
            tier = provider.service_tier
            info["tier"] = tier if tier in _TIERS else "已在服务器配置"
        else:
            info["thinking"] = "on" if provider.thinking else "off"
        return info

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
                if key not in (_WORKERS_KEY, _CITATIONS_KEY):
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

    async def answer(self, question: str, group_id: str, user_id: str) -> str:
        async with self._lock:
            with use_simulation_pool(self._pool):
                return await self.assistant.answer(question, group_id, user_id)

    async def aclose(self) -> None:
        async with self._lock:
            await _close_assistant(self.assistant)
            if self._pool is not None:
                await asyncio.to_thread(self._pool.close)
