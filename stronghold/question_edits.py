"""Keep the order of the original question and its accepted replacements."""

from dataclasses import dataclass, field
import re

from .covenants import ACTIVATION_COUNTS


_BASE = "原题（保留未修改的要求）"
_EDIT = "\n最新修改（优先）"
_LINK = "沿用原题「"
_REQUEST = "」。本次要求（优先）"
_DRAFT = "；前题暂定条件（数值需重算）"
_BOND = "|".join(map(re.escape, ACTIVATION_COUNTS)) + "|[叙维谢乌阿莱]"
_SHORT_BOND = r"(?:叙拉古|谢拉格|维多利亚|[叙谢维])"
_LAYER_END = r"(?=\s*(?:呢|时|下|吗|吧|都测|各算|分别测|分别算|[，,、。；;？！?!]|$))"
_LEADING_LAYERS = re.compile(rf"(?<![\d.A-Za-z])(\d{{2,4}})\s*({_SHORT_BOND}){_LAYER_END}")
# A comma can continue the same axis, as in 六叙300、400、500层.
_TRAILING_LAYERS = re.compile(rf"({_SHORT_BOND})\s*(\d{{2,4}})(?!\s*[，,、]\s*\d){_LAYER_END}")
_PAIR_JOIN = r"\s*(?:和|与|、|/|还是|或者|或)\s*"
_PAIR_LAYERS = re.compile(
    rf"(?<![\d.A-Za-z])(\d{{2,4}})层?({_BOND}){_PAIR_JOIN}(\d{{2,4}})层?\2{_LAYER_END}")
_NAMED_PAIR = re.compile(
    rf"([二两三五六2356]?(?:{_BOND}))\s*(\d{{2,4}})层?{_PAIR_JOIN}\1\s*(\d{{2,4}})层?{_LAYER_END}")
_LEVEL_VALUES = r"\d{2,4}(?:/\d{2,4})*"
_BOND_VALUE = re.compile(rf"([二两三五六]?(?:{_BOND}))\s*({_LEVEL_VALUES})层?")
_VALUE_BOND = re.compile(rf"({_LEVEL_VALUES})层?\s*({_BOND})")
_COMPACT_LEVELS = re.compile(
    rf"(?<![\d.A-Za-z层])(?:"
    rf"(?P<tier>[2356]?){_BOND_VALUE.pattern}(?:\s*{_BOND_VALUE.pattern})+"
    rf"|{_VALUE_BOND.pattern}(?:\s*{_VALUE_BOND.pattern})+)"
    rf"(?={_LAYER_END}|\s*(?:打|测|跑)\s*\d+秒)")
_UNIT = r"(?:层|点|(?:战斗|现实|实际|倒计时)?秒)"
_VERB = r"(?:改成|改为|换成|换到|改到|调到|调整为|更正为|纠正为)"
_LITERAL = re.compile(
    r"(?:(?:刚才)?(?:我)?(?:说错|写错|打错)了?[，,。]?)?(?:请|麻烦|帮我|再|把|将)*"
    rf"(\d{{1,6}})({_UNIT})?{_VERB}(\d{{1,6}})({_UNIT})?"
    r"(?:[，,]?(?:其他|其它|别的)(?:不变|照旧))?[吧。！!]*")
_REPLACE = re.compile(
    r"(?:请|麻烦|帮我|再|把|将)*"
    rf"(?:(?P<bond>[二两三五六2356]?(?:{_BOND}))(?:层数)?|"
    r"(?P<stat>防御力?|防|法术抗性?|法抗|抗性?)|"
    r"(?P<window>(?:战斗|观察|输出|作战)?(?:时长|时间窗|窗口|时窗|时间)))"
    rf"(?:从|由)?-?\d{{1,6}}(?:\.\d+)?(?P<old_unit>{_UNIT})?{_VERB}"
    rf"(?P<new>-?\d{{1,6}}(?:\.\d+)?)(?P<unit>{_UNIT})?"
    r"(?:吧|了|就好|即可)?")


def layer_units(text):
    """Expand unambiguous stack shorthand for numeric checks, leaving the user's wording intact."""
    def separate(match):
        # Pick one direction for a complete run. Otherwise the middle of
        # 谢90层维80层 can also be read as 90层维.
        if match["tier"] is not None:
            return match["tier"] + "，".join(f"{name}{level}层" for name, level in _BOND_VALUE.findall(match[0]))
        return "，".join(f"{name}{level}层" for level, name in _VALUE_BOND.findall(match[0]))

    text = _NAMED_PAIR.sub(r"\1\2/\3层", text)
    text = _PAIR_LAYERS.sub(r"\1/\3层\2", text)
    text = _COMPACT_LEVELS.sub(separate, text)
    text = _LEADING_LAYERS.sub(r"\1层\2", text)
    return _TRAILING_LAYERS.sub(r"\1\2层", text)


_CORE_NAMES = {n: n for n, count in ACTIVATION_COUNTS.items() if count == 3 and n != "投资人"}
_CORE_NAMES.update({name[0]: name for name in tuple(_CORE_NAMES) if name[0] in "叙谢维炎乌阿莱"})
_CORE = "(?:" + "|".join(sorted(_CORE_NAMES, key=len, reverse=True)) + ")"
_FULL_CORE = "|".join(re.escape(name) for name in _CORE_NAMES if len(name) > 1)
_NUMBER = "零一二三四五六七八九"
_MEMBERS = re.compile(
    rf"(?P<total>[{_NUMBER}两0-9])[名位人](?P<full>{_FULL_CORE})"
    rf"|(?<![\d.sS])(?P<tier>[三六36])(?P<people>人)?(?P<short>{_CORE})"
    rf"(?=\d|[三六]|{_CORE}|层|转|呢|吗|吧|时|下|和|与|的|还是|或|对比|[，,、。；;？！?!+＋/]|$)"
    rf"|(?P<name>{_CORE})(?:的人数|人数)?(?:从[{_NUMBER}两0-9][人名位])?"
    rf"(?:改成|改为|换成|换为|只有|只剩|恰好|刚好|只要|一?共(?:有)?|有|是|按|为)?"
    rf"(?P<count>[{_NUMBER}两0-9])[人名位](?!数|次|置|额)")


@dataclass(frozen=True)
class MemberCount:
    number: int
    exact: bool

    def matches(self, actual):
        if self.exact:
            return actual == self.number
        return type(actual) is int and actual >= self.number and (self.number == 6 or actual < 6)


def member_counts(text):
    """Keep bare core tiers distinct from explicit numbers of members."""
    text = re.sub(r"\s+", "", text)
    found = {}
    alternatives = set()
    for m in _MEMBERS.finditer(text):
        before = text[max(0, m.start()-12):m.start()]
        if re.search(r"(?:不(?:要|用|是)?|别|排除|取消|至少|至多|超过|少于|原先|原来|之前|此前)"
                     r"(?:改成|换成|改为|换为|算|一共|共有|只有|只剩|有)?$", before):
            continue
        if m["total"]:
            # A stated roster size is not the number to recruit, replace or remove.
            if not re.search(r"(?:^有?|[，,、。；;？！?!]有?|只有|仅有|只剩|一共|共有|一共有|恰好|刚好|"
                             r"改成|改为|换成|换为|转完|转后|场上有|队里有|现有|现在有|还是|或者|或|对比|和|与)$", before):
                continue
        if re.match(r"(?:干员)?(?:以上|以下|起步|起算|及以上|及以下)", text[m.end():]):
            continue
        name = _CORE_NAMES[m["short"] or m["name"] or m["full"]]
        if m["count"] and re.match(rf"(?:还是|或者?|和|对比|/|、)[{_NUMBER}两0-9][名位人](?!{_FULL_CORE})", text[m.end():]):
            alternatives.add(name)
            continue
        token = (m["tier"] or m["count"] or m["total"]).replace("两", "二")
        count = int(token) if token.isdecimal() else _NUMBER.index(token)
        found.setdefault(name, set()).add(MemberCount(count, bool(m["people"] or m["count"] or m["total"])))
    # A new comparison removes the old single tier without selecting one of its alternatives.
    result = {name: next(iter(counts)) if len(counts) == 1 else None for name, counts in found.items()}
    result.update(dict.fromkeys(alternatives))
    return result


_DELTA = re.compile(
    rf"(?:那|如果|其余不变[，,]?|其他不变[，,]?)?(?:把|给)?(?:(?P<first>{_BOND})(?:的?层数)?)?"
    r"(?P<periodic>每回合|每轮|每秒)?(?P<neg>不|别|不用|不要)?(?:额外)?"
    r"(?P<op>再叠|再?多叠?|再?少叠?|再?增加?|再?加上?|再?减少?|再?减去?)"
    rf"(?P<n>\d{{1,4}})层(?P<last>{_BOND})?(?:呢|吗|吧|了)?(?:[，,]?(?:其他|其余)不变)?[。？！?!]*")
_UNDO_DELTA = re.compile(r"(?:那|算了[，,]?)?不(?:再)?(加|多叠|减|少叠)了[。！!]*")


@dataclass(frozen=True)
class LayerDelta:
    name: str
    amount: int | None

    def apply(self, level):
        if level is not None and self.amount is not None and 0 <= level + self.amount <= 9999:
            return level + self.amount
        return None


def layer_delta(text):
    """Only a complete request can move one named point. Never guess a starting level."""
    m = _DELTA.fullmatch(re.sub(r"\s+", "", text))
    if not m or bool(m["first"]) == bool(m["last"]):
        return None
    token = m["first"] or m["last"]
    name = next(n for n in ACTIVATION_COUNTS if n.startswith(token))
    amount = int(m["n"]) * (-1 if re.search("少|减", m["op"]) else 1)
    return LayerDelta(name, None if m["periodic"] else 0 if m["neg"] else amount)


def named_destinations(question, names):
    """Identify transfer targets in player order using the caller's covenant catalog."""
    aliases={name:name for name in names}
    for name in names:
        if sum(other.startswith(name[0]) for other in names)==1:
            aliases[name[0]]=name
    token='(?:'+'|'.join(map(re.escape,sorted(aliases,key=len,reverse=True)))+')'
    prefix=r'(?<!不)转(?:职)?(?:为|成|到)?\s*'
    found=[]
    for m in re.finditer(prefix+'('+token+')',question):
        found.append((m.start(1),aliases[m[1]]))
        suffix=question[m.end():]
        follow=re.match(r'\s*(?:/|／|还是|或者|或|与|和|、)\s*(?:转(?:职)?(?:为|成|到)?)?\s*('+token+')',suffix)
        if follow:
            found.append((m.end()+follow.start(1),aliases[follow[1]]))
    reverse = ('('+token+r')\s*(?:和|与|还是|或者|或|/|／|、)\s*('+token+r')'
               r'\s*(?:的)?(?:转职|转入)(?:方案|选择|哪个|哪种)?')
    for m in re.finditer(reverse,question):
        found.extend(((m.start(1),aliases[m[1]]),(m.start(2),aliases[m[2]])))
    return tuple(dict.fromkeys(name for _,name in sorted(found)))


_LEVEL_FIELD = rf"(?:(?:两个|两边的?)?副(?:盟)?约(?:的?层数)?|(?:{_BOND})的?层数)"
_SHARED_LEVEL = re.compile(
    r"(^|[，,。；;？！?!\n])\s*(?:那|把|将|只把)?(?:双方|两边|两个)?(?:的)?副(?:盟)?约(?:的?层数)?"
    r"(?:都|均|各自?|分别|统一)?(?:按|取|为|设为|用|改成|改为|换成|调整为)?\s*(\d{1,4})\s*层"
    r"(?:呢|吧)?(?=\s*(?:$|[。；;？！?!\n]|[，,](?!\s*\d)))")
_RESET_LEVEL = re.compile(
    rf"(?:请|把|将|那)*(?P<keep>别|不要|不必|不用)?"
    rf"(?:(?:清空|重置|取消|忽略|不沿用|不继承)(?:原先|之前|原来)?的?(?P<after>{_LEVEL_FIELD})"
    rf"|(?P<before>{_LEVEL_FIELD})(?:改为|改成|设为)?"
    r"(?:不限(?:定|制)?|不指定|任意|取消|清空|重置|恢复默认|按默认|用默认|不用之前的|不沿用之前的))(?:了|吧)?")


def _level_resets(text, history, secondary):
    """Separate a scoped cancellation from assignments elsewhere in the same request."""
    if not re.search(r"取消|忽略|清空|重置|默认|任意|不限|不指定|不沿用|不继承|不用之前", text):
        return (), text
    clauses = re.split(r"([，,；;。？！?!\n])", text)
    removed = []
    for i in range(0, len(clauses), 2):
        m = _RESET_LEVEL.fullmatch(re.sub(r"\s+", "", clauses[i]))
        if not m:
            continue
        field = m["after"] or m["before"]
        if not m["keep"]:
            if "副" in field:
                names = secondary or named_destinations(" ".join((*history, text)), ACTIVATION_COUNTS)
                if not names:
                    continue
                removed.extend(names)
            else:
                name = field.removesuffix("层数").removesuffix("的")
                removed.append(next(n for n in ACTIVATION_COUNTS if n.startswith(name)))
        clauses[i] = ""
    return tuple(dict.fromkeys(removed)), "".join(clauses).strip("，,；;。？！?!\n ")


@dataclass(frozen=True)
class LayerReplacement:
    name: str
    old: int
    new: int
    keep: int | None


_NAMED_LEVEL_EDIT = re.compile(
    r"(?:请|把|将|前面的?|刚才的?|之前的?)*"
    rf"(?:(?P<left>{_BOND})(?:层数)?(?:从|由)?(?P<value>\d{{2,4}})层?"
    rf"|(?P<old>\d{{2,4}})层?(?P<right>{_BOND}))"
    rf"(?:这(?:一)?档)?(?:不算了|不要了|取消)?[，,]?{_VERB}"
    rf"(?P<new>\d{{1,4}})层?(?P<new_name>{_BOND})?"
    rf"(?:[，,]?(?:保留(?P<keep>\d{{1,4}})层?(?P<keep_name>{_BOND})?|其他不变|其余不变))?[吧。！!]*")


def layer_replacement(text):
    """An explicit old and new level of one named bond, never a veto or comparison."""
    m = _NAMED_LEVEL_EDIT.fullmatch(re.sub(r"\s+", "", text))
    if not m:
        return None
    token = m["left"] or m["right"]
    name = next(n for n in ACTIVATION_COUNTS if n.startswith(token))
    if any(s and not name.startswith(s) for s in (m["new_name"], m["keep_name"])):
        return None
    old, new = int(m["value"] or m["old"]), int(m["new"])
    keep = int(m["keep"]) if m["keep"] else None
    return LayerReplacement(name, old, new, keep) if old != new and old != keep else None


_VETO = r"(?P<neg>不要|不用|不必|没有|不是|并非|不|别|没)?"
_GAME_CHANGE = re.compile(
    _VETO + r"(?:重开(?:一局|(?=[，,。？！?!\s]|$))|(?:另开|新开|新的|新|下)一局|换一?局)")
_ALL_CONDITIONS = re.compile(
    _VETO + r"(?:"
    r"(?:(?:之前|此前|原来|上局|旧)的?)?(?:条件|设定|数据)(?:全部|全都|都)?(?:清空|重置|恢复默认)"
    r"|(?:清空|重置|不沿用|不继承)(?:之前|此前|原来|上局|旧)?的?(?:全部|所有)?(?:条件|设定|数据))")
_KEEP_SETUP = re.compile(
    r"(?:其他|其它|其余|别的|所有|全部)(?:条件|设定|设置|参数)?(?:都|全部)?(?:不变|照旧|沿用|保持原样)"
    r"|(?<!不)(?<!别)(?<!不要)(?:沿用|保留|照搬)(?:之前|原来|上局)?的?(?:其他|其余|所有|全部)(?:条件|设定|设置|参数)")
_SETUP_FIELD = {
    "固定靶": "target", "训练靶": "target", "木桩": "target", "靶子": "target",
    "时间窗": "window", "时窗": "window", "时长": "window", "随机种子": "seeds", "种子": "seeds",
}
_RETAIN = re.compile(
    r"(?:(?:只|仍|还)?(?:沿用|保留|保持|用回)(?:同一|原来|旧|之前|上局)?的?(.+?)(?:不变)?"
    r"|(.+?)(?:保持不变|照旧|不变))")


def _retained_setup(text):
    fields = set()
    for clause in re.split(r"[，,。；;？！?!\n]", text):
        if m := _RETAIN.fullmatch(clause.strip()):
            names = re.split("[和与、]", m[1] or m[2])
            if all(name in _SETUP_FIELD for name in names):
                fields.update(_SETUP_FIELD[name] for name in names)
    return fields


@dataclass
class BattleExperiment:
    keep: set[str] = field(default_factory=set)
    turns: list[str] = field(default_factory=list)


def battle_experiments(question, previous=()):
    """Group numeric turns by match. Only explicitly kept settings cross a boundary."""
    experiments = [BattleExperiment()]
    for text in question_turns(question, previous):
        if not (_GAME_CHANGE.search(text) or _ALL_CONDITIONS.search(text)):
            experiments[-1].turns.append(text)
            continue
        keep = _KEEP_SETUP.search(text)
        reset = [m.end() for m in _ALL_CONDITIONS.finditer(text) if not m["neg"]]
        restart = [m.end() for m in _GAME_CHANGE.finditer(text) if not m["neg"] and not keep]
        start = max([*reset, *restart], default=0)
        if start:
            fields = _retained_setup(text) if not reset else set()
            if not fields:
                experiments.clear()
            experiments.append(BattleExperiment(fields))
            text = text[start:]
        # A veto of a restart is not a veto of the layers in the next clause.
        text = _GAME_CHANGE.sub("", _ALL_CONDITIONS.sub("", text))
        experiments[-1].turns.append(text.strip(" \n，,；;。"))
    return experiments


def normalized_layer_turns(source, *, secondary=()):
    """Normalize only the numeric checks. Preserve the player's text in the conversation."""
    turns = []
    for text in source:
        undo = _UNDO_DELTA.fullmatch(re.sub(r"\s+", "", text))
        if undo and turns:
            last = layer_delta(turns[-1])
            if last and last.amount and (last.amount > 0) == (undo[1] in ("加", "多叠")):
                turns.pop()
        reset, text = _level_resets(text, turns, secondary)
        turns.extend(f"取消{name}层数" for name in reset)
        if _SHARED_LEVEL.search(text):
            names = secondary or named_destinations(" ".join((*turns, text)), ACTIVATION_COUNTS)
            if len(names) >= 2:
                text = _SHARED_LEVEL.sub(
                    lambda m: m[1] + "，".join(f"{name}{m[2]}层" for name in names), text)
        if text or not reset:
            turns.append(layer_units(text))
    return turns


@dataclass(frozen=True)
class LiteralReplacement:
    old: str
    unit: str
    new: str

    @property
    def label(self):
        return self.old + self.unit

    def hits(self, turns):
        """Use the same whole-number and unit checks for selection and replacement."""
        suffix = r"(?:战斗|现实|实际|倒计时)?秒" if self.unit == "秒" else self.unit
        number = re.compile(rf"(?<![\d.A-Za-z-]){self.old}(?!\d|\.\d)(?=\s*{suffix})")
        return [(i, match) for i, part in enumerate(turns)
                for match in number.finditer(layer_units(part) if self.unit == "层" else part)]


def literal_replacement(edit):
    m = _LITERAL.fullmatch(re.sub(r"\s+", "", edit))
    if not m or m[2] and m[4] and m[2] != m[4]:
        return None
    return LiteralReplacement(m[1], m[2] or m[4] or "", m[3])


def ambiguous_replacement(question, edit):
    """Ask which field to replace before interrupting a task with repeated values."""
    change = literal_replacement(edit)
    return change.label if change and len(change.hits(question_turns(question))) > 1 else None


def _numeric_edit(text):
    """Drop the superseded value only in a single, named scalar assignment."""
    if re.search(r"[?？]|前后|分别|对比|(?:假如|假设|如果|要是)|[，,]\s*\d", text):
        return text

    def replace(clause):
        m = _REPLACE.fullmatch(re.sub(r"\s+", "", clause))
        if not m:
            return clause
        old, new, value = m["old_unit"], m["unit"], m["new"]
        if old and new and old != new:
            return clause
        unit = new or old
        if m["window"] and unit and unit.endswith("秒") and not value.startswith("-"):
            return "时间窗改成" + value + unit
        if m["bond"] and unit == "层" and value.isdigit():
            return m["bond"] + "改成" + value + unit
        if m["stat"] and unit in (None, "点") and "." not in value:
            return m["stat"] + "改成" + value
        return clause

    return re.sub(r"[^，,。；;！!？?\n]+", lambda m: replace(m[0]), text)


def revised_question(question, edit):
    return _BASE + question + _EDIT + edit


def linked_question(inherited, question):
    return _LINK + inherited + _REQUEST + question.strip()


def linked_snapshot(snapshot, plan, preview, *, limit=1800):
    """Keep player inputs ahead of provisional model text in a bounded snapshot."""
    text = snapshot[-limit:]
    for item in (plan, preview):
        if item and item not in text and len(text) + len(_DRAFT) < limit:
            text = (text + _DRAFT + item)[:limit]
    return text


def _linked_turns(text):
    # Quoted tasks can themselves be follow-ups. Only a complete wrapper
    # delimits a turn. A research plan or preview is never a player input.
    later = []
    while text.startswith(_LINK):
        parent, sep, request = text[len(_LINK):].rpartition(_REQUEST)
        if not sep or not parent.strip() or not request.strip():
            break
        later.append(request.strip())
        text = parent.rsplit(_REQUEST, 1)
        text[-1] = text[-1].partition(_DRAFT)[0]
        text = _REQUEST.join(text)
    return [text, *reversed(later)]


def question_turns(question, previous=()):
    """Read the stored prompt format for numerical checks, never for authorization."""
    turns = []
    for text in (part for item in (*previous, question) for part in _linked_turns(item)):
        parts = text.split(_EDIT)
        prefix = _BASE * (len(parts) - 1)
        if len(parts) > 1 and parts[0].startswith(prefix):
            parts[0] = parts[0][len(prefix):]
            if all(part.strip() for part in parts):
                current = [parts[0]]
                for part in parts[1:]:
                    change = literal_replacement(part)
                    if change and len(hits := change.hits(current)) == 1:
                        (index, match), = hits
                        prior = match.string
                        current[index] = prior[:match.start()] + change.new + prior[match.end():]
                    else:
                        current.append(_numeric_edit(part))
                turns.extend(current)
                continue
        turns.append(text)
    return turns
