"""Match explicit player choices to the loadout observed in each fight."""

from dataclasses import dataclass
import json
import re

from .equipment_rules import _MERGEABLE, _NONMERGEABLE
from .module_evidence import _code
from .operator_aliases import EQUIPMENT_ALIASES
from .requested_items import requested_items_gap

_RANK = r"尚未精锐|未精锐|不精锐|非精锐|没精锐|没有精锐|未进阶|不进阶|普通|初始形态|精锐|已进阶|进阶"
_POT = r"(?:潜能?(?:为|是|固定|设为|改成|改为|换成|改到|[:：=])?([1-6一二三四五六满])(?!\d)|(?<![\dsS])([1-6一二三四五六满])潜(?:能)?(?!\d))"
_NUM = str.maketrans("一二三四五六满", "1234566")
_KIND = r"(?:[A-Z]{2,5}[-－])?[XYZDΔ]"
_NONE = r"(?:不装|不带|不开|不使用|不携带|不配|不选|卸下|卸掉|取消|无|没有|去掉)(?:任何)?模组(?!限制|要求|约束|锁定|对比)"
_MULTI = r"(?:和|或|及|与|跟|还是|、|/|／|对比|比较|vs\.?)"
_GEAR = "(?:" + "|".join(map(re.escape, sorted(
    _MERGEABLE | _NONMERGEABLE | set(EQUIPMENT_ALIASES) | {"装备", "不融冰", "镜子", "重锤"},
    key=len, reverse=True))) + ")"
_GEAR_RANK = re.compile(
    rf"(?:普通|基础|精锐|进阶)(?:的)?{_GEAR}|{_GEAR}(?:的)?进阶(?:前后|与否)"
)
_RANK_PAIR = re.compile(
    rf"(?:普通(?:形态)?|不进阶|未进阶){_MULTI}(?:精锐|进阶)|(?:精锐|进阶){_MULTI}(?:普通|未进阶|不进阶)|"
    r"(?:进阶|精锐)(?:前后|与否)|进不进阶|是否进阶|追精锐|要不要(?:精锐|进阶)", re.I
)
_CHANGE = r"(?:改成|改为|换成|换为|调整到|变为)"
_NEGATED = re.compile(
    r"(?:不是|并非|无需|不用|不要|不必|不要求|不一定|不限定|不限制|不考虑|除了|不算|排除|别用)$"
)


def _modules(text):
    """Only explicit module names. '有无模组' has no requested type."""
    text = re.sub(r"(?i)([xyzΔd])模(?!组|拟|式|型|板|块)", r"\1模组", text)
    if "模组" not in text:
        return set()
    text = text.upper().replace("－", "-")
    # “卸下Δ模组” removes it. “把Δ模组换成Y模组” only requests Y.
    text = re.sub(rf"(卸下|卸掉|去掉|取消){_KIND}模组", r"\1模组", text)
    text = re.sub(rf"{_KIND}模组(?:改成|换成|换为|改为|改用)({_KIND})(?:模组)?(?![A-Z])", r"\1模组", text)
    if re.search(
        r"有无模组|带不带模组|装不装模组|开不开模组|有(?:没有|和无)模组|是否(?:携带|装备|带|装|开)模组", text
    ):
        return set()
    values = set()
    for m in re.finditer(_NONE, text):
        if not _NEGATED.search(text[: m.start()]):
            values.add("none")
    for m in re.finditer(
        rf"(?<![A-Z])({_KIND}(?:{_MULTI}{_KIND})*)模组|模组(?:类型)?(?:为|是|选|用|换成|换为|改用|改成|改为|[:：=])?({_KIND})(?![A-Z])",
        text,
        re.I,
    ):
        if not _NEGATED.search(text[: m.start()]) and not text[: m.start()].endswith(
            ("不带", "不装", "不开", "不使用", "不用")
        ):
            values.update(_code(x) for x in re.split(_MULTI, m[1] or m[2], flags=re.I))
    if "默认模组" in text and not values:
        values.add("default")
    if "默认模组" in text and values == {"none"}:
        values.add("default")
    return values


def _potentials(text):
    # Keep the skill index separate from the following potential ("S3 一潜").
    text = re.sub(r"([sS][1-3])(?=[1-6一二三四五六满]潜)", r"\1 ", text)
    values = set()
    for m in re.finditer(_POT, text):
        if not _NEGATED.search(text[: m.start()]) and not re.search(
            r"未|不|不是|非", text[max(0, m.start() - 1) : m.start()]
        ):
            values.add(int((m[1] or m[2]).translate(_NUM)))
    if re.search(
        r"潜能?[1-6一二三四五六]"
        + _MULTI
        + r"[1-6一二三四五六]|[1-6一二三四五六]"
        + _MULTI
        + r"[1-6一二三四五六]潜|(?:潜能?|[1-6]潜).{0,5}(?:至|到|~|～|-)[1-6]",
        text,
        re.I,
    ):
        return set()
    return values


def operator_rank_text(text):
    """Mask gear quality and comparisons before looking for a fixed operator rank."""
    return _RANK_PAIR.sub("对照", _GEAR_RANK.sub("装备", text))


def _ranks(text, name, solo):
    # A "普通靶" or an "精锐敌人" is never an operator rank.
    n = re.escape(name)
    values = set()
    before = rf"({_RANK})(?:形态|版)?(?:的)?(?:满潜|满练|[1-6]潜)*{n}"
    after = rf"{n}(?:的)?(?:S[123])?(?:按|用|为|是|改为|改成|换成|固定为|保持|选)?({_RANK})(?!靶|攻击|轮|回合|敌|怪|目标|固定靶|木桩|关卡|训练靶|装备|模组|前|材料|条件)"
    patterns = [before, after]
    if solo:
        patterns.append(
            rf"(?:^|[，,；;。]|[（(]|{_CHANGE})(?:按|用|选|保持)?({_RANK})(?=[，,。；;）)！？!?]|满练|满潜|形态|$)"
        )
    for pattern in patterns:
        for m in re.finditer(pattern, text, re.I):
            if not _NEGATED.search(text[: m.start()]) and not text[: m.start()].endswith(("不", "未")):
                values.add(m[1] in ("精锐", "进阶", "已进阶"))
    return values


def _module_name(value):
    return {"none": "无模组", "default": "默认模组", "D": "Δ模组"}.get(value, value + "模组")


def _module_matches(panel, value):
    if "module" not in panel:
        return False
    if value == "none":
        return panel["module"] in ("none", None)
    info = panel.get("module_info") or {}
    if not info.get("id") or info["id"] != panel["module"]:
        return False
    return info.get("default") is True if value == "default" else _code(info.get("type")) == value


def _module_family(plan, slot):
    """Compare the same units with only the tested module changed."""
    roster = []
    for u in plan["roster"]:
        copy = {
            k: u.get(k)
            for k in (
                "name",
                "chessId",
                "skillIndex",
                "potential",
                "cultivate",
                "items",
                "moduleId",
                "self_tier",
            )
        }
        if u["uid"] == slot:
            copy.pop("moduleId")
        copy["focus"] = u["uid"] in plan["focus"]
        roster.append(json.dumps(copy, sort_keys=True))
    return json.dumps(
        [
            sorted(roster),
            plan.get("layers"),
            plan.get("output_windows_s"),
            plan.get("effective_output_s"),
            plan.get("warmup_s"),
        ],
        sort_keys=True,
    )


@dataclass(frozen=True)
class Actor:
    name: str
    elite: bool | None
    potential: int | None
    cultivate: int | None
    modules: frozenset

    def brief(self):
        fields = []
        if self.elite is not None:
            fields.append("精锐 elite=true" if self.elite else "普通未精锐 elite=false")
        if self.potential is not None:
            fields.append(f"潜能{self.potential}")
        if self.cultivate is not None:
            fields.append("满练")
        if self.modules:
            fields.append("、".join(_module_name(x) for x in sorted(self.modules)))
        return self.name + " " + "，".join(fields)


def _only(values):
    return next(iter(values)) if len(values) == 1 else None


_COMMON = re.compile(
    r"^(?:这次|现在|改成|改为)?(?:都|均|各自|两人|这两人|他们|她们|二者|两位|双方)(?:都|均|按|是|为|用|各|给)?"
)
_KEEP = r"(?:保持不变|不变|不动|照旧|沿用|同上)"
_MODULE_ABBR = re.compile(r"(?i)(?<![a-z])[xyzΔd]模(?!组|拟|式|型|板|块)")


def _scoped_conditions(text, name, names):
    """Separate shared conditions from clauses that describe one participant."""
    if len(names) == 1:
        return text
    scoped = []
    for part in re.split(r"[，,。；;！？!?、]", text):
        present = {n for n in names if n in part}
        if present == {name}:
            scoped.append(part)
        elif not present and _COMMON.match(part):
            scoped.append(_COMMON.sub("", part, count=1))
        elif name in present and len(present) > 1:
            # “甲和乙都一潜” applies to both. “甲一潜和乙满潜” does not.
            end = max(part.rfind(n) + len(n) for n in present)
            if _COMMON.match(part[end:]):
                scoped.append(_COMMON.sub("", part[end:], count=1))
    return "，".join(scoped)


@dataclass(frozen=True)
class Loadouts:
    actors: tuple
    alone: bool = False
    single_subject: bool = False

    @classmethod
    def parse(cls, text, names, previous=()):
        if not names:
            return cls(())
        solo = len(names) == 1
        actors = []
        alone = False
        for name in sorted(names):
            rank = pot = cult = None
            modules = set()
            for question in (*previous, text):
                q = re.sub(r"\s+", "", question)
                local = _scoped_conditions(q, name, names)
                if not local and name not in q and not solo:
                    continue
                if solo:
                    if re.search(
                        r"单人(?:上场|出战|作战|站场|无|不|空|打|[,，。；;]|精锐|普通|"
                        + re.escape(name)
                        + r")|独自出战|只上"
                        + re.escape(name),
                        q,
                    ):
                        alone = True
                    if re.search(
                        r"队友|带人|添人|不是单人|不(?:再)?单人|加个|换队|加入|组队|同队|全队|凑齐", q
                    ):
                        alone = False
                # Only mask equipment for rank parsing. Keep its name in the original question.
                rank_text = operator_rank_text(q)
                rank_local = rank_text if solo else operator_rank_text(local)
                ranks = _ranks(rank_text, name, solo)
                if not solo:
                    ranks |= _ranks(rank_local, name, True)
                if ranks or _RANK_PAIR.search(_GEAR_RANK.sub("装备", local)):
                    rank = _only(ranks)
                if re.search(
                    r"(?:不限制|不限|不要求|不用|忽略|取消)(?:干员)?(?:形态|精锐|进阶)|(?:形态|精锐)(?:不限|不锁定)",
                    local,
                ):
                    rank = None
                if "潜" in local:
                    potentials = _potentials(local)
                    if potentials or re.search(
                        r"不限潜|不锁潜|不要求.{0,2}潜|潜能?(?:不限|不锁|随意|默认|对比)|默认潜|不同潜|[1-6一二三四五六]潜?(?:到|至|/|和|~|～|-)[1-6一二三四五六满]",
                        local,
                    ):
                        pot = _only(potentials)
                if re.search(r"(?<!不)(?<!未)(?<!非)满练|练度拉满", local):
                    cult = 3
                if re.search(r"低练|不满练|未满练|练度(?:档位)?[012]|练度对比|不用满练", local):
                    cult = None
                if "模组" in local or _MODULE_ABBR.search(local):
                    specified = _modules(local)
                    if specified or not re.search(
                        r"模组(?:也|都)?" + _KEEP + "|" + _KEEP + r"(?:原来|之前|上次)?的?模组", local
                    ):
                        modules = specified
                elif modules and (
                    short := re.fullmatch(
                        r"(?:那|这次|先)?(?:只算|只看|改成|改用|换成|换用)([xyzΔd])(?:呢|吧|试试)?[？?。！!]*",
                        local,
                        re.I,
                    )
                ):
                    modules = {_code(short[1])}
            if rank is not None or pot or cult or modules or alone:
                actors.append(Actor(name, rank, pot, cult, frozenset(modules)))
        return cls(tuple(actors), alone, solo)

    def brief(self):
        parts = [a.brief() for a in self.actors]
        if self.alone:
            parts.append("单人仅上该干员")
        if any(a.modules for a in self.actors):
            parts.append(
                "module 直接填题设字母 X、Y、Δ，不要猜编号。不带模组填 'none'，省略时使用默认。"
                "要求比较不同模组时放入同一批 plans，其他条件相同。"
            )
        return "。".join(parts)

    def check(self, result):
        """Separate a wrong panel (unusable) from a missing alternative (valid partial)."""
        for a in self.actors:
            families = {}
            found = False
            for plan in result.get("plans", ()):
                roster = plan.get("roster", ())
                if self.alone and (len(roster) != 1 or roster[0].get("name") != a.name):
                    return f"题设要求{a.name}单人出战。", ""
                for unit in roster:
                    if unit.get("name") != a.name:
                        continue
                    found = True
                    slot = unit["uid"]
                    panels = [
                        f.get("panels_first_seed", {}).get(slot, {})
                        for p in plan.get("points", ())
                        for f in p.get("fights", ())
                    ]
                    if not panels:
                        return f"缺少{a.name}的战斗面板。", ""
                    for key, field, expected in (
                        ("elite", "形态", a.elite),
                        ("potential", "潜能", a.potential),
                        ("cultivation", "练度", a.cultivate),
                    ):
                        if expected is not None and any(p.get(key) != expected for p in panels):
                            return f"{a.name}实测{field}与题设不符。请核对{a.brief()}。", ""
                    if not a.modules:
                        continue
                    kinds = {v for v in a.modules if all(_module_matches(p, v) for p in panels)}
                    if not kinds:
                        return f"{a.name}实际模组与题设或目标形态不符。{self.brief()}", ""
                    labels = _modules(plan["label"])
                    if len(labels) == 1 and not all(_module_matches(p, next(iter(labels))) for p in panels):
                        return f"方案「{plan['label']}」的名称与{a.name}实际模组不符。{self.brief()}", ""
                    families.setdefault(_module_family(plan, slot), set()).update(kinds)
            if self.single_subject and not found:
                return f"本次实测没有题目指定的{a.name}。", ""
            if a.modules and not any(a.modules <= seen for seen in families.values()):
                missing = a.modules - max(families.values(), key=len, default=set())
                return "", f"{a.name}同条件实测还缺" + "、".join(
                    _module_name(x) for x in sorted(missing)
                ) + "。请在同一批保留全部对照。"
        return "", ""


def requests_default_position(turns):
    """Respect an explicit request to skip additional tests, including on follow-ups."""
    enabled = False
    for turn in turns:
        if re.search(
            r"站位|摆位|部署位置|距离|朝向|坐标|格外|[一二两三四五六\d]+格|触发狙击镜|吃到镜|吃满", turn
        ):
            return False
        if re.search(r"(?:不|不要|不用|无需|不必|不做|不需要)(?:额外)?补测|只测一组", turn):
            enabled = True
        elif re.search(r"补测|加测|多测|再测几|敏感性|对照|对比|比较", turn):
            enabled = False
    return enabled


def omit_extra_positions(submitted):
    """Keep a single automatic position only if every other input is identical."""
    plans = submitted.get("plans")
    target = submitted.get("target")
    if (
        not isinstance(plans, list)
        or not 2 <= len(plans) <= 16
        or submitted.get("sweep")
        or submitted.get("matrix")
        or not isinstance(target, dict)
        or target.get("kind") != "fixed"
    ):
        return 0
    auto = []
    common = None
    coordinates = {"row", "col", "dir"}
    for plan in plans:
        if not isinstance(plan, dict) or not isinstance(plan.get("units"), list) or len(plan["units"]) != 1:
            return 0
        unit = plan["units"][0]
        if not isinstance(unit, dict):
            return 0
        if coordinates.isdisjoint(unit):
            auto.append(plan)
        normalized = {k: v for k, v in plan.items() if k not in ("label", "units")}
        normalized["units"] = [{k: v for k, v in unit.items() if k not in coordinates}]
        if common is not None and normalized != common:
            return 0
        common = normalized
    if len(auto) != 1:
        return 0
    submitted["plans"] = auto
    return len(plans) - 1


def select_single_loadout(result, loadouts, name, skills, equipment, question, previous, root):
    """Project one unambiguous, requested measurement out of a larger valid batch.

    The caller must already have excluded comparisons, grids and rankings.
    Keep the raw batch intact for replay and audits. Never pick by damage,
    plan label, order or the model's preferred conclusion.
    """
    plans = result.get("plans") or []
    if (
        not result.get("complete")
        or result.get("warnings")
        or result.get("matrix")
        or result.get("sweep")
        or not 2 <= len(plans) <= 16
        or len(skills) > 1
        or any(len(a.modules) > 1 for a in loadouts.actors)
        or not (loadouts.actors or equipment or skills)
    ):
        return result
    eligible = []
    for plan in plans:
        focus = [u for u in plan.get("roster", ()) if u.get("uid") in plan.get("focus", ())]
        if len(focus) != 1 or focus[0].get("name") != name:
            continue
        actor = focus[0]
        if skills and actor.get("skillIndex") != skills[0] - 1:
            continue
        candidate = dict(result, plans=[plan], comparisons=[])
        if any(loadouts.check(candidate)):
            continue
        if equipment and requested_items_gap(question, {name}, candidate, root, previous=previous):
            continue
        eligible.append(candidate)
    if len(eligible) != 1:
        return result
    selected = eligible[0]
    plan = selected["plans"][0]
    selected["batch_selection"] = dict(
        selected=plan["label"],
        excluded=[p["label"] for p in plans if p is not plan],
        simulations=result.get("simulations"),
    )
    selected["simulations"] = len(result["seeds"]) * sum(len(pt["fights"]) for pt in plan["points"])
    return selected
