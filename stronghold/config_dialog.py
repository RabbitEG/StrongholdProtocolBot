"""Per-member, short-lived menus for the QQ configuration command."""

from __future__ import annotations

from dataclasses import dataclass, field
from time import monotonic

from .config_profiles import (
    PROFILES, model_profile, parse_config_json, profile_key, profile_label, resolve_settings,
)
from .group_commands import COMMAND_SCHEMES, CommandScheme
from .runtime_config import CONFIG_OPTIONS, MODEL_PRESETS, PROVIDER_LABELS, ConfigError, RuntimeConfig, preset_model
from .usage import model_display_name

DIALOG_SECONDS = 300
_CONTROLS = {"返回", "上一步", "back", "取消", "cancel", "保存", "确认", "save"}
EXTRA_ACTIONS = {"preset": "常用预设", "import": "导入 JSON", "prompt": "获取 AI 提示词", "export": "导出当前 JSON"}
_LABELS = {
    "on": "开启", "off": "关闭", "online": "允许联网", "local": "本地",
    "model": "主模型判断", "shadow": "Jev 影子对照", "jev": "Jev 优先",
    **{key: scheme.description for key, scheme in COMMAND_SCHEMES.items()},
}


def config_values(status: dict[str, str]) -> dict[str, str]:
    return {key: status[key] for key in CONFIG_OPTIONS if key in status}


def model_label(provider: str, model: str, reasoning: str) -> str:
    return f"{PROVIDER_LABELS[provider]} / {model_display_name(model)} / {reasoning.capitalize()}"


def model_path(text: str) -> list[str] | None:
    """Resolve a slash-separated preset to the same preview as the step-by-step menu."""
    provider, _, rest = text.partition("/")
    name, _, effort = rest.rpartition("/")
    choices = CONFIG_OPTIONS["reasoning"].choices_by_provider
    if provider not in MODEL_PRESETS or effort not in choices[provider]:
        return None
    model = preset_model(provider, name)
    return ["model", provider, model, effort] if model else None


@dataclass
class ConfigDialog:
    original: dict[str, str]
    path: list[str] = field(default_factory=list)
    expires: float = field(default_factory=lambda: monotonic() + DIALOG_SECONDS)
    prompt_id: str | None = None
    batch: dict[str, str] = field(default_factory=dict)

    @property
    def step(self) -> str:
        if not self.path:
            return "menu"
        if self.path[0] == "model":
            return ("provider", "model", "reasoning", "save")[len(self.path) - 1]
        return self.path[0] if len(self.path) == 1 else "save"

    @property
    def provider(self) -> str:
        if len(self.path) >= 2 and self.path[0] == "model":
            return self.path[1]
        return self.original.get("provider", "openai")

    def options(self) -> tuple[str, ...]:
        step = self.step
        if step == "menu":
            model = ("model",) if "model" in self.original else ()
            return model + tuple(key for key in config_values(self.original) if key not in ("model", "provider")) + tuple(EXTRA_ACTIONS)
        if step == "preset":
            return tuple(PROFILES)
        if step == "import":
            return ()
        if step == "model":
            return MODEL_PRESETS[self.provider]
        if step == "save":
            return ()
        spec = CONFIG_OPTIONS[step]
        if spec.choices_by_provider:
            return spec.choices_by_provider[self.provider]
        return spec.choices

    def selection(self, text: str) -> str | None:
        options = self.options()
        if text.isascii() and text.isdigit() and len(text) <= 2:
            if self.step in ("workers", "image_limit"):
                return text
            if 1 <= int(text) <= len(options):
                return options[int(text) - 1]
        if text in options:
            return text
        if self.step == "menu" and text == "选择模型":
            return "model"
        if self.step == "preset" and profile_key(text) in PROFILES:
            return profile_key(text)
        if self.step == "model":
            model = preset_model(self.provider, text)
            if model:
                return model
            return next((key for key in options if model_display_name(key).split()[-1].lower() == text), None)
        for key in options:
            if self.step == "menu" and text == (EXTRA_ACTIONS[key] if key in EXTRA_ACTIONS else CONFIG_OPTIONS[key].title).lower():
                return key
            if self.step != "menu" and key in _LABELS and text == _LABELS[key].lower():
                return key
        return None

    def accepts(self, text: str) -> bool:
        if self.step == "import" and text.startswith(("{", "```")):
            return True
        return text in _CONTROLS or self.selection(text) is not None or (
            text.isascii() and text.isdigit() and len(text) <= 2
        )

    def _summary(self) -> str:
        if self.batch:
            label = profile_label(self.path[-1]) + "\n" if self.path[0] == "preset" else ""
            return label + "\n".join(f"{CONFIG_OPTIONS[key].title}　{self.original.get(key, '未设置')} → {value}"
                                     for key, value in self.batch.items())
        if self.path[0] == "model":
            _, provider, model, effort = self.path
            extra = "（开启思考）" if provider == "deepseek" else ""
            return f"{model_label(provider, model, effort)}{extra}\n模型 ID  {model}"
        key, value = self.path
        return f"{CONFIG_OPTIONS[key].title}　{self.original.get(key, '未设置')} → {value}"

    def render(self, scheme: CommandScheme, *, editable: bool = True, restricted: bool = False) -> str:
        step = self.step
        options = self.options()
        if step == "menu":
            lines = ["当前配置", f"模型档位　{model_profile(self.original)}"]
            if editable:
                lines.append(f"切换档位　{scheme.render('/config preset')}（Sol、DeepSeek、Astra）")
            for number, key in enumerate(options, 1):
                if key in EXTRA_ACTIONS:
                    if editable:
                        lines.append(f"{number}. {EXTRA_ACTIONS[key]}　{key}")
                elif key == "model":
                    model = self.original["model"]
                    effort = "关闭思考" if self.original.get("thinking") == "off" else self.original["reasoning"]
                    label = model_label(self.provider, model, effort)
                    lines.append(f"{number}. 选择模型　{label}\n    {model}")
                else:
                    value = self.original[key]
                    description = _LABELS.get(value, value)
                    if key == "mode" and value == "local":
                        description = "仅本地资料"
                    if key == "command_scheme":
                        description = COMMAND_SCHEMES[value].render("/ask")
                    display = description if editable else f"{key}  {value}"
                    if key == "workers" and self.original.get("effective_workers", value) != value:
                        display += f"（实际 {self.original['effective_workers']}）"
                    if key in {"jev", "jev_skill_intent"} and (detail := self.original.get(key + "_status")):
                        display += f"（{detail}）"
                    lines.append(f"{number}. {CONFIG_OPTIONS[key].title}　{display}")
            lines.append(f"\n参数说明和示例见 {scheme.render('/help -config')}")
            if not editable:
                lines.append("仅部署者指定的账号可以修改。" if restricted else "群主、Bot 管理员及授权账号可以修改。")
                return "\n".join(lines)
            lines.append("想改哪一项？")
        elif step == "save":
            lines = ["确认以下设置", self._summary(), "回复「保存」后，下条请求起生效。"]
        elif step == "preset":
            lines = ["选哪套预设？", *(f"{i}. {profile_label(key)}（{key}）" for i, key in enumerate(options, 1)),
                     "使用所选主模型分流，关闭 Jev 技能识别。其余配置保留。"]
        elif step == "import":
            hint = "引用这条消息粘贴" if scheme.requires_mention else "直接粘贴"
            return (f"{hint} JSON，核对预览后回复「保存」。不要发送密钥。\n"
                    '例如 {"preset":"sol","citations":"on"}\n'
                    f"需要给 AI 的提示词可发 {scheme.render('/config prompt')}。\n返回 · 取消 · 5 分钟内有效")
        else:
            spec = CONFIG_OPTIONS[step]
            if step == "model":
                lines = [f"{PROVIDER_LABELS[self.provider]} · 选哪个型号？"]
            elif step == "reasoning":
                model = self.path[2] if self.path[0] == "model" else self.original["model"]
                lines = [f"{model_display_name(model)} · 选哪个推理档位？"]
                if self.path[0] == "reasoning" and self.original.get("thinking") == "off":
                    lines.append(f"思考已关闭。用 {scheme.render('/config -thinking on')} 开启后才会使用该档位。")
            elif step == "provider":
                lines = ["选哪个模型供应商？"]
            else:
                lines = [spec.title, spec.description]
            if not options:
                lines.append(f"直接填写数值，范围 {spec.value_hint}。当前为 {self.original.get(step, '未设置')}。")
            for number, key in enumerate(options, 1):
                if step == "model":
                    label = f"{model_display_name(key)}  ·  {key}"
                elif step == "provider":
                    label = PROVIDER_LABELS[key]
                else:
                    label = f"{key}  ·  {_LABELS[key]}" if key in _LABELS else key
                current = self.provider == self.original.get("provider") and self.original.get(step) == key
                lines.append(f"{number}. {label}" + ("（当前）" if current else ""))
        action = "保存" if step == "save" else "1"
        example = scheme.render(f"/config {action}")
        hint = "引用菜单回复" if scheme.requires_mention else "直接回复"
        if step == "save":
            hint += f"或发 {example}"
        else:
            hint += ("编号或名称" if options else "数值") + f"，也可发 {example}"
        lines.append(f"\n{hint}\n返回 · 取消 · 5 分钟内有效")
        return "\n".join(lines)

    async def advance(self, text: str, config: RuntimeConfig) -> str | None:
        """Return a final response or stay in the dialog for another selection."""
        self.expires = monotonic() + DIALOG_SECONDS
        if text in {"取消", "cancel"}:
            return "已取消配置。"
        if text in {"返回", "上一步", "back"}:
            self.batch.clear()
            if self.path:
                self.path.pop()
            return None
        if text in {"保存", "确认", "save"} and self.step == "save":
            summary = self._summary()
            if self.batch:
                await config.set_many(self.batch)
            elif self.path[0] == "model":
                await config.set_model(*self.path[1:])
            else:
                await config.set(*self.path)
            return f"配置已保存，下条请求起生效\n{summary}"
        if self.step == "import":
            self.batch = parse_config_json(text, self.provider)
            self.path.append("json")
            return None
        value = self.selection(text)
        if value is None:
            raise ConfigError("请从当前选项里选一个。")
        if self.step == "preset":
            self.batch = resolve_settings({"preset": text if text in ("personal", "openai", "全openai", "gpt") else value}, self.provider)
        if self.step in {"workers", "image_limit"}:
            option = CONFIG_OPTIONS[self.step]
            value = option.parse(value, self.provider)
        self.path.append(value)
        return None
