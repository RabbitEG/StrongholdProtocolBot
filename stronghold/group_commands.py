"""Register QQ commands and parse the active scheme's explicit syntax."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
import re

from .board_codes import ASSAULT_CONTEXT, PAIRING_CONTEXT, PARTY_CONTEXT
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
    "task": "任务与排队",
    "feedback": "评价与纠错",
    "memory": "群知识管理",
    "alias": "术语别名",
    "skill": "默认技能",
    "session": "讨论与上下文",
    "config": "模型与配置",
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
    ask_options: tuple[tuple[str, str], ...] = ()
    context_mode: str = "auto"
    ban_code: str = ""
    appendix_page: int = 1
    team: str = ""
    swap: str = ""
    second_team: str = ""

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
_ASK_OPTION = re.compile(r"(?<!\S)--?(reason(?:ing)?|preset|model|provider|thinking|tier|citations|new|ban|局|队|换|对照|联防|合战|配对)(?=[=\s]|$)", re.I)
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
    end = _OPTION_END.search(argument)
    head, literal = (argument[:end.start()], argument[end.end():]) if end else (argument, "")
    options = {}
    mode = "follow" if spec.command == "/follow" else "auto"
    pieces, start = [], 0
    for match in _ASK_OPTION.finditer(head):
        key = match[1].lower()
        if key in ("new", "局"):
            if head[match.end():].startswith("="):
                return _invalid(spec)
            if key == "局":
                if "ban" in options:
                    return _invalid(spec)
                options["ban"] = "本局"
            elif mode == "auto":
                mode = "fresh"
            else:
                return _invalid(spec)
            pieces.append(head[start:match.start()])
            start = match.end()
            continue
        if key == "reason":
            key = "reasoning"
        value = _OPTION_VALUE.match(head, match.end())
        if key in options or not value or value[1].startswith("-"):
            return _invalid(spec)
        if key == "合战":
            groups = [re.split("[、,，]", field) for field in re.split("[/／]", value[1])]
            parts = [x for group in groups for x in group]
            if (list(map(len, groups)) not in ([2], [2, 1], [2, 2])
                    or any(not x or len(x) > 100 or x.startswith("-") for x in parts)):
                return _invalid(spec)
            options[key] = ",".join(parts).lower()
        elif key in ("联防", "对照", "配对"):
            if key == "配对" and re.search("[/／]", value[1]):
                return _invalid(spec)
            parts = re.split("[、,，]", value[1])
            low, high = (1, 3) if key == "对照" else (2, 4)
            if not low <= len(parts) <= high or any(not v or len(v) > 100 or v.startswith("-") for v in parts):
                return _invalid(spec)
            options[key] = ",".join(parts).lower()
        elif len(value[1]) > 100:
            return _invalid(spec)
        else:
            options[key] = value[1].lower()
        pieces.append(head[start:match.start()])
        start = value.end()
    pieces.append(head[start:])
    if literal:
        pieces.append(literal)
    question = ""
    for piece in pieces:
        pending = question[len(question.rstrip()):] + piece[:len(piece) - len(piece.lstrip())]
        question = question.rstrip() + ("\n" if "\n" in pending else " ") + piece.lstrip()
    question = question.strip()
    code = options.pop("ban", "")
    team, swap = options.pop("队", ""), options.pop("换", "")
    second = options.pop("对照", "")
    assault = options.pop("合战", "")
    party = options.pop("联防", "")
    matching = options.pop("配对", "")
    if party or assault or matching:
        if team or second or sum(map(bool, (party, assault, matching))) != 1:
            return _invalid(spec)
        team, second = (party or assault or matching).split(",", 1)
    if (swap or second) and not team:
        return _invalid(spec)
    effort = options.pop("reasoning", None)
    if not question or (effort and not re.fullmatch(r"[a-zA-Z]{2,12}", effort)):
        return _invalid(spec)
    if party:
        question += "\n" + PARTY_CONTEXT
    if matching:
        question += "\n" + PAIRING_CONTEXT[matching.count(",") + 1]
    if assault:
        question += "\n" + ASSAULT_CONTEXT[assault.count(",") + 1]
    return GroupCommand(spec.name, question, reasoning_effort=effort, ask_options=tuple(options.items()),
                        context_mode=mode, ban_code=code.upper() if code.isascii() else code,
                        team=team, swap=swap, second_team=second)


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
    if argument.startswith(("{", "```")):
        return GroupCommand("config_import", argument)
    fields = argument.split(maxsplit=1)
    action = fields[0].lstrip("-").lower()
    if len(fields) == 2 and action in ("import", "apply", "preset"):
        return GroupCommand("config_" + action, fields[1])
    if len(fields) == 1 and len(argument) <= 100:
        choice = argument.removeprefix("--").removeprefix("-").lower()
        if not choice or (argument.startswith("-") and not choice[0].isalpha()):
            return _invalid(spec)
        return GroupCommand("config_choice", choice)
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
    if topic in {"follow", "ban"}:
        topic = "ask"
    if topic in {"cancel", "status", "resend", "queue"}:
        topic = "task"
    return GroupCommand(spec.name, topic) if not topic or topic in HELP_TOPICS else _invalid(spec)


def _id_option(argument: str, option: str) -> str:
    fields = argument.split(maxsplit=1)
    if fields and fields[0] in (f"-{option}", f"--{option}"):
        return fields[1] if len(fields) == 2 else "-"
    return argument


def _parse_sessions(spec: CommandSpec, argument: str) -> GroupCommand:
    return _optional_id(spec, _id_option(argument, "before"))


def _parse_appendix(spec: CommandSpec, argument: str) -> GroupCommand:
    m = re.fullmatch(r"(?:-task +([Tt][1-9]\d{0,17}))?(?: *-v +([1-9]\d{0,8}))?(?: *-p +([1-9]\d{0,8}))?", argument)
    if not m:
        return _invalid(spec)
    return GroupCommand(spec.name, (m[1] or "").upper(), int(m[2]) if m[2] else None,
                        appendix_page=int(m[3] or 1))


def _parse_personal(spec: CommandSpec, argument: str) -> GroupCommand:
    return GroupCommand(spec.name, argument) if argument in ("", "-on", "-off") else _invalid(spec)


def _parse_decision(spec: CommandSpec, argument: str) -> GroupCommand:
    match = re.fullmatch(r"-id +([0-9a-fA-F]{8})", argument)
    return GroupCommand(spec.name, match[1].lower()) if match else _invalid(spec)


def _parse_resume(spec: CommandSpec, argument: str) -> GroupCommand:
    return _required_id(spec, _id_option(argument, "id"))


def _parse_task(spec: CommandSpec, argument: str) -> GroupCommand:
    """An omitted task ID is resolved from the QQ reply by the transport layer."""
    if not argument:
        return GroupCommand(spec.name)
    match = re.fullmatch(r"[Tt]([0-9]{1,19})", argument)
    if not match or not 0 < int(match[1]) <= 2**63 - 1:
        return _invalid(spec)
    return GroupCommand(spec.name, f"T{int(match[1])}")


def _parse_resend(spec: CommandSpec, argument: str) -> GroupCommand:
    fields = argument.split(maxsplit=1)
    if not fields or fields[0].lower() not in {"-task", "--task"}:
        return _invalid(spec)
    return _parse_task(spec, fields[1] if len(fields) == 2 else "")


def _parse_cancel(spec: CommandSpec, argument: str) -> GroupCommand:
    if argument.startswith("-"):
        fields = argument.split(maxsplit=1)
        if fields[0].lower() not in {"-task", "--task"}:
            return _invalid(spec)
        if len(fields) == 1:
            return GroupCommand(spec.name, "quote")
        argument = fields[1]
    return _parse_task(spec, argument)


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
    CommandSpec("/ask", "ask", "ask", "提问与计算", "提问或继续当前讨论", (
        "问题", "-new 问题", "-ban 莱淬 四本还剩哪些人？", "-局 已有角峰和锏，空六格，能开哪些六加三？",
        "-局 -队 雪队 六本十块，差两格开六谢三卡，这排有初雪，先买还是刷掉？",
        "-局 六本还剩十块，初雪和哈洛德任一张就行，够八成吗？",
        "-局 六本10块首选初雪，哈洛德、雪猎、极光也行。想八成能买到一个，第几排开始收替补？",
        "-局 三本12块，升本3块，还有一次免费刷。要买齐初雪和灵知，先升还是先刷？",
        "-局 四本剩十块，升本六块，余来了第三张。想找锏，先升本再买？",
        "-局 双方六本十块，我收初雪或哈洛德，队友只收初雪，谁先刷？",
        "-局 双方六本，魔王只剩1份，我有4块店里亮了，队友10块没见到，要等队友先刷吗？",
        "-局 双方一本4块，我有角峰对子和一张野鬃，队友反过来。互相卡牌，什么时候卖才容易都升精？",
        "晋升三选一锏、逻各斯、夕，店里锏、真理、魔王。真理对子，手牌空1格，6块留1块，锏和魔王都要，先领还是先买？",
        "四本有一张普通促销券，狙击镜或可靠怀表都行。现在开还是升六再开？",
        "第6轮有0块，手里一只普通驮兽储蓄罐，店里第二只3块。还要付5块，开出多少再买？",
        "-队 雪队 -对照 炎队 第五轮各守一路，联防后各扣几血？",
        "-联防 雪队,炎队,冰队 第五轮谁去帮守？甲只剩五血，能活吗？",
        "-联防 乌,炎队 第13轮各剩3血，守完原盘接着打矩兽。甲左乙右，能进隐藏吗？",
        "-合战 雪队,炎队/盾队 第14轮矩兽，合计40血，两场各扣几血，能进隐藏吗？",
        "-配对 雪队,炎队,盾队 第14轮矩兽，共24血，谁落单最危险？",
        "-合战 乌,炎队 第14轮矩兽接着打胄，共3血，塔露拉带哪个技能能两轮都过？",
        "-队 雪队 第14轮谢拉格有390层，队友能算800层，手牌有魔王和初雪，换谁够进隐藏的层数？",
        "-队 雪队 第五轮我这路只挪一人，站哪能少漏？",
        "-队 棋盘码 锏和角峰手里各一张空装，店里都有。手牌满，一份拟态，怎么对调装备最省？",
        "-队 棋盘码 第5轮鸿雪的打字机摆哪格、朝哪？不手摆呢？",
        "-队 棋盘码 第5轮飞行、隐匿、复苏各试2场，只动耶拉，哪格最稳？",
        "-队 棋盘码 第5轮有6块想留3块，店里初雪、哈洛德、真理和魔王，买谁放哪能少漏？",
        "-队 棋盘码 第5轮，手里炎国短刀和可靠怀表分给谁？试3场，每场最多漏9只，能留一件吗？",
        "-队 棋盘码 第5轮复苏、特异、折射各试2场，金炎国短刀和金可靠怀表先穿一件，看怪再穿另一件，每场能压到8漏以内吗？",
        "-队 甲棋盘码 -对照 乙棋盘码,丙棋盘码 第5轮飞行、隐匿、复苏，照抄哪盘最稳？每场最多漏9只，至少存几张盘？",
        "-队 甲棋盘码 -对照 乙棋盘码 第五轮，换装和转向只抄哪项就能少漏？",
        "领袖轮固定靶，锏 S3 要开出第七次技能，留几血？",
        "问题 -reason high", "-preset ds 问题", "-model sol -reason high 问题",
    ), _parse_ask, (
        "默认自动判断是否追问。加 -new 只按这条问题计算，忽略引用和旧问答，不清空群讨论，也不会停掉正在算的题。",
        "涉及领袖且未指定目标时，默认比对第 15 回合的六种隐秘核心。",
        "装备选取可以问「角峰已戴天马之盔。再拿一盔一枪，怎样给锏天马之耀，又不用角峰补穿？」",
        "刷装备可以问「三到六本刷到奥术法阵要多久？画张分布图」。默认看几刷内出现，也可指定恰好第几刷出现。购买预算另算。",
        "参数可放在问题前或后，只影响本题和续算。用 -- 分隔含参数名的原文。",
    )),
    CommandSpec("/ban", "ban", "ask", "识别或随机抽取 Ban 位", "识图查 Ban 位，选本局，抽卡默认十连", (
        "", "random", "抽卡", "随机 10", "莱淬", "MATK", "101980", "list", "cancel",
        "use MATK", "use", "current", "clear",
    ), _optional_text, (
        "use 和一张截图一起发，认出就选局。也可用 use 加代号，或引用单局记录发 use。current 查看，clear 清除。只对自己在本群生效。",
        "提问或追问加 -局 才带入所选局。换局不影响已排队的问题。",
        "只查不选就直接带图发 ban，或收到提示后 2 分钟内单发一张图。保留三排盟约图标。",
        "random 或「随机」等概率抽一局，大小盟约各禁 5 个。识图和抽取都不调用 AI。",
        "抽卡、随机或 random 后加数量可抽 1 到 30 组。每抽独立，可能重复。批量只显示编号、代号和角色，不写入最近记录。",
        "首字代表核心禁用，次字代表附加禁用。莱淬、MATK 和 #101980 指同一局，均可用于 -ban。",
        "查两字代号时优先匹配现行原字，找不到就显示同音第一组，也可输入全拼。旧版汉字映射已停用，查旧局请用短码或编号。用 -ban 指定对局请复制查到的短码。",
        "提问时可按拼音查代号，支持首字、次字、两字连拼和汉字混拼。按现行表单字首选读音匹配，忽略声调。",
        "首字和次字都优先取自实际出池的干员。借字仅帮助记忆，另列本局出池示例。多盟约干员须按调配池规则核对。",
        "list 看本群最近五组，cancel 取消等图。提问和追问均可加 -ban 代号，续算沿用。省略时由模型按上下文判断。",
    )),
    CommandSpec("/team", "team", "ask", "我的常用阵容", "按名字保存干员，提问加 -队 才使用", (
        "save 雪队 角峰 锏 耶拉 灵知 野鬃", "list", "show 雪队", "check", "check 雪队 5", "swap 雪队 灵知 初雪",
        "set 雪队 角峰 锏 耶拉 初雪 野鬃", "share 雪队", "cover 2 雪队", "bench 雪队 1", "del 雪队",
        "map 05 棋盘码", "map 05 棋盘码 C4 第2种",
        "diff 甲棋盘码 乙棋盘码", "diff 甲棋盘码 乙棋盘码 装备 朝向",
        "board 04", "board 04 雪队 C5 B4左*S3 D2 B2 C7",
        "board 04 雪队 C5 B4左*S3 D2 B2 C7 锏=金精准狙击镜+可靠怀表 谢拉格=190",
    ), _optional_text, (
        "仅本人在本群能管理和选用。列表、名单和回答仍在群内可见。每队 1 至 8 人，只存干员名。",
        "选局后 check 看哪些队能从零买齐，指定队名看缺谁和补位。末尾可加本数，默认六本。",
        "save 新增，show 查看，swap 永久换一人，set 替换全队，del 删除。加入任务后按当时的名单计算。",
        "提问加 -队 雪队 可与 -局 同用。临时改人加 -换 灵知=初雪，不改保存的名单。",
        "同题带两队用 -队 雪队 -对照 炎队。再加两队可写 -对照 炎队,冰队,风队。-换 只改本题甲队。",
        "各守一路可用 -联防 雪队,炎队,冰队，按甲乙丙丁座次填二至四队。可混用自己的队名、队伍码和同图棋盘码。",
        "领袖战已知配对用 -合战 雪队,炎队/盾队，未知用 -配对 雪队,炎队,盾队。",
        "开局前用 cover 2 从存档里挑最互补的两队，末尾可加必留的队名。bench 雪队 1 看只练一个替补选谁能保住原核心档。",
        "share 生成只含名单的队伍码。其他人可把码填在 -队、-对照 或 check 后，也可用 save 新队 队伍码 另存。",
        "board 加图号查普通轮可用格，再加队名和各人站位生成棋盘码。用 -队 或 -对照 带入，board 加码查看。临时换人保留格子、朝向、精锐和装备，技能重新选。",
        "在棋盘码后加 B4.1=炎国短刀 可只换第一件，B4=无 卸下两件，谢拉格=0 清除层数。修改后发新码，不改原码。",
    )),
    CommandSpec("/follow", "ask", "ask", "接着问", "明确沿用原题，优先采用新条件", (
        "那改成300层呢", "T82 那五本呢", "-ban MNAV 换成这局呢", "答复 #82 改成300层呢",
    ), _parse_ask, (
        "接自己在当前讨论的上一题。它还在排队或计算时，沿用题设重算。可引用 Bot 答复、写任务号 T82 或指定答复编号来追问群友。支持同样的模型参数。",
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
    CommandSpec("/skill", "skill_list", "skill", "查询和维护默认技能", "按干员查看或修改全局默认技能，所有群共用", (
        "", "干员", "-set 干员 S3", "-set 干员 S3 S2", "-del 干员",
    ), _parse_skill, (
        "第一项是默认，后面是可比较的技能。干员可填正式名、已有别名或能唯一匹配的写法。",
        "当前问题及相关前文明确指定技能时，以指定技能为准。",
        "群友都可以查。QQ群主、QQ 群管理员和 Bot 管理员可以维护。",
    )),
    CommandSpec("/appendix", "task_appendix", "session", "调阅实验明细", "引用答复或指定任务号和版次，查看存档的实测或试算明细，不重新算。",
                ("", "-task T82", "-task T82 -v 1", "-task T82 -v 1 -p 2"), _parse_appendix,
                ("长试算表分成多份，默认看第一份。加 -p 2 可看第二份。",)),
    CommandSpec("/solo", "personal", "session", "个人讨论", "不带参数查看状态，开启后可续接自己的讨论。消息仍在群内可见。",
                ("", "-on", "-off"), _parse_personal),
    CommandSpec("/confirm", "research_accept", "session", "同意研究变更", "原提问者确认指定变更或扩大研究，5 分钟有效。",
                ("-id 8位确认码",), _parse_decision),
    CommandSpec("/decline", "research_decline", "session", "拒绝研究变更", "保留原研究或只看小规模结果。",
                ("-id 8位确认码",), _parse_decision),
    CommandSpec("/new", "new", "session", "开启共享讨论", "开启一段新讨论，旧问答留档", access=CommandAccess.SESSION),
    CommandSpec("/sessions", "sessions", "session", "查看讨论列表", "查看当前讨论、编号和各段首题", (
        "", "-before 讨论编号",
    ), _parse_sessions, ("指定编号时只显示比该编号更早的讨论。",)),
    CommandSpec("/resume", "resume", "session", "恢复旧讨论", "按讨论编号切回该段问答", (
        "-id 讨论编号",
    ), _parse_resume, access=CommandAccess.SESSION),
    CommandSpec("/cancel", "task_cancel", "session", "取消任务", "停止正在处理的请求", (
        "", "T82", "-task T82",
    ), _parse_cancel, (
        "同一讨论有多道题时可指定任务号。也可引用提问或确认消息，或指定编号取消排队中的任务。",
        "本人可取消自己的任务。群友提议修改或停止，须经原提问者确认。具有本群任务管理权限的账号可取消他人的任务。已开始发送的答复不能取消。",
        "已产生的费用仍会计入。取消后可按编号手动续算。",
    )),
    CommandSpec("/resume task", "task_resume", "session", "继续任务", "继续本人任务或由管理员继续本群任务", (
        "", "T82",
    ), _parse_task, ("省略编号时，引用任务的提问、开始处理消息或答复。",)),
    CommandSpec("/status task", "task_status", "session", "查看任务", "查看共享题或本人的个人讨论进度", (
        "", "T82",
    ), _parse_task, ("省略编号时，引用任务的提问、开始处理消息或答复。",)),
    CommandSpec("/resend", "task_resend", "session", "重发任务答复", "重发本人任务答复或由管理员重发本群任务答复", (
        "-task", "-task T82",
    ), _parse_resend, ("省略编号时，引用任务的提问、开始处理消息或答复。",)),
    CommandSpec("/config", "config", "admin", "运行配置", "查看当前设置，按编号逐步修改",
                ("", "model", "preset", "prompt", "export", "import", "apply JSON", "-参数 值"), _parse_config,
                ("只填参数名会列出选项，带值的指令直接生效。模型向导和示例见配置帮助。",),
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

_ASK_ATTACHED_CHINESE = re.compile(r"(?:ask|follow)(?=[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f])", re.I)


def parse_group_command(text: str, scheme: CommandScheme = _DEFAULT_SCHEME) -> GroupCommand | None:
    """Parse the command after the app has verified the group and mention policy."""
    leading = text.lstrip()
    if leading.startswith(scheme.prefix):
        remainder = leading[len(scheme.prefix):]
        if match := _ASK_ATTACHED_CHINESE.match(remainder):
            return _parse_ask(COMMAND_REGISTRY["/" + match.group().lower()], remainder[match.end():].strip())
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
