"""Defense and resistance observed on successful HP loss, grouped by credited slot."""

from math import fsum, isfinite
import re

GUIDE = (
    "mitigation 仅统计实际扣血。leader 为领袖或主靶，other 为其他目标。"
    "panel 是该击目标防御或法抗，按 ignore_flat 再 ignore_pct(%) 得 effective。"
    "input 已含倍率后、扣抗前的 arts_addition，不能再加。floor_hits 为保底次数。"
    "次数与扣血为每种子均值，区间是各字段极值，不能任意配对。"
    "by_effective 每行是[有效防抗,命中数,实扣生命]，unmatched 非零时只覆盖部分命中。"
)
_KIND = {"arts": "法抗", "phys": "防御"}


def _finite(value):
    return type(value) in (int, float) and abs(value) <= 1e100 and isfinite(value)


def _bounds(value):
    if _finite(value):
        return value, value
    if isinstance(value, list) and len(value) == 2 and all(map(_finite, value)) and value[0] <= value[1]:
        return tuple(value)
    return None


def measurement_issue(unit, metric):
    """Validate only newly available columns. Older records lack attribution."""
    if "leader_bursts" in unit or "leader_elemental_sources" in unit:
        bursts = unit.get("leader_bursts")
        sources = unit.get("leader_elemental_sources")
        if not all(
            isinstance(v, dict) and all(_finite(x) and x >= 0 for x in v.values())
            for v in (bursts, sources, unit.get("leader_types"))
        ):
            return "领袖元素记录缺少可核验的损伤爆发次数或扣血来源。"
        if abs(fsum(sources.values()) - unit["leader_types"].get("elemental", 0)) > 0.00051 * (
            len(sources) + 1
        ):
            return "领袖元素伤害与各来源扣血合计不符。"
        if "leader_erosion_bursts" in unit and bursts.get("erosion", 0) != unit["leader_erosion_bursts"]:
            return "领袖侵蚀爆发次数与分项不符。"
        first = unit.get("first_leader_burst_s_first_seed", {})
        if not isinstance(first, dict) or any(
            k not in bursts or not _finite(t) or t < 0 for k, t in first.items()
        ):
            return "领袖首次爆发时间与实测记录不符。"
    if unit.get("rate_metric", metric) != metric:
        return "技能期与周期 DPS 的目标范围不符合所选统计指标。"
    if "mitigation" not in unit:
        return ""
    groups = unit["mitigation"]
    if not isinstance(groups, dict):
        return "防抗命中记录格式无效。"
    for key, row in groups.items():
        if not isinstance(key, str):
            return "防抗命中记录的目标或伤害类型无效。"
        role, _, kind = key.partition("_")
        if role not in ("leader", "other") or kind not in _KIND or not isinstance(row, dict):
            return "防抗命中记录的目标或伤害类型无效。"
        if not all(_finite(row.get(k)) and row[k] >= 0 for k in ("hp", "hits", "unmatched", "floor_hits")):
            return "防抗命中次数或扣血数据无效。"
        if row["floor_hits"] > row["hits"]:
            return "保底伤害次数超过已核对命中数。"
        if "leader_types" in unit and "types" in unit:
            if not isinstance(unit["types"], dict) or not isinstance(unit["leader_types"], dict):
                return "防抗命中记录缺少伤害分项。"
            expected = unit["leader_types"].get(kind, 0)
            if role == "other":
                expected = unit["types"].get(kind, 0) - expected
            if row["hp"] > expected + 0.00151 or (
                not row["unmatched"] and abs(row["hp"] - expected) > 0.00151
            ):
                return "防抗命中记录的扣血与该目标的伤害分项不一致。"
        if not row["hits"]:
            if row["hp"]:
                return "防抗记录有扣血却没有命中。"
            continue
        fields = ("panel", "ignore_flat", "ignore_pct", "effective", "input")
        if not all(_bounds(row.get(k)) for k in fields) or (
            kind == "arts" and not _bounds(row.get("arts_addition"))
        ):
            return "防抗命中记录缺少有效范围。"
        ranges = [_bounds(row[k]) for k in fields]
        if ranges[2][0] < 0 or ranges[2][1] > 100 or ranges[3][0] < 0:
            return "无视比例或有效防抗超出范围。"
        if all(a == b for a, b in ranges[:3]):
            panel, flat, pct = (a for a, _ in ranges[:3])
            value = max(0, panel - flat) * (1 - pct / 100)
            # Propagate the 0.001 precision of the stored percentages and stat values.
            if any(abs(v - value) > 0.0016 + abs(panel - flat) * 0.0000051 for v in ranges[3]):
                return "有效防抗与命中时的面板、固定和百分比穿透不符。"
        if "by_effective" in row:
            buckets = row["by_effective"]
            if (
                not isinstance(buckets, list)
                or not 2 <= len(buckets) <= 8
                or any(
                    not isinstance(b, list) or len(b) != 3 or not all(_finite(v) and v >= 0 for v in b)
                    for b in buckets
                )
            ):
                return "防抗分档无效。"
            levels = [b[0] for b in buckets]
            if levels != sorted(set(levels)) or (levels[0], levels[-1]) != ranges[3]:
                return "有效防抗分档与范围不符。"
            if any(
                abs(fsum(b[i] for b in buckets) - row[k]) > 0.00051 * (1 + len(buckets))
                for i, k in ((1, "hits"), (2, "hp"))
            ):
                return "有效防抗分档之和与总命中或扣血不符。"
    return ""


def compact_inputs(unit, metric):
    """Small model view. Detailed reads and Python retain the original buckets."""
    out = {}
    for key, row in unit.get("mitigation", {}).items():
        if metric == "leader_damage" and key.startswith("other_"):
            continue
        keep = {"panel", "effective", "hits"}
        out[key] = {k: v for k, v in row.items() if k in keep or (v and k not in ("input", "hp"))}
    return out


def _fmt(value):
    return "～".join(f"{x:g}" for x in value) if isinstance(value, list) else f"{value:g}"


def describe(row, kind):
    stat = _KIND[kind]
    label = "法术" if kind == "arts" else "物理"
    given = f"{label}扣血{row['hits']:g}次"
    if row.get("arts_addition"):
        given += f"，扣抗前附加{_fmt(row['arts_addition'])}点"
    if row.get("ignore_flat") or row.get("ignore_pct"):
        given += f"，目标{stat}{_fmt(row['panel'])}"
        if row.get("ignore_flat"):
            given += f"，固定无视{_fmt(row['ignore_flat'])}"
        if row.get("ignore_pct"):
            given += f"，百分比无视{_fmt(row['ignore_pct'])}%"
    given += f"，有效{stat}{_fmt(row['effective'])}"
    if row.get("floor_hits"):
        given += f"，其中{row['floor_hits']:g}次触及保底"
    return given


def _single_unit(results):
    """Only infer a common denominator for one actor and one primary target."""
    valid = [r for r in results if r.get("_partial_verified") and r.get("complete") and not r.get("warnings")]
    if len(valid) != 1:
        return {}
    result = valid[0]
    if result.get("sweep") or result.get("matrix") or len(result.get("plans", ())) != 1:
        return {}
    plan = result["plans"][0]
    if len(plan.get("focus", ())) != 1 or len(plan.get("points", ())) != 1:
        return {}
    fights = plan["points"][0].get("fights", ())
    if len(fights) != 1 or fights[0].get("add_counts"):
        return {}
    slot = plan["focus"][0]
    unit = fights[0].get("units", {}).get(slot, {})
    if not unit or measurement_issue(unit, result["metric"]):
        return {}
    return unit


def single_target_inputs(results):
    groups = _single_unit(results).get("mitigation", {})
    if not groups or any(k.startswith("other_") for k in groups):
        return {}
    return {
        k: row for k in _KIND if (row := groups.get("leader_" + k)) and row["hits"] and not row["unmatched"]
    }


def explanation_issue(rows, text):
    """Check only explicit current-window claims, never infer causes from ranges."""
    if not rows or not isinstance(text, str):
        return ""
    for clause in re.split(r"[。；;\n！？]|\\n", text):
        if re.search(
            r"若|如果|假设|举例|上次|最初|原来|原本|此前|原先|原题|之前|对照|另一|初始|分别|首击|开技|技能期|未触发|触发时|忽略|不计|理论|可能|从|[→⇒]|变成|改成|改为|升至|降至|不是|并非|不等于|错误|不对|不正确|不成立",
            clause,
        ):
            continue
        for kind, row in rows.items():
            value = row.get("effective")
            if not _finite(value):
                continue
            stat = r"(?:法抗|法术抗性)" if kind == "arts" else r"防御(?:力)?"
            match = re.search(
                rf"(?:有效|实际结算|结算时有效){stat}(?:始终|全程|均)?(?:为|是|按|[:：=])?\s*(\d+(?:\.\d+)?)(?![.\d%％～~至到/、与和])",
                clause,
            )
            if match:
                tolerance = 0.00051 + 0.5 * 10 ** -len(match[1].partition(".")[2])
                if abs(float(match[1]) - value) > tolerance:
                    return "请修正本次实测的有效防抗。" + describe(row, kind) + "。"
    return ""


_ELEMENTS = {"burn": "灼燃", "neural": "神经", "apoptosis": "凋亡", "erosion": "侵蚀"}
_SOURCES = {"burst": "爆发自身", "talent": "天赋附伤", "other": "其他来源"}


def element_facts(results):
    """Only summarize actual events on the primary target, attributed to a single focus."""
    unit = _single_unit(results)
    sources = unit.get("leader_elemental_sources") or {}
    bursts = unit.get("leader_bursts") or {}
    if not (sources or bursts):
        return {}
    r = next(r for r in results if r.get("_partial_verified") and r.get("complete") and not r.get("warnings"))
    plan = r["plans"][0]
    roster = [u for u in plan.get("roster", []) if u.get("uid") in plan["focus"]]
    if len(roster) != 1 or not roster[0].get("name"):
        return {}
    return dict(
        actor=roster[0]["name"],
        solo=len(plan["roster"]) == 1,
        window=r["window_s"],
        seeds=r.get("seeds", []),
        bursts=bursts,
        first=unit.get("first_leader_burst_s_first_seed", {}),
        hp=sources,
    )


def element_description(facts):
    if not facts:
        return ""
    parts = []
    for key, count in facts["bursts"].items():
        label = _ELEMENTS.get(key, key)
        timing = facts["first"].get(key)
        first = "第一个种子首次触发于" if len(facts["seeds"]) > 1 else "首次触发于"
        parts.append(f"{label}爆发{count:g}次" + (f"（{first}{timing:g}秒）" if timing is not None else ""))
    if not parts:
        parts.append("未记录归属该干员的损伤爆发")
    if facts["hp"]:
        parts.append(
            "元素扣血中"
            + "、".join(f"{_SOURCES[k]}{facts['hp'][k]:,.2f}点" for k in _SOURCES if k in facts["hp"])
        )
    average = "每场平均" if len(facts["seeds"]) > 1 else ""
    return facts["actor"] + "对主目标的实测结果，" + average + "，".join(parts) + "。"


def burst_issue(facts, previous, text):
    """Reject explicit claims only for a unique solo source and measured element."""
    if not facts or not facts["solo"] or len(facts["bursts"]) != 1 or not isinstance(text, str):
        return ""
    key, count = next(iter(facts["bursts"].items()))
    if key not in _ELEMENTS:
        return ""
    comparable = (
        previous
        and previous.get("solo")
        and all(previous.get(k) == facts[k] for k in ("actor", "window", "seeds"))
    )
    prior = (previous.get("bursts") or {}).get(key) if comparable else None
    for clause in re.split(r"[。；;\n！？]|\\n", text):
        if re.search(
            r"若|如果|可能|假设|上次|上一|原来|原本|理论|未必|并未|没有|并非|没变|未变|不(?:是|会|等于|代表|能|一定)|反例|未减少|假如|别的|另一个|小兵|杂兵|每秒|技能期|首次爆发",
            clause,
        ):
            continue
        label = _ELEMENTS[key]
        if any(name in clause for name in _ELEMENTS.values() if name != label):
            continue
        match = re.search(
            rf"{label}(?:损伤)?(?:共|实际|总共|只)?(?:触发了?)?爆发(?:了|共|为|次数为|次数是)?\s*(\d+(?:\.\d+)?|[零一二两三四五六七八九十])\s*次",
            clause,
        )
        if match and not re.search(r"从|原先|之前|此前|对照", clause):
            value = match[1]
            number = 2 if value == "两" else "零一二三四五六七八九十".find(value)
            if number < 0:
                number = float(value)
            if abs(number - count) > 0.501 * 10 ** -len(value.partition(".")[2]):
                return "请按爆发事件核对次数，不能用损伤量除以阈值。" + element_description(facts)
        if prior == count and re.search(
            r"爆发(?:的)?(?:次数|频率)?(?:也|随之|因此|就|有|明显|相应|变得|变)?(?:变少|减少|增多|增加|少了|多了)",
            clause,
        ):
            return (
                f"两次实测的{label}爆发都是每场{count:g}次，不能用次数变化解释差值。"
                + element_description(facts)
            )
    return ""
