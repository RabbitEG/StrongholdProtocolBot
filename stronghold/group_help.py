"""Build the QQ quick-start card and the topic guides from the command registries."""

from collections.abc import Iterable

from .group_commands import COMMAND_REGISTRY, COMMAND_SCHEMES, DEFAULT_COMMAND_SCHEME, HELP_TOPICS, CommandScheme
from .runtime_config import CONFIG_OPTIONS


_DEFAULT_SCHEME = COMMAND_SCHEMES[DEFAULT_COMMAND_SCHEME]
_PLAY_DEFAULTS = "默认环境　规程序列Ⅰ · 终极模拟 · 满练度"
_QUICK_COMMANDS = ("/ask", "/feedback", "/memory", "/memory list", "/status")
_EXAMPLES = (
    ("伤害分析", "500 叙时，拉和罪的 DPS 差多少？"),
    ("干员池查询", "Ban掉炎和维，五本还剩哪些人？"),
    ("阵容决策", "叙转谢还是转维比较好？"),
    ("伤害图表", "比较普通和精锐克莱门莎的累计伤害，画张图。"),
)


def _command_rows(scheme: CommandScheme, keys: Iterable[str], *, quick: bool = False) -> list[dict]:
    rows = []
    for key in keys:
        spec = COMMAND_REGISTRY[key]
        forms = (spec.syntax,) if quick else spec.forms
        lines = [spec.summary]
        if not quick:
            lines.extend(spec.details)
            if spec.permission:
                lines.append(f"权限 · {spec.permission}")
        rows.append({"command": "\n".join(scheme.render(form) for form in forms), "description": "\n".join(lines)})
    return rows


def _commands(scheme: CommandScheme, title: str, keys: Iterable[str], *, quick: bool = False, icon: str = "") -> dict:
    return {"kind": "commands", "title": title, "icon": icon, "rows": _command_rows(scheme, keys, quick=quick)}


def _examples(scheme: CommandScheme) -> dict:
    return {
        "kind": "examples", "title": "可以这样问", "icon": "ask",
        "rows": [{"category": category, "command": scheme.render(f"/ask {question}")} for category, question in _EXAMPLES],
    }


def _navigation(scheme: CommandScheme, *, back: bool = False) -> dict:
    rows = [{"command": scheme.render("/help"), "description": "返回快速入门"}] if back else [
        {"command": scheme.render(f"/help -{topic}"),
         "description": f"{title} · {scheme.prefix}aliasset" if topic == "alias" else title}
        for topic, title in HELP_TOPICS.items()
        if topic not in {"ask", "feedback"}
    ]
    return {"kind": "navigation", "title": "帮助导航" if back else "更多帮助", "rows": rows}


def _topic_commands(scheme: CommandScheme, topic: str, title: str) -> list[dict]:
    keys = [key for key, spec in COMMAND_REGISTRY.items() if spec.topic == topic]
    if topic == "admin":
        return [_commands(scheme, COMMAND_REGISTRY[key].title, (key,), icon=topic) for key in keys]
    if topic != "session":
        if len(keys) == 1:
            title = COMMAND_REGISTRY[keys[0]].title
        elif topic == "memory":
            title = "群知识指令"
        elif topic == "alias":
            title = "别名指令"
        return [_commands(scheme, title, keys, icon=topic)]
    view = [key for key in keys if not COMMAND_REGISTRY[key].permission]
    manage = [key for key in keys if COMMAND_REGISTRY[key].permission]
    return [
        _commands(scheme, "查看讨论", view, icon="session"),
        _commands(scheme, "管理共享讨论", manage, icon="admin"),
    ]


def _config_blocks(scheme: CommandScheme) -> list[dict]:
    grouped = {}
    for name, option in CONFIG_OPTIONS.items():
        lines = [option.title, option.description, option.value_hint]
        if option.default:
            lines.append(f"默认 {option.default}。")
        grouped.setdefault(option.category, []).append({
            "command": scheme.render(f"/config -{name} {option.example}"),
            "description": "\n".join(line for line in lines if line),
        })
    return [
        *({"kind": "options", "title": title, "icon": "admin", "rows": rows} for title, rows in grouped.items()),
        {
            "kind": "options", "title": "指令方案", "icon": "admin",
            "rows": [
                {"command": preset.render("/ask 你的问题"),
                 "description": f"{preset.name}{'（当前）' if preset == scheme else ''} · {preset.description}。"}
                for preset in COMMAND_SCHEMES.values()
            ],
        },
    ]


def help_card(scheme: CommandScheme = _DEFAULT_SCHEME, *, topic: str = "") -> tuple[str, str, list[dict]]:
    """Return deterministic sections for either the rendered or the text guide."""
    intro = "用 QQ 的 @ 选中 Bot，再输入指令。" if scheme.requires_mention else ""
    defaults = {"kind": "meta", "text": _PLAY_DEFAULTS}
    if not topic:
        return "快速入门", intro, [
            {"kind": "hero", "title": "直接提问", "command": scheme.render(COMMAND_REGISTRY["/ask"].forms[0]),
             "description": "查机制、算伤害和概率、比较阵容、生成图表。"},
            _examples(scheme),
            _commands(scheme, "常用指令", _QUICK_COMMANDS, quick=True),
            _navigation(scheme),
            defaults,
        ]
    if topic not in HELP_TOPICS:
        raise ValueError("未知帮助主题。")
    if topic == "all":
        blocks = []
        for key in HELP_TOPICS:
            blocks.extend(_topic_commands(scheme, key, "其他指令" if key == "all" else HELP_TOPICS[key]))
        blocks.extend(_config_blocks(scheme))
        blocks.append(defaults)
    else:
        blocks = _topic_commands(scheme, topic, HELP_TOPICS[topic])
        if topic == "ask":
            blocks.extend((_examples(scheme), defaults))
        elif topic == "admin":
            intro = f"{intro}用 {scheme.render('/config')} 查看当前设置。下列默认值适用于未单独配置的部署。"
            blocks.extend(_config_blocks(scheme))
    blocks.append(_navigation(scheme, back=True))
    return HELP_TOPICS[topic], intro, blocks


def help_text(scheme: CommandScheme = _DEFAULT_SCHEME, *, topic: str = "") -> str:
    """Render the same Help sections without images."""
    title, intro, blocks = help_card(scheme, topic=topic)
    paragraphs = ["\n".join(line for line in (title, intro) if line)]
    for block in blocks:
        kind = block["kind"]
        if kind == "meta":
            paragraphs.append(block["text"])
        elif kind == "hero":
            paragraphs.append("\n".join(block[key] for key in ("title", "command", "description")))
        else:
            pairs = (f"{row['category']} · {row['command']}" if kind == "examples" else
                     f"{row['command']}\n{row['description']}" for row in block["rows"])
            paragraphs.append("\n".join((block["title"], *pairs)))
    return "\n\n".join(paragraphs)
