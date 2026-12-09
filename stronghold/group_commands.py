"""Parse explicit QQ group commands and describe them in the help card."""

from dataclasses import dataclass


@dataclass(frozen=True)
class GroupCommand:
    name: str
    argument: str = ""


def _positive_id(value: str) -> str:
    number = value.removeprefix("#")
    if number.isascii() and number.isdigit() and len(number) <= 18 and int(number) > 0:
        return str(int(number))
    return ""


def parse_group_command(text: str) -> GroupCommand | None:
    """Parse the command after the app has verified the bot mention and group."""
    parts = text.split(maxsplit=1)
    if not parts:
        return None

    command = parts[0].lower()
    argument = parts[1].strip() if len(parts) == 2 else ""
    if command == "/ask":
        return GroupCommand("ask", argument) if argument else GroupCommand("invalid", "/ask")
    if command == "/config":
        if not argument:
            return GroupCommand("config")
        fields = argument.split(maxsplit=1)
        if len(fields) == 2 and len(fields[0]) <= 24 and len(fields[1]) <= 100:
            return GroupCommand("config_set", argument)
        return GroupCommand("invalid", "/config")
    if command == "/memory":
        if not argument:
            return GroupCommand("invalid", "/memory")
        option = argument.split(maxsplit=1)
        if option[0].lower() == "list":
            return GroupCommand("memory_list", option[1] if len(option) == 2 else "")
        if option[0].lower() == "forget":
            if number := _positive_id(option[1] if len(option) == 2 else ""):
                return GroupCommand("memory_forget", number)
            return GroupCommand("invalid", "/memory forget")
        return GroupCommand("memory_add", argument)
    if command == "/sessions" and not argument:
        return GroupCommand("sessions")
    if command in ("/sessions", "/resume"):
        number = _positive_id(argument)
        return GroupCommand(command[1:], number) if number else GroupCommand("invalid", command)
    if command in ("/help", "/new", "/status"):
        return GroupCommand(command[1:]) if not argument else GroupCommand("invalid", command)
    return None


def usage_for(command: str) -> str:
    return {
        "/ask": "用法  @Bot /ask 问题",
        "/memory": "用法  @Bot /memory 知识、适用条件和来源",
        "/memory list": "用法  @Bot /memory list，可附关键词或 #编号",
        "/memory forget": "用法  @Bot /memory forget 记忆编号",
        "/new": "用法  @Bot /new",
        "/sessions": "用法  @Bot /sessions，附上编号可查看更早的讨论。",
        "/resume": "用法  @Bot /resume 讨论编号。用 /sessions 看编号。",
        "/config": "用法  @Bot /config 查看配置，@Bot /config workers 32 等可更改配置。",
        "/status": "用法  @Bot /status",
        "/help": "用法  @Bot /help",
    }.get(command, "用 @Bot /help 查看指令。")


def help_card() -> tuple[str, str, list[dict]]:
    return (
        "使用说明",
        "我可以查卫戍协议资料、核对战斗机制、计算收益和做伤害仿真。用 QQ 的 @ 功能选中我，在同一条消息里输入指令。",
        [
            {
                "kind": "table",
                "headers": ["指令", "用途"],
                "rows": [
                    ["`/ask 问题`", "查数值、比较配置或做仿真。"],
                    ["`/memory 知识`", "整理并保存一条本群知识。附上适用条件、版本或实测依据。"],
                    ["`/memory list`", "查看本群近期知识。可加关键词筛选，或加 `#编号` 查看单条。"],
                    ["`/memory forget`", "加上编号删除自己提交的知识，如 `/memory forget 12`。群主和管理员也可删除。"],
                    ["`/new`", "群主或管理员开启一段新的共享讨论。已存问答和知识会继续保留。"],
                    ["`/sessions`", "查看本群讨论编号、首个问题和当前讨论。附编号可看更早的讨论。"],
                    ["`/resume 编号`", "群主或管理员切回指定讨论，之后的 /ask 接着该段讨论。"],
                    ["`/config`", "查看模型、运行模式和仿真进程数。群主及部署者授权的账号可修改。"],
                    ["`/status`", "查看队列里剩余的请求和工作模式。"],
                    ["`/help`", "重新打开本说明。"],
                ],
            },
            {
                "kind": "formula",
                "title": "示例",
                "lines": [
                    "`@Bot /ask 找 40 灵巧还是进阶克莱门莎？`",
                    "`@Bot /memory 实测条件、观察结果和出处`",
                ],
            },
            {
                "kind": "conditions",
                "title": "群内使用",
                "lines": [
                    "机器人只响应带上述指令的 @。请求按到达顺序处理，会提示排队及当前阶段。",
                    "群内问答与保存的知识会长期存储，成员后续提问可引用相关内容。群成员分享的知识保留其来源和核验状态。",
                ],
            },
        ],
    )
