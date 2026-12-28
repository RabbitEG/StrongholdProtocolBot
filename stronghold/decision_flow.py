"""Recognize strategy tradeoffs that need a quantitative model."""

import re

from .layer_comparison import asks_layer_count


_DECISION_ACTION = re.compile(
    r"转职|转谢|转维|装备|分配|主[ＣCc]|副(?:盟约|约)|流派|阵容|开[36三六]|凑[36三六]|"
    r"升本|运营|抓牌|叠层|进阶|精锐|灵巧|狙击镜|[36三六]\s*(?:叙|谢|维|阿|炎)"
)
_TRADEOFF = re.compile(r"还是|二选一|对比|优先|哪个(?:好|值|强)|哪[个种套]更|怎么选|怎么配|值不值|划算|要不要|先.{1,18}再|要不")
_RESEARCH = re.compile(
    r"仿真|蒙特卡洛|完整\s*(?:战斗|Boss|作战)|全场|共享(?:计数器|随机)|[全逐]队|多目标|灵敏度|敏感性|参数扫描|函数(?:关系|图)|等伤(?:害)?曲线", re.I,
)
_CROSSOVER = re.compile(r"反超|超过|追平|追上|赶上|打平|交(?:叉)?点")
_DAMAGE_PARITY = re.compile(r"(?:伤害|输出|dps|秒伤)[^，。；,;]{0,16}(?:差不多|相当|相近|相等|一样|持平)|等伤(?:害)?", re.I)
_RELATION_QUERY = re.compile(r"函数|曲线|关系图|怎么(?:配|叠|换算)|多少层|几层|层数[^，。；,;]{0,8}(?:关系|怎么变|如何变化)")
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
_L2 = re.compile(r"(?<![a-z0-9])L2(?![a-z0-9])", re.I)
_WAVES = re.compile(
    r"(?<![a-z0-9])L2(?![a-z0-9])|小兵|杂兵|出怪|波次|溅射|转火|群攻|多目标|群伤|清杂|"
    r"(?:领袖|boss|敌方|敌人).{0,5}召唤|召唤出来的敌人", re.I,
)
_L1 = re.compile(r"(?<![a-z0-9])L1(?![a-z0-9])", re.I)
_IDEAL_ONLY = re.compile(
    r"(?:只|仅)(?:想|需要|看|算|比较|给|考虑|要){1,3}(?:纸面|理论|理想输出)|"
    r"(?:不(?:用|需要|要|做|跑|考虑)|无需|跳过)\s*(?:L2|敏感性(?:分析)?|条件化(?:仿真|模拟))", re.I,
)
_DAMAGE_RESEARCH = re.compile(
    r"dps|秒伤|伤害(?:构成|占比)|(?:累计|稳定|稳态|理论|技能期)\s*(?:伤害|输出)|输出能力|"
    r"(?:干员|主[ＣCc]).{0,7}(?:强度|输出)|谁更?强|(?:装备|盟约|层数).{0,8}(?:伤害|dps|输出)|"
    r"(?<![a-z0-9])L[12](?![a-z0-9])", re.I,
)
_NEGATED_CONDITION = re.compile(r"(?:不(?:需要|使用|考虑|计入|纳入|指定|涉及|要|取|给|跑|算|看|做|用|把)|无需|忽略|排除|(?<![分特区个级类])别|避免)[^，。！？；、,!?;:\n]{0,12}$")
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


_DUMMY = re.compile(r"(?<!非)(?:固定(?:单)?(?:靶|目标|木桩|无限血目标)|(?:理想|训练|普通)靶场?)")
_LEADER_DUMMY = re.compile(r"(?:固定)?(?:领袖|首领|boss)(?:级|等级)?(?:固定)?靶", re.I)
_LEADER = re.compile(r"领袖|首领|boss|隐秘核心|第?(?:15|十五)回合", re.I)


def fixed_training_only(question: str) -> bool:
    """A named practice target supersedes the usual round-15 default."""
    question = _LEADER_DUMMY.sub("固定靶", question)
    # The round controls the clock. A boss round can still use a normal dummy.
    question = re.sub(r"(?:领袖|首领|boss)(?:轮|回合)", "回合", question, flags=re.I)
    return (_requested(_DUMMY, question) and not _requested(_LEADER, question)
            and not _requested(_WAVES, question))


def single_training_target(question: str) -> bool:
    return fixed_training_only(question) and not re.search(
        r"不同|多种|两种|两档|分别测|换成|切换|体型|盾|阶段|状态|多靶|双靶|[两二2-9]个靶|"
        r"(防|法抗|抗性).{0,12}\1|\d\s*[/、~～]\s*\d+\s*(?:防|法抗|抗性)", question, re.I)


def edited_single_target(previous, question):
    """A sequence of edits to one dummy is not a request to measure multiple targets."""
    if not previous or not single_training_target(previous[0]):
        return False
    for turn in (*previous[1:], question):
        # An explicit request for two targets, states or a comparison with
        # the old target must stay open even when only one new stat is given.
        if re.search(r"分别|各测|对比|比较|差多少|(?:与|跟|和|比)(?:之前|原来|上次|原先)|"
                     r"大小|体型|有盾|无盾|状态|阶段|不同|多种|两种|两档|两靶|双靶|多靶|"
                     r"另一[个种]|再测|补测|追加|同时|还是|(?:普通|领袖)靶.{0,10}(?:普通|领袖)靶|"
                     r"(?:防御?|法抗|抗性|血量).{0,7}\d+\s*(?:[/、~～]|和|与|至|到)\s*\d+|"
                     r"\d+(?:防御?|法抗|抗性)?\s*(?:[/、~～]|和|与|至|到)\s*\d+\s*(?:防御?|法抗|抗性)", turn):
            return False
    return bool(re.search(r"改|换|去掉|卸下|保持|不变|沿用|照旧",question))


def damage_model(question: str) -> str:
    """Choose the primary model; an ideal baseline can also get a sensitivity check."""
    if _requested(_L1, question):
        return "L1"
    return "L2" if _requested(_WAVES, question) and not requests_ideal_only(question) else "L1"


def requests_both_models(question: str) -> bool:
    return _requested(_L1, question) and _requested(_L2, question) and not _IDEAL_ONLY.search(question)


def requests_ideal_only(question: str) -> bool:
    return bool(_IDEAL_ONLY.search(question)) or (_requested(_L1, question) and not _requested(_L2, question))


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
    return bool(_CROSSOVER.search(question) or is_equal_damage_scan(question))


def is_equal_damage_scan(question: str) -> bool:
    return bool(_DAMAGE_PARITY.search(question) and (_RELATION_QUERY.search(question) or asks_layer_count(question)))


def conversion_ratio(question: str) -> bool:
    """Compare a supplied damage share or multiplier without inventing a fight."""
    if not (("转" in question or "副盟约" in question or "副约" in question)
            and _KJERAG.search(question) and _VICTORIA.search(question)):
        return False
    if re.search(r"总伤|累计伤害|整场|全场|全队|战斗窗口|技能期|技能倍率|实战|实际输出|模拟|秒伤|dps|"
                 r"多长时间|多久|(?:几|多少|\d+)秒|时间轴|击杀|首开|几次|装备格|合成|能否转|能不能转",
                 question, re.I):
        return False
    threshold = _CROSSOVER.search(question) or re.search(r"临界|持平|相等", question)
    if threshold and re.search(r"寒冷.{0,12}(?:覆盖|伤害占|占比)", question):
        return True
    return bool(re.search(r"增伤|倍率|基准伤害", question)
                and (threshold or re.search(r"哪[个边方种]更?高|谁更?高|只(?:比较?|看|算)|纯倍率", question)))


def is_battle_damage_comparison(question: str) -> bool:
    if conversion_ratio(question):
        return False
    if _INPUT_ASSUMPTION.search(question) and len(_OUTCOME_INPUT.findall(question)) >= 2:
        return False
    if _FIGHT_OUTPUT.search(question) and (_TRADEOFF.search(question) or _CROSSOVER.search(question)):
        return True
    return bool(
        is_damage_crossover(question) and _DAMAGE_CONTEXT.search(question) and not _HIT_ONLY.search(question)
        and not is_secondary_conversion_comparison(question)
    )


def is_secondary_conversion_comparison(question: str) -> bool:
    return conversion_ratio(question) or bool(
        ("转" in question or "副盟约" in question)
        and _TRADEOFF.search(question) and _KJERAG.search(question) and _VICTORIA.search(question)
    )


def open_build_choice(question: str) -> bool:
    """A choice of combat investments, with no narrower outcome specified."""
    text = re.sub(r"\s+", "", question)
    if not _TRADEOFF.search(text) or _HIT_ONLY.search(text) or conversion_ratio(text):
        return False
    if re.search(r"原文|定义|机制|区别是什么|如何触发|什么效果|能否激活|能不能|怎么合成|"
                 r"只(?:想|需要)?(?:比较|看|问|算|查|要|给|考虑)|不(?:用|要|必|需要)(?:算|模拟|仿真)|"
                 r"理论|倍率|面板|攻击力|限伤|概率|覆盖率|临界|临界点|几秒|多少秒|技力|"
                 r"成本|费用|价格|商店|刷[新几]|升本|运营|抓牌|生存|奶量|治疗|防御力|阻挡|"
                 r"站位|时长|首开|初动|减伤|抗伤|控制时间|叠层速度|^(?:是|到底是)", text):
        return False
    if _INPUT_ASSUMPTION.search(text) and len(_OUTCOME_INPUT.findall(text)) >= 2:
        return False
    return bool(
        is_secondary_conversion_comparison(text)
        or re.search(r"转(?:职|成|到)?[\u4e00-\u9fff]{1,6}(?:还是|或者|对比)转|副盟约|副约", text)
        or re.search(r"追|升|补|进阶|精锐", text) and re.search(r"\d+层|灵巧|攻速|补装|追层", text)
        or re.search(r"装备|狙击镜|配装", text) and _EQUIPMENT_ALLOCATION.search(text)
    )


def requires_event_experiment(question: str) -> bool:
    """Recognize quantitative output questions that need kit and event mechanics."""
    if re.search(r"打死.*(?:多久|几秒)|(?:多久|几秒|秒内).{0,10}(?:打死|打够|打掉|击杀|能杀)|"
                 r"(?:伤害|输出|领袖|boss).{0,16}(?:达标率|翻车率|波动|几成把握)|"
                 r"(?:装备|配装|套装).{0,20}(?:预算|性价比)|(?:预算|性价比).{0,20}(?:装备|配装|套装)|"
                 r"(?:再叠|多叠|边际收益).{0,20}(?:伤害|输出|dps)|(?:伤害|输出|dps).{0,20}(?:再叠|边际收益)", question, re.I):
        return True
    if (
        _INPUT_ASSUMPTION.search(question) and len(_OUTCOME_INPUT.findall(question)) >= 2
        or _HIT_ONLY.search(question) and not _DAMAGE_RESEARCH.search(question)
        or conversion_ratio(question)
    ):
        return False
    if (
        is_battle_damage_comparison(question) or is_secondary_conversion_comparison(question)
        or _DAMAGE_RESEARCH.search(question) or _FIGHT_OUTPUT.search(question) and "比较" in question
        or damage_model(question) == "L2" and _DAMAGE_CONTEXT.search(question)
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
