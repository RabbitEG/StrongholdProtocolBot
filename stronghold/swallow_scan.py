"""Compare two Clementia S3 plans across explicitly sampled swallowed attack."""

from decimal import ROUND_CEILING, Decimal

from .calculator import (
    CALCULATOR_TOOLS,
    CLEMENTIA,
    DAMAGE,
    DEFAULT_CLEMENTIA_TRIALS,
    EROSION,
    EROSION_DEFENSE_LOSS,
    MAX_CLEMENTIA_TRIALS,
    _CLEMENTIA_DAMAGE_MULTIPLIERS,
    _simulate_scenario,
    _support_steps,
    _validate_argument,
)
from .simulation_pool import run_simulation_batches


MAX_SWALLOW_SAMPLES = 8
MAX_SWALLOW_TRIALS = 160_000
_MAX_CHECKPOINTS = 8
_SIMULATION_SCHEMA = next(tool["parameters"] for tool in CALCULATOR_TOOLS if tool["name"] == "simulate_clementia_s3")
_PLAN_PROPERTIES = {
    name: schema
    for name, schema in _SIMULATION_SCHEMA["properties"].items()
    if name not in {"swallowed_attack", "trials", "seed", "battle_checkpoints_s"}
}
_PLAN_SCHEMA = {
    "type": "object",
    "description": "克莱门莎 S3 方案。吞噬、试验数、种子及累计伤害采样时刻由两方案共用。",
    "properties": _PLAN_PROPERTIES,
    "required": _SIMULATION_SCHEMA["required"],
    "additionalProperties": False,
}

SWALLOW_TOOL = {
    "type": "function",
    "name": "calculate_swallow_sensitivity",
    "description": (
        "在共同的吞噬加攻采样点上仿真两套克莱门莎 S3 配置，比较首轮技能期 DPS、总伤及累计伤害。"
        "同时给出命中、非暴击的一次普攻打满侵蚀条所需的加攻，与两套方案的收益交叉区间分别报告。"
        f"每组默认 {DEFAULT_CLEMENTIA_TRIALS} 次，总试验数上限 {MAX_SWALLOW_TRIALS}。"
    ),
    "strict": False,
    "parameters": {
        "type": "object",
        "properties": {
            "plan_a": _PLAN_SCHEMA,
            "plan_b": _PLAN_SCHEMA,
            "swallowed_attack_values": {
                "type": "array", "minItems": 2, "maxItems": MAX_SWALLOW_SAMPLES,
                "description": "不同的吞噬最终加攻数值，两方案对同一采样点各跑一次。",
                "items": {"type": "number", "minimum": 0, "maximum": 100_000},
            },
            "trials": {"type": "integer", "minimum": 1, "maximum": MAX_CLEMENTIA_TRIALS},
            "seed": _SIMULATION_SCHEMA["properties"]["seed"],
            "battle_checkpoints_s": {
                "type": "array", "minItems": 1, "maxItems": _MAX_CHECKPOINTS,
                "description": "从开战计时的累计伤害采样点。两方案的部署及首开时间由各自的 start_time_s 控制。",
                "items": {"type": "number", "minimum": 0, "maximum": 600},
            },
        },
        "required": ["plan_a", "plan_b", "swallowed_attack_values"],
        "additionalProperties": False,
    },
}


def _validate_plan(plan: dict) -> None:
    if not isinstance(plan, dict) or plan.keys() - _PLAN_PROPERTIES.keys():
        raise ValueError("方案必须使用仿真参数。吞噬、试验数、种子及采样时刻在比较工具的顶层提供。")
    if not all(key in plan for key in _PLAN_SCHEMA["required"]):
        raise ValueError("两个方案都必须提供克的基础攻击 base_attack 和目标防御 defense。")
    for key, value in plan.items():
        _validate_argument(key, value, _PLAN_PROPERTIES[key])


def _sample_axis(values, *, minimum: int, maximum: int, upper: int, name: str) -> list[float]:
    if not isinstance(values, list) or not minimum <= len(values) <= maximum:
        raise ValueError(f"{name}需要 {minimum} 到 {maximum} 个采样点。")
    if not all(type(value) in (int, float) and 0 <= value <= upper for value in values):
        raise ValueError(f"{name}必须在 0 到 {upper} 之间。")
    if len(set(values)) != len(values):
        raise ValueError(f"{name}的采样点不能重复。")
    return sorted(values)


def _noncritical_thresholds(plan: dict) -> dict:
    def value(name, default=0):
        return Decimal(str(plan.get(name, default)))

    base = value("base_attack")
    attack_before_swallow = base * (1 + value("attack_percent_bonus") / 100) + value("inspiration_attack")
    attack_multipliers = _CLEMENTIA_DAMAGE_MULTIPLIERS[bool(plan.get("elite", True))]
    hit_multiplier = Decimal(str(attack_multipliers["attack_multiplier"]))
    erosion_scale = Decimal("0.20") * (1 - value("erosion_resistance_percent") / 100)
    physical_scale = 1 - value("physical_reduction_percent") / 100
    damage_scale = erosion_scale * physical_scale * value("scope_damage_multiplier", 1)
    required_physical_before_reduction = value("erosion_threshold", 2000) / damage_scale if damage_scale else None
    buff_steps = _support_steps(plan.get("ulpi_an_tier", "off"), plan.get("aegir_layers", 0))
    attacks = {"without_ulpi_an": attack_before_swallow}
    if buff_steps and value("start_time_s") < value("buff_seconds", 30):
        attacks["with_ulpi_an"] = attack_before_swallow + base * buff_steps / 100

    cases = []
    for defense in dict.fromkeys((value("defense"), Decimal(0))):
        source = None
        if required_physical_before_reduction is not None:
            # Either the 5% physical floor or the post-defense part can reach the required damage.
            source = min(required_physical_before_reduction * 20, required_physical_before_reduction + defense)
        for buff, attack in attacks.items():
            needed = None if source is None else max(Decimal(0), source / hit_multiplier - attack)
            cases.append({
                "defense": float(defense),
                "buff": buff,
                "attack_before_swallow": float(attack),
                "required_swallowed_attack": float(needed) if needed is not None else None,
                "required_whole_swallowed_attack": int(needed.to_integral_value(rounding=ROUND_CEILING))
                if needed is not None else None,
            })
    return {
        "noncrit_attack_multiplier": float(hit_multiplier),
        "erosion_threshold": float(value("erosion_threshold", 2000)),
        "shred_bursts_to_zero_defense": int((value("defense") / EROSION_DEFENSE_LOSS).to_integral_value(rounding=ROUND_CEILING)),
        "may_hit": value("physical_evasion_percent") < 100,
        "cases": cases,
    }


def _compact_result(result: dict) -> dict:
    fields = (
        "mean_dps", "dps_standard_error", "mean_damage", "mean_seconds",
        "mean_erosion_bursts", "mean_ammo_fired", "completed_trials", "first_s3_timeline", "battle_window",
    )
    return {key: result[key] for key in fields if key in result}


def _sign_change_intervals(axis: list[float], deltas: list[float | None]) -> list[dict]:
    return [
        {"from_swallowed_attack": left, "to_swallowed_attack": right,
         "new_leader": "A" if after > 0 else "B"}
        for left, right, before, after in zip(axis[:-1], axis[1:], deltas[:-1], deltas[1:], strict=True)
        if before is not None and after is not None and (before < 0 < after or after < 0 < before)
    ]


def calculate_swallow_sensitivity(
    *, plan_a: dict, plan_b: dict, swallowed_attack_values: list[float],
    trials: int = DEFAULT_CLEMENTIA_TRIALS, seed: int = 1, battle_checkpoints_s: list[float] | None = None,
) -> dict:
    """Execute both plans across the attack axis, then summarize observed differences."""
    _validate_plan(plan_a)
    _validate_plan(plan_b)
    axis = _sample_axis(swallowed_attack_values, minimum=2, maximum=MAX_SWALLOW_SAMPLES, upper=100_000, name="吞噬加攻")
    checkpoints = [] if battle_checkpoints_s is None else _sample_axis(
        battle_checkpoints_s, minimum=1, maximum=_MAX_CHECKPOINTS, upper=600, name="开战时刻",
    )
    duration = plan_a.get("battle_duration_s")
    if duration != plan_b.get("battle_duration_s"):
        raise ValueError("两方案的整战时长 battle_duration_s 必须相同。")
    _validate_argument("trials", trials, _SIMULATION_SCHEMA["properties"]["trials"])
    _validate_argument("seed", seed, _SIMULATION_SCHEMA["properties"]["seed"])
    total_trials = 2 * len(axis) * trials
    if total_trials > MAX_SWALLOW_TRIALS:
        raise ValueError(f"吞噬扫描合计最多 {MAX_SWALLOW_TRIALS:,} 次仿真。请减少采样点或试验数。")

    common = {"trials": trials, "seed": seed, "battle_checkpoints_s": checkpoints}
    payloads = [dict(plan, **common, swallowed_attack=attack) for attack in axis for plan in (plan_a, plan_b)]
    results = run_simulation_batches(_simulate_scenario, payloads)
    rows = []
    for attack, left, right in zip(axis, results[::2], results[1::2], strict=True):
        dps_delta = round(left["mean_dps"] - right["mean_dps"], 2)
        row = {
            "swallowed_attack": attack,
            "plan_a": _compact_result(left),
            "plan_b": _compact_result(right),
            "dps_delta_a_minus_b": dps_delta,
            "dps_relative_to_b_percent": round(dps_delta / right["mean_dps"] * 100, 2) if right["mean_dps"] else None,
            "damage_delta_a_minus_b": round(left["mean_damage"] - right["mean_damage"], 2),
        }
        if duration is not None:
            left_window, right_window = left["battle_window"], right["battle_window"]
            complete = not (left_window["incomplete_trials"] or right_window["incomplete_trials"])
            row["battle_dps_delta_a_minus_b"] = round(left_window["mean_dps"] - right_window["mean_dps"], 2) if complete else None
            row["battle_window_damage_delta_a_minus_b"] = round(left_window["mean_damage"] - right_window["mean_damage"], 2) if complete else None
            errors = [window.get("dps_standard_error") for window in (left_window, right_window)]
            row["battle_dps_difference_se_upper_bound"] = round(sum(errors), 2) if complete and None not in errors else None
        rows.append(row)

    skill_cumulative_crossovers = []
    for index, time_s in enumerate(checkpoints):
        deltas = [
            row["plan_a"]["first_s3_timeline"][index]["mean_cumulative_damage"]
            - row["plan_b"]["first_s3_timeline"][index]["mean_cumulative_damage"]
            for row in rows
        ]
        intervals = _sign_change_intervals(axis, deltas)
        if intervals:
            skill_cumulative_crossovers.append({"battle_time_s": time_s, "intervals": intervals})
    window_cumulative_crossovers = []
    for time_s in (second for second in checkpoints if duration is not None and second <= duration):
        deltas = []
        for row in rows:
            if row["battle_dps_delta_a_minus_b"] is None:
                deltas.append(None)
            else:
                values = [next(point["mean_cumulative_damage"] for point in row[side]["battle_window"]["timeline"]
                               if point["battle_time_s"] == time_s) for side in ("plan_a", "plan_b")]
                deltas.append(values[0] - values[1])
        if intervals := _sign_change_intervals(axis, deltas):
            window_cumulative_crossovers.append({"battle_time_s": time_s, "intervals": intervals})
    return {
        "plans": {"A": plan_a, "B": plan_b},
        "seed": seed,
        "trials_per_plan_per_sample": trials,
        "total_trials": total_trials,
        "units": {"swallowed_attack": "攻击力", "mean_dps": "伤害/秒", "mean_damage": "伤害", "mean_seconds": "秒"},
        "samples": rows,
        "dps_crossover_intervals": _sign_change_intervals(axis, [row["dps_delta_a_minus_b"] for row in rows]),
        "damage_crossover_intervals": _sign_change_intervals(axis, [row["damage_delta_a_minus_b"] for row in rows]),
        "first_s3_damage_crossover_intervals": skill_cumulative_crossovers,
        **({
            "battle_duration_s": duration,
            "battle_dps_crossover_intervals": _sign_change_intervals(axis, [row["battle_dps_delta_a_minus_b"] for row in rows]),
            "battle_window_damage_crossover_intervals": window_cumulative_crossovers,
        } if duration is not None else {}),
        "noncrit_single_hit_thresholds": {"A": _noncritical_thresholds(plan_a), "B": _noncritical_thresholds(plan_b)},
        "scope": (
            "以固定单格无限生命目标的首轮 S3 为准。单击门槛从空侵蚀条起算，假设本次非暴击普攻命中且侵蚀冷却已结束。"
            "吞噬区间仅表示相邻采样点的仿真均值领先方翻转。选择整战时，两方案按同一时长，只开一次 S3，技能外按普通攻击模型。"
            "有未完成试次的整战采样点只报告伤害下限和未完成次数。两边标准误相加是 DPS 差的保守误差尺度。"
        ),
        "sources": [CLEMENTIA, EROSION, DAMAGE],
    }
