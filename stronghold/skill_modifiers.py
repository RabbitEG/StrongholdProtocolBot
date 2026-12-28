"""Conservative summaries of documented skill ATK modifiers and damage ratios."""

from dataclasses import dataclass
import re

from .loadout_evidence import operator_rank_text


_NUMBER = r"\d+(?:\.\d+)?"
_BUFF = re.compile(r"攻击力\s*(?:\+|＋|增加|提升|提高)\s*(?:了)?\s*(" + _NUMBER + r")\s*[%％]")
_RATIO = re.compile(r"攻击力\s*(?:的)?\s*(" + _NUMBER + r")\s*[%％]\s*(?:的)?\s*(物理|法术|元素|真实)伤害")
_PAIR = re.compile(
    r"造成([2-9]\d?)次相当于攻击力[\d.]+%的(物理|法术|元素|真实)伤害"
    r"[与和及]相当于攻击力[\d.]+%的(物理|法术|元素|真实)伤害"
)


def repeated_hits(description):
    """A count governing two coordinated damage components applies to both."""
    match = _PAIR.search(description or "")
    if match is None or match[2] == match[3]:
        return ""
    count, a, b = match.groups()
    return (
        f"完整命中{count}轮，每轮各有1段{a}和1段{b}，共{count}段{a}和{count}段{b}。只问单段时不要另报合计。"
    )


def repeated_hit_issue(descriptions, text):
    pairs = {m.groups() for desc in descriptions if (m := _PAIR.search(desc or ""))}
    if len(pairs) != 1:
        return ""
    n, a, b = next(iter(pairs))
    for part in re.split(r"[。；;！？\n]|\\n", text):
        if re.search("只命中|漏掉|落空|未命中|未打满|中断|假如|假设|不是|并非|取消|未结算|如果", part):
            continue
        if re.search(
            rf"(?:{a}(?:伤害)?\s*{n}\s*[段次]|{n}\s*[段次]\s*{a}(?:伤害)?)"
            rf"\s*(?:加|和|与|[+＋、])\s*(?:{b}(?:伤害)?\s*[1一]\s*[段次]|[1一]\s*[段次]\s*{b})",
            part,
        ):
            return f"请核对同一组多段伤害。完整命中{n}轮，每轮各有1段{a}和1段{b}。删除未经计算的额外合计。"
    return ""


_MAYBE_BUFF = re.compile(
    r"攻击力[^，。；;]{0,14}(?:提升|提高|增加|加成|变为|强化)|"
    r"(?:提升|提高|增加|获得|赋予)[^，。；;]{0,14}攻击力"
)
_CONDITIONAL = re.compile(
    r"如果|假如|假设|若|可能|未必|不一定|不代表|不等于|不是|并非|"
    r"天赋|特质|盟约|装备|模组|狙击镜|重锤|转职|鼓舞|潜能|队友|辅助|其他来源|额外加成"
)
_CONTEXTUAL = re.compile(
    r"(?:每|最多|叠加|叠满|根据|随|取决|生命(?:值|上限|低|高|比例|百分比)|若|如果|"
    r"(?<!相)当.{0,12}(?:时|后)|只有|仅当|在.{0,8}(?:时|后)|技能结束|上限|期间逐渐)"
)

# Text extraction cannot reliably resolve recipients, stack state or changes
# made later in the same skill. Keep these cases as raw text for the model.
_OTHER_RECIPIENT = re.compile(
    r"友方|我方|队友|其他干员|其他单位|其他角色|召唤物|装置|援军|"
    r"浮游单元|重构体|机动盾牌|流形|敌人攻击力|敌方攻击力|目标攻击力|模组|装备|天赋|特质"
)
_COMPLEX_ATK = re.compile(
    r"攻击力\s*(?:额外|每层|每次|叠加|逐渐|降低|减少|下降|衰减|[-－−])|"
    r"(?:每次|每层|叠加|最多叠|至多叠|逐渐|衰减)[^，。；;/]{0,40}攻击力(?:额外)?\s*(?:[+＋－−-]|增加|提升|提高|降低|减少)|"
    r"攻击力\s*[%％]?\s*[-－−]"
)


def _ambiguous_bonus(description, matches):
    if _COMPLEX_ATK.search(description):
        return True
    if not matches:
        return bool(_MAYBE_BUFF.search(description) or re.search(r"攻击力[^，。；;/]{0,12}[-－−]", description))
    if _OTHER_RECIPIENT.search(description):
        return True
    for match in matches:
        # Conditions may precede or follow the number in the same clause.
        left = max(description.rfind(c, 0, match.start()) for c in "，。；;/\n") + 1
        ends = [i for c in "，。；;/\n" if (i := description.find(c, match.end())) >= 0]
        right = min(ends, default=len(description))
        if _CONTEXTUAL.search(description[left:right]) or re.search(
            r"第[一二三四五\d]+次[^，。；;/]{0,12}(?:时|后)|后续", description[left:right]
        ):
            return True
    return False


@dataclass(frozen=True)
class SkillFacts:
    operator: str
    number: int
    # (rank label, known bonus tuple or None, damage-ratio tuple, description)
    ranks: tuple

    @property
    def summary(self):
        lines = [f"{self.operator} S{self.number} 技能文本中，攻击面板加成与伤害倍率分别为："]
        for label, bonus, ratios, desc in self.ranks:
            if bonus is None:
                buff = "面板加攻的表述需结合原文核对"
            elif bonus:
                buff = "面板加攻 " + "、".join(f"+{value:g}%" for value in bonus) + "（生效条件依原文）"
            else:
                buff = "技能文本未列出面板加攻"
            damage = (
                "；伤害倍率 " + "、".join(f"{value:g}%{kind}伤害" for value, kind in ratios) if ratios else ""
            )
            lines.append(f"{label}：{buff}{damage}。")
            lines.append(f"{label}技能原文：{desc}")
        lines.extend(dict.fromkeys(hint for *_, desc in self.ranks if (hint := repeated_hits(desc))))
        lines.append("技能文本以外的天赋、特质、盟约与装备另算；伤害倍率不可直接当作面板加攻。")
        return "\n".join(lines)

    def conflict(self, text):
        if isinstance(text, str) and (issue := repeated_hit_issue([row[3] for row in self.ranks], text)):
            return issue
        if not isinstance(text, str):
            return ""
        for clause in re.split(r"[。！？!?\n；;]", text):
            if not clause or _CONDITIONAL.search(clause):
                continue
            # Only check an explicitly skill-attributed assertion. A bare
            # final ATK may legitimately include other unmentioned sources.
            skill = rf"(?:s\s*{self.number}(?!\d)|[{self.number}{'一二三'[self.number - 1]}]技能|技能\s*{self.number}|(?:该|这个|此|本)技能)"
            if not re.search(skill, clause, re.I):
                continue
            selected = self.ranks
            specified = False
            rank_text = operator_rank_text(clause)
            if re.search(r"(?:精锐|进阶)(?!的?(?:装备|道具|模组))", rank_text) and not re.search(
                r"未精锐|非精锐|不精锐|未进阶|不进阶", rank_text
            ):
                specified = True
                selected = tuple(row for row in selected if row[0] == "精锐")
            elif re.search(r"未精锐|非精锐|不精锐|未进阶|不进阶|普通(?:形态|档|状态)", rank_text):
                specified = True
                selected = tuple(row for row in selected if row[0] == "普通")
            if not specified and {row[0] for row in selected} != {"普通", "精锐"}:
                continue
            if not selected or any(bonus is None for _, bonus, _, _ in selected):
                continue
            # An explicit skill bonus that is actually one of its damage
            # multipliers cannot establish panel ATK when neither rank grants it.
            claim = re.search(
                skill
                + r"[^，,。]{0,18}?(?:自身|干员)?攻击力\s*(?:增加|提升|提高|加)\s*(?:了)?\s*("
                + _NUMBER
                + r")\s*[%％]",
                clause,
                re.I,
            )
            if claim and selected and all(row[1] == () for row in selected):
                value = float(claim[1])
                if value and any(any(ratio == value for ratio, _ in row[2]) for row in selected):
                    return "技能文本中的该百分比是伤害倍率，不是攻击面板加成；请区分两者并按适用档位重写。"
            # A clear unconditional skill ATK buff is contradicted by claiming
            # the skill has no ATK buff, but not by a conditional build.
            no_buff = re.search(
                skill
                + r"[^，,。]{0,18}?(?:不|未|没有)(?:会|再|额外|任何)?(?:增加|提升|提高|加)(?:自身)?攻击力|"
                + skill
                + r"[^，,。]{0,18}?攻击力(?:不|未|没有)(?:增加|提升|提高|加)",
                clause,
                re.I,
            )
            if no_buff and all(row[1] and not _CONTEXTUAL.search(row[3]) for row in selected):
                return "技能文本记载了攻击面板加成，请核对适用档位和生效条件后重写。"
        return ""


def build(profiles, question, player_skills):
    """Summarize exactly one explicitly selected operator and skill.

    ``profiles`` is the list from KnowledgeStore.skill_profiles. Empty output
    means unknown/ambiguous, not proof of no bonus. Unqualified requests keep
    both ranks so a rank-specific claim cannot inherit the wrong value.
    """
    if (
        not isinstance(profiles, (list, tuple))
        or not isinstance(question, str)
        or not isinstance(player_skills, dict)
    ):
        return None
    selections = [
        (name, tuple(slots))
        for name, slots in player_skills.items()
        if isinstance(name, str) and isinstance(slots, (tuple, list, set)) and len(slots) == 1
    ]
    if len(player_skills) != 1 or len(selections) != 1:
        return None
    name, (number,) = selections[0]
    if type(number) is not int or number not in (1, 2, 3):
        return None
    rows = [
        p
        for p in profiles
        if isinstance(p, dict) and p.get("operator") == name and p.get("skill_number") == number
    ]
    if len(rows) != 1:
        return None
    p = rows[0]
    # Explicit initial/elite is recognized only where it describes a unit,
    # not generic terms such as “普通攻击” or “精锐狙击镜”.
    name_pattern = re.escape(name)
    question = operator_rank_text(re.sub(r"\s+", "", question))
    normal = bool(
        re.search(
            r"未精锐|非精锐|不精锐|未进阶|不进阶|普通(?:形态|档|状态)|普通(?:的)?" + name_pattern, question
        )
    )
    elite = bool(
        re.search(
            r"(?<!未)(?<!不)(?<!非)(?:精锐|进阶)(?:形态|档|状态|的)?"
            + name_pattern
            + r"|"
            + name_pattern
            + r"(?:的)?(?:精锐|进阶)(?!狙击镜|装备|道具|模组|重锤)|精锐(?:形态|档|状态)",
            question,
        )
    )
    if normal and elite:
        normal = elite = False
    wanted = (
        (("普通", "rank_4"),)
        if normal
        else (("精锐", "rank_7"),)
        if elite
        else (("普通", "rank_4"), ("精锐", "rank_7"))
    )
    ranks = []
    for label, key in wanted:
        row = p.get(key)
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("description"), str)
            or not row["description"].strip()
        ):
            continue
        description = row["description"]
        matches = tuple(_BUFF.finditer(description))
        bonuses = tuple(float(m[1]) for m in matches)
        # If an alternate construction might encode a buff, the absence of a
        # recognized "+N%" is not evidence that no buff exists.
        if _ambiguous_bonus(description, matches):
            bonuses = None
        ratios = tuple((float(m[1]), m[2]) for m in _RATIO.finditer(description))
        ranks.append((label, bonuses, ratios, description))
    return SkillFacts(name, number, tuple(ranks)) if ranks else None
