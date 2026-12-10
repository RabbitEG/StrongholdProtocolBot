"""Register QQ commands and parse the active scheme's explicit syntax."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
import re

from .group_memory import FEEDBACK_CONTEXT_HOURS, MAX_FEEDBACK_INPUT, MAX_NOTE_INPUT


@dataclass(frozen=True)
class CommandScheme:
    name: str
    prefix: str
    requires_mention: bool
    description: str

    def render(self, syntax: str) -> str:
        command = self.prefix + syntax.removeprefix("/")
        return f"@Bot {command}" if self.requires_mention else command


COMMAND_SCHEMES = {
    scheme.name: scheme for scheme in (
        CommandScheme("slash_direct", "/", False, "小群可直接用斜杠指令"),
        CommandScheme("slash_mention", "/", True, "大群用真实 @ 加斜杠指令"),
        CommandScheme("hash_direct", "#", False, "与斜杠机器人共存时可直接用井号指令"),
        CommandScheme("hash_mention", "#", True, "与斜杠机器人共存时可用真实 @ 加井号指令"),
    )
}
DEFAULT_COMMAND_SCHEME = "slash_mention"
_DEFAULT_SCHEME = COMMAND_SCHEMES[DEFAULT_COMMAND_SCHEME]

HELP_TOPICS = {
    "ask": "提问与数值分析",
    "feedback": "评价与纠错",
    "memory": "群知识管理",
    "alias": "术语别名",
    "skill": "默认技能",
    "session": "讨论与上下文",
    "admin": "管理员配置",
    "all": "完整指令手册",
}


def command_scheme(name: str) -> CommandScheme:
    try:
        return COMMAND_SCHEMES[name.strip().lower()]
    except KeyError:
        raise ValueError("指令方案可选 " + "、".join(COMMAND_SCHEMES)) from None


@dataclass(frozen=True)
class GroupCommand:
    name: str
    argument: str = ""
    exchange_id: int | None = None
    reasoning_effort: str | None = None

    @property
    def is_feedback(self) -> bool:
        return self.name == "feedback" or (self.name == "invalid" and self.argument == "/feedback")

    @property
    def is_help(self) -> bool:
        return self.name == "help" or (self.name == "invalid" and self.argument == "/help")


class CommandAccess(StrEnum):
    PLAYER = "player"
    CONFIG = "config"
    BOT_ADMIN = "bot_admin"
    SESSION = "session"
    NOTE = "note"


_PERMISSION_LABELS = {
    CommandAccess.PLAYER: "",
    CommandAccess.CONFIG: "群友均可查看。群主、Bot 管理员及服务器授权账号可修改。",
    CommandAccess.BOT_ADMIN: "仅限部署者指定的 Bot 管理员。",
    CommandAccess.SESSION: "仅限 QQ 群主、QQ 群管理员或 Bot 管理员。",
    CommandAccess.NOTE: "投稿人、QQ 群主、QQ 群管理员及 Bot 管理员可删除对应投稿。",
}


def _optional_text(spec: CommandSpec, argument: str) -> GroupCommand:
    return GroupCommand(spec.name, argument)


def _invalid(spec: CommandSpec) -> GroupCommand:
    return GroupCommand("invalid", spec.command)


def _required_text(spec: CommandSpec, argument: str) -> GroupCommand:
    return _optional_text(spec, argument) if argument else _invalid(spec)


def _no_argument(spec: CommandSpec, argument: str) -> GroupCommand:
    return _invalid(spec) if argument else GroupCommand(spec.name)


def _positive_id(value: str) -> str:
    number = value.removeprefix("#")
    if number.isascii() and number.isdigit() and len(number) <= 18 and int(number) > 0:
        return str(int(number))
    return ""


def _required_id(spec: CommandSpec, argument: str) -> GroupCommand:
    number = _positive_id(argument)
    return GroupCommand(spec.name, number) if number else _invalid(spec)


def _optional_id(spec: CommandSpec, argument: str) -> GroupCommand:
    return _required_id(spec, argument) if argument else GroupCommand(spec.name)


_OPTION_END = re.compile(r"(?<!\S)--(?=\s|$)")
_REASON_OPTION = re.compile(r"(?<!\S)--?reason(?:ing)?(?=[=\s]|$)", re.I)
_ID_OPTION = re.compile(r"(?<!\S)--?id(?=[=\s]|$)", re.I)
_OPTION_VALUE = re.compile(r"(?:\s*=\s*|\s+)(\S+)")


def _text_option(argument: str, option: re.Pattern) -> tuple[str, str | None]:
    """Extract a supported flag and keep the surrounding free-form message."""
    end = _OPTION_END.search(argument)
    head, literal = (argument[:end.start()], argument[end.end():]) if end else (argument, "")
    matches = list(option.finditer(head))
    if not matches:
        return (head + literal).strip(), None
    match = matches[0]
    value = _OPTION_VALUE.match(head, match.end())
    if len(matches) != 1 or value is None or value[1].startswith("-"):
        raise ValueError("参数缺少值或重复出现。")
    left, right = head[:match.start()], head[value.end():]
    join = "\n" if "\n" in left[len(left.rstrip()):] + right[:len(right) - len(right.lstrip())] else " "
    return (left.rstrip() + join + (right + literal).lstrip()).strip(), value[1]


def _parse_ask(spec: CommandSpec, argument: str) -> GroupCommand:
    try:
        question, effort = _text_option(argument, _REASON_OPTION)
    except ValueError:
        return _invalid(spec)
    if not question or (effort and not re.fullmatch(r"[a-zA-Z]{2,12}", effort)):
        return _invalid(spec)
    return GroupCommand(spec.name, question, reasoning_effort=effort.lower() if effort else None)


def _parse_feedback(spec: CommandSpec, argument: str) -> GroupCommand:
    try:
        argument, answer_id = _text_option(argument, _ID_OPTION)
    except ValueError:
        return _invalid(spec)
    if answer_id is not None:
        number = _positive_id(answer_id)
        return GroupCommand(spec.name, argument, int(number)) if number and argument else _invalid(spec)
    if argument.startswith("#"):
        fields = argument.split(maxsplit=1)
        if len(fields) == 2 and (number := _positive_id(fields[0])):
            return GroupCommand(spec.name, fields[1], int(number))
        return _invalid(spec)
    return _required_text(spec, argument)


def _parse_config(spec: CommandSpec, argument: str) -> GroupCommand:
    if not argument:
        return GroupCommand(spec.name)
    fields = argument.split(maxsplit=1)
    if len(fields) == 2:
        key = fields[0].removeprefix("--").removeprefix("-")
        if key and len(key) <= 24 and len(fields[1]) <= 100:
            return GroupCommand("config_set", f"{key} {fields[1]}")
    return _invalid(spec)


def _parse_bot_control(spec: CommandSpec, argument: str) -> GroupCommand:
    fields = argument.lower().split()
    if fields in ([], ["-status"], ["--status"]):
        return GroupCommand(spec.name)
    if len(fields) == 2:
        scope, value = fields
        if scope in {"-group", "--group", "-all", "--all"} and value in {"on", "off"}:
            return GroupCommand(spec.name, f"{scope.lstrip('-')} {value}")
    return GroupCommand(spec.name, "invalid")


def _parse_help(spec: CommandSpec, argument: str) -> GroupCommand:
    topic = argument.lower().removeprefix("--").removeprefix("-") if len(argument) > 1 else argument
    return GroupCommand(spec.name, topic) if not topic or topic in HELP_TOPICS else _invalid(spec)


def _id_option(argument: str, option: str) -> str:
    fields = argument.split(maxsplit=1)
    if fields and fields[0] in (f"-{option}", f"--{option}"):
        return fields[1] if len(fields) == 2 else "-"
    return argument


def _parse_sessions(spec: CommandSpec, argument: str) -> GroupCommand:
    return _optional_id(spec, _id_option(argument, "before"))


def _parse_resume(spec: CommandSpec, argument: str) -> GroupCommand:
    return _required_id(spec, _id_option(argument, "id"))


def _parse_memory_list(spec: CommandSpec, argument: str) -> GroupCommand:
    candidate = _id_option(argument, "id")
    if candidate == argument:
        return _optional_text(spec, argument)
    number = _positive_id(candidate)
    return GroupCommand(spec.name, f"#{number}") if number else _invalid(spec)


def _parse_alias(spec: CommandSpec, argument: str) -> GroupCommand:
    group_set = re.fullmatch(r"-(?:-)?set\s+-(?:-)?group\s+(\S+)\s+(.+)", argument, re.I)
    if group_set:
        return GroupCommand("alias_group_set", f"{group_set[1]} {group_set[2]}")
    group_delete = re.fullmatch(r"-(?:-)?(?:del|delete)\s+-(?:-)?group\s+(\S+)", argument, re.I)
    if group_delete:
        return GroupCommand("alias_group_delete", group_delete[1])
    fields = argument.split(maxsplit=2)
    if not fields:
        return GroupCommand(spec.name)
    first = fields[0].lower().removeprefix("--").removeprefix("-")
    if not fields[0].startswith("-"):
        if len(fields) == 3 and fields[1].lower() in {"-set", "--set"}:
            return GroupCommand("alias_set", f"{fields[0]} {fields[2]}")
        return _optional_text(spec, argument)
    if first == "list":
        return _optional_text(spec, argument[len(fields[0]):].strip())
    if first == "set" and len(fields) == 3:
        return GroupCommand("alias_set", f"{fields[1]} {fields[2]}")
    if first in {"del", "delete"} and len(fields) == 2:
        return GroupCommand("alias_delete", fields[1])
    return _invalid(spec)


def _parse_alias_set(spec: CommandSpec, argument: str) -> GroupCommand:
    return _parse_alias(spec, "-set " + argument)


def _parse_alias_confirmation(spec: CommandSpec, argument: str) -> GroupCommand:
    if not argument or re.fullmatch(r"[1-9][0-9]{0,2}", argument):
        return GroupCommand(spec.name, argument)
    return _invalid(spec)


def _parse_skill(spec: CommandSpec, argument: str) -> GroupCommand:
    fields = argument.split(maxsplit=1)
    if not fields or not fields[0].startswith("-"):
        return _optional_text(spec, argument)
    action = fields[0].lower().lstrip("-")
    if len(fields) == 2 and action in {"set", "del"}:
        if action == "del" or len(fields[1].split()) >= 2:
            return GroupCommand("skill_set" if action == "set" else "skill_delete", fields[1])
    return _invalid(spec)


@dataclass(frozen=True)
class CommandSpec:
    command: str
    name: str
    topic: str
    title: str
    summary: str
    suffixes: tuple[str, ...] = ("",)
    parser: Callable[[CommandSpec, str], GroupCommand] = _no_argument
    details: tuple[str, ...] = ()
    access: CommandAccess = CommandAccess.PLAYER
    usage_note: str = ""

    @property
    def syntax(self) -> str:
        command, separator, action = self.command.partition(" ")
        return f"{command} -{action}" if separator else command

    @property
    def forms(self) -> tuple[str, ...]:
        return tuple(f"{self.syntax} {suffix}" if suffix else self.syntax for suffix in self.suffixes)

    @property
    def permission(self) -> str:
        return _PERMISSION_LABELS[self.access]


COMMAND_REGISTRY = {spec.command: spec for spec in (
    CommandSpec("/ask", "ask", "ask", "提问与计算", "提问或继续当前讨论", ("问题", "问题 -reason high"), _parse_ask, (
        "可附上盟约层数、装备、干员状态、战斗目标和时长。要接着别人的题问，可以引用 Bot 的答复或写明答复编号。",
        "涉及领袖且未指定目标时，默认比对第 15 回合的六种隐秘核心。",
        "-reason 可放在正文前或后，仅为本次提问指定推理强度。可用档位见运行配置。",
    )),
    CommandSpec("/feedback", "feedback", "feedback", "评价答复", "纠正错误、提交建议", (
        "评价内容", "-id 答复编号 评价内容",
    ), _parse_feedback, (
        "引用机器人答复，或用 -id 指定答复编号。两者都省略时，关联你在当前讨论中的最近一次答复。",
        f"每条评价最多 {MAX_FEEDBACK_INPUT} 字。待复核评价可在 {FEEDBACK_CONTEXT_HOURS} 小时内随相关追问，正式资料由维护者核验。",
    ), usage_note="可用 QQ 回复功能引用要评价的 Bot 答复。"),
    CommandSpec("/memory", "memory_add", "memory", "保存群知识", "分享游戏经验", ("知识、适用条件和来源",), _required_text, (
        f"每条最多 {MAX_NOTE_INPUT} 字。附上版本、适用条件或实测依据，原文和核验状态随投稿保存。",
    )),
    CommandSpec("/memory list", "memory_list", "memory", "查看群知识", "查询已保存的群知识", (
        "", "关键词", "-id 记忆编号",
    ), _parse_memory_list, (
        "无参数时看近期投稿。填关键词筛选，用 -id 查看单条原文及已有来源。",
    )),
    CommandSpec("/memory forget", "memory_forget", "memory", "删除群知识", "按编号删除投稿", (
        "[#]记忆编号",
    ), _required_id, access=CommandAccess.NOTE),
    CommandSpec("/alias", "alias_list", "alias", "查询和维护", "查询或维护干员、装备、盟约和策略别名", (
        "", "简称或正式名称", "-set 简称 目标名称", "-set -group 简称 目标名称", "-del 简称", "-del -group 简称",
    ), _parse_alias, (
        "支持名称片段、同音、全拼和拼音首字母。目标为盟约时，若有只带该盟约的干员，会一起列出。",
        "策略支持指令名和头像别名。头像与干员同名时可按编号选择，或填写「复奏策略」。",
        "一个候选可直接确认。多个候选的编号从 1 开始。",
        "-set 默认设置全局别名，-set -group 设置本群别名。本群设置优先。",
        "-del 删除全局别名，-del -group 删除本群别名。",
        "群友都可以查。QQ 群主、QQ 群管理员和 Bot 管理员可以维护。",
    )),
    CommandSpec("/aliasset", "alias_set", "alias", "设置别名", "设置全局或本群别名", (
        "简称 目标名称", "-group 简称 目标名称",
    ), _parse_alias_set, (
        "不带 -group 设置全局别名，加 -group 仅在本群生效。本群别名优先。",
        "目标名称有歧义时按提示使用 /yes 确认或 /no 取消。",
        "QQ 群主、QQ 群管理员和 Bot 管理员可以维护。",
    )),
    CommandSpec("/yes", "alias_confirm", "alias", "确认别名", "确认自己最近一次待确认的别名更新，5 分钟内有效。",
                ("", "候选编号"), _parse_alias_confirmation, access=CommandAccess.SESSION),
    CommandSpec("/no", "alias_cancel", "alias", "取消别名更新", "取消自己最近一次待确认的别名更新。", access=CommandAccess.SESSION),
    CommandSpec("/skill", "skill_list", "skill", "查询和维护默认技能", "按干员查看或修改本群的实战技能偏好", (
        "", "干员", "-set 干员 S3", "-set 干员 S3 S2", "-del 干员",
    ), _parse_skill, (
        "第一项是默认，后面是可比较的技能。干员可填正式名、已有别名或能唯一匹配的写法。",
        "当前问题及相关前文明确指定技能时，以指定技能为准。",
        "群友都可以查。QQ群主、QQ 群管理员和 Bot 管理员可以维护。",
    )),
    CommandSpec("/new", "new", "session", "开启共享讨论", "开启一段新讨论，旧问答留档", access=CommandAccess.SESSION),
    CommandSpec("/sessions", "sessions", "session", "查看讨论列表", "查看当前讨论、编号和各段首题", (
        "", "-before 讨论编号",
    ), _parse_sessions, ("指定编号时只显示比该编号更早的讨论。",)),
    CommandSpec("/resume", "resume", "session", "恢复旧讨论", "按讨论编号切回该段问答", (
        "-id 讨论编号",
    ), _parse_resume, access=CommandAccess.SESSION),
    CommandSpec("/config", "config", "admin", "运行配置", "查看或调整运行配置", ("", "-参数 值"), _parse_config,
                access=CommandAccess.CONFIG),
    CommandSpec("/bot", "bot_control", "admin", "服务开关", "暂停或恢复本群或整个 Bot",
                ("-status", "-group off", "-group on", "-all off", "-all on"), _parse_bot_control, (
        "全局暂停时所有群停止接收指令。恢复全局后，本群开关仍按原设置生效。",
        "暂停时已经开始的请求可以完成，排队中的请求会跳过。管理员随时可以用本指令恢复。",
    ), access=CommandAccess.BOT_ADMIN),
    CommandSpec("/status", "status", "all", "查看状态", "查看处理状态", details=("显示排队数量和部署提供的处理状态。",)),
    CommandSpec("/help", "help", "all", "打开帮助", "打开快速入门或分类说明", ("", *(f"-{topic}" for topic in HELP_TOPICS)), _parse_help),
)}
COMMAND_USAGE = {command: spec.forms for command, spec in COMMAND_REGISTRY.items()}


def parse_group_command(text: str, scheme: CommandScheme = _DEFAULT_SCHEME) -> GroupCommand | None:
    """Parse the command after the app has verified the group and mention policy."""
    parts = text.split(maxsplit=1)
    if not parts or not parts[0].startswith(scheme.prefix):
        return None

    command = "/" + parts[0][len(scheme.prefix):].lower()
    spec = COMMAND_REGISTRY.get(command)
    if spec is None:
        return None
    argument = parts[1].strip() if len(parts) == 2 else ""
    fields = argument.split(maxsplit=1)
    action = fields[0].lower().removeprefix("--").removeprefix("-") if fields else ""
    if action and (subcommand := COMMAND_REGISTRY.get(f"{command} {action}")) is not None:
        spec = subcommand
        argument = fields[1] if len(fields) == 2 else ""
    return spec.parser(spec, argument)


def usage_for(command: str, scheme: CommandScheme = _DEFAULT_SCHEME) -> str:
    spec = COMMAND_REGISTRY.get(command)
    if spec is None:
        return f"用 {scheme.render('/help')} 查看指令。"
    lines = [scheme.render(form) for form in spec.forms]
    if spec.usage_note:
        lines.append(spec.usage_note)
    return "用法\n" + "\n".join(lines)
