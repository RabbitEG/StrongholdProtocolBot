"""Integrate explicit DPS scenarios over an enemy's time in range."""

from math import isfinite


WINDOW_TOOL = {
    "type": "function",
    "name": "compare_damage_windows",
    "description": "用已测或已知的分段 DPS 计算条件化累计伤害。辅助覆盖、装备生效和可攻击时间可分别给 0–1 的比例。"
                   "覆盖率指可攻击时间内的比例。两个增益都部分覆盖时，另填它们同时覆盖的比例。",
    "strict": False,
    "parameters": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "baseline": {
                "type": "number",
                "description": "把第一名干员的伤害归一到这个正数，例如40。",
            },
            "combatants": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "name": {"type": "string"},
                        "windows": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "start_s": {"type": "number"},
                                    "end_s": {"type": "number"},
                                    "dps": {"type": "number"},
                                    "multiplier": {"type": "number"},
                                    "target_uptime": {"type": "number", "minimum": 0, "maximum": 1},
                                    "support_coverage": {"type": "number", "minimum": 0, "maximum": 1},
                                    "support_multiplier": {"type": "number", "minimum": 0},
                                    "equipment_uptime": {"type": "number", "minimum": 0, "maximum": 1},
                                    "equipment_multiplier": {"type": "number", "minimum": 0},
                                    "overlap_coverage": {"type": "number", "minimum": 0, "maximum": 1},
                                },
                                "required": ["start_s", "end_s", "dps", "multiplier"],
                            },
                        },
                    },
                    "required": ["name", "windows"],
                },
            },
        },
        "required": ["baseline", "combatants"],
    },
}


def _coverage_multiplier(window: dict) -> tuple[float, float]:
    uptime = window.get("target_uptime", 1)
    support = window.get("support_coverage", 0)
    gear = window.get("equipment_uptime", 0)
    support_bonus = window.get("support_multiplier", 1) - 1
    gear_bonus = window.get("equipment_multiplier", 1) - 1
    if not all(isfinite(value) and 0 <= value <= 1 for value in (uptime, support, gear)):
        raise ValueError("可攻击时间、辅助及装备覆盖比例须在 0–1 之间")
    if not all(isfinite(value) and value >= -1 for value in (support_bonus, gear_bonus)):
        raise ValueError("辅助和装备倍率须为非负有限值")
    minimum = max(0, support + gear - 1)
    maximum = min(support, gear)
    overlap = window.get("overlap_coverage")
    if overlap is None:
        if support_bonus and gear_bonus and maximum - minimum > 1e-12:
            raise ValueError("两个有伤害收益的效果均部分覆盖时，请指定重叠比例 overlap_coverage")
        overlap = minimum
    if not isfinite(overlap) or not minimum - 1e-12 <= overlap <= maximum + 1e-12:
        raise ValueError("辅助与装备同时覆盖的比例超出两者可行范围")
    multiplier = 1 + support * support_bonus + gear * gear_bonus + overlap * support_bonus * gear_bonus
    return uptime, multiplier


def compare_damage_windows(baseline: float, combatants: list[dict]) -> dict:
    if not isfinite(baseline) or baseline <= 0:
        raise ValueError("归一化基准必须是正数")
    if not 2 <= len(combatants) <= 12:
        raise ValueError("请提供 2–12 名干员")

    rows = []
    for combatant in combatants:
        name, windows = combatant["name"], combatant["windows"]
        if not 1 <= len(windows) <= 30:
            raise ValueError(f"{name}需要 1–30 个区间")
        last_end = active_seconds = total_damage = 0.0
        for window in sorted(windows, key=lambda item: item["start_s"]):
            start, end = window["start_s"], window["end_s"]
            dps, multiplier = window["dps"], window["multiplier"]
            if not all(isfinite(value) for value in (start, end, dps, multiplier)):
                raise ValueError(f"{name}的区间含有非有限数值")
            if not (last_end <= start < end and dps >= 0 and multiplier >= 0):
                raise ValueError(f"{name}的区间重叠或参数无效")
            uptime, coverage = _coverage_multiplier(window)
            duration = (end - start) * uptime
            active_seconds += duration
            total_damage += duration * dps * multiplier * coverage
            last_end = end
        if not isfinite(total_damage):
            raise ValueError(f"{name}的累计伤害超出数值范围")
        rows.append({"name": name, "active_seconds": active_seconds, "damage": total_damage})

    first_damage = rows[0]["damage"]
    if first_damage <= 0:
        raise ValueError("第一名干员的累计伤害必须大于零")
    for row in rows:
        row["relative_damage"] = baseline * (row["damage"] / first_damage)
        if not isfinite(row["relative_damage"]):
            raise ValueError("相对伤害超出数值范围")
    return {"comparison": rows, "assumption": "每段采用题设恒定 DPS。辅助和装备覆盖按可攻击时间计，重叠部分按给定倍率相乘。"}
