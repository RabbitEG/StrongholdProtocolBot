"""Regimen I 1.0.1. Per-trait activation counting, independent of the damage simulator."""

from __future__ import annotations

import re

from .count_words import HAN_COUNT, count_value
from .covenants import ACTIVATION_COUNTS
from .equipment_rules import _COVENANT_PARTNERS
from .lessons import NO_STACK
from .store import KnowledgeStore

STACK_NAME = "calculate_skill_stacks"
_REPLAY = "https://soillayer.github.io/garrison-stack-calculator/muguizifenxiao/"
_SUPPORTS = ("华法琳", "阿米娅", "凛御银灰", "Mon3tr", "薇薇安娜")
_SUPPORT_ALIASES = {"银灰": "凛御银灰", "m3": "Mon3tr", "mon3tr": "Mon3tr", "阿米娅（医疗）": "阿米娅"}
_SUBJECT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "elite"],
    "properties": {"name": {"type": "string", "enum": list(_SUPPORTS)}, "elite": {"type": "boolean"}},
}
SUPPORT_SCHEMA = {
    "type": "array", "items": _SUBJECT, "maxItems": 8,
    "description": "已满足朝向或范围的辅助，每人一项。金白华法琳拆成精锐和普通各一项。",
}
_CASE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["target", "elite", "covenant", "supports", "coach"],
    "properties": {
        "target": {"type": "string", "description": "实际开技并接收特质的干员全名。"},
        "elite": {"type": "boolean", "description": "精锐为 true，普通为 false。"},
        "covenant": {"type": "string", "enum": list(ACTIVATION_COUNTS), "description": "本组统计的一个已激活盟约。"},
        "conversion": {"type": "string", "description": "受益者转职获得的额外盟约。不转职省略。"},
        "supports": SUPPORT_SCHEMA,
        "coach": {
            "type": "integer",
            "minimum": 0,
            "maximum": 15,
            "description": "正直教官给开技者的上限增量，等于回合数，未给填0。",
        },
        "checkpoints": {
            "type": "array",
            "items": {"type": "integer", "minimum": 0, "maximum": 10000},
            "maxItems": 60,
            "description": "要额外查看的累计开技次数，例如 6、10、15。",
        },
    },
}
STACK_TOOL = {
    "name": STACK_NAME,
    "type": "function",
    "strict": False,
    "description": "查本地干员特质，计算每个激活盟约战斗中开技叠层、上限、分段累计和叠满次数。"
    "可批量比较换人、转职、金白华法琳、阿米娅、凛御银灰、Mon3tr、薇薇安娜和坚雷策略。"
    "按社区回放口径计算，休整另列。不能推断实际战斗可开技次数。",
    "parameters": {
        "type": "object",
        "additionalProperties": False,
        "required": ["cases"],
        "properties": {"cases": {"type": "array", "items": _CASE, "minItems": 1, "maxItems": 24}},
    },
}
STACK_INSTRUCTIONS = (
    "本题求开技叠层。必须调用 calculate_skill_stacks，按题意列入所有受益者、实际转职和辅助，"
    "同一干员换人前后用不同 cases 重算。银灰指凛御银灰，m3 指 Mon3tr，金白华法琳拆成精锐和普通两人。"
    "只继承上轮明确条件，旧答案的公式和数字不可作为证据。给出各特质的上限、需开次数、阿米娅额外层数、"
    "合计和同一技能并行触发时的叠满次数。正直教官的效果可用 without_coach 和新增有效次数说明。"
    "按同一个已激活盟约分别报数，不把多个盟约相加。休整和战斗分开，注明取整及末笔属于社区回放模型，"
    "问开技若干次时 checkpoints 填入每个次数，用对应 stacks 作答。每个所问盟约单独一行。"
    "多名干员分别开技时，按各自符合条件的盟约和次数列方案，不把两人的盟约任意交叉组合。"
    "对位条件按 front_sources 填写，名单里的辅助须面向开技者，开技者在辅助身前一格。"
    "转职后检查 conversion_available，缺少对应的转职搭档必须说明仅为假设。"
    "没有实际战斗时间轴时不声称一定能开满。"
)


def asks_for_skill_stacks(text: str) -> bool:
    """Request the capped activation metric only, without diverting combat or probability questions."""
    if re.search(r"伤害|输出|秒伤|DPS|概率|商店|抽到|刷新|反超|回技时间|几秒|天赋层数|技能层数|"
                 r"不开技能|未激活|没(?:有)?激活|未生效|激活不了|几秒内|实战能开", text, re.IGNORECASE):
        return False
    if re.search(r"(?:哪些干员|什么干员|谁能|谁可以|都有谁).{0,25}(?:开技|开.{0,5}技能|叠层|叠盟约)", text):
        return False
    event = re.search(r"华法琳|ff0|正直教官|坚雷|开.{0,5}技能|开技|每次技能", text, re.IGNORECASE)
    bonds = {name for name in ACTIVATION_COUNTS if name in text}
    if bonds and bonds <= NO_STACK:
        return False
    bond_mentioned = bool(bonds)
    if not bond_mentioned and not re.search(r"华法琳|ff0|正直教官|坚雷|盟约|霍尔海雅|雅雅|空弦|阿米娅|叠层上限", text, re.IGNORECASE):
        return False
    metric = re.search(
        r"叠满|叠到|叠几层|叠.{0,5}多少|叠层.{0,8}(?:多少|上限|损失|最多)|"
        r"层数上限|上限.{0,6}层|[+＋]\s*\d+层?.{0,12}几次|吃满.{0,4}层|"
        r"(?:叠|加|增加|提升|获得).{0,8}(?:多少|几)层",
        text,
    )
    return bool(event and metric)


_COUNT = rf"(?:[0-9]{{1,5}}|{HAN_COUNT})"
_CASTS = re.compile(
    rf"(?:开技(?:能)?|开启技能|开)\s*({_COUNT}(?:[次、，,和及或\s]+{_COUNT})*)\s*次(?:技能)?"
    rf"|(?<![0-9一二两三四五六七八九十])({_COUNT})\s*次\s*(?:开技|技能)"
)


def _cast_requirements(current):
    """Do not take a Cartesian product when different actors have their own counts."""
    from .pool_state import snapshot
    actors = sorted((r["name"] for r in snapshot()["operators"] if not r["special"]), key=len, reverse=True)
    for match in _CASTS.finditer(current):
        prefix = current[:match.start()].rstrip()
        actor = next((n for n in actors if prefix.endswith(n)), "")
        if actor and prefix[:-len(actor)].rstrip().removesuffix("精锐").removesuffix("普通").endswith(("和", "与", "、")):
            actor = ""
        for token in re.findall(_COUNT, match[1] or match[2]):
            yield actor, count_value(token)


def stack_gap(context: str, current: str, results: list[tuple[str, dict]]) -> str:
    """Confirm explicit, unambiguous constraints together on a single computed case."""
    cases = [case for name, result in results if name == STACK_NAME for case in result.get("cases", ())]
    if not cases:
        return "需要先计算开技特质的层数和触发次数。"
    # Each explicitly requested cast count needs an actual checkpoint.
    # A theoretical cap does not establish the value after a finite number
    # of activations, especially when individual sources cap at different times.
    grouped, latest = {}, {}
    for tool_name, result in results:
        if tool_name != STACK_NAME:
            continue
        this_batch = {}
        for case in result.get("cases", ()):
            subject = (case["target"], case["elite"], case["covenant"])
            identity = (*subject, case.get("conversion", ""), case["coach"], tuple(case["supports"]))
            grouped.setdefault(identity, set()).update(p.get("casts") for p in case.get("checkpoints", []))
            this_batch.setdefault(subject, set()).add(identity)
        latest.update(this_batch)
    for actor, n in _cast_requirements(current):
        scenarios = [key for subject, keys in latest.items() if not actor or subject[0] == actor for key in keys]
        if not scenarios or any(n not in grouped[key] for key in scenarios):
            return f"请为{actor or '题目指定的各方案'}开技 {n} 次补充 checkpoints。"
    for name in {case["target"] for case in cases}:
        quality = set(re.findall(r"(普通|精锐)\s*" + re.escape(name), current))
        if len(quality) == 1:
            wanted = next(iter(quality))
            if not any(c["target"] == name and c["elite"] == (wanted == "精锐") for c in cases):
                return f"请按题目指定的{wanted}{name}重新计算。"
    # When players explicitly enumerate actors, do not present one actor's
    # result as a complete comparison. Match names from the version snapshot,
    # and only a grammatical list immediately followed by the activation.
    if re.search(r"各(?:开技|开.{0,4}技能)|分别(?:开技|开.{0,4}技能)", current):
        from .pool_state import snapshot
        before = re.split(r"各(?:开技|开.{0,4}技能)|分别(?:开技|开.{0,4}技能)", current, maxsplit=1)[0]
        before = re.split(r"[，,。；;]|辅助|拐着", before)[-1]
        if re.search(r"和|与|、", before):
            candidates = sorted((row["name"] for row in snapshot()["operators"] if not row["special"]),
                                key=len, reverse=True)
            matches = []
            for name in candidates:
                for found in re.finditer(re.escape(name), before):
                    if not any(found.start() < end and found.end() > start for start, end, _ in matches):
                        matches.append((found.start(), found.end(), name))
            names = [name for _, _, name in sorted(matches)]
            missing = [name for name in names if not any(c["target"] == name for c in cases)]
            if missing:
                return "缺少开技者的独立计算：" + "、".join(missing) + "。"
    # A conversion adds membership but does not expand an explicitly
    # restricted native trait. Both separately requested bonds must be
    # evaluated so the excluded conversion receives an actual zero.
    if len({c["target"] for c in cases}) == 1 and re.search(r"分别|各自|这两个盟约", current):
        named = [bond for bond in ACTIVATION_COUNTS if bond in current]
        measured = {c["covenant"] for c in cases}
        if len(named) >= 2 and (missing := [bond for bond in named if bond not in measured]):
            return "还缺对应盟约的独立计算：" + "、".join(missing) + "。"
    replacement = re.search(
        r"(?:换成|替换为|改成)(?:精锐|普通|精二|金|白)?([一-鿿a-zA-Z0-9·]{2,12})(?=[，,。 ；;]|$)", current
    )
    if replacement and re.search(r"(?:别的|其他|其它|其余).{0,4}不变", current):
        name = replacement[1]
        # Support swaps change who buffs the target, not the activation owner.
        if _SUPPORT_ALIASES.get(name.lower(), name) not in _SUPPORTS and name not in ACTIVATION_COUNTS:
            cases = [c for c in cases if c["target"].lower() == name.lower()]
            if not cases:
                return f"换人后还缺{name}作为开技者的结果。"
    changing_supports = bool(re.search(r"下掉|下哪|撤下|少带|去掉|不带|不要|不用|取消|有无|有没有|轮流|分别(?:带|上|用|由|吃)|两种辅助", current))
    coach = set(re.findall(r"(?:正直教官|坚雷)(?:策略)?(?:给|加|提供|[+＋])?\s*(\d{1,2})层", context))
    no_coach = re.search(r"(?:下掉|撤下|去掉|不带|不要|不用|取消|没有|无视).{0,6}(?:正直教官|坚雷)", current)
    if len(coach) == 1 and not no_coach:
        bonus = int(next(iter(coach)))
        if (re.search(r"(?:有无|有没有|有和无|加与不加).{0,6}(?:正直教官|坚雷)|"
                      r"(?:正直教官|坚雷).{0,8}(?:有无|有没有|有和无|加与不加)", current)
                and not any(c["coach"] == 0 for c in cases)):
            return "还缺没有正直教官的对照方案。"
        cases = [c for c in cases if c["coach"] == bonus]
        if not cases:
            return f"需保留正直教官的 +{bonus} 层上限。"
    if (re.search(r"(?:金白|白金|一金一白|一白一金)华法琳", context)
            and not re.search(r"(?:下掉|撤下|去掉|不带|不要|不用|取消).{0,8}(?:华法琳|ff0)", current, re.I)):
        cases = [c for c in cases if {"精锐华法琳", "普通华法琳"} <= set(c["supports"])]
        if not cases:
            return "请在同一个方案中同时加入普通和精锐华法琳。"
    if not changing_supports and not re.search(r"换掉|移除|不生效|不吃|没有|无视|不计|不算|改为|改成|不考虑", current):
        # Explicit support requirements must co-exist on a measured case.
        for token, name in (
            ("阿米娅", "阿米娅"),
            ("(?:凛御)?银灰", "凛御银灰"),
            ("华法琳|ff0", "华法琳"),
            (r"mon3tr|(?<![a-z0-9])m3(?![a-z0-9])", "Mon3tr"),
        ):
            if not re.search(token, context, re.IGNORECASE):
                continue
            if name == "凛御银灰" and not re.search("灵巧|谢拉格", context):
                continue
            qualities = set(re.findall(rf"(普通|精锐)\s*(?:{token})", current, re.I))
            wanted = next(iter(qualities)) if len(qualities) == 1 else ""
            cases = [
                case for case in cases
                if case["target"] == name or any(support.endswith(wanted + name) for support in case["supports"])
            ]
            if not cases:
                return f"请核对同一组条件中的{wanted}{name}，确认是否对开技者生效。"
    return ""


def _value(pattern, text):
    match = re.search(pattern, text)
    if not match:
        raise ValueError("当前资料中的卫戍特质与计算规则不一致，请复核版本和品质。")
    return int(match[1])


def placement_conflict(results, text):
    """Reject a reversed, affirmative front-tile requirement, not a discussion of other placements."""
    for tool, result in results:
        if tool != STACK_NAME:
            continue
        for case in result.get("cases", ()):
            actor = case["target"]
            for support in case.get("front_sources", ()):
                opposite = (re.escape(support) + r"(?:要|需|应|须|必须)?(?:站|放|位)?在(?:普通|精锐)?"
                            + re.escape(actor) + r"的?身前(?:一格)?")
                for m in re.finditer(opposite, text):
                    if re.search(r"(?:不|非|并非|不能|不要|不是|如果|若)(?:普通|精锐)?$", text[:m.start()]):
                        continue
                    if re.match(r".{0,4}(?:不|无效|无法|没有|不能|并非)", text[m.end():]):
                        continue
                    return f"将对位条件写反了。{support}须面向{actor}，{actor}在{support}身前一格。"
    return ""


def _trait(row, elite):
    if type(elite) is not bool:
        raise ValueError("需要分别指定每名干员的精锐或普通品质。")
    text = row["elite_trait" if elite else "initial_trait"]
    if elite and not text and row.get("trait_status") == "unsplit":
        # The single entries on this version of the roster share the two
        # garrison descriptions and numeric parameters. Never fill a split gap.
        text = row["initial_trait"]
    if not text:
        raise ValueError(f"{row['names'][0]}缺少该品质的卫戍特质。")
    return text


def _activation(text):
    return _value(r"层数[+＋](\d+)", text), _value(r"至多叠加(\d+)层", text)


def _source(name, rate, base, percent, fixed, amiya, *, native):
    # Integer arithmetic also handles percentages with a non-integral result.
    whole, fraction = divmod(base * (100 + percent), 100)
    scaled = whole + bool(fraction)
    cap = scaled + fixed
    # Community replay convention: a grant with only an odd flat remainder and
    # no rounding carry does not proc again. Keep the nominal cap observable.
    usable = cap if native or fraction else cap - cap % rate
    casts = (usable + rate - 1) // rate
    return {
        "name": name,
        "per_cast": rate,
        "base_cap": base,
        "scaled_cap": scaled,
        "cap": cap,
        "usable": usable,
        "casts": casts,
        "last_gain": usable - (casts - 1) * rate if casts else 0,
        "extra": casts * amiya,
        "total": usable + casts * amiya,
    }


def cast_gain(sources, amiya, casts):
    """One activation can proc several grants, each with a separate cap."""
    return sum(min(casts * s["per_cast"], s["usable"]) + min(casts, s["casts"]) * amiya for s in sources)


def _case(rows, *, target, elite, covenant, supports, coach, conversion="", checkpoints=None):
    if not isinstance(target, str) or target not in rows:
        raise ValueError("找不到开技干员的卫戍资料，请使用正式名称。")
    if type(coach) is not int or not 0 <= coach <= 15:
        raise ValueError("正直教官加成为 0 或当前回合数（1–15）。")
    if not isinstance(supports, list) or len(supports) > 8:
        raise ValueError("请列出实际能覆盖同一目标的辅助。")
    if checkpoints is None:
        checkpoints = []
    if (
        not isinstance(checkpoints, list)
        or len(checkpoints) > 60
        or any(type(n) is not int or not 0 <= n <= 10000 for n in checkpoints)
    ):
        raise ValueError("最多指定 60 个非负整数开技次数，单项不超过 10000。")
    row = rows[target]
    own = _trait(row, elite)
    tags = set(row["covenants"])
    if conversion:
        if conversion not in ACTIVATION_COUNTS or conversion in tags:
            raise ValueError("转职栏只填额外获得的盟约。")
        tags.add(conversion)
    if covenant not in tags or covenant not in ACTIVATION_COUNTS:
        raise ValueError(f"{target}不具有该盟约，请核实转职。")
    if covenant in NO_STACK:
        raise ValueError(f"{covenant}没有叠层机制。请区分激活条件和叠层。")
    warnings, traits, applied, front_sources = [], [], [], []
    partners = [name for name, bond in _COVENANT_PARTNERS.items() if bond == conversion]
    if conversion and not partners:
        warnings.append(f"当前版本没有能与变形同构体搭配转职为{conversion}的装备。以下只是假设额外获得该盟约的数值。")
    grants = set()
    rest_self = 0
    active_members = {target}
    if own.startswith("<战斗中>每次开启技能时") and "层数+" in own:
        restricted = re.findall(r"【([^】]+)】", own)
        if not restricted or covenant in restricted:
            traits.append((target + "（自身）", *_activation(own), True))
        else:
            warnings.append("本体特质点名" + "、".join(restricted) + f"，开技不会直接给{covenant}叠层。")
    elif own.startswith("<进入休整期时>") and "自身及身前一格干员已激活的盟约层数" in own:
        rest_self = _value(r"层数[+＋](\d+)", own)
    elif ("层数+" in own or "层数＋" in own) and "开启技能" not in own:
        warnings.append("本体另有非开技触发的叠层，本次只统计开启技能事件。")
    percent = amiya = viviana = front = near = 0
    for support in supports:
        if not isinstance(support, dict) or set(support) != {"name", "elite"} or not isinstance(support["name"], str):
            raise ValueError("辅助必须逐个指定名称和品质。")
        name = _SUPPORT_ALIASES.get(support["name"].lower(), support["name"])
        if name not in _SUPPORTS or name not in rows:
            raise ValueError(f"无法核实辅助「{name}」的开技叠层效果。")
        unit = rows[name]
        text = _trait(unit, support["elite"])
        if covenant in unit["covenants"]:
            active_members.add(name)
        front += "身前一格" in text
        near += "周围八格" in text
        label = ("精锐" if support["elite"] else "普通") + name
        if name == "华法琳":
            if label in grants:
                warnings.append("同品质华法琳对同一目标按 PRTS 帮助 v2 仅计一份，部分社区记录对此有分歧。")
                continue
            grants.add(label)
            traits.append((label, *_activation(text), False))
        elif name == "阿米娅":
            amiya += _value(r"额外[+＋](\d+)", text)
        elif name == "薇薇安娜":
            if not tags.intersection(unit["covenants"]):
                warnings.append(label + "与目标没有共同盟约，未计入。")
                continue
            viviana += _value(r"叠层上限[+＋](\d+)", text)
        else:
            if name == "凛御银灰" and not tags.intersection({"谢拉格", "灵巧"}):
                warnings.append(label + "只提高谢拉格或灵巧干员的上限，未计入。")
                continue
            percent += _value(r"叠层上限[+＋](\d+)%", text)
        applied.append(label)
        if "身前一格" in text and name not in front_sources:
            front_sources.append(name)
    if front > 4 or front + near > 8:
        raise ValueError("对位辅助超过四个正交相邻格或八个邻格，需先分组比较可行阵容。")
    if target == "凛御银灰":
        percent += _value(r"叠层上限[+＋](\d+)%", own)
    if len(active_members) < ACTIVATION_COUNTS[covenant]:
        warnings.append("列出的不同名干员不足以激活该盟约，结果以另有队友补足为条件，否则新增为 0。")

    def evaluate(bonus):
        sources = [
            _source(label, rate, base, percent, viviana + bonus, amiya, native=native)
            for label, rate, base, native in traits
        ]
        return {
            "max_stacks": sum(x["total"] for x in sources),
            "casts_to_cap": max((x["casts"] for x in sources), default=0),
            "sources": sources,
        }

    result, baseline = evaluate(coach), evaluate(0)
    sources = result["sources"]
    points = {0, 1, *checkpoints}
    for src, old in zip(sources, baseline["sources"]):
        src["additional_casts"] = src["casts"] - old["casts"]
        points.update([src["casts"], old["casts"]])
        if src["cap"] != src["usable"]:
            warnings.append(f"{src['name']}上限为 {src['cap']} 层，按社区回放口径只计完整触发，实际计入 {src['usable']} 层。")

    def gain(n):
        return cast_gain(sources, amiya, n)

    assert gain(result["casts_to_cap"]) == result["max_stacks"]
    baseline.pop("sources")
    return dict(
        target=target,
        elite=elite,
        covenant=covenant,
        conversion=conversion,
        conversion_available=bool(partners) if conversion else None,
        conversion_partners=partners,
        coach=coach,
        cap_percent=percent,
        other_fixed=viviana,
        amiya_per_gain=amiya,
        supports=applied,
        front_sources=front_sources,
        **result,
        without_coach=baseline,
        rest_self=rest_self,
        warnings=warnings,
        checkpoints=[{"casts": n, "stacks": gain(n)} for n in sorted(points)],
    )


def calculate_skill_stacks(*, cases, store=None):
    store = store or KnowledgeStore()
    if not isinstance(cases, list) or not 1 <= len(cases) <= 24:
        raise ValueError("请提供 1–24 个开技叠层方案。")
    if store.status().get("patch") != "1.0.1":
        raise ValueError("开技叠层模型只核对过规程序列Ⅰ 1.0.1。")
    rows = {row["names"][0]: row for row in store.roster()}
    if not rows or not all(isinstance(case, dict) for case in cases):
        raise ValueError("需要本地卫戍干员数据和有效方案。")
    return {
        "model": "规程序列Ⅰ 1.0.1 · 单个已激活盟约的战斗开技新增，不含休整或其他来源。",
        "assumptions": "按社区回放模型。每条特质独立，百分比相加后向上取整，再加固定值。"
        "阿米娅每笔有效叠层额外增加。各来源同时触发。实际局内能否开满另计。",
        "references": {
            "operator_revisions": sorted({r["revision"] for r in rows.values() if r.get("revision")}),
            "help_revision": 458435,
            "strategy_revision": 457275,
            "community": _REPLAY,
        },
        "cases": [_case(rows, **item) for item in cases],
    }
