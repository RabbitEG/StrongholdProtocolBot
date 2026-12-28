"""Reviewed mistake patterns. Pending user feedback is never a source of instructions."""

from functools import lru_cache
import json
from pathlib import Path
import re

from .covenants import ACTIVATION_COUNTS, NO_STACK
from .pool_state import snapshot
from .report_layout import parse_report_fields


@lru_cache(maxsize=1)
def notebook():
    return json.loads(Path(__file__).with_name("data").joinpath("lessons.json").read_text(encoding="utf8"))


def match(question, version):
    book = notebook()
    if (not isinstance(version, dict) or version.get("calculator_baseline_matches") is False
            or any(version.get(k) != book[k] for k in ("season", "sequence", "patch"))):
        return []
    text = re.sub(r"\s+", "", question.casefold())
    hits = []
    for lesson in book["lessons"]:
        if (lesson["id"] == "stack-sources" and listing_request(question)) or all(
                any(word in text for word in choices) for choices in lesson["groups"]):
            hits.append(lesson)
    return hits[:2]


def reminders(hits):
    # Only reviewed general checks. Neither failed answers nor examples belong in the prompt.
    return "\n错题本复核。只在题设适用时检查，按本题重新取数。\n" + "\n".join(h["check"] for h in hits)


def requested_bonds(question):
    return [c for c in ACTIVATION_COUNTS if c in question and
            (c != "炎" or re.search("(?<!赤刃)炎(?!熔|狱)", question))]


def _roles(traits, members, bond, family):
    """Resolve recipients before interpreting gains. A class label is not an effect."""
    groups = []
    def add(role):
        if role not in groups:
            groups.append(role)

    tag = f"【{bond}】"
    for trait in traits:
        for line in trait.splitlines():
            if tag in line:
                # A trigger such as 每有一名【X】干员 is not necessarily the recipient.
                if re.search(re.escape(tag) + r"(?:【[^】]+】)*(?:盟约)?(?:临时)?(?:层数[+＋]|叠加等同于)", line):
                    add("点名")
                elif "获得等同于" in line and tag + "层数" in line:
                    add("点名")
                elif "转化" in line and "临时层数" in line:
                    add("临时转固定")
                elif "临时层数提升" in line:
                    add("强化")
            if "获得特质" in line and "自身已激活的盟约层数" in line:
                add("授予")
            elif "自身" in line and re.search(r"(自身所属|已激活的)盟约(?:层数[+＋]|叠加等同于)", line):
                if bond in members:
                    add("自身所属")
                if re.search(r"身[前后]一格", line):
                    add("邻格")
                if "被召唤干员" in line and tag in line:
                    add("召唤")
            if family + "盟约层数+" in line:
                add("全类")
            if "层数最多的盟约" in line:
                add("最高层")
            if "整备区每名干员已激活的盟约" in line:
                add("整备区")
            if "提升盟约层数时" in line:
                add("增幅")
            if "叠层上限+" in line and ("【" not in line or tag in line):
                add("提高上限")
    return groups


def stack_sources(store, bond, *, roster=None):
    """Join mode membership with the actual two qualities, without a cached answer list."""
    if bond in NO_STACK:
        return {"盟约": bond, "可叠层": False, "常驻已查": 0, "缺资料": [], "来源": []}
    data = snapshot(notebook()["patch"])
    family = next("核心" if core else "附加" for name, core, _ in data["bonds"] if name == bond)
    expected = {r["name"] for r in data["operators"] if not r["special"]}
    entries = []
    seen = set()
    roster = store.roster() if roster is None else roster
    for row in roster:
        name = row["names"][0]
        if name not in expected:
            continue
        traits = list(dict.fromkeys(t for t in (row.get("initial_trait"), row.get("elite_trait")) if t))
        if not row.get("initial_trait") or (row.get("trait_status") == "split" and not row.get("elite_trait")):
            continue
        seen.add(name)
        roles = _roles(traits, row["covenants"], bond, family)
        if any("身前一格" in t and "休整期结束时" in t and "特质与其相同" in t for t in traits):
            roles.append("复制")
        if roles:
            entries.append({"干员": name, "阶": row["tier"], "途径": roles, "特质": traits})
    groups = {}
    for entry in entries:
        for role in entry["途径"]:
            groups.setdefault(role, []).append(entry["干员"])
    return {"盟约": bond, "可叠层": True, "激活人数": ACTIVATION_COUNTS[bond], "常驻已查": len(seen),
            "缺资料": sorted(expected-seen), "来源": entries, "分类名单（可重叠）": groups}


def broad_list(question, bond):
    """Only enforce enumeration for unfiltered questions, never a restricted team or a ranking."""
    text = re.sub(r"[，。！？、,.?!\s]", "", question)
    if bond not in text:
        return False
    rest = text.replace(bond, "")
    return (bool(re.search(r"谁|哪些|哪几|什么人|名单|有哪些|有什么|(?:所有|全部).*干员|干员.*(?:所有|全部)", rest))
            and bool(re.search(r"叠|层|加|涨|攒", rest))
            and not re.sub(r"请问|帮我|列出|列举|一下|所有|全部|都|有|哪些|哪几|谁|什么人|什么|干员|人|能|可以|给|帮|叠|"
                           r"层数|层|增加|加|涨|攒|的|盟约|来源|名单|位|啊|呢|来|提高|提升", "", rest))


def required_names(report):
    # Situational, adjacent and granted effects must be distinguished, not asserted unconditionally.
    return [item["干员"] for item in report["来源"]
            if set(item["途径"]) & {"点名", "自身所属", "全类", "最高层"}]


def visible_prose(text):
    fields = parse_report_fields(text)
    if isinstance(fields.get("blocks"), list):
        # Unrendered JSON keys and component IDs cannot stand in for visible evidence.
        lines = [fields.get("conclusion"), fields.get("condition_review")]
        if isinstance(fields.get("conditions"), list):
            lines.extend(fields["conditions"])
        lines.extend(b.get("note") for b in fields["blocks"] if isinstance(b, dict))
        return "\n".join(s for s in lines if isinstance(s, str))
    return text


def listing_gap(report, text):
    if report["缺资料"]:
        return "本地特质资料不完整，不能确认全名单。"
    text = visible_prose(text)
    if not report["可叠层"]:
        return "" if re.search(r"不(?:能|可|会|支持|存在|参与|用|设)|没有|无层数|无法", text) else "该盟约没有叠层机制，请核对。"
    # Do not count 拉普兰德 solely because 荒芜拉普兰德 occurs in the reply.
    names = required_names(report)
    mentioned = set(re.findall("|".join(map(re.escape, sorted(names, key=len, reverse=True))), text)) if names else set()
    missing = [name for name in names if name not in mentioned]
    if missing:
        return "叠层来源清单漏核了" + "、".join(missing) + "。请按各自触发条件补齐，按作用范围分组，重新核对人数。"
    if indirect_notes(report, text) and re.search(r"只有|仅有|全部(?:来源|名单)|除此之外没有|仅这", text):
        return "请限定排他性说法的范围。除直接来源外还要核对能借其他干员叠层的特质。"
    for n, words in re.findall(r"([0-9]{1,3})\s*(?:名|人|位)(?:干员)?(?:通过|借助|依靠)([^。；\n]{2,38})", text):
        roles = [k for k in ("邻格","整备区","授予","复制") if k in words]
        if roles and re.fullmatch(r"(?:邻格|整备区|授予|复制|特质|传导|加层|叠层|[、，,或和及与])+", words):
            group = {r["干员"] for r in report["来源"] if set(roles).intersection(r["途径"])}
            if int(n) != len(group):
                return f"按{'、'.join(roles)}去重共 {len(group)} 人，请核对人数。"
    return ""


_INDIRECT = {
    "邻格": "利用特质指定的相邻干员，需该干员拥有并激活此盟约",
    "整备区": "按整备区干员各自已激活的盟约叠层",
    "授予": "把开技叠层特质授予身前一格干员，按受益者已激活的盟约计",
    "复制": "复制身前一格干员的休整期结束时特质，能否加层还取决于复制后的受益对象",
    "临时转固定": "将已有临时层转成固定层",
    "强化": "提高既有临时叠层效果",
}


def indirect_notes(report, text):
    """Cover indirect recipients separately, even when omitted from the main list."""
    visible = visible_prose(text)
    lines = []
    for role, phrase in _INDIRECT.items():
        missing = [r["干员"] for r in report["来源"] if role in r["途径"] and r["干员"] not in visible]
        if missing:
            lines.append("、".join(missing) + "可" + phrase + "。")
    return "\n".join(lines)


def source_evidence(store, question, bonds):
    """Join sources for a multi-bond question without implying equal triggers."""
    roster = store.roster()
    reports = [stack_sources(store, name, roster=roster) for name in bonds]
    if len(reports) == 1:
        return reports[0]
    by_actor = {}
    for report in reports:
        for row in report["来源"]:
            actor = by_actor.setdefault(row["干员"], {"阶": row["阶"], "特质": row["特质"], "用途": {}})
            actor["用途"][report["盟约"]] = row["途径"]
    primary = set.intersection(*(set(required_names(r)) for r in reports))
    # "Can add to either one" and "both on one trigger" are different.
    direct = [name for name in by_actor if name in primary and all(
        set(roles) & {"点名", "自身所属", "全类"} for roles in by_actor[name]["用途"].values()
    )]
    joint = bool(re.search(r"同时|一起|都能叠|都可以叠|一并|兼顾", question))
    if joint and not re.search(r"分别|各自|各有|单独|除此之外", question):
        by_actor = {k:v for k,v in by_actor.items() if len(v["用途"]) == len(bonds)}
    return {
        "逐盟约": [{k:v for k,v in r.items() if k != "来源"} for r in reports],
        "本体可分别增加所有所问盟约的候选": direct,
        "条件": "逐项核对相同触发时机。层数最高、邻格、授予、整备区等途径有额外条件。提高上限或增幅不能单独叠层。",
        "干员": by_actor,
    }


def partial_listing(report, reason):
    if not report["可叠层"]:
        return f'部分完成。{report["盟约"]}在当前规程中不支持叠层，不能把激活人数当成层数。'
    rows = [item for item in report["来源"] if "提高上限" not in item["途径"]]
    return "\n".join(["部分完成。"+reason, "已查到的"+report["盟约"]+"叠层线索（普通、精锐按顺序列出）"] +
                     [f'{item["干员"]}（{"、".join(item["途径"])}） ' + " / ".join(item["特质"]) for item in rows])


def listing_request(question):
    bonds = requested_bonds(question)
    if len(bonds) == 1 and broad_list(question, bonds[0]):
        return bonds[0]
    return None
