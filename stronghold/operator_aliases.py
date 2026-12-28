"""Resolve operator and game term names using built-in and group-specific aliases."""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from functools import lru_cache

from pypinyin import lazy_pinyin


ALIASES = {
    "奥尔加": "奥尔佳",
    "红蒂": "浊心斯卡蒂",
    "蒂蒂": "斯卡蒂",
    "异格斯卡蒂": "浊心斯卡蒂",
    "异格红蒂": "浊心斯卡蒂",
    "克莱门沙": "克莱门莎",
    "鲨鲨": "幽灵鲨",
    "归鲨": "归溟幽灵鲨",
    "异格蒂": "浊心斯卡蒂",
    "异拉": "荒芜拉普兰德",
    "乌拉": "荒芜拉普兰德",
    "拉狗": "拉普兰德",
    "异格拉普兰德": "荒芜拉普兰德",
    "易拉": "荒芜拉普兰德",
    "赤穗": "斥罪",
    "贝贝": "贝洛内",
    "ff0": "华法琳",
    "弦宝": "空弦",
    "ew": "维什戴尔",
    "火陈": "赤刃明霄陈",
    "冻合": "冻河",
    "雅雅": "霍尔海雅",
    "小羊": "艾雅法拉",
    "火羊": "艾雅法拉",
    "纯爱": "纯烬艾雅法拉",
    "纯艾": "纯烬艾雅法拉",
    "奶羊": "纯烬艾雅法拉",
    "纯净艾雅法拉": "纯烬艾雅法拉",
    "莫菲斯": "莫菲丝",
    "52": "乌尔比安",
    "歌蒂": "歌蕾蒂娅",
}
EQUIPMENT_ALIASES = {"人事录": "人事部记录", "电话": "简易通讯机", "通讯机": "简易通讯机", "蛋": "变形同构体", "转职器": "变形同构体", "转职球": "变形同构体", "狙击镜": "精准狙击镜"}
STRATEGY_ALIASES = {"歌蒂策略": "策略·歌蕾蒂娅"}
DEFAULT_ALIASES = {**ALIASES, **EQUIPMENT_ALIASES, **STRATEGY_ALIASES}
STRATEGY_PREFIX = "策略·"

_ALIAS_KEY = re.compile(r"[a-z0-9\u3400-\u9fff][a-z0-9\u3400-\u9fff·._-]{0,23}")
_DASHES = str.maketrans(dict.fromkeys("‐‑‒–—―−﹣－", "-"))
_SEPARATORS = re.compile(r"[\s·._-]+")
_HAN_NAME = re.compile(r"[\u3400-\u9fff]{2,16}")
_HAN_FRAGMENT = re.compile(r"[\u3400-\u9fff]{1,16}")
# Short initials are useful as explicit lookups. In prose, match longer tokens.
_ROMAN_NAME = re.compile(r"[a-z]{2,48}")
_ROMAN_TOKEN = r"(?<![a-z0-9_])[a-z]{3,48}(?![a-z0-9_])"
_TERM_LEFT = re.compile(r"(?:^|[^\u3400-\u9fff]|带|用|拿|换|有|给|上|拿到|抽到|刷到|开出|佩戴|装备|购买|这个|那个)$")
_TERM_RIGHT = re.compile(r"^(?:$|[^\u3400-\u9fff]|转|有|算|效果|装备|怎么|啥|是|能|可以|合成|触发|占|换|和|跟|还是|时|呢)")
_OPERATOR_LEFT = re.compile(r"(?:^|[^\u3400-\u9fff]|用|带|上|有|给|拿|换|选|队里|加上|对比|比较|还是|和|跟)$")
_OPERATOR_RIGHT = re.compile(r"^(?:$|[^\u3400-\u9fff]|的|带|用|打|上|有|默认|开|怎么|能|要|可以|伤害|输出|技能|和|跟|还是|呢)")
_COVENANT_JOINERS = re.compile(r"[\s+·]+")
_OPERATOR_QUERY_RIGHT = re.compile(
    r"^\s*(?:的\s*)?(?:s[123](?!\d)|[一二三123]\s*技能|技能|特质|普攻|面板|dps|伤害(?!加成|增益)|输出|"
    r"精锐|进阶|带|穿|打|开技|怎么(?:用|打|玩|样)|要不要升|有多强|是谁|是哪个干员)"
)
_COVENANT_CONTEXT_LEFT = re.compile(r"(?:开|凑|叠|双|禁用|禁掉|ban)\s*$")
_STRATEGY_QUERY_LEFT = re.compile(r'(?:策略|指令|头像)(?:选|用|带|换成|是)?[\s:“"「【]*$')
_STRATEGY_QUERY_RIGHT = re.compile(
    r"^\s*(?:的\s*)?(?:策略|指令|头像|效果|初始生命|初始血量|开局血量|(?:怎么|如何)解锁)"
)
_UNIT_QUERY_RIGHT = re.compile(
    r"^\s*(?:的\s*)?(?:有无|有没有|有没|能否|能不能|会不会|是否会?|会|多少层)?\s*"
    r"(?:转(?!换|化)|装备|攻击|(?:触发|达到)?限伤|自爆|技能|普攻)"
)
_SKILL_SUBJECT = re.compile(
    r"(?:^|[\s，,。；;：:、])(?:请问|帮我算一下)?"
    r"([\u3400-\u9fffa-z·._-]{2,16}?)\s*(?:的\s*)?(?:s[123](?!\d)|(?:第\s*)?[一二三123]{1,3}\s*技能)"
)
_MATCH_REASONS = ("标点和空格", "完整同音或全拼", "名称片段", "一处错字、漏字或多字", "拼音首字母", "拼音开头", "近似拼音")
_EXACT_ROMAN_REASONS = {"完整同音或全拼", "拼音首字母"}


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower().translate(_DASHES)


@lru_cache(maxsize=4096)
def _pinyin(name: str) -> tuple[str, str]:
    parts = lazy_pinyin(name)
    return "".join(parts), "".join(part[0] for part in parts)


def _one_edit(left: str, right: str) -> bool:
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    if len(left) > len(right):
        left, right = right, left
    first = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), len(left))
    return left[first:] == right[first + 1:]


def alias_key(value: str) -> str:
    key = normalize(value.strip())
    if not _ALIAS_KEY.fullmatch(key):
        raise ValueError("简称需为 1–24 个汉字、字母或数字，可在中间使用点、连字符或下划线。")
    return key


_NUMBER_LIST_PREFIX = re.compile(
    r"(?:种子|seeds?|层数|战斗秒数|时长|攻速|防御力?|攻击力?)\s*(?:分别)?(?:取|用|设为|为|是)?\s*[:=]?\s*"
    r"[\[(]?\s*(?:\d+(?:\s*[,、/和与及~到至-]\s*|\s+))*$"
)


def _pattern_key(key: str) -> str:
    escaped = re.escape(key)
    if key.isascii() and key.isdecimal():
        # 数字简称可放在技能编号前，但数值、百分比、层数与时长不是干员名。
        return (rf"(?<![a-z0-9_.]){escaped}"
                rf"(?=s[123](?!\d)|(?![a-z0-9_]|\s*(?:层|秒|%|％|点|级|回合|本|阶|费|万|千|人|个|倍|次|轮|帧|元|块)))")
    if key.isascii():
        return rf"(?<![a-z0-9_]){escaped}(?=s[123](?![a-z0-9_])|(?![a-z0-9_]))"
    return escaped


class OperatorAliases:
    def __init__(
        self, names: Iterable[str] = (), overrides: Mapping[str, str] | None = None,
        *, terms: Mapping[str, str] | None = None,
        covenant_aliases: Mapping[str, tuple[str, ...]] | None = None,
        strategy_titles: Mapping[str, str] | None = None,
        global_aliases: Mapping[str, str] | None = None,
    ):
        term_types = {name: "equipment" for name in EQUIPMENT_ALIASES.values()}
        term_types.update({name: "strategy" for name in STRATEGY_ALIASES.values()})
        term_types.update(terms or {})
        self.names = {normalize(name): name for name in (*term_types, *names)}
        self.term_types = {normalize(name): kind for name, kind in term_types.items()}
        self.strategy_names = {key.removeprefix(STRATEGY_PREFIX): self.names[key]
                               for key, kind in self.term_types.items() if kind == "strategy"}
        self.strategy_titles = {
            target: title for portrait, title in (strategy_titles or {}).items()
            if (target := self.strategy_names.get(normalize(portrait)))
        }
        self.directive_names = {
            spelling: target for target, title in self.strategy_titles.items()
            for spelling in (normalize(title), normalize(title).strip('“”"‘’!?'))
        }
        self.strategy_aliases = {
            alias: name for subject, name in self.strategy_names.items()
            for alias in (f"{subject}策略", f"策略{subject}", f"策略 {subject}", f"{subject}(策略)")
        }
        self.strategy_aliases.update(self.directive_names)
        self.strategy_aliases.update({
            alias: target for title, target in self.directive_names.items()
            for alias in (f"{STRATEGY_PREFIX}{title}", f"{title}策略")
        })
        self.global_aliases = {normalize(key): value for key, value in (global_aliases or {}).items()}
        self.overrides = {normalize(key): value for key, value in (overrides or {}).items()}
        custom = {**self.global_aliases, **self.overrides}
        combined = {**DEFAULT_ALIASES, **self.strategy_aliases, **custom}
        self.entries = {key: tuple(value.split("/")) for key, value in combined.items() if key not in self.names}
        # A strategy can award a unit whose official name quotes the directive.
        # Keep both identities for typed lookups when players omit the quotes.
        self.shared_titles = {}
        for name, canonical in self.names.items():
            bare = name.removeprefix("“").removesuffix("”")
            if (bare != name and self.kind(canonical) == "operator"
                    and bare in self.directive_names and bare not in custom and bare not in self.names):
                self.shared_titles[bare] = (canonical, self.directive_names[bare])
                self.entries[bare] = self.shared_titles[bare]
        # Registered aliases keep their saved default. Only an actual namesake
        # unit provides a second interpretation in combat or a typed field.
        by_strategy = {pair[1]: pair for pair in self.shared_titles.values()}
        for key, target in custom.items():
            if key in self.entries and target in by_strategy:
                self.shared_titles[key] = by_strategy[target]
        self.covenant_aliases = {
            key: self.entries.get(key, candidates) for key, candidates in (covenant_aliases or {}).items()
            if key not in self.names
        }
        self.entries.update(self.covenant_aliases)
        # Recognize longer full names before scanning for an embedded alias.
        subjects = set(self.entries).union(self.names, self.strategy_names)
        patterns = [_pattern_key(key) for key in sorted(subjects, key=lambda key: (-len(key), key))]
        self._pattern = re.compile("|".join((*patterns, _ROMAN_TOKEN)))

    def exact(self, text: str) -> tuple[str, ...]:
        key = normalize(text.strip())
        strategy = self.strategy_names.get(key)
        if key in self.names:
            return (self.names[key], strategy) if strategy else (self.names[key],)
        if key in self.entries:
            return self.entries[key]
        if strategy:
            return (strategy,)
        return self.covenant_aliases.get(_COVENANT_JOINERS.sub("", key), ())

    def is_covenant_alias(self, text: str) -> bool:
        key = normalize(text.strip())
        return key in self.covenant_aliases or (
            key not in self.names and key not in self.entries
            and _COVENANT_JOINERS.sub("", key) in self.covenant_aliases
        )

    def kind(self, name: str) -> str:
        return self.term_types.get(normalize(name), "operator")

    def display_name(self, target: str) -> str:
        if title := self.strategy_titles.get(target):
            return f"{title}（策略，头像{target.removeprefix(STRATEGY_PREFIX)}）"
        return target

    def tool_candidates(self, text: str) -> tuple[str, ...]:
        return self.shared_titles.get(normalize(text.strip())) or self.exact(text)

    def name_for_tool(self, text: str, *, kind: str | None = None) -> str:
        names = self.tool_candidates(text) if kind else self.exact(text)
        if names and kind is not None:
            eligible = tuple(name for name in names if self.kind(name) == kind)
            if not eligible:
                raise ValueError(f"「{text}」对应{'、'.join(names)}，请使用本字段所需的正式名称。")
            names = eligible
        if len(names) == 1:
            return names[0]
        if not names:
            matches = self.fuzzy(text, kind=kind)
            if len(matches) == 1 and matches[0]["reason"] != _MATCH_REASONS[-1]:
                return matches[0]["operator"]
            names = tuple(match["operator"] for match in matches)
        if names:
            wanted = "干员全名" if all(self.kind(name) == "operator" for name in names) else "正式名称"
            raise ValueError(f"「{text}」的候选为{'、'.join(names)}，请确认{wanted}。")
        return text

    def fuzzy(self, text: str, *, kind: str | None = None, partial: bool = False) -> list[dict[str, str]]:
        raw = normalize(text.strip())
        key = _SEPARATORS.sub("", raw)
        han = bool((_HAN_FRAGMENT if partial else _HAN_NAME).fullmatch(key))
        if self.exact(raw) or not (han or _ROMAN_NAME.fullmatch(key)):
            return []
        full = _pinyin(key)[0] if han else key
        ranked = {}
        variants = {**{key: (name,) for key, name in self.names.items()}, **self.entries}
        for subject, strategy in self.strategy_names.items():
            variants[subject] = (*variants.get(subject, ()), strategy)
        for variant, names in variants.items():
            if variant in self.covenant_aliases:
                continue
            if kind is not None:
                names = tuple(name for name in names if self.kind(name) == kind)
                if not names:
                    continue
            spelling = _SEPARATORS.sub("", variant)
            is_han = bool(_HAN_NAME.fullmatch(spelling))
            if key == spelling:
                score = 0
            elif partial and han and key in spelling and (variant in self.names or len(names) == 1):
                score = 2
            elif not is_han:
                continue
            else:
                pinyin, initials = _pinyin(spelling)
                if full == pinyin:
                    score = 1
                elif han and len(key) >= 3 and len(spelling) >= 3 and _one_edit(key, spelling):
                    score = 3
                elif not han and key == initials:
                    score = 4
                elif partial and not han and len(key) >= 3 and (pinyin.startswith(key) or initials.startswith(key)):
                    score = 5
                elif not han and len(key) >= 6 and (pinyin.startswith(key) or _one_edit(key, pinyin)):
                    score = 6
                else:
                    continue
            for name in names:
                rank = (score, variant)
                if name not in ranked or rank < ranked[name]:
                    ranked[name] = rank
        if not ranked:
            return []
        best = min(score for score, _ in ranked.values())
        candidates = [
            {"operator": name, "matched_name": variant, "reason": _MATCH_REASONS[score]}
            for name, (score, variant) in sorted(ranked.items()) if score == best
        ]
        return candidates if partial else candidates[:8]

    def skill_subjects(self, text: str) -> tuple[str, dict]:
        """Resolve only explicit name slots before skill numbers in prose."""
        found = {}

        def replace(match: re.Match) -> str:
            subject = match[1]
            candidates = self.fuzzy(subject, kind="operator")
            if not candidates:
                return match[0]
            found[subject] = candidates
            if len(candidates) != 1 or candidates[0]["reason"] == _MATCH_REASONS[-1]:
                return match[0]
            start, end = match.span(1)
            return match[0][:start - match.start()] + candidates[0]["operator"] + match[0][end - match.start():]

        resolved = _SKILL_SUBJECT.sub(replace, normalize(text))
        return (resolved if found else text), found

    def _matches(self, text: str) -> Iterable[tuple[re.Match, dict]]:
        for match in self._pattern.finditer(text):
            key = match.group()
            if (key.isdecimal() and _NUMBER_LIST_PREFIX.search(text[:match.start()])
                    and not re.match(r"\s*s[123](?!\d)", text[match.end():])):
                continue
            names = self.entries.get(key)
            if key in self.shared_titles:
                actor, directive = self.shared_titles[key]
                left, right = text[:match.start()], text[match.end():]
                if (len(key) == 1 and key not in self.directive_names
                        and not self._single_mention(text, match, operator=False)
                        and not self._single_mention(text, match, operator=True)):
                    continue
                row = self._row(key)
                if (_STRATEGY_QUERY_LEFT.search(left) or _STRATEGY_QUERY_RIGHT.match(right)
                        or re.match(r"^\s*(?:开局|解锁|初始生命)", right)):
                    row["targets"] = [directive]
                elif (_OPERATOR_QUERY_RIGHT.match(right)
                      or re.search(r"(?:精锐|进阶|干员|给|装备给|转给)\s*$", left)
                      or _UNIT_QUERY_RIGHT.match(right)
                      or (key in self.directive_names and re.match(r"^\s*的?(?:有无|有没有|能否|会不会)", right))):
                    row["targets"] = [actor]
                yield match, row
            elif key in self.covenant_aliases:
                if text.strip() == key or (
                    _OPERATOR_QUERY_RIGHT.match(text[match.end():])
                    and not _COVENANT_CONTEXT_LEFT.search(text[:match.start()])
                ):
                    yield match, self._row(key)
            elif names and (
                len(match.group()) > 1
                or self._single_mention(text, match, operator=all(self.kind(name) == "operator" for name in names))
            ):
                yield match, self._row(key)
            elif strategy := self.strategy_names.get(key):
                right = text[match.end():]
                active = (_STRATEGY_QUERY_LEFT.search(text[:match.start()]) or _STRATEGY_QUERY_RIGHT.match(right)
                          or text.strip() == key)
                if active or (len(key) > 1 and key not in self.names):
                    targets = [strategy]
                    if text.strip() == key and key in self.names:
                        targets.insert(0, self.names[key])
                    yield match, {"alias": key, "targets": targets, "source": "头像别名"}
                elif len(key) > 1 and not _OPERATOR_QUERY_RIGHT.match(right):
                    yield match, {"alias": key, "targets": [self.names[key], strategy], "source": "头像别名"}
            elif not names and key not in self.names and _ROMAN_NAME.fullmatch(key):
                candidates = self.fuzzy(key)
                if len(candidates) > 1 and _OPERATOR_QUERY_RIGHT.match(text[match.end():]):
                    candidates = [row for row in candidates if self.kind(row["operator"]) == "operator"]
                if len(candidates) == 1 and candidates[0]["reason"] in _EXACT_ROMAN_REASONS:
                    yield match, {"alias": key, "targets": [candidates[0]["operator"]], "source": candidates[0]["reason"]}

    @staticmethod
    def _single_mention(text: str, match: re.Match, *, operator: bool) -> bool:
        if operator and match.group() == "锏":
            return not text[:match.start()].endswith(("杀手", "撒手"))
        left, right = (_OPERATOR_LEFT, _OPERATOR_RIGHT) if operator else (_TERM_LEFT, _TERM_RIGHT)
        return bool(left.search(text[:match.start()]) and right.match(text[match.end():]))

    def expand(self, text: str) -> str:
        normalized = normalize(text)
        matches = [(match, row) for match, row in self._matches(normalized)
                   if row["source"] not in {"盟约组合", "头像别名", "同名指令"} or len(row["targets"]) == 1]
        if not matches:
            return text
        parts = []
        previous = 0
        for match, row in matches:
            parts.extend((normalized[previous:match.start()], "/".join(row["targets"])))
            previous = match.end()
        return "".join((*parts, normalized[previous:]))

    def _row(self, key: str) -> dict:
        source = ("本群" if key in self.overrides else "全局" if key in self.global_aliases
                  else "同名指令" if key in self.shared_titles
                  else "盟约组合" if key in self.covenant_aliases else "内置")
        return {"alias": key, "targets": list(self.entries[key]), "source": source}

    def matches(self, text: str) -> list[dict]:
        return list({match.group(): row for match, row in self._matches(normalize(text))}.values())[:12]

    def tool_matches(self, text: str, *, kind: str | None = None) -> list[dict]:
        key = normalize(text.strip())
        if key not in self.shared_titles:
            return self.matches(text)
        targets = [n for n in self.shared_titles[key] if kind is None or self.kind(n) == kind]
        return [dict(self._row(key), targets=targets)] if targets else []

    def list(self, query: str = "") -> list[dict]:
        term = normalize(query.strip())
        if term in self.entries:
            return [self._row(term)]
        if self.is_covenant_alias(term):
            return [self._row(_COVENANT_JOINERS.sub("", term))]
        keys = list(dict.fromkeys((*self.overrides, *self.global_aliases, *self.entries)))
        if not term:
            keys = [key for key in keys if key in self.overrides or key in self.global_aliases or (
                key not in self.covenant_aliases and key not in self.strategy_aliases
            )]
        if term in self.names or term in self.strategy_names:
            targets = set(self.exact(term))
            return [self._row(key) for key in keys if key in self.entries and targets.intersection(self.entries[key])]
        return [
            self._row(key) for key in keys
            if key in self.entries and (term in key or any(term in normalize(name) for name in self.entries[key]))
        ]

    def mentioned(self, text: str) -> set[str]:
        normalized = normalize(text.strip())
        if normalized in self.names:
            return {self.names[normalized]}
        aliases = list(self._matches(normalized))
        strategy_spans = {match.span() for match, row in aliases
                          if len(row["targets"]) == 1 and self.kind(row["targets"][0]) == "strategy"}
        result = set()
        for match in self._pattern.finditer(normalized):
            key = match.group()
            if key in self.names and match.span() not in strategy_spans and (len(key) > 1 or self._single_mention(
                normalized, match, operator=self.kind(self.names[key]) == "operator",
            )):
                result.add(self.names[key])
        for _, row in aliases:
            if row["source"] not in {"盟约组合", "头像别名", "同名指令"} or len(row["targets"]) == 1:
                result.update(row["targets"])
        return result


BUILTIN_ALIASES = OperatorAliases()
