"""Integrate explicit DPS scenarios over an enemy's time in range."""

from math import isfinite


WINDOW_TOOL = {
    "type": "function",
    "name": "compare_damage_windows",
    "description": "基于明确给定的有效输出区间、DPS 和增伤倍率，计算总伤害和相对比例。区间可以依 Boss 格子、索敌、暖机或技能覆盖拆开。DPS 或时长没有实测时，这只是给定参数的情景计算。",
    "strict": True,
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
            duration = end - start
            active_seconds += duration
            total_damage += duration * dps * multiplier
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
    return {"comparison": rows, "assumption": "每段内使用输入的恒定有效 DPS 与倍率。"}
