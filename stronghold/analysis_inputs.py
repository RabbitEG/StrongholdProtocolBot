"""Collect bounded, reproducible inputs before an unsupported battle comparison."""

import re

from .covenants import ACTIVATION_COUNTS, evaluate_covenant
from .round15_bosses import lookup_round15_bosses
from .store import KnowledgeStore, normalize


_ALIASES = {"叙": "叙拉古", "阿": "阿戈尔", "谢": "谢拉格", "维": "维多利亚", "奥": "奥术", "灵": "灵巧"}
_NAMES = {**{name: name for name in ACTIVATION_COUNTS}, **_ALIASES}
_COVENANT = re.compile("|".join(re.escape(name) for name in sorted(_NAMES, key=len, reverse=True)))
_LAYERS_BEFORE = re.compile(r"(?<![\d.,])([0-9]{1,7})\s*层\s*(?:的\s*)?(?:[一二两三四五六七八九十0-9]+\s*)?$")
_LAYERS_AFTER = re.compile(r"^\s*(?:盟约)?\s*(?:固定|层数|为|有|是|=)?\s*([0-9]{1,7})\s*层")
_COUNTS = r"(?:[1-9][0-9]?|[一二两三四五六七八九十])"
_COUNT_SEPARATOR = r"[/、和与或]"
_COUNT_LIST = rf"({_COUNTS}(?:\s*(?:名|人)?\s*{_COUNT_SEPARATOR}\s*{_COUNTS})*)"
_MEMBERS_BEFORE = re.compile(rf"(?<![\d.]){_COUNT_LIST}\s*(?:名|人)?\s*$")
_MEMBERS_AFTER = re.compile(rf"^\s*(?:盟约)?\s*{_COUNT_LIST}\s*(?:名|人)")
_RANGE = r"([0-9]{1,7})\s*(?:~|–|—|-|至|到)\s*([0-9]{1,7})\s*层"
_RANGE_BEFORE = re.compile(rf"(?<![\d.,]){_RANGE}\s*(?:的\s*)?$")
_RANGE_AFTER = re.compile(rf"^\s*(?:盟约)?\s*(?:层数|为|在)?\s*{_RANGE}")
_CHINESE = dict(zip("一二两三四五六七八九十", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10), strict=True))
_SKILL = re.compile(r"(?<![a-z0-9])s\s*([123])|([一二三123])\s*技能")
_ROUND = re.compile(r"第\s*(\d+|十五)\s*(?:回合|轮)")
_LAYER_SAMPLES = (0, 100, 300, 500)


def _count(value: str) -> int:
    return _CHINESE[value] if value in _CHINESE else int(value)


def _covenant_inputs(text: str) -> dict[str, tuple[set[int], set[int], set[tuple[int, int]]]]:
    found: dict[str, tuple[set[int], set[int], set[tuple[int, int]]]] = {}
    seen_layer_positions: set[int] = set()
    for match in _COVENANT.finditer(text):
        name = match.group()
        start = max(0, match.start() - 22)
        before, after = text[start:match.start()], text[match.end():match.end() + 22]
        layers_after = _LAYERS_AFTER.match(after)
        layers = layers_after or _LAYERS_BEFORE.search(before)
        range_after = _RANGE_AFTER.match(after)
        span = range_after or _RANGE_BEFORE.search(before)
        members = _MEMBERS_AFTER.match(after) or _MEMBERS_BEFORE.search(before)
        if len(name) == 1:
            if not (layers or span or members or after.lstrip().startswith("盟约")):
                continue
            if re.match(r"[\u3400-\u9fff]", after) and not after.startswith(("和", "与", "或", "盟约")):
                continue
        layer_values, member_values, ranges = found.setdefault(_NAMES[name], (set(), set(), set()))
        if span:
            low, high = (int(value) for value in span.groups())
            origin = match.end() if range_after else start
            position = origin + span.start(1)
            if position not in seen_layer_positions and 0 <= low <= high <= 1_000_000:
                ranges.add((low, high))
                seen_layer_positions.update(origin + span.start(index) for index in (1, 2))
        elif layers:
            position = (match.end() if layers_after else start) + layers.start(1)
            if position not in seen_layer_positions and (value := int(layers.group(1))) <= 1_000_000:
                layer_values.add(value)
                seen_layer_positions.add(position)
        if members:
            member_values.update(value for token in re.findall(_COUNTS, members.group(1))
                                 if (value := _count(token)) <= 24)
    return found


def _covenant_results(text: str) -> list[tuple[str, dict]]:
    results = []
    for name, (layers, members, ranges) in list(_covenant_inputs(text).items())[:3]:
        minimum = ACTIVATION_COUNTS[name]
        member_counts = sorted(members)[:3] or [minimum]
        if ranges:
            sweep_layers = sorted({point for low, high in sorted(ranges)[:2]
                                   for point in (low, *_LAYER_SAMPLES, high) if low <= point <= high})
        else:
            sweep_layers = _LAYER_SAMPLES
        levels = sorted(layers)[:4] or sweep_layers
        if not members:
            base = evaluate_covenant(covenant=name, layers=levels[0], member_count=minimum)
            threshold = base.get("threshold", {}).get("minimum_members")
            if type(threshold) is int and threshold > minimum:
                member_counts.append(threshold)
        for count in member_counts:
            for level in levels:
                outcome = evaluate_covenant(covenant=name, layers=level, member_count=count)
                outcome["analysis_input"] = {"sampled_layers": not layers, "assumed_members": not members}
                results.append(("evaluate_covenant", outcome))
    return results


def collect_analysis_inputs(
    store: KnowledgeStore, question: str, *, battle: bool = False,
    skill_preferences: dict[str, tuple[int, ...]] | None = None,
) -> list[tuple[str, dict]]:
    """Read named profiles and evaluate covenant conditions independently of model tool calls."""
    text = normalize(question)
    results = _covenant_results(text)
    find_operators = getattr(store, "mentioned_operators", None)
    profile = getattr(store, "operator_profile", None)
    if find_operators is not None and profile is not None:
        names = sorted(find_operators(question), key=lambda name: (-len(name), name))
        count = 0
        for name in names:
            visible = text
            for other in names:
                if name != other and name in other:
                    visible = visible.replace(normalize(other), "")
            if normalize(name) in text and normalize(name) not in visible:
                continue
            if len(names) == 1:
                match = _SKILL.search(text)
            else:
                match = next((skill for occurrence in re.finditer(re.escape(normalize(name)), text)
                              if (skill := _SKILL.match(text[occurrence.end():].lstrip()))), None)
            skill_number = _count(match.group(1) or match.group(2)) if match else None
            preference = (skill_preferences or {}).get(name)
            row = profile(name, preference[0] if skill_number is None and preference else skill_number)
            if preference:
                row["group_skill_preference"] = {"default": preference[0], "alternatives": list(preference[1:])}
            results.append(("lookup_operator", row))
            count += 1
            if count >= 3:
                break
    rounds = {_count(match) if match != "十五" else 15 for match in _ROUND.findall(text)}
    if battle and rounds <= {15}:
        results.append(("lookup_round15_bosses", lookup_round15_bosses()))
    return results
