"""Read player-specified skill choices from the question, before the model runs."""

import re
from collections.abc import Collection, Mapping

from .operator_aliases import OperatorAliases, normalize


# Gameplay defaults, independent of the engine's raw loadout and group overrides.
LINEUP_SKILLS = {"锏": {"single": 3, "multiple": 1}}


def lineup_rule_text(name: str) -> str:
    rule = LINEUP_SKILLS[name]
    return (f"{name} 同时激活至少两个大盟约默认 S{rule['multiple']}，"
            f"普通单大盟约默认 S{rule['single']}。只看已激活的大盟约，小盟约和未激活的所属盟约不计。")


def lineup_hint(question: str, previous: str = "") -> str | None:
    """Identify a single stated lineup for prefetch. Mixed plans need per-board resolution."""
    for text in (question, previous):
        text = re.sub(r"\s+", "", normalize(text))
        single = re.search(r"(?:单|只开一|仅开一)(?:个)?大(?:盟)?约|(?:单|只开|只玩)(?:卡西米尔|谢拉格|莱塔尼亚|[卡谢莱])", text)
        multiple = re.search(
            r"(?:多|双|两|[二三四五六2-6])个?大(?:盟)?约|(?:三|3)个盟约(?:各|都|均)"
            r"|(?:自身|自带|所属)(?:的)?(?:大?盟约)?(?:层数)?(?:各|都|均)"
            r"|(?:卡(?:西米尔)?|谢(?:拉格)?|莱(?:塔尼亚)?){2,3}(?:各|都|均)", text)
        # '6谢3卡' and '300卡300谢' imply joint play, unlike a list of alternative decks.
        named = set(re.findall(r"(?:\d+|[三六])层?([卡谢莱])", text))
        multi = bool(multiple or (len(named) >= 2 and not re.search(r"还是|对比|分别玩|或者|vs", text)))
        if single or multi:
            return None if single and multi else "multiple" if multi else "single"
    return None


_NUMBERS = "一二三123"
_SKILL_NUMBER = re.compile(f"[{_NUMBERS}]")
_NUMBERED_SKILL = rf"(?:第\s*)?[{_NUMBERS}]"
_SKILL_LIST = rf"{_NUMBERED_SKILL}(?:\s*(?:[/、,和与]\s*{_NUMBERED_SKILL}|[一二三])){{1,2}}\s*技能"
_TYPED = rf"(?:(?<![a-z0-9])(?:s\s*[1-3]){{1,3}}(?![a-z0-9])|{_SKILL_LIST}|技能\s*[{_NUMBERS}](?!\d)|{_NUMBERED_SKILL}\s*技能)"
_BARE = rf"[{_NUMBERS}](?!\d|\s*(?:[层本阶格秒人件轮发枚点倍个名%卡谢莱]|大?盟约|大约))"
_VALUE = rf"(?:{_TYPED}|{_BARE})"
_FIRST = re.compile(
    rf"^\s*(?:的\s*)?(?:(?:这次|分别|只|都|各|默认|改成|换成|改用|改带|换用|换带|让|要|带|用|选|开|从|换)\s*)*"
    rf"(?:(?:对比|比较|测试|测|试)(?:一下)?\s*(?:技能\s*)?)?(?P<skill>{_TYPED})"
)
_SHORT = re.compile(
    rf"^\s*(?:的\s*)?(?:(?:这次|分别|只|都|各|默认|让|要)\s*)*"
    rf"(?:改成|换成|改用|改带|换用|换带|带|用|选|开|从|换)\s*(?P<skill>{_VALUE})"
)
_NEXT = re.compile(
    rf"^\s*(?:还是|或者|或|以及|和|与|、|/|,(?=\s*{_TYPED})|vs\.?|对比|对照|换成|换|比|跟|[,]?\s*(?:然后|再)"
    rf"|(?={_TYPED}))\s*(?P<skill>{_VALUE})"
)
_ALL_SKILLS = r"(?:各个?|不同|全(?:部)?|所有|(?:三|3)\s*个)\s*技能"
_ALL_SKILL_CUE = re.compile(rf"(?<!第){_ALL_SKILLS}|技能\s*都(?:测|跑|比|算)")
_SKILL_COMPARISON = re.compile(
    rf"^\s*(?:的\s*)?(?:这次\s*)?(?:(?:比较|对比|测试|测)(?:一下)?\s*(?:{_ALL_SKILLS}|技能)|"
    rf"技能对比|(?:用|带|选)?(?:哪(?:一)?(?:个|项)?|什么)技能(?:更|好|强|合适)|{_ALL_SKILL_CUE.pattern})"
)
_SHARED_CHOICE = re.compile(r"^\s*(?:的\s*)?(?:都|各自)\s*(?:带|用|选|开)")
_NAME_JOIN = re.compile(r"^\s*(?:和|与|跟|、)\s*$")
_ANONYMOUS_CHANGE = re.compile(
    r"^\s*(?:(?:其余|其他|其它|别的|剩下的)(?:条件)?\s*(?:都|保持)?(?:不变|照旧)[,，]?)?\s*(?:那|如果|再)?\s*")
_SKILL_DEFAULT = re.compile(
    r"(?<!不)(?<!别)(?:按|改回|改成|换回|恢复|用|带)(?:本群|群里|全局)?默认(?:的?技能|(?=[呢吧算来,，。！？?!\s]|$))")


def resets_skill_choice(text):
    return bool(_SKILL_DEFAULT.search(normalize(text)))


_SHORT_NAME = re.compile(
    r"^(?:那|如果)?\s*([\u3400-\u9fff]{1,3}|[a-z]{2,6}?)"
    r"(?=\s*(?:改成|换成|改用|改带|换用|换带|带|用|选|开))"
)
_PARSE_TOKENS = str.maketrans("一二三", "123")
_SKILL_CUE = re.compile(
    rf"技能|哪[一几]?招|{_TYPED}|(?:带|用|开|切|换|改|放|选)\s*{_BARE}|"
    r"(?:第)?[一二三123]\s*技"
)
_OPEN_COMPARISON = re.compile(r"对比|比较|测试|分别|哪[一几两]?个|哪[一几]?招|什么技能|各个技能|(?:所有|全部|三(?:个)?|3个)技能")
_TYPED_BEFORE_NAME = re.compile(rf"{_TYPED}\s*(?:的\s*)?$")
_SHARED_SUBJECTS = re.compile(r"^\s*(?:都|各自|分别|各)")
_SWAP = re.compile(
    r"(?<!不)(?<!别)(?<!不要)(?<!不用)(?:更换为|替换成|替换为|换成|换上|换回|换为|改成|换用|改用|换)"
    r"\s*(?:(?:精锐|普通|未精锐|满练|满潜|一潜|[1-6]潜)(?:的)?\s*)*$"
)
_COMPARE_SWAP = re.compile(r"换人前后|更换前后|对比原|(?:和|跟|与|比)(?:之前|原来|原阵容|原方案)|还是|相比|差多少|提升多少")


def _replacement(text, names, active, recent):
    """Return a single unambiguous outgoing and incoming actor. Preserve alternatives."""
    if not names or not active or _COMPARE_SWAP.search(text):
        return None
    table = {normalize(name): name for name in names}
    candidates = []
    for match in re.finditer("|".join(map(re.escape, sorted(table, key=len, reverse=True))),text):
        swap = _SWAP.search(text[:match.start()])
        if not swap:
            continue
        target = table[match[0]]
        clause = re.split(r"[,，。;；!?！？]", text[:swap.start()])[-1]
        if re.search(r"不(?:要|用)?(?:把|将)|(?:装备|模组|技能)(?:也|先|只)?$",clause):
            continue
        explicit = {n for n in active if normalize(n) in clause}
        old = explicit or (recent if len(recent)==1 else active)
        if len(old)==1 and target not in old:
            candidates.append((next(iter(old)),target))
    return candidates[0] if len(candidates)==1 else None


def current_lineup(previous, current, names):
    """Keep global scenario history separate from gear or skills tied to a removed actor.

    The inputs are already expanded to canonical names. The returned history is
    only for actor-specific checks, never for targets, shop events or clocks.
    """
    if not previous or len(names)<2:
        return names,previous,set()
    table = {normalize(name): name for name in names}
    pattern = re.compile("|".join(map(re.escape, sorted(table, key=len, reverse=True))))
    active,recent,removed=set(),set(),set()
    history=[]
    for raw in (*previous,current):
        text=normalize(raw)
        here={table[m[0]] for m in pattern.finditer(text)}
        change=_replacement(text,here,active,recent)
        if change:
            old,target=change
            if active=={old}:
                history.clear()
            else:
                # Drop the outgoing actor's clauses so they cannot be attributed
                # to the next operator when only one subject remains.
                history=["，".join(c for c in re.split(r"[,，。;；]",q) if old not in c) for q in history]
            active.discard(old)
            here.discard(old)
            removed.add(old)
            recent={target}
        elif here:
            recent=here
        removed.difference_update(here)
        active.update(here)
        history.append(raw)
    return names-removed,tuple(history[:-1]),removed


def _revised_skills(text, all_skills):
    """Read an explicit edit within a multi-condition message, without interpreting bare numbers."""
    found=[]
    for part in re.split(r"[,，;；。!?！？]",text):
        m=re.search(rf"(?:(?:只|改|再)?(?:用|选|带|算|测|看|换成|换为|改成|改为|改用|换用)|技能(?:改|换|用|选|是|为)?|^那?(?:只)?(?:有)?)\s*(?={_TYPED})",part)
        if not m or re.search(r"(?:不|别|不要|不用|不再|排除|除了|并非|不是)$",part[:m.start()]):
            continue
        suffix=part[m.end():]
        if re.search(r"先别用|不用|不算|不带|的?(?:倍率|名称|描述|说明|图标)",suffix):
            continue
        options=_choices_after(suffix,all_skills)
        if options:
            found.append(options)
    return found[0] if len(found)==1 else ()


def _choices_after(text: str, all_skills: tuple[int, ...]) -> tuple[int, ...]:
    match = _FIRST.match(text) or _SHORT.match(text)
    if match is None and _SKILL_COMPARISON.match(text):
        return all_skills
    numbers = []
    while match:
        numbers.extend(int(value.translate(_PARSE_TOKENS)) for value in _SKILL_NUMBER.findall(match["skill"]))
        text = text[match.end():]
        match = _NEXT.match(text)
    return tuple(dict.fromkeys(numbers))


def single_skill_fact(question: str, aliases: OperatorAliases) -> dict[str, tuple[int, ...]]:
    """Recognize a standalone request for a printed field, never a combat estimate."""
    text = normalize(aliases.expand(aliases.skill_subjects(question)[0]))
    if not re.search(_TYPED, text):
        return {}
    choices = player_skill_choices(question, aliases)
    if len(choices) != 1:
        return {}
    name, slots = next(iter(choices.items()))
    if len(slots) != 1 or normalize(name) not in text:
        return {}
    tail = re.sub(_TYPED, "", text.replace(normalize(name), "", 1), count=1)
    if not re.search(r"攻击力|攻击速度|攻速|防御力?|法抗|生命值|倍率|技力|持续时间|弹药|目标数|充能", tail):
        return {}
    # Remove only known phrasing. Conditions, another variable, comparisons
    # and actual damage questions must still go through the numerical workflow.
    tail = re.sub(r"攻击力|攻击速度|攻速|防御力?|法抗|生命值|伤害倍率|倍率|技力|持续时间|弹药|目标数|充能"
                  r"|请问|查一下|查查|初始|普通|精锐|满练度|面板|上限|需要|所需|消耗|多少|多久|几秒|几发|几次"
                  r"|提高|提升|增加|加成|[有是加的了点呢吗啊?。!，,\\s]", "", tail)
    return choices if not tail else {}


def player_skill_choices(
    question: str, aliases: OperatorAliases, *, previous_question: str = "",
    previous_questions: tuple[str, ...] = (),
    available_skills: Mapping[str, Collection[int]] | None = None,
) -> dict[str, tuple[int, ...]]:
    """Resolve choices made in the linked player questions, oldest to newest."""
    if previous_question and previous_questions:
        raise ValueError("previous_question 和 previous_questions 只能使用一个")
    skill_slots = available_skills or {}

    def all_skills(name: str) -> tuple[int, ...]:
        return tuple(sorted(skill_slots.get(name, (1, 2, 3))))

    def read(text: str) -> tuple[dict[str, tuple[int, ...]], set[str]]:
        resolved, _ = aliases.skill_subjects(text)
        expanded = normalize(aliases.expand(resolved))
        names = {name for name in aliases.mentioned(expanded) if aliases.kind(name) == "operator"}
        if not names:
            fragment = _SHORT_NAME.match(expanded)
            if fragment:
                candidates = aliases.fuzzy(fragment[1], kind="operator", partial=True)
                if len(candidates) == 1:
                    name = candidates[0]["operator"]
                    if choices := _choices_after(expanded[fragment.end():], all_skills(name)):
                        return {name: choices}, {name}
            return {}, names
        canonicals = {normalize(name): name for name in names}
        pattern = "|".join(re.escape(name) for name in sorted(canonicals, key=len, reverse=True))
        matches = list(re.finditer(pattern, expanded))
        result = {}
        for index, match in enumerate(matches):
            name = canonicals[match[0]]
            suffix = expanded[match.end():matches[index + 1].start() if index + 1 < len(matches) else len(expanded)]
            # Compact support notation such as “重岳配冻合2”. Do not read layer counts as skills.
            if name == "冻河" and re.match(r"^[123](?:$|[，,。！？?!、+ ]|辅助|配合|加持|拐)", suffix):
                suffix = "s" + suffix
            choices = _choices_after(suffix, all_skills(name))
            if len(names)==1 and (not choices or re.search(r"先别用|不算|不用|改用|改成|换成|只算|只看",suffix)):
                choices = _revised_skills(suffix,all_skills(name)) or choices
            if not choices and name in LINEUP_SKILLS and len(names) == 1:
                # A lineup description can intervene between the name and a skill override.
                delayed = re.search(rf"(?:带|用|换成|改成|改带|改用)\s*{_VALUE}|{_TYPED}", suffix)
                if delayed and not re.search(r"(?:不用|不带|别用|别带|不要|排除)", suffix):
                    choices = _choices_after(suffix[delayed.start():], all_skills(name))
            if choices:
                result[name] = choices
                if _SHARED_CHOICE.match(suffix):
                    while index > 0 and _NAME_JOIN.fullmatch(expanded[matches[index - 1].end():matches[index].start()]):
                        index -= 1
                        result[canonicals[matches[index][0]]] = choices
        return result, names

    history = tuple(previous_questions) if previous_questions else ((previous_question,) if previous_question else ())
    choices, subjects, active = {}, set(), set()
    for text in (*history, question):
        current, current_names = read(text)
        expanded = normalize(aliases.expand(text))
        # An explicit replacement identifies a new subject, not a skill
        # belonging to the replaced operator. Keep unrelated roster members.
        if current_names:
            replaced = _replacement(expanded,current_names,active,subjects)
            if replaced:
                old,target=replaced
                choices.pop(old,None)
                current.pop(old,None)
                active.discard(old)
                current_names.discard(old)
                subjects = {target}
            else:
                subjects = set(current_names)
            active.update(current_names)
        elif len(subjects) == 1:
            name = next(iter(subjects))
            edit=_ANONYMOUS_CHANGE.sub("", expanded, count=1)
            if choice := _revised_skills(edit,all_skills(name)) or _choices_after(edit, all_skills(name)):
                current[name] = choice
        choices.update(current)
        if resets_skill_choice(expanded):
            if re.search(r"(?:都|全员|所有人)(?:按|用|带|改回|换回|恢复)", expanded):
                choices.clear()
            elif len(subjects) == 1:
                choices.pop(next(iter(subjects)), None)
    return choices


def _skill_request_evidence(text: str, titles: dict[int, str]) -> set[int]:
    """Numbers/titles that can support a remote choice in player text."""
    text = normalize(text)
    if _ALL_SKILL_CUE.search(text):
        return set(titles)
    numbers = {int(value.translate(_PARSE_TOKENS)) for match in re.finditer(_TYPED, text)
               for value in _SKILL_NUMBER.findall(match[0])}
    if _SKILL_CUE.search(text):
        numbers.update(int(value.translate(_PARSE_TOKENS)) for value in re.findall(rf"(?<!\d){_BARE}", text))
    numbers.update(_named_skills(text, titles))
    if _SKILL_CUE.search(text) and _OPEN_COMPARISON.search(text) and not numbers:
        return set(titles)
    return numbers & titles.keys()


def _named_skills(text: str, titles: dict[int, str]) -> set[int]:
    result = set()
    for number, title in titles.items():
        title = normalize(title).strip('“”"`「」 ')
        if title and title in text:
            result.add(number)
    return result


def skill_evidence_by_operator(text: str, titles: dict[str, dict[int, str]]) -> dict[str, set[int]]:
    """Tie skill mentions to their subject before accepting a classifier decision."""
    if not titles or not text:
        return {}
    text = normalize(text)
    if len(titles) == 1:
        name, skills = next(iter(titles.items()))
        return {name: _skill_request_evidence(text, skills)}
    names = {normalize(name): name for name in titles}
    pattern = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    mentions = list(re.finditer(pattern, text))
    evidence = {name: _named_skills(text, skills) for name, skills in titles.items()}
    for index, mention in enumerate(mentions):
        name = names[mention[0]]
        end = mentions[index + 1].start() if index + 1 < len(mentions) else len(text)
        tail = text[mention.end():end]
        lead = _TYPED_BEFORE_NAME.search(text[:mention.start()])
        choices = _skill_request_evidence(f"{lead[0]} {tail}" if lead else tail, titles[name])
        evidence[name].update(choices)
        if _SHARED_SUBJECTS.match(tail):
            while index and _NAME_JOIN.fullmatch(text[mentions[index - 1].end():mentions[index].start()]):
                index -= 1
                linked = names[mentions[index][0]]
                evidence[linked].update(choices & titles[linked].keys())
    return evidence
