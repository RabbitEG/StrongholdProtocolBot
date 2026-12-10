"""Read player-specified skill choices from the question, before the model runs."""

import re
from collections.abc import Collection, Mapping

from .operator_aliases import OperatorAliases, normalize


_NUMBERS = "一二三123"
_SKILL_NUMBER = re.compile(f"[{_NUMBERS}]")
_NUMBERED_SKILL = rf"(?:第\s*)?[{_NUMBERS}]"
_SKILL_LIST = rf"{_NUMBERED_SKILL}(?:\s*(?:[/、,和与]\s*{_NUMBERED_SKILL}|[一二三])){{1,2}}\s*技能"
_TYPED = rf"(?:(?<![a-z0-9])(?:s\s*[1-3]){{1,3}}(?![a-z0-9])|{_SKILL_LIST}|技能\s*[{_NUMBERS}](?!\d)|{_NUMBERED_SKILL}\s*技能)"
_BARE = rf"[{_NUMBERS}](?!\d|\s*[层本阶格秒人件轮发枚点倍%])"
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
_ANONYMOUS_CHANGE = re.compile(r"^\s*(?:那|如果|再)?\s*")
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


def player_skill_choices(
    question: str, aliases: OperatorAliases, *, previous_question: str = "",
    available_skills: Mapping[str, Collection[int]] | None = None,
) -> dict[str, tuple[int, ...]]:
    """Resolve only choices made by players, including the preceding question on a follow-up."""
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
            if choices := _choices_after(suffix, all_skills(name)):
                result[name] = choices
                if _SHARED_CHOICE.match(suffix):
                    while index > 0 and _NAME_JOIN.fullmatch(expanded[matches[index - 1].end():matches[index].start()]):
                        index -= 1
                        result[canonicals[matches[index][0]]] = choices
        return result, names

    current, current_names = read(question)
    if not previous_question:
        return current
    earlier, earlier_names = read(previous_question)
    if not current_names and len(earlier_names) == 1:
        name = next(iter(earlier_names))
        if choice := _choices_after(_ANONYMOUS_CHANGE.sub("", normalize(question), count=1), all_skills(name)):
            current[name] = choice
    return {**earlier, **current}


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
