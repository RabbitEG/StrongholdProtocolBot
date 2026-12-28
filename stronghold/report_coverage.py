"""Conservative proof that verified transfer tables replace a raw battle table."""

import math
import re

from .battle_engine import BATTLE_NAME
from .report_components import build_components


def covered_transfer_tables(investment, primary) -> frozenset[str]:
    """Return only complete, same-experiment raw tables covered cell by cell."""
    try:
        return _covered(investment, primary)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
        return frozenset()


def _covered(investment, primary):
    if not investment or not investment.complete or investment.missing or investment.gap:
        return frozenset()
    ids = investment.tables.experiments
    if not isinstance(ids, (set, frozenset)) or len(ids) != 1:
        return frozenset()
    source = [r for r in primary if r.get("battle_result_id") in ids]
    if len(source) != 1:
        return frozenset()
    r = source[0]
    if (not r.get("_partial_verified") or not r.get("complete") or r.get("warnings")
            or r.get("model") != "L1" or r.get("metric") != "leader_damage"
            or r.get("sweep") or r.get("matrix") or r.get("aggregation")
            or r.get("rules", {}).get("wave_side")
            or r.get("rules", {}).get("tocka_respects_cooldown")):
        return frozenset()
    plans = r["plans"]
    if not plans or not r["targets"] or not r["seeds"]:
        return frozenset()
    names = tuple(investment.destinations)
    if len(names) != 2 or len(set(names)) != 2:
        return frozenset()
    keys = {}
    for key, name in r["layer_names"].items():
        if name in names:
            if name in keys:
                return frozenset()
            keys[name] = key
    if set(keys) != set(names):
        return frozenset()
    by_level = {}
    for table in investment.tables.tables:
        m = re.fullmatch(r"measured-transfer-(\d+)", table.get("id", ""))
        if m:
            level = int(m[1])
            if level in by_level:
                return frozenset()
            by_level[level] = table
    if not by_level:
        return frozenset()
    target_labels = {key: value.get("label") or value["name"] for key, value in r["targets"].items()}
    if len(set(target_labels.values())) != len(target_labels):
        return frozenset()
    target_names = set(target_labels.values())
    vectors = {}
    headers = ["目标状态", "不转伤害", *(f"转{n}伤害 / 相对不转" for n in names), "转职方案较高"]
    for level, table in by_level.items():
        if table.get("kind") != "table" or table.get("headers") != headers:
            return frozenset()
        rows = table["rows"]
        if len(rows) != len(target_names) or {row[0] for row in rows} != target_names:
            return frozenset()
        if any(len(row) != len(headers) for row in rows):
            return frozenset()
        vectors[level] = {
            col: {row[0]: str(row[col]).split(" / ", 1)[0] for row in rows}
            for col in range(1, len(names) + 2)
        }
    focus_signature = None
    assigned = set()
    gear_by_destination = {}
    for plan in plans:
        if (plan.get("effective_output_s") != r["window_s"] or plan.get("warmup_s") not in (None, 0)
                or plan.get("output_windows_s")):
            return frozenset()
        focus = tuple(sorted(plan.get("focus") or ()))
        roster = {u["uid"]: u for u in plan["roster"]}
        if not focus or any(u not in roster for u in focus):
            return frozenset()
        signature = tuple(sorted((roster[u]["name"], roster[u].get("skillIndex")) for u in focus))
        if any(type(skill) is not int for _, skill in signature):
            return frozenset()
        if focus_signature is None:
            focus_signature = signature
        if signature != focus_signature:
            return frozenset()
        if len(plan["points"]) != 1:
            return frozenset()
        point = plan["points"][0]
        if not point.get("complete", True) or set(point["target_values"]) != set(target_labels):
            return frozenset()
        fights = {f["target"]: f for f in point["fights"]}
        if set(fights) != set(target_labels) or len(fights) != len(point["fights"]):
            return frozenset()
        actual = {}
        for key, label in target_labels.items():
            fight = fights[key]
            if fight.get("warnings") or fight.get("actual_span_s") != [r["window_s"], r["window_s"]]:
                return frozenset()
            if any((unit.get("skill_stats") or {}).get("tocka_s2_casts_during_cooldown", 0)
                   for unit in fight.get("units", {}).values()):
                return frozenset()
            value = point["target_values"][key]["value"]
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                return frozenset()
            if abs(value - fight["focus"]["leader_damage"]) > 0.0011:
                return frozenset()
            actual[label] = f"{value:,.2f}"
        for table in by_level.values():
            note = table.get("note", "")
            if any(f"{name} S{skill + 1}" not in note for name, skill in signature if type(skill) is int):
                return frozenset()
        dest = [name for name in names if keys[name] in plan.get("layers", {})]
        if not dest:
            if any(actual != vectors[level][1] for level in by_level):
                return frozenset()
            tag = ("base", None)
        elif len(dest) == 1:
            name = dest[0]
            level = plan["layers"][keys[name]]
            if level not in by_level or actual != vectors[level][names.index(name) + 2]:
                return frozenset()
            bond = point["bonds"].get(keys[name], {})
            if not bond.get("active") or bond.get("layers") != level:
                return frozenset()
            gear = tuple(sorted((u["uid"], u.get("chessId"), u.get("skillIndex"), u.get("moduleId"),
                                 u.get("potential"), u.get("cultivate"), tuple(u.get("items", ())))
                                for u in plan["roster"]))
            if name in gear_by_destination and gear_by_destination[name] != gear:
                return frozenset()
            gear_by_destination[name] = gear
            tag = (name, level)
        else:
            return frozenset()
        if tag in assigned:
            return frozenset()
        assigned.add(tag)
    if assigned != {("base", None), *((name, level) for name in names for level in by_level)}:
        return frozenset()
    raw = [c["id"] for c in build_components(BATTLE_NAME, r)
           if c.get("id", "").startswith("battle-targets-")]
    return frozenset(raw) if len(raw) == 1 else frozenset()
