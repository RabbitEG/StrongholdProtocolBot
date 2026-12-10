"""Recognize strategy tradeoffs that need a quantitative model."""

import re


_DECISION_ACTION = re.compile(
    r"转职|转谢|转维|装备|分配|主[ＣCc]|副(?:盟约|约)|流派|阵容|开[36三六]|凑[36三六]|"
    r"升本|运营|抓牌|叠层|进阶|精锐|灵巧|狙击镜|[36三六]\s*(?:叙|谢|维|阿|炎)"
)
_TRADEOFF = re.compile(r"还是|二选一|对比|优先|哪个(?:好|值|强)|哪[个种套]更|怎么选|怎么配|值不值|划算|要不要|先.{1,18}再|要不")
_RESEARCH = re.compile(r"仿真|蒙特卡洛|完整\s*(?:战斗|Boss|作战)|全场|共享(?:计数器|随机)|[全逐]队|多目标|灵敏度|敏感性|参数扫描", re.I)
_CROSSOVER = re.compile(r"反超|超过|追平|追上|赶上|打平|交(?:叉)?点")
_FIGHT_OUTPUT = re.compile(r"累计伤害|总伤害|全场|整场|战斗窗口|伤害占比|伤害构成")
_DAMAGE_CONTEXT = re.compile(r"伤害|输出|奥术|吞噬|精准|叙拉古|六叙|攻速|dps|秒伤", re.I)
_HIT_ONLY = re.compile(r"单次|一击|一刀|单发|单段|每次命中|理论倍率")
_OUTCOME_INPUT = re.compile(
    r"(?:累计伤害|总伤害|dps|秒伤)\s*(?:是|为|=|各为|分别为)?\s*\d[\d,.]*\s*[万千kKmM]?"
    r"|(?:打出|打了|能打|打|造成)\s*\d[\d,.]*\s*[万千kKmM](?:点)?(?:的?伤害)?",
    re.I,
)
_INPUT_ASSUMPTION = re.compile(r"已知|给定|实测|假设|按我给|按题设")
_CONVERT_TO = r"(?:转(?:职)?(?:到|成|为|给)?|还是|或者|对比)\s*"
_KJERAG = re.compile(rf"谢拉格|不融冰|{_CONVERT_TO}谢(?!谢)")
_VICTORIA = re.compile(rf"维多利亚|重锤|{_CONVERT_TO}维")
_EQUIPMENT_ALLOCATION = re.compile(r"集中|分散|分配|分发|配发|同一个|给谁")
_SPATIAL_DETAIL = r"(?:地图|战场|站位|朝向|地块|敌人路径|部署顺序|完整阵容|录像)"
_SPATIAL = re.compile(
    r"(?<![a-z0-9])L3(?![a-z0-9])|(?:完整战斗|完整战场|实际地图|实战波次)(?:的)?(?:仿真|模拟)|"
    r"(?:(?:跑|模拟|仿真|还原|复盘).{0,8}(?:完整战斗|完整战场|真实波次|整张地图|整场实战))|"
    rf"(?:按|照|用|根据|换|研究|分析|复现|复盘)[^，。！？；,!?;]{{0,9}}{_SPATIAL_DETAIL}|"
    rf"{_SPATIAL_DETAIL}[^，。！？；,!?;]{{0,5}}(?:怎么摆|怎么放|怎么选|怎样布阵|如何部署|怎么走|是否影响|有何影响)",
    re.I,
)
_CONDITIONAL_OUTPUT = re.compile(
    r"有效输出(?:时间|时长|区间|窗口)|输出时长|辅助覆盖率|装备(?:生效|覆盖)率|转火损失|"
    r"辅助覆盖\s*\d+(?:\.\d+)?\s*[%％]|(?:空窗|暖机).{0,6}(?:损失|时间不同|长短|影响|敏感性)|"
    r"(?<![a-z0-9])L2(?![a-z0-9])", re.I,
)
_L1 = re.compile(r"(?<![a-z0-9])L1(?![a-z0-9])", re.I)
_IDEAL_ONLY = re.compile(
    r"(?:只|仅)(?:想|需要|看|算|比较|给|考虑|要){1,3}(?:纸面|理论|理想输出)|"
    r"(?:不(?:用|需要|要|做|跑|考虑)|无需|跳过)\s*(?:L2|敏感性(?:分析)?|条件化(?:仿真|模拟))", re.I,
)
_DAMAGE_RESEARCH = re.compile(
    r"dps|秒伤|伤害(?:构成|占比)|(?:累计|稳定|稳态|理论|技能期)\s*(?:伤害|输出)|输出能力|"
    r"(?:干员|主[ＣCc]).{0,7}(?:强度|输出)|谁更?强|(?:装备|盟约|层数).{0,8}(?:伤害|dps|输出)|"
    r"(?<![a-z0-9])L[123](?![a-z0-9])", re.I,
)
_NEGATED_CONDITION = re.compile(r"(?:不(?:需要|使用|考虑|计入|纳入|指定|涉及|要|取|给|跑|算|看|做|用|把)|无需|忽略|排除|别|避免)[^，。！？；、,!?;:\n]{0,12}$")
_AVERAGE_OBJECT = re.compile(
    r"(?:[二三四五六2-6](?:种|头|个)?|全部|所有|不同|跨)\s*(?:领袖|隐秘核心|boss)|(?:领袖|boss)\s*(?:整体|总体)", re.I,
)
_AVERAGE = re.compile(r"加权|等权|均值|平均(?:值|表现|结果|伤害|dps|输出|(?=[。！？，,]|$))|取平均", re.I)


def _requested(pattern: re.Pattern, question: str) -> bool:
    for match in pattern.finditer(question):
        prefix = question[:match.start()]
        if not prefix.endswith("不") and not _NEGATED_CONDITION.search(prefix):
            return True
    return False


def damage_model(question: str) -> str:
    """Choose the primary model; an ideal baseline can also get a sensitivity check."""
    if _requested(_SPATIAL, question):
        return "L3"
    if _requested(_CONDITIONAL_OUTPUT, question):
        return "L2"
    return "L1"


def requests_ideal_only(question: str) -> bool:
    return bool(_IDEAL_ONLY.search(question)) or _requested(_L1, question)


def requests_leader_average(question: str) -> bool:
    return any(_AVERAGE_OBJECT.search(clause) and (
        _requested(re.compile(r"等权|加权|均值|取平均|平均表现"), clause)
        or "分别" not in clause and "逐个" not in clause and _requested(_AVERAGE, clause)
    )
               for clause in re.split(r"[。！？；;\n]", question))


def decision_level(question: str) -> str | None:
    """Use a larger budget only when the decision requires event-level analysis."""
    if is_battle_damage_comparison(question):
        return "research" if _RESEARCH.search(question) else "decision"
    if not _DECISION_ACTION.search(question) or not _TRADEOFF.search(question):
        return None
    return "research" if _RESEARCH.search(question) else "decision"


def is_damage_crossover(question: str) -> bool:
    return bool(_CROSSOVER.search(question))


def is_battle_damage_comparison(question: str) -> bool:
    if _INPUT_ASSUMPTION.search(question) and len(_OUTCOME_INPUT.findall(question)) >= 2:
        return False
    if _FIGHT_OUTPUT.search(question) and (_TRADEOFF.search(question) or _CROSSOVER.search(question)):
        return True
    return bool(
        is_damage_crossover(question) and _DAMAGE_CONTEXT.search(question) and not _HIT_ONLY.search(question)
        and not is_secondary_conversion_comparison(question)
    )


def is_secondary_conversion_comparison(question: str) -> bool:
    return bool(
        ("转" in question or "副盟约" in question)
        and _TRADEOFF.search(question) and _KJERAG.search(question) and _VICTORIA.search(question)
    )


def requires_event_experiment(question: str) -> bool:
    """Recognize quantitative output questions that need kit and event mechanics."""
    if (
        _INPUT_ASSUMPTION.search(question) and len(_OUTCOME_INPUT.findall(question)) >= 2
        or _HIT_ONLY.search(question) and not _DAMAGE_RESEARCH.search(question)
    ):
        return False
    if (
        is_battle_damage_comparison(question) or is_secondary_conversion_comparison(question)
        or _DAMAGE_RESEARCH.search(question) or _FIGHT_OUTPUT.search(question) and "比较" in question
        or damage_model(question) == "L3" and _DAMAGE_CONTEXT.search(question)
    ):
        return True
    if _EQUIPMENT_ALLOCATION.search(question) and re.search(r"装备|武器|狙击镜", question):
        return True
    return bool(
        _TRADEOFF.search(question) and (
            _DECISION_ACTION.search(question) and _DAMAGE_CONTEXT.search(question)
            or re.search(r"精锐|进阶", question) and re.search(r"攻速|灵巧|技力", question)
        )
    )
