"""Load deployment settings without printing credentials."""

import os
import re
from collections.abc import Mapping
from dataclasses import replace
from getpass import GetPassWarning, getpass
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from warnings import catch_warnings, simplefilter

import httpx
from dotenv import load_dotenv
from dotenv.parser import parse_stream
from openai import AsyncOpenAI, DefaultAsyncHttpxClient

from .providers import MODEL_WAIT_SECONDS, OPENAI_INPUT_LIMIT, DeepSeekProvider, OpenAIProvider, validate_flash_response
from .routing import PRIMARY_ROUTING_RESPONSE_FORMAT, ROUTING_RESPONSE_FORMAT, RoutingMode, TopicRouter, jev_backend
from .usage import record_model_retry


CONFIG_PATH = Path(__file__).resolve().parent.parent / ".env"
MODEL_PROVIDERS = ("openai", "deepseek", "personal")
DEFAULT_MODEL_PROVIDER = "openai"
DEFAULT_MODEL_SETTINGS = {
    "OPENAI_MODEL": "gpt-6.2-sol",
    "OPENAI_REASONING_EFFORT": "max",
    "OPENAI_SERVICE_TIER": "default",
    "DEEPSEEK_MODEL": "deepseek-flash",
    "DEEPSEEK_REASONING_EFFORT": "high",
}
DEFAULT_DEEPSEEK_THINKING = True
DEFAULT_SAFE_MODE = True
DEFAULT_ROUTING_MODE = RoutingMode.MODEL
JEV_SKILL_INTENT_KEY = "JEV_SKILL_INTENT"
DEFAULT_JEV_SKILL_INTENT = False
_OPENAI_ROUTING_MODEL = "gpt-6.1-terra"
_MODEL_MAX_RETRIES = 5
PRIVATE_CONFIG_KEYS = frozenset({
    "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "JEV_API_KEY", "OPENROUTER_API_KEY", "QQ_BOT_ID", "QQ_PASSWORD",
    "LUCKYLILLIA_AUTH_TOKEN", "LUCKYLILLIA_WEBUI_PASSWORD", "ONEBOT_API_TOKEN", "ONEBOT_POST_SECRET",
    "OPENAI_FALLBACK_PROXY_URL",
})
_CONFIG_NAME = re.compile(r"[A-Z_][A-Z0-9_]*\Z")
_QQ_ACCOUNT = re.compile(r"[1-9][0-9]{4,19}\Z")
_QQ_LABEL = re.compile(r"^\s*(?:qq(?:\s*(?:账号|帐号|号码|号))?|账号|帐号|uin)\s*[:：=._-]?\s*([1-9][0-9]{4,19})(?![0-9])", re.I | re.M)


def load_config(path: str | Path = CONFIG_PATH) -> bool:
    """Load the central local config, keeping environment overrides and literal password values."""
    return load_dotenv(path, interpolate=False, encoding="utf-8-sig")


def _private_write(path: Path, text: str) -> None:
    staged = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".stronghold-config-", delete=False) as stream:
            staged = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def _check_config_value(value: str) -> None:
    if not isinstance(value, str) or any(character in value for character in "\r\n\0"):
        raise ValueError("配置值必须是单行文本")


def _config_line(name: str, value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"{name}='{escaped}'\n"


def save_config(changes: Mapping[str, str | None], path: str | Path = CONFIG_PATH) -> None:
    """Atomically edit the local .env in mode 0600. A None value removes a setting."""
    if not changes:
        return
    for name, value in changes.items():
        if not isinstance(name, str) or not _CONFIG_NAME.fullmatch(name):
            raise ValueError("配置项名称应使用大写字母、数字和下划线")
        if value is not None:
            _check_config_value(value)

    path = Path(path).expanduser().resolve()
    directory = None
    try:
        if os.name == "posix":
            import fcntl

            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            fcntl.flock(directory, fcntl.LOCK_EX)
        original = path.read_text(encoding="utf-8-sig") if path.exists() else ""
        pending = dict(changes)
        lines = []
        for entry in parse_stream(StringIO(original)):
            if entry.error:
                raise ValueError(f"配置文件第 {entry.original.line} 行格式错误")
            if entry.key not in changes:
                lines.append(entry.original.string)
                continue
            value = pending.pop(entry.key, None)
            if value is not None:
                leading = entry.original.string[:len(entry.original.string) - len(entry.original.string.lstrip())]
                lines.append(leading + _config_line(entry.key, value))
        text = "".join(lines)
        for name, value in pending.items():
            if value is not None:
                if text and not text.endswith("\n"):
                    text += "\n"
                text += _config_line(name, value)
        _private_write(path, text)
    finally:
        if directory is not None:
            os.close(directory)


def prompt_and_save_secret(name: str, path: str | Path = CONFIG_PATH) -> bool:
    if name not in PRIVATE_CONFIG_KEYS:
        raise ValueError("请选择可在终端隐藏输入的配置项")
    try:
        with catch_warnings():
            simplefilter("error", GetPassWarning)
            value = getpass(f"输入 {name}（不会回显）: ")
    except KeyboardInterrupt:
        return False
    except (EOFError, GetPassWarning) as error:
        raise ValueError("请在能隐藏输入的交互式终端运行此命令") from error
    if not value.strip():
        raise ValueError("输入为空，配置保持原值")
    save_config({name: value}, path)
    return True


def option_bool(name: str, default: bool, *, values: Mapping[str, str] | None = None) -> bool:
    settings = os.environ if values is None else values
    value = settings.get(name, "").strip().lower()
    if not value:
        return default
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} 应为 true 或 false")


def read_setting(name: str, *, values: Mapping[str, str] | None = None) -> str:
    settings = os.environ if values is None else values
    direct = settings.get(name, "").strip()
    if direct:
        return direct
    file_setting = f"{name}_FILE"
    path = settings.get(file_setting, "").strip()
    if not path:
        return ""
    try:
        with Path(path).expanduser().open(encoding="utf-8-sig") as stream:
            value = stream.read(4097)
    except (OSError, UnicodeError) as error:
        raise ValueError(f"无法读取 {file_setting} 指定的 UTF-8 文件") from error
    if len(value) > 4096:
        raise ValueError(f"{file_setting} 指定的文件过长")
    return value.strip()


def qq_account() -> str:
    value = read_setting("QQ_BOT_ID")
    if _QQ_ACCOUNT.fullmatch(value):
        return value
    matches = _QQ_LABEL.findall(value)
    if len(set(matches)) == 1:
        return matches[0]
    raise ValueError("请通过 QQ_BOT_ID 或 QQ_BOT_ID_FILE 指定一个可识别的 QQ 号")


def jev_config(*, values: Mapping[str, str] | None = None) -> dict[str, str | None]:
    settings = os.environ if values is None else values
    provider = settings.get("JEV_PROVIDER", "").strip().lower() or "typesafe"
    backend = jev_backend(provider)
    return {
        "api_key": read_setting(backend.key_setting, values=values) or None,
        "provider": provider,
        "model": settings.get("JEV_MODEL", "").strip() or None,
        "proxy_url": settings.get("JEV_PROXY_URL", "").strip() or None,
    }


def make_topic_router(
    *, values: Mapping[str, str] | None = None, model_provider: OpenAIProvider | DeepSeekProvider | None = None,
) -> TopicRouter:
    settings = os.environ if values is None else values
    raw_mode = settings.get("JEV_MODE", "").strip().lower() or DEFAULT_ROUTING_MODE.value
    try:
        mode = RoutingMode(raw_mode)
    except ValueError:
        raise ValueError("JEV_MODE 应为 model、local、shadow 或 jev") from None
    skill_intent = option_bool(JEV_SKILL_INTENT_KEY, DEFAULT_JEV_SKILL_INTENT, values=values)
    analysis_focus = option_bool("JEV_ANALYSIS_FOCUS", False, values=values)
    primary = None
    if mode is RoutingMode.MODEL:
        if isinstance(model_provider, OpenAIProvider):
            primary = replace(model_provider, reasoning_effort="low", response_format=PRIMARY_ROUTING_RESPONSE_FORMAT)
        elif isinstance(model_provider, DeepSeekProvider):
            primary = replace(model_provider, thinking=False, think_in_compact_replies=False)
        analysis_focus = False
    if mode in {RoutingMode.MODEL, RoutingMode.LOCAL} and not (skill_intent or analysis_focus):
        return TopicRouter(mode=mode, model_primary=primary, upgrade_single_path=True)
    fallback = None
    if mode is RoutingMode.JEV:
        if isinstance(model_provider, OpenAIProvider):
            fallback = replace(
                model_provider, model=_OPENAI_ROUTING_MODEL, service_tier="default", reasoning_effort="low",
                response_format=ROUTING_RESPONSE_FORMAT,
            )
        elif isinstance(model_provider, DeepSeekProvider):
            fallback = replace(model_provider, model=DEFAULT_MODEL_SETTINGS["DEEPSEEK_MODEL"], thinking=False)
    return TopicRouter(mode=mode, model_primary=primary, upgrade_single_path=True, model_fallback=fallback,
                       skill_intent=skill_intent, analysis_focus=analysis_focus,
                       billing_db=settings.get("STRONGHOLD_BILLING_DB"), **jev_config(values=values))


def bridge_launch_settings(webhook_port: int = 8080) -> dict[str, str]:
    """Build only the OneBot and loopback UI settings expected by the bridge launcher."""
    if type(webhook_port) is not int or not 1 <= webhook_port <= 65535:
        raise ValueError("Webhook 端口必须在 1–65535 之间")
    try:
        webui_port = int(os.environ.get("LUCKYLILLIA_WEBUI_PORT", "3080"))
        api = urlsplit(os.environ.get("ONEBOT_API_URL", "http://127.0.0.1:3000"))
        api_port = api.port if api.port is not None else 80
    except ValueError as error:
        raise ValueError("请检查 ONEBOT_API_URL 和 LUCKYLILLIA_WEBUI_PORT") from error
    if not 1 <= webui_port <= 65535:
        raise ValueError("LUCKYLILLIA_WEBUI_PORT 必须在 1–65535 之间")
    if (
        api.scheme != "http" or api.hostname not in {"127.0.0.1", "::1", "localhost"}
        or api.username is not None or api.path not in {"", "/"} or api.query or api.fragment
        or not 1 <= api_port <= 65535
    ):
        raise ValueError("本机桥接要求 ONEBOT_API_URL 是回环 HTTP 地址")
    api_token = read_setting("ONEBOT_API_TOKEN")
    post_secret = read_setting("ONEBOT_POST_SECRET")
    if not api_token or not post_secret:
        raise ValueError("请配置 ONEBOT_API_TOKEN 和 ONEBOT_POST_SECRET")
    return {
        "LLBOT_WEBUI_HOST": "127.0.0.1",
        "LLBOT_WEBUI_PORT": str(webui_port),
        "ONEBOT_HTTP_HOST": api.hostname,
        "ONEBOT_HTTP_PORT": str(api_port),
        "ONEBOT_HTTP_TOKEN": api_token,
        "ONEBOT_HTTP_POST_URL": f"http://127.0.0.1:{webhook_port}/onebot/v11/events",
        "ONEBOT_HTTP_POST_TOKEN": post_secret,
    }


def apply_bridge_secrets(data_directory: str | Path) -> tuple[str, ...]:
    """Apply configured passwords to a stopped local bridge, returning setting names only."""
    path = Path(data_directory)
    targets = {
        "LUCKYLILLIA_WEBUI_PASSWORD": path / "webui_token.txt",
        "LUCKYLILLIA_AUTH_TOKEN": path / "plugin-data/@luckylillia-dev+plugin-nt-protocol/auth_token.txt",
    }
    values = {name: read_setting(name) for name in targets}
    for value in values.values():
        _check_config_value(value)
    applied = []
    for name, value in values.items():
        if value:
            target = targets[name]
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            _private_write(target, value + "\n")
            applied.append(name)
    return tuple(applied)


def _openai_proxy(setting: str, values: Mapping[str, str] | None) -> httpx.Proxy | None:
    if not (url := read_setting(setting, values=values)):
        return None
    try:
        proxy = httpx.Proxy(url)
        if proxy.url.scheme in {"http", "https"} and proxy.url.host:
            return proxy
    except (ValueError, httpx.InvalidURL):
        pass
    raise ValueError(f"{setting} 需为有效的 HTTP 或 HTTPS 代理地址")


def _openai_options(settings: Mapping[str, str], provider: str) -> dict:
    def option(suffix):
        key = "OPENAI_" + suffix
        return settings.get(provider.upper() + "_" + suffix, settings.get(key, DEFAULT_MODEL_SETTINGS[key]))

    primary = _openai_proxy("OPENAI_PROXY_URL", settings)
    backup = _openai_proxy("OPENAI_FALLBACK_PROXY_URL", settings)
    if primary is not None and backup is not None and primary.url == backup.url and primary.auth == backup.auth:
        raise ValueError("OpenAI 的主代理和备用代理需使用不同的连接")
    return dict(model=option("MODEL"), service_tier=option("SERVICE_TIER"),
                reasoning_effort=option("REASONING_EFFORT"), backup_proxy=backup,
                input_token_limit=OPENAI_INPUT_LIMIT, billing_db=settings.get("STRONGHOLD_BILLING_DB"))


def make_provider(*, values: Mapping[str, str] | None = None) -> OpenAIProvider | DeepSeekProvider:
    settings = os.environ if values is None else values
    provider = settings.get("MODEL_PROVIDER", DEFAULT_MODEL_PROVIDER).strip().lower()
    if provider not in MODEL_PROVIDERS:
        raise ValueError("MODEL_PROVIDER 应为 openai、personal 或 deepseek")

    if provider == "personal":
        from .session_provider import SessionClients, SessionProvider
        return SessionProvider(
            SessionClients(settings.get("PERSONAL_PROFILE", "default")),
            **_openai_options(settings, provider),
        )

    key_setting = f"{provider.upper()}_API_KEY"
    key = read_setting(key_setting, values=values)
    if not key or not re.fullmatch(r"[A-Za-z0-9_-]{20,}", key):
        raise ValueError(f"请设置 {key_setting}，或用 {key_setting}_FILE 指向单行密钥文件")

    thinking = provider == "deepseek" and option_bool("DEEPSEEK_THINKING", DEFAULT_DEEPSEEK_THINKING, values=values)
    billing_currency = settings.get("DEEPSEEK_BILLING_CURRENCY", "USD").strip().upper() or "USD"
    if provider == "deepseek" and billing_currency not in {"CNY", "USD"}:
        raise ValueError("DEEPSEEK_BILLING_CURRENCY 应为 CNY 或 USD")
    primary = _openai_proxy("OPENAI_PROXY_URL", values) if provider == "openai" else None
    options = _openai_options(settings, provider) if provider == "openai" else {}
    hooks = {"request": [record_model_retry]}
    if provider == "deepseek":
        hooks["response"] = [validate_flash_response]
    client = AsyncOpenAI(
        api_key=key,
        base_url="https://api.openai.com/v1" if provider == "openai" else "https://api.deepseek.com",
        timeout=httpx.Timeout(MODEL_WAIT_SECONDS, connect=8.0),
        max_retries=_MODEL_MAX_RETRIES,
        http_client=DefaultAsyncHttpxClient(event_hooks=hooks,
                                          **({"proxy": primary} if primary is not None else {})),
    )
    if provider == "openai":
        return OpenAIProvider(client, **options)

    return DeepSeekProvider(
        client,
        model=settings.get("DEEPSEEK_MODEL", DEFAULT_MODEL_SETTINGS["DEEPSEEK_MODEL"]),
        reasoning_effort=settings.get("DEEPSEEK_REASONING_EFFORT", DEFAULT_MODEL_SETTINGS["DEEPSEEK_REASONING_EFFORT"]),
        thinking=thinking,
        billing_currency=billing_currency,
        billing_db=settings.get("STRONGHOLD_BILLING_DB"),
    )
