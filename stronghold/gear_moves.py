"""Compare reallocations with the same starting inventory and battle conditions."""
from collections import Counter, defaultdict
from math import isfinite


FIELDS = {
    "owners": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 6,
               "description": "挪装备时按 items 顺序填每件当前所属 slot。须为合法起装，仍用空栏模板。"},
    "max_moves": {"type": "integer", "minimum": 0, "maximum": 6,
                  "description": "最多几件装备换持有人。对调两件算两件，同 ID 同持有人不重复算。需 owners。"},
    "keep_pct": {"type": "object", "additionalProperties": {"type": "number", "minimum": 0, "maximum": 100},
                 "description": "每位受保护 slot 至少保留的原伤害百分比，例如锏保九成填 90。需 owners。"},
    "team_min": {"type": "number", "minimum": 1,
                 "description": "全队平均累计伤害目标，反求过线至少要挪几件。按同一 metric 分目标状态计算。需 owners。"},
}


def _number(v, high):
    return type(v) in (int, float) and 0 <= v <= high and isfinite(v)


def limits(spec):
    if not FIELDS.keys() & spec.keys():
        return None
    owners, slots = spec.get("owners"), spec["slots"]
    if (not isinstance(owners, list) or len(owners) != len(spec["items"])
            or not all(isinstance(s, str) and s in slots for s in owners)):
        raise ValueError("挪装备请按 items 顺序，给每件填一个当前持有人的 slot 到 owners。")
    cap = spec.get("max_moves", len(owners))
    if type(cap) is not int or not 0 <= cap <= len(owners):
        raise ValueError("max_moves 需为非负整数，最多等于库存件数。")
    keep = spec.get("keep_pct", {})
    if not isinstance(keep, dict) or not all(s in slots and _number(v,100) for s,v in keep.items()):
        raise ValueError("keep_pct 要按分配对象的 slot 填 0 至 100 的百分比。")
    goal = spec.get("team_min")
    if "team_min" in spec and (not _number(goal, 10**15) or goal < 1):
        raise ValueError("team_min 需为正的全队累计伤害目标。")
    return dict(owners=list(owners), max_moves=cap, keep_pct=dict(keep), team_min=goal)


def initial(slots, keys, owners):
    return {s: sorted(k for k, owner in zip(keys, owners, strict=True) if owner == s) for s in slots}


def changes(before, after):
    """Match identical copies to their current wearer first, then pair the rest."""
    lost, gained = defaultdict(list), defaultdict(list)
    for s in before:
        here, there = Counter(before[s]), Counter(after[s])
        for k in (here - there).elements():
            lost[k].append(s)
        for k in (there - here).elements():
            gained[k].append(s)
    if lost.keys() != gained.keys():
        raise ValueError("调整前后的装备库存不一致。")
    return [[k, a, b] for k in sorted(lost) for a, b in zip(lost[k], gained[k], strict=True)]


def _measure(result, allocation):
    slots = allocation["slots"]
    variants = allocation["variants"]
    fixed = None
    values = {k: {} for k in result["targets"]}
    metric = result["metric"]
    seen = set()
    for plan in result["plans"]:
        key = plan["label"]
        if key not in variants or key in seen or len(plan["points"]) != 1:
            raise ValueError("实测分配方案缺失、重复或含有额外扫描点。")
        seen.add(key)
        roster = plan["roster"]
        actual = {u["uid"]: sorted(u["items"]) for u in roster if u["uid"] in slots}
        if actual != variants[key]:
            raise ValueError("实测装备栏与分配清单不符。")
        # Position can change automatically for a scope. Such an experiment
        # cannot identify the effect of moving equipment alone.
        state = ([dict(u, items=[]) if u["uid"] in slots else u for u in roster],
                 [plan.get(k) for k in ("placements", "layers", "output_windows_s", "effective_output_s", "warmup_s")])
        if fixed is not None and state != fixed:
            raise ValueError("装备以外的队伍、站位或计伤条件变化，请固定站位与朝向后重测。")
        fixed = state
        point = plan["points"][0]
        if not point.get("complete") or len(point["fights"]) != len(values):
            raise ValueError("实测目标状态不齐。")
        for fight in point["fights"]:
            target = fight["target"]
            if target not in values or key in values[target] or fight.get("warnings"):
                raise ValueError("实测目标重复、缺失或有警告。")
            units = fight["units"]
            if any((units.get(s) or {}).get("first_deploy_s") is None for s in slots):
                raise ValueError("分配对象未全部部署。")
            personal = {s: units[s].get(metric) for s in slots}
            team = fight["team"].get(metric)
            if (not all(_number(v, 10**18) for v in [team, *personal.values()])
                    or sum(personal.values()) > team + .001*(len(slots)+1)):
                raise ValueError("个人与全队伤害无法核对。")
            values[target][key] = dict(team=team, personal=personal)
    if not values or seen != variants.keys():
        raise ValueError("没有测完本次允许的全部分法。")
    return values


def evaluate(result):
    """A floor applies per state to the observed mean, never across unrelated bosses."""
    allocation = result["matrix"]["allocation"]
    rule = allocation["movement"]
    if not result.get("complete") or result.get("warnings"):
        return
    try:
        measured = _measure(result, allocation)
    except ValueError as exc:
        result["complete"] = False
        result["warnings"].append(str(exc))
        return
    base = rule["baseline"]
    moved = {label: changes(allocation["variants"][base], equipment)
             for label, equipment in allocation["variants"].items()}
    keep = rule["keep_pct"]
    goal = rule["team_min"]
    decisions, shown = {}, {base}
    for target, scores in measured.items():
        origin = scores[base]
        eligible = [k for k, score in scores.items() if all(
            score["personal"][s]*100 >= origin["personal"][s]*pct for s,pct in keep.items())]
        def rank(k):
            return (-scores[k]["team"], len(moved[k]), k)
        def details(k):
            shown.add(k)
            score = scores[k]
            return dict(plan=k, moves=len(moved[k]), team=score["team"],
                        gain=round(score["team"] - origin["team"], 3), personal=score["personal"])
        by_count = {}
        for k in sorted(eligible, key=rank):
            by_count.setdefault(len(moved[k]), k)
        shown.update(by_count.values())
        best = min(eligible, key=rank)
        change = min((k for k in eligible if moved[k]), key=rank, default=None)
        free = min(scores, key=rank)
        row = dict(baseline=details(base), best=details(best), best_change=details(change) if change else None,
                   feasible=len(eligible), total=len(scores),
                   best_by_moves=[[count, key, scores[key]["team"]] for count, key in sorted(by_count.items())])
        if free not in eligible:
            row["without_personal_floor"] = details(free)
        if goal is not None:
            passing = [k for k in by_count.values() if scores[k]["team"] >= goal]
            row["minimum_to_goal"] = details(min(passing,key=lambda k:len(moved[k]))) if passing else None
            row["shortfall"] = max(0,round(goal-scores[best]["team"],3))
        decisions[target] = row
    rule.update(by_target=decisions, changes={k:moved[k] for k in sorted(shown)},
                scope="只变装备持有人。按各状态同场平均累计伤害计算，全队取 team，个人底线以原穿法为准。"
                      "改动数按换了持有人的件数算，不代表点击次数。并列优先少挪，同件数展示一例。")
