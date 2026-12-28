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


def _copy_limits(sources, bonds):
    """Only additive, explicitly named recipients. Do not multiply neighbor effects blindly."""
    from .lineup_search import CAP
    rows = []
    for row in sources:
        for form, trait in zip(("初始", "精锐"), row["特质"]):
            match = re.search(r"已激活的((?:【[^】]+】)+)层数\+(\d+)$", trait)
            if not match or not any(f"【{b}】" in match[1] for b in bonds):
                continue
            scale = "常数"
            if "同一行" in trait:
                scale = "两人各自所在行人数之和，不能默认整队同行"
            elif "携带装备的干员" in trait:
                scale = "场上带装备人数的两倍，一人多件只算一人"
            elif not trait.startswith("<休整期结束时>使已激活"):
                continue
            n = int(match[2])
            rows.append(dict(来源=form+row["干员"], 作用于=match[1],
                             单位层数=n, 原持有者与复制者合计乘数=2 if scale == "常数" else scale,
                             常规人数下两人每次合计的算术上界=2*n*(1 if scale == "常数" else CAP)))
    rows.sort(key=lambda r: -r["常规人数下两人每次合计的算术上界"])
    examples = []
    for row in rows:
        gain = row["常规人数下两人每次合计的算术上界"]
        examples.append([row["来源"], *(gain * n for n in (1, 2, 4))])
    return dict(常规部署上限=CAP, 点名加层=rows,
                条件成立后剩余一二四次时两人贡献的理论层数=examples,
                条件="只算这两人的贡献。同行取决于站位、朝向、格子，上界不保证可摆。扩人口、转职、额外来源另算。"
                   "此处点名的休整结束特质按社区引擎各自结算，不能套战斗中持续叠加的每轮上限。"
                   "加到自身和身前的特质要逐人判断盟约和邻格，非点名加层。"
                   "战斗前层数取 min(999, 成型前已有层数+各次实得之和)。"
                   "若第r轮休整结束前才凑齐，第t轮开战前有 max(0,t-r+1) 次。"
                   "未给r时可列最后1、2、4次的贡献，不要丢掉较高收益的方案。即使本次增加很少，也可能从高起点封顶。"
                   "请勿默认高阶干员从开局就已上场、所有位置或装备都已齐备。")


def layer_comparison(question, bonds):
    """Supply marginal quantities from the same live formulas used by evaluate_covenant."""
    from .covenants import evaluate_covenant

    if {"谢拉格", "维多利亚"} <= set(bonds) and re.search(r"反超|反过来|占优|追平|几层|多少层|交点|临界", question):
        def multipliers(n):
            k = evaluate_covenant(covenant="谢拉格", layers=n)["base"]
            v = evaluate_covenant(covenant="维多利亚", layers=n)["base"]
            return [k["damage_multiplier_percent"], k["damage_multiplier_against_cold_or_frozen_percent"],
                    v["damage_multiplier_with_equipment_percent"]]
        base, next_ = multipliers(0), multipliers(1)
        examples = []
        for weight in (0, .5, .75, .8, 1):
            def difference(row):
                return row[2] - (1-weight)*row[0] - weight*row[1]
            start = difference(base)
            slope = round(difference(next_)-start, 10)
            first = 0 if start > 0 else int(round(-start/slope, 9))+1 if slope > 0 else None
            examples.append([weight, round(start, 8), slope, first])
        return dict(条件="同层数，仅盟约增伤，双方均有对应身份，维多利亚带装。另有加攻、装备换装或不同层数需另算。",
                    算法="权重为享受冷冻加成的基准伤害份额，不是时间占比。维减谢的百分点差=截距+斜率×层数。",
                    依次为权重_截距_斜率_首次严格领先层数=examples, 空值="此条件下不会反超。覆盖率未知时保留部分覆盖的交点。")
    if {"乌萨斯", "奥术"} <= set(bonds) and re.search(r"叠|增量|多打|那部分|层数", question):
        # Compare like for like before resistance, using the base attack as unit.
        def damage(n, arc):
            u = evaluate_covenant(covenant="乌萨斯", layers=n, member_count=6)
            a = evaluate_covenant(covenant="奥术", layers=arc, member_count=2)
            atk = 1 + u["base"]["attack_increase_percent"] / 100
            return (atk*u["threshold"]["arts_damage_per_second_to_blocked_enemy_attack_percent"],
                    atk*a["base"]["additional_arts_damage_attack_percent"])
        sample = []
        for layers in (0, 40, 100):
            low, high = damage(0, layers), damage(1, layers)
            sample.append([layers, *(round(b-a, 6) for a,b in zip(low, high))])
        return dict(单位="基础攻击力的百分比，六乌从0到1层的差分示例。无其他加攻，阻挡者兼奥术成员，敌人存活，忽略法抗和其他增减伤。",
                    列为奥术层数_阻挡主跳增量_奥术附跳增量=sample,
                    算法="六乌同时提升阻挡者攻击和主跳系数。每档分别用当档攻击乘主跳系数和奥术系数，再各自作差。"
                         "只看同一跳，非奥术成员没有附跳。若题给的是已结算面板不要再叠一次加攻。固定最终面板时的差分与固定基础攻击不同。")


def related_traits(store, question, actors, bonds):
    """Retrieve actual triggered effects before comparing a lineup's contributions."""
    stack = re.search(r"叠|涨层|层数|几层|加层", question)
    economy = re.search(r"经济|免刷|免费刷新|省钱", question)
    if not ((stack and actors) or (economy and bonds)):
        return {}
    roster = store.roster()
    def traits(row):
        return list(dict.fromkeys(t for t in (row.get("initial_trait"), row.get("elite_trait")) if t))

    def label(row):
        return dict(干员=row["names"][0], 盟约=row["covenants"], 特质=traits(row))

    result = {}
    if stack:
        for row in roster:
            if row["names"][0] not in actors:
                continue
            if any("特质与其相同" in t and "休整期结束时" in t for t in traits(row)):
                # Self and neighbor grants can apply to the copy even if the
                # original has different covenants. Keep both memberships.
                result["休整结束可复制的加层来源"] = [
                    label(other) for other in roster
                    if any("<休整期结束时>" in t and "层数" in t and (
                        "自身" in t or any(f"【{b}】" in t for b in bonds)
                    ) for t in traits(other))
                ]
                result["复制的结算口径"] = _copy_limits(result["休整结束可复制的加层来源"], bonds)
                if row.get("tier", 1) > 1:
                    from .level_route import ordinary_access
                    acquisition = ordinary_access(row["names"][0], row["tier"])
                    result["复制者的取得限制"] = acquisition
                    if acquisition:
                        first = acquisition["能买下的最早条件轮次"]
                        limits = result["复制的结算口径"]["点名加层"]
                        gains = [v["常规人数下两人每次合计的算术上界"] for v in limits]
                        if gains:
                            result["同一假设下的终局示例"] = dict(
                                仅比较上列点名普通人口上界=[v["来源"] for v,n in zip(limits,gains) if n==max(gains)],
                                假设其他条件已具备且首次能买就买=first, 到第十五轮开战含末次共结算=16-first,
                                每次两人合计=max(gains), 从零计算的合计贡献=max(gains)*(16-first),
                                提醒="同行和带装备是两项独立假设，可能并列。无转职、扩人口和其他来源，示例不代表全局最高。")
                break
    if stack and actors and re.search(r"开技|技能|连发|几段|命中", question):
        granted = [label(row) for row in roster if any("获得特质" in t and "开启技能" in t for t in traits(row))]
        if granted:
            result["能授予开技效果的干员，未确认上场"] = granted
            result["授予方向"] = [
                dict(朝向的起点=r["干员"], 身前一格应站="接受特质的开技者", 时机="战斗开始时")
                for r in granted if all(t.startswith("<战斗开始时>使身前一格干员获得特质") for t in r["特质"])]
            result["开技者的资格，未计装备或队友"] = [
                dict(干员=row["names"][0], 原有盟约=row["covenants"],
                     不属于该干员的所问盟约=sorted(set(bonds).difference(row["covenants"])),
                     本人特质=traits(row)) for row in roster if row["names"][0] in actors
            ]
            result["自身已激活的盟约"] = ("只给开技者本人已加入且已激活的盟约加层。站位授予不增加盟约身份。"
                                   "缺少身份时先说本次给该盟约加零，再说明授予、转职和开约都具备时如何按次算。")
    if economy:
        selected = [label(row) for row in roster if set(bonds).intersection(row["covenants"])
                    and any(re.search(r"免费刷新|获得时.*效果|刷新.*层数|获得.*资金", t) for t in traits(row))]
        if selected:
            result["同盟约干员的经营效果，未确认实际上场"] = selected
    return result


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
