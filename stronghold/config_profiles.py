"""Shared, credential-free settings for JSON, presets and single questions."""

import json
import re

from .runtime_config import CONFIG_OPTIONS, MODEL_PRESETS, ConfigError, _setting_change, preset_model
from .usage import model_display_name

_ASTRA_HIGH = dict(model="gpt-6.3-astra", reasoning="high", tier="default")

PROFILES = {
    "sol": ("Sol 模式", dict(provider="openai", model="gpt-6.2-sol", reasoning="high", tier="default")),
    "deepseek": ("全 DeepSeek", dict(provider="deepseek", model="deepseek-flash", reasoning="high", thinking="on")),
    "astra": ("Astra 模式", dict(provider="openai", **_ASTRA_HIGH)),
    "personal": ("个人模型", dict(provider="personal", **_ASTRA_HIGH)),
}
_PROVIDER_ALIASES = {"ds": "deepseek", "dpsk": "deepseek", "gpt": "openai"}
_PROFILE_ALIASES = {
    # Keep old settings and resumable task overrides readable.
    "luxury": "astra", "奢侈": "astra", "奢侈模式": "astra", "最奢侈": "astra",
    "高配": "astra", "高配模式": "astra",
    "openai": "sol", "全openai": "sol", "gpt": "sol", "standard": "sol", "常规": "sol",
    "ds": "deepseek", "dpsk": "deepseek", "deepseek全家桶": "deepseek",
}
_SWITCHES = {"citations", "thinking", "jev_skill_intent"}


def profile_key(value: str) -> str:
    value = value.strip().lower().replace(" ", "")
    for key, (title, _) in PROFILES.items():
        label = title.lower().replace(" ", "")
        if value in (label, label.removesuffix("模式")):
            return key
    return _PROFILE_ALIASES.get(value, value)


def profile_label(key: str) -> str:
    title, settings = PROFILES[key]
    tier = {"fast": " Fast", "default": " 标准档"}.get(settings.get("tier"), "")
    return f"{title} · {model_display_name(settings['model'])} {settings['reasoning'].capitalize()}{tier}"


def model_profile(status: dict[str, str]) -> str:
    """Identify model settings only. Routing and other switches are shown separately."""
    return next((title for title, settings in PROFILES.values()
                 if all(status.get(k) == v for k, v in settings.items())), "自定义")


def resolve_settings(options: dict, current: str, *, ask: bool = False) -> dict[str, str]:
    """Expand the base preset first, then validate explicit values against the final provider."""
    if not options or not isinstance(options, dict):
        raise ConfigError("请提供一个非空的 JSON 对象。")
    allowed = {"provider", "model", "thinking", "reasoning", "tier", "citations"} if ask else set(CONFIG_OPTIONS)
    if options.keys() - allowed - {"preset"}:
        raise ConfigError("含有不支持的字段。只能填写配置菜单里的参数，请勿发送密钥。")
    explicit = {}
    for key, value in options.items():
        if type(value) is bool and key in _SWITCHES:
            value = "on" if value else "off"
        if type(value) is int and key in {"workers", "image_limit"}:
            value = str(value)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100:
            raise ConfigError(f"{key} 的值无效。请按配置帮助填写。")
        explicit[key] = value.strip().lower()
    choices = {}
    requested = explicit.get("provider", current)
    if "preset" in explicit:
        preset = explicit.pop("preset")
        profile = profile_key(preset)
        if profile not in PROFILES:
            raise ConfigError("预设可选 " + "、".join(PROFILES) + "。")
        choices.update(PROFILES[profile][1], jev="model", jev_skill_intent="off")
        if (
            choices["provider"] == "openai" and requested == "personal"
            and preset not in ("openai", "全openai", "gpt")
        ):
            choices["provider"] = "personal"
    if "provider" in explicit:
        explicit["provider"] = _PROVIDER_ALIASES.get(explicit["provider"], explicit["provider"])
    if "model" in explicit:
        value = explicit["model"]
        preferred = explicit.get("provider", choices.get("provider", current))
        for vendor in sorted(MODEL_PRESETS, key=lambda name: name != preferred):
            models = MODEL_PRESETS[vendor]
            model = preset_model(vendor, value) or next(
                (item for item in models if model_display_name(item).lower().split()[-1] == value), None)
            if model:
                if explicit.setdefault("provider", vendor) != vendor:
                    raise ConfigError("型号与供应商不匹配。")
                explicit["model"] = model
                break
        else:
            raise ConfigError("型号可选 sol、terra、luna、astra、flash、pro 或对应的完整 ID。")
    if choices and explicit.get("provider", choices["provider"]) != choices["provider"]:
        raise ConfigError("所选供应商与预设冲突。请去掉预设或改用同一供应商。")
    choices.update(explicit)
    provider = choices.get("provider", current)
    if provider not in MODEL_PRESETS:
        raise ConfigError("供应商可选 openai、personal 或 deepseek。")
    if provider == "deepseek" and "reasoning" in explicit:
        if ask and explicit.get("thinking") == "off":
            raise ConfigError("指定推理档位时需要开启思考，请去掉 -thinking off。")
        choices["thinking"] = explicit.get("thinking", "on")
    for key, value in choices.items():
        _setting_change(key, value, provider)
    return choices


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError("JSON 字段重复，请为每个参数只保留一个值。")
        result[key] = value
    return result


def parse_config_json(text: str, provider: str) -> dict[str, str]:
    if len(text) > 4096:
        raise ConfigError("配置 JSON 过长，请控制在 4096 字以内。")
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text.strip(), re.I | re.S)
    try:
        data = json.loads(fenced[1] if fenced else text, object_pairs_hook=_unique_object)
    except ConfigError:
        raise
    except (ValueError, RecursionError):
        raise ConfigError("JSON 格式有误，请检查双引号、逗号和大括号。") from None
    return resolve_settings(data, provider)


def export_settings(status: dict[str, str]) -> str:
    data = {key: status[key] for key in CONFIG_OPTIONS if key in status}
    if "model" in data and data["model"] not in MODEL_PRESETS.get(data.get("provider"), ()):
        raise ConfigError("当前是自定义型号，无法用预设型号导出。")
    return json.dumps(data, ensure_ascii=False, indent=2)


def config_prompt() -> str:
    lines = [
        "请根据我的需求，为卫戍协议 QQ Bot 生成一个可导入的 JSON 对象。只输出 JSON，使用双引号，不要解释、注释或 Markdown。",
        "我的需求：【填写用途、预算、速度和质量偏好】",
        "只写需要改变的字段，省略的设置保持原值。不得包含密钥、网址、账号、环境变量和嵌套对象。除非我明确要求，不改指令方案、联网权限、仿真进程数。",
        "可以先选 preset，再用同一供应商的字段覆盖。以下预设均使用所选主模型分流，关闭 Jev 技能识别。",
        *(f"{key} = {profile_label(key)}" for key in PROFILES),
        "也可不用预设，直接指定 provider、model、reasoning。以下是允许的字段与取值，开关用字符串 on 或 off。",
        *(f"{key}（{spec.title}） " + ("，".join(f"{vendor} 用 {' / '.join(models)}" for vendor, models in MODEL_PRESETS.items())
          if key == "model" else spec.value_hint) for key, spec in CONFIG_OPTIONS.items()),
        "tier 适用于 OpenAI 和 personal，sol、astra 和 personal 预设均使用 default。thinking 仅适用于 DeepSeek，off 时不使用推理档位。workers、image_limit 用整数。",
        "mode 的 local 为本地资料，online 使用部署允许的联网检索。jev 的 model 由主模型分流，local 为本地分流，shadow 为 Jev 对照，jev 为优先 Jev。默认优先 model。",
        '例子 {"preset":"deepseek","citations":"on","image_limit":2}',
    ]
    return "\n".join(lines)
