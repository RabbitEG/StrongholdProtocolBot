"""Keep the target of a headcount edit separate from its reference build."""
from dataclasses import dataclass
import re

from .covenants import ACTIVATION_COUNTS
from .question_edits import question_turns


_NAMES = {n[0]: n for n, minimum in ACTIVATION_COUNTS.items() if minimum == 3 and n != "投资人"}
_TIER = r"(?<![0-9.sS])(?:三|六|3|6)人?(?:" + "|".join(_NAMES.values()) + "|" + "|".join(_NAMES) + r")(?!池|张)"
_CHANGE = re.compile(f"({_TIER})(?:变成|改成|换成|变为|改为|换为|切到|降为|升为|改到|降到|升到|换|改|变|→|->)({_TIER})")
_BASE = re.compile(r"(?:相比|相较于?|对比|比起|和|与)((?:" + _TIER + r"[+＋、]?)+)")


def _pair(text):
    return _NAMES[text[1:].removeprefix("人")[0]], int(text[0].translate(str.maketrans("三六","36")))


def mentions(text):
    return [_pair(token) for token in re.findall(_TIER, re.sub(r"\s+", "", text))]


def describe(tiers):
    return "＋".join(f"{count}{name[0]}" for name, count in tiers.items())


def actual(row):
    """Equipment input takes precedence over what a model called the row."""
    tags = dict(mentions(row.get("strike", "") + " " + row.get("label", "")))
    inputs = row.get("calculation_inputs", {})
    if loadout := inputs.get("loadout"):
        tags["维多利亚"] = loadout[1]
    elif row.get("victoria_transfer"):
        tags["维多利亚"] = int(row["victoria_transfer"][0])
    return tags


@dataclass
class Comparison:
    baseline: dict
    target: dict

    @classmethod
    def requested(cls, question, previous=()):
        turns = question_turns(question, previous)
        text = re.sub(r"\s+", "", turns[-1])
        changes = list(_CHANGE.finditer(text))
        if not changes:
            return None
        old, new = {}, {}
        for change in changes:
            name, a = _pair(change[1])
            other, b = _pair(change[2])
            if name != other or a == b or name in old:
                return None
            old[name], new[name] = a, b
        # A trailing comparison specifies the reference, never the new build.
        if ref := _BASE.search(text, changes[-1].end()):
            base = dict(mentions(ref[1]))
            if any(base.get(name, n) != n for name, n in old.items()):
                return None
            earlier = {}
            for prior in turns[:-1]:
                for change in _CHANGE.finditer(re.sub(r"\s+", "", prior)):
                    name, count = _pair(change[2])
                    if name == _pair(change[1])[0]:
                        earlier[name] = count
            for name, n in base.items():
                if name not in old:
                    new[name] = earlier.get(name, n)
            old = {**base, **old}
            new = {name:new[name] for name in old}
        return cls(old, new)

    def guidance(self):
        return (f"本题人数档对照，基准 {describe(self.baseline)}，改后 {describe(self.target)}。"
                "分别实算，不能把参照组当成改后的阵容。每段 label 和同击 strike 都标明所属档位及状态。"
                "维多利亚转职必须按实际人数填 victoria_members。逐段核对受益资格。")

    def side(self, row):
        tags = actual(row)
        for i, tiers in enumerate((self.baseline, self.target)):
            if tiers.items() <= tags.items():
                return i
        return None

    def gap(self, results):
        seen = set()
        states = [set(), set()]
        for result in results:
            for row in result.get("cases", ()):
                if row.get("rows") or row.get("calculation_inputs", {}).get("kind") == "panel":
                    side = self.side(row)
                    if side is not None:
                        seen.add(side)
                        states[side].add((row.get("cold"),result.get("hit_limit",True)))
        if len(seen) == 2 and states[0] != states[1]:
            return "两组相同的寒冷与限伤条件"
        return "、".join(describe(build) for i,build in enumerate((self.baseline,self.target)) if i not in seen)
