"""Build the QQ quick-start card and the topic guides from the command registries."""

from collections.abc import Iterable

from .config_profiles import PROFILES, profile_label
from .group_commands import COMMAND_REGISTRY, COMMAND_SCHEMES, DEFAULT_COMMAND_SCHEME, HELP_TOPICS, CommandScheme
from .runtime_config import CONFIG_OPTIONS, MODEL_PRESETS
from .usage import model_display_name


_DEFAULT_SCHEME = COMMAND_SCHEMES[DEFAULT_COMMAND_SCHEME]
_PLAY_DEFAULTS = "卫戍默认环境　规程序列Ⅰ · 终极模拟 · 满练度"
_QUICK_COMMANDS = ("/ban", "/feedback", "/memory", "/memory list", "/status", "/cancel")
_EXAMPLES = (
    ("伤害分析", "500 叙时，拉和罪的 DPS 差多少？"),
    ("干员池查询", "Ban掉炎和维，五本还剩哪些人？"),
    ("国服干员卡", "阿能什么情况？"),
    ("阵容决策", "叙转谢还是转维比较好？"),
    ("练度对比", "本篇红蒂精二80和90级，攻击差多少？"),
    ("伤害图表", "比较普通和精锐克莱门莎的累计伤害，画张图。"),
)


def _command_rows(scheme: CommandScheme, keys: Iterable[str], *, quick: bool = False) -> list[dict]:
    rows = []
    for key in keys:
        spec = COMMAND_REGISTRY[key]
        forms = (spec.syntax,) if quick else spec.forms
        lines = [spec.summary]
        if quick and key == "/status":
            lines = ["查队列，戳一戳 Bot 看进度"]
        if quick and key == "/cancel":
            lines = [f"停止当前请求，详见 {scheme.prefix}help cancel"]
        if not quick:
            lines.extend(spec.details)
            if spec.permission:
                lines.append(f"权限 · {spec.permission}")
        # Keep each command and its explanation together when the manual paginates.
        team_forms = [f for f in forms if f.startswith(("/ask -队 ", "/ask -联防 ", "/ask -合战 ", "/ask -配对 "))]
        gear_forms = [f for f in team_forms if f.startswith("/ask -队 棋盘码 ")]
        compare_forms = [f for f in team_forms if f.startswith("/ask -队 甲棋盘码 -对照 ")]
        team_forms = [f for f in team_forms if f not in gear_forms + compare_forms]
        reward_forms = [f for f in forms if f.startswith("/ask 晋升三选一")]
        joint_forms = [f for f in forms if f.startswith("/ask -局 双方")]
        map_forms = [f for f in forms if f.startswith("/team map ")]
        diff_forms = [f for f in forms if f.startswith("/team diff ")]
        rows.append({"command": "\n".join(scheme.render(f) for f in forms if f not in team_forms + diff_forms + map_forms + joint_forms + gear_forms + reward_forms + compare_forms),
                     "description": "\n".join(lines)})
        if reward_forms:
            rows.append({"command": "\n".join(scheme.render(f) for f in reward_forms),
                         "description": "晋升奖励和商店一起拿\n写清三选一、店里亮出的牌和自己有几张。报手牌空几格、要拿谁或升精谁。"
                                        "\n可以要求拿完后再留一格手牌。后面排队的奖励先不算，本轮休整结束会过期。"})
        if joint_forms:
            rows.append({"command": "\n".join(scheme.render(f) for f in joint_forms),
                         "description": "两人一起刷牌\n说清两人各有几块、几本、想买谁。默认先手买一张，后手再刷。"
                                        "\n互相卡牌时各报一张愿卖的手牌。说明对子、精锐和免费刷新，卖牌的钱归持有人。"
                                        "\n店里已有目标就写明谁看到了、池里剩几份。可以等队友先刷，自己留住本排和买价。此时不同时卖牌。"})
        if gear_forms:
            rows.append({"command": "\n".join(scheme.render(f) for f in gear_forms),
                         "description": "同一张棋盘怎么守\n不卖人换装请报副本、店里亮出的牌和拟态。装备区另有几格已占也要说。\n召唤物可以指定摆法，如 B6下。也能找空格和方向，跟不手摆比。\n换几种来敌，可指定特训敌种。比较提前挪一次和看清来敌再挪。\n买人补空位要报余额、留几块和这排人选。新人默认朝右，可指定空格和方向。\n装备报一两件闲置成品。只填空位，原装备不动。"
                                        "\n可限定穿给谁、每场最多漏几只。对比单穿、集中和分穿，再拿新棋盘码。另可问先穿一件，看到来敌再穿第二件。"})
        if compare_forms:
            rows.append({"command": "\n".join(scheme.render(f) for f in compare_forms),
                         "description": "照抄哪一盘\n同图可比两到四张盘，成员可以不同。各自守同一路，试相同来敌。可问每盘只转一人、看清来敌再选。"
                                        "\n同一批人摆了两套，也能分开试换装、站位和朝向，找出哪项最有用。"})
        if map_forms:
            rows.append({"command": "\n".join(scheme.render(f) for f in map_forms),
                         "description": "换图或原图腾格。图号后贴原棋盘码，可再写要留空的格子，用空格分开。"
                                        "\n先少挪人，再少挪格。末尾可指定第几种，直接生成新码。"
                                        "\n要试打就用 -队 带原码，写清目标图、轮数和留空格。"})
        if diff_forms:
            rows.append({"command": "\n".join(scheme.render(f) for f in diff_forms),
                         "description": "查两张同图、同名单的棋盘码差在哪儿，不调用 AI。"
                                        "\n末尾加类别，从乙盘抄到甲盘并生成新码。可选多类，用空格分隔。"
                                        "\n要试打差异，提问时用 -队 和 -对照 分别带入原码，一次至多四类变化。"})
        if team_forms:
            rows.append({"command": "\n".join(scheme.render(f) for f in team_forms),
                         "description": "带阵容提问\n用队名、队伍码或棋盘码。棋盘码还带站位、装备和准备前的层数。"
                                        "\n查第 14 轮谁能换上凑层，写清手牌和不能换下的人。远见、奇迹、投资人还计手牌。"
                                        "\n只比开战层数时，队友也能只报能计入的层数。"
                                        "\n已知配对用 -合战，每场先左后右，斜杠分场。三人时最后一队单独打。"
                                        "\n配对未知用 -配对，填二至四队和一位领袖，试遍分场和左右。"
                                        "\n要连打两轮，13轮接领袖用 -联防，14轮接隐藏用 -合战。写明首战领袖和余血。没点名的隐藏目标分算六种。"})
    return rows


def _commands(scheme: CommandScheme, title: str, keys: Iterable[str], *, quick: bool = False, icon: str = "") -> dict:
    return {"kind": "commands", "title": title, "icon": icon, "rows": _command_rows(scheme, keys, quick=quick)}


def _examples(scheme: CommandScheme, *, quick=False) -> dict:
    examples = _EXAMPLES[:4] if quick else _EXAMPLES
    return {
        "kind": "examples", "title": "可以这样问", "icon": "ask",
        "rows": [{"category": category, "command": scheme.render(f"/ask {question}")} for category, question in examples],
    }


def _navigation(scheme: CommandScheme, *, back: bool = False) -> dict:
    rows = [{"command": scheme.render("/help"), "description": "返回快速入门"}] if back else [
        {"command": scheme.render(f"/help -{topic}"),
         "description": f"{title} · {scheme.prefix}aliasset" if topic == "alias" else title}
        for topic, title in HELP_TOPICS.items()
    ]
    return {"kind": "navigation", "title": "帮助导航" if back else "更多帮助", "rows": rows}


def _topic_commands(scheme: CommandScheme, topic: str, title: str) -> list[dict]:
    if topic == "task":
        return [{
            "kind": "commands", "title": "查进度、取消和续算", "icon": "status", "rows": [
                {"command": scheme.render(command), "description": description}
                for command, description in (
                    ("/status", "查看当前任务和排队数量。戳一戳 Bot 也能查进度。"),
                    ("/status -task T82", "查 T82 的进度和累计费用。把 T82 换成消息里的任务号。"),
                    ("/cancel", "停止当前请求。引用原提问或确认消息时，只取消对应任务。"),
                    ("/cancel T82", f"取消运行中或排队的 T82，也可用 {scheme.prefix}cancel -task T82。已产生的费用仍会计入，开始发送答复后不能取消。"),
                    ("/resume -task T82", "从已保存的进度继续，按本次续算的发送时间排队，可能产生新的模型费用。"),
                    ("/appendix -task T82 -v 1", "调阅第 1 版实验明细。可省略版次查最新版，或直接引用答复发指令。不会重新计算。"),
                    ("/resend -task T82", "重发已保存的答复，不调用模型。"),
                )
            ],
        }]
    if topic == "config":
        return _config_guide(scheme)
    keys = [key for key, spec in COMMAND_REGISTRY.items() if spec.topic == topic]
    if topic == "ask":
        return [_commands(scheme, "提问与计算", keys, icon=topic), {
            "kind": "options", "title": "本题设置", "icon": "ask", "rows": [
                {"command": "-队 雪队\n-换 灵知=初雪", "description": "用 " + scheme.render("/team save 雪队 角峰 锏 耶拉 灵知 野鬃") +
                 " 保存。例 " + scheme.render("/ask -队 雪队 -局 空两格，六谢三卡补谁？") + "。-换 只对本题生效。"},
                {"command": "-局\n-ban 本局", "description": "先发 " + scheme.render("/ban use MATK") +
                 "，或引用单局结果发 " + scheme.render("/ban use") + "。加 -局 可反复用这组禁用。"},
                {"command": "-ban 莱淬\n-ban MATK\n-ban 101980", "description": "用 " + scheme.render("/ban") + " 获取两字代号、四字母短码或编号，三种写法都可指定本局禁用。"},
                {"command": "-preset ds", "description": "可选 sol、deepseek（ds）、astra、personal。后两项均为 GPT-6.3 Astra High。只改本题，单项参数优先。"},
                {"command": "-model sol", "description": "sol、terra、luna、astra、flash、pro 或完整 ID，自动选择供应商。"},
                {"command": "-provider deepseek", "description": "可选 openai、personal 或 deepseek。"},
                {"command": "-reason high", "description": CONFIG_OPTIONS["reasoning"].value_hint},
                {"command": "-thinking off", "description": "DeepSeek 思考开关，on 或 off。指定推理档位会开启思考。"},
                {"command": "-tier default", "description": "OpenAI 和个人模型的服务档。非标准档可能无法估价。"},
                {"command": "-citations on", "description": "显示引用，用 off 隐藏。"},
            ]}, {
            "kind": "options", "title": "处理与状态", "icon": "status", "rows": [{
                "command": scheme.render("/cancel"),
                "description": "停止当前任务。也可引用原消息或带编号取消，例如 " + scheme.render("/cancel T82") + "。",
            }, {
                "command": scheme.render("/status -task T82"),
                "description": "回答期间每 3 分钟自动报告一次进度。同群可同时研究多题，满员后按消息发送时间排队。"
                               "排队时先收到排队提示，不再另发开始确认。可引用原提问或确认消息查进度。",
            }, {
                "command": "群内戳一戳 Bot",
                "description": "查看自己正在进行或排队的任务。没有自己的任务时可查看共享题目、进度与已知开销。"
                               "可查看阶段、当前和已完成轮次、工具次数及本轮和总耗时。没有在途任务时提示空闲。",
            }],
        }]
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


def _config_guide(scheme: CommandScheme) -> list[dict]:
    reply = "引用最新菜单回复，或 @Bot 后输入选项。" if scheme.requires_mention else "直接回复编号或名称即可。"
    rows = [
        {"command": scheme.render("/config"), "description": "查看设置，按编号选一项。\n"
         + COMMAND_REGISTRY["/config"].permission},
        {"command": scheme.render("/config model"), "description": "选供应商、型号和推理档位。\n"
         "例如 OpenAI 或个人模型 → GPT-6.2 Sol → High → 保存。\nDeepSeek 选择推理档位后会开启思考。"},
        {"command": scheme.render("/config 1"), "description": f"选当前菜单的第 1 项。{reply}\n"
         "可回复「返回」「取消」。最后回复「保存」才生效，5 分钟无操作自动退出。"},
        {"command": scheme.render("/config -reasoning"), "description": "只填参数名即可查看选项。\n"
         "加上值直接保存，例如在指令末尾加 high。"},
    ]
    models = [
        {"command": model_display_name(model), "description": model}
        for choices in dict.fromkeys(MODEL_PRESETS.values()) for model in choices
    ]
    return [
        {"kind": "options", "title": "按提示设置", "icon": "admin", "rows": rows},
        {"kind": "options", "title": "常用型号与模型 ID", "icon": "admin", "rows": models},
        {"kind": "options", "title": "常用预设", "icon": "admin", "rows": [
            {"command": scheme.render(f"/config preset {key}"), "description": profile_label(key)}
            for key in PROFILES
        ] + [{"command": scheme.render("/config sol"),
              "description": f"也可用 {scheme.render('/config ds')}、{scheme.render('/config astra')} 或 {scheme.render('/config personal')}。预览后回复「保存」。预设使用主模型分流，关闭 Jev 技能识别。"},
             {"command": scheme.render("/ask -preset astra 问题"),
              "description": f"本题用 Astra High，费用高于 Sol。详见 {scheme.render('/help -ask')}。"}]},
        {"kind": "options", "title": "整套导入与导出", "icon": "admin", "rows": [
            {"command": scheme.render("/config prompt"), "description": "复制提示词，填入需求交给 AI 生成 JSON。不要发送密钥。"},
            {"command": scheme.render("/config export"), "description": "导出当前可调参数，可作备份或交给 AI 修改。"},
            {"command": scheme.render("/config import"), "description": "按提示粘贴 JSON，检查预览后回复「保存」。也可直接把 JSON 写在指令后。"},
            {"command": scheme.render("/config apply JSON"), "description": '把 JSON 换成对象即可直接保存。\n例如 {"preset":"sol","citations":"on"}。省略的参数保持原值。'},
        ]},
        {"kind": "options", "title": "所有参数", "icon": "admin", "rows": [
            {"command": scheme.render("/help -admin"), "description": "查看推理与服务档位、仿真进程、资料来源、分流、图片上限和指令方案的可选值与默认值。"},
        ]},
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
        {"kind": "options", "title": "整组设置", "icon": "admin", "rows": [{
            "command": scheme.render("/config openai/gpt/6.2/sol/high"),
            "description": "预览主模型设置，回复「保存」生效。型号也可以写成 gpt6.2sol。\n"
                           "处理中可通过任务编号查询状态。",
        }]},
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


def help_card(scheme: CommandScheme = _DEFAULT_SCHEME, *, topic: str = "",
              restricted: bool = False) -> tuple[str, str, list[dict]]:
    """Return deterministic sections for either the rendered or the text guide."""
    intro = "用 QQ 的 @ 选中 Bot，再输入指令。" if scheme.requires_mention else ""
    defaults = {"kind": "meta", "text": _PLAY_DEFAULTS}
    if not topic:
        return "快速入门", intro, [
            {"kind": "hero", "title": "直接提问", "command": scheme.render(COMMAND_REGISTRY["/ask"].forms[0]),
             "description": f"追问用 {scheme.prefix}follow，独立提问用 {scheme.prefix}ask -new。"},
            _examples(scheme, quick=True),
            _commands(scheme, "常用指令", _QUICK_COMMANDS, quick=True),
            _navigation(scheme),
            defaults,
        ]
    if topic not in HELP_TOPICS:
        raise ValueError("未知帮助主题。")
    if topic == "all":
        blocks = []
        for key in HELP_TOPICS:
            if key == "task":  # The full command forms are already in the session section.
                continue
            blocks.extend(_topic_commands(scheme, key, "其他指令" if key == "all" else HELP_TOPICS[key]))
        blocks.extend(_config_blocks(scheme))
        blocks.append(defaults)
    else:
        blocks = _topic_commands(scheme, topic, HELP_TOPICS[topic])
        if topic == "task":
            manager = "指定账号" if restricted else "管理员"
            intro += (f"你可以管理自己的任务，{manager}可以管理本群任务。"
                      "等待中的请求按消息发送时间排序。时间相同或缺失时按接收顺序排。"
                      "帮助、配置和重发不用等模型。")
        elif topic == "ask":
            blocks.extend((_examples(scheme), defaults))
        elif topic == "admin":
            intro = f"{intro}用 {scheme.render('/config')} 查看当前设置。下列默认值适用于未单独配置的部署。"
            blocks = _config_guide(scheme)[:-1] + blocks
            blocks.extend(_config_blocks(scheme))
    if restricted:
        if topic in ("ask", "admin", "config", "all"):
            intro += "本群仅指定账号可改配置或为单题切换模型和推理档位。普通提问用默认模型。"
        for block in blocks:
            for row in block.get("rows", []):
                desc = row.get("description", "")
                if not desc:
                    continue
                desc = desc.replace(COMMAND_REGISTRY["/config"].permission, "群友均可查看，仅指定账号可修改。")
                desc = desc.replace("由管理员", "由指定账号")
                if block.get("icon") in {"alias", "skill"}:
                    for role in ("QQ 群主、QQ 群管理员和 Bot 管理员", "QQ群主、QQ 群管理员和 Bot 管理员"):
                        desc = desc.replace(role + "可以维护", "本群仅指定账号可以维护")
                row["description"] = desc
    blocks.append(_navigation(scheme, back=True))
    return HELP_TOPICS[topic], intro, blocks


def help_text(scheme: CommandScheme = _DEFAULT_SCHEME, *, topic: str = "", restricted: bool = False) -> str:
    """Render the same Help sections without images."""
    title, intro, blocks = help_card(scheme, topic=topic, restricted=restricted)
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
