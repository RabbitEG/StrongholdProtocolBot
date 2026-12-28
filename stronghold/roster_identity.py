"""Ground standalone covenant-intersection identity questions in the roster."""
from dataclasses import dataclass
import re

from .ban_pool import parse_covenant_names
from .lessons import visible_prose
from .store import normalize


@dataclass(frozen=True)
class RosterIdentity:
    subject: str
    bonds: tuple[str, ...]
    names: tuple[str, ...]
    tier: int | None
    ranks: tuple[int, ...] = ()

    def as_evidence(self) -> dict:
        return {"来源": "本地卫戍名册，按全部指定盟约取交集", "原称呼": self.subject,
                "盟约": list(self.bonds), "限定干员等阶": self.tier,
                "匹配干员": list(self.names), "匹配人数": len(self.names),
                "干员阶级": dict(zip(self.names, self.ranks))}

    def summary(self):
        scope = f"{self.tier} 阶干员中" if self.tier else "本期名册中"
        bonds = "、".join(self.bonds)
        if not self.names:
            return f"{scope}没有同时拥有{bonds}的干员。"
        ranks = dict(zip(self.names, self.ranks))
        names = "、".join(f"{n}（{ranks[n]} 阶）" if n in ranks else n for n in self.names)
        return f"{scope}同时拥有{bonds}的干员共 {len(self.names)} 名，分别为{names}。" if len(self.names)>1 else (
            f"{scope}只有{names}同时拥有{bonds}。")


_TIER = r"([一二三四五六1-6])\s*(?:阶|费)"
_SUBJECT = r"([\u3400-\u9fff+、,，/\s]{2,32}?)"
_PATTERNS = (
    re.compile(rf"^(?:请问|查一下)?(?:{_TIER}(?:的)?(?:干员)?中?)?{_SUBJECT}(?:盟约)?(?:是|指)(?:谁|哪[个位]干员)$"),
    re.compile(rf"^(?:请问|查一下)?(?:{_TIER}(?:的)?(?:干员)?中?)?{_SUBJECT}(?:双|三)?(?:盟约)?(?:干员)?(?:有谁|有哪些(?:干员|人)?|有哪[些位个]干员)$"),
    re.compile(rf"^(?:请问)?哪些(?:{_TIER})?干员(?:同时)?(?:拥有|具有|有){_SUBJECT}(?:盟约)?$"),
)


def match(question, aliases, store):
    """Return factual candidates only when the whole standalone question is understood."""
    text = normalize(question).strip().rstrip("。！？，.!?,")
    text = re.sub(r"[，,？?。]\s*(?:各|分别)?(?:是)?几阶$", "", text)
    if not text or re.search(r"[一二三四五六1-6]\s*本|本体|非卫|普通模式|策略|技能|伤害|输出|概率|叠层|装备|效率|收益|boss|领袖", text, re.I):
        return None
    for pattern in _PATTERNS:
        m = pattern.fullmatch(text)
        if m:
            tier_text, subject = m.groups()
            break
    else:
        return None
    subject = subject.strip()
    if (subject.startswith(("和", "与", "及", "、", "+")) or
            aliases.exact(subject) and not aliases.is_covenant_alias(subject)):
        return None
    try:
        bonds = parse_covenant_names(subject, reject_repeated=True)
    except ValueError:
        return None
    if len(bonds) < 2:
        return None
    compact = re.sub(r"[\s、,，/+和与及]", "", subject)
    canonical = "".join(bonds)
    if any(key in aliases.overrides or key in aliases.global_aliases for key in (normalize(subject), compact, canonical)):
        return None
    tier = (int(tier_text) if tier_text.isdecimal() else "一二三四五六".index(tier_text) + 1) if tier_text else None
    if not hasattr(store, "roster"):
        names = aliases.covenant_aliases.get(canonical, ())
        return RosterIdentity(subject, bonds, names, None) if len(names) == 1 and tier is None else None
    roster = store.roster()
    # An absent database is not proof of an empty intersection.
    if not roster:
        return None
    matches = {row["names"][0]: row["tier"] for row in roster
               if row.get("names") and set(bonds) <= set(row.get("covenants", ()))
               and (tier is None or row.get("tier") == tier)}
    return RosterIdentity(subject, bonds, tuple(matches), tier, tuple(matches.values()))


def gap(identity, text):
    prose = visible_prose(text)
    missing = [name for name in identity.names if name not in prose]
    if missing:
        return "本期名册中还匹配到" + "、".join(missing) + "。"
    if not identity.names and not re.search(r"没有|不存|未查到|找不到|无(?:人|此|匹配|符合|对应|交集)|空集|为空|0\s*(?:名|人)", prose):
        return "限定条件下名册交集为空。"
    if len(identity.names) > 1 and re.search(r"(?:只有|唯一)(?:的?干员)?(?:是|有)?(?:"
                                             + "|".join(map(re.escape, identity.names)) + ")", prose):
        return "同一盟约组合对应多名干员。"
    return ""
