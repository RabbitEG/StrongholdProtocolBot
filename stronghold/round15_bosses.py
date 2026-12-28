"""Compare two Clementia plans against the six fixed round-15 hidden-core profiles."""

from dataclasses import dataclass
from statistics import fmean

from .battle_clock import DEFAULT_WINDOW
from .calculator import (
    CALCULATOR_TOOLS,
    CLEMENTIA,
    DEFAULT_CLEMENTIA_TRIALS,
    EROSION,
    MODE,
    _CLEMENTIA_DAMAGE_MULTIPLIERS,
    _simulate_scenario,
    _source,
    _support_steps,
    _validate_argument,
)
from .simulation_pool import run_simulation_batches


@dataclass(frozen=True)
class _Boss:
    alias: str
    revision: int
    round15_hp: int
    defense: int
    arts_resistance: int
    hitbox_offset: tuple[float, float] | None
    mechanics: str

    @property
    def title(self) -> str:
        return f"假想敌：{self.alias}"


_BOSSES = (
    _Boss("胄", 456020, 10_773_000, 1200, 30, (0, 1), "低于20%生命时减免50%物法伤。妖怪死亡会提供额外真伤，剑与锤也会参与作战。"),
    _Boss("铳", 456653, 8_073_000, 1100, 60, None, "其他铳或碎铳之簧在场时物法伤乘0.2。冲锋、锁链和碎铳之簧改变受击环境。"),
    _Boss("管", 435997, 14_079_000, 700, 50, (1, 1), "低于50%生命时有10%物法闪避，并加快召唤余音。假想敌：弦协助作战。"),
    _Boss("械", 451396, 8_229_375, 600, 30, (0, 1), "入场和首次低于50%生命时召唤冲击之械并进入护甲形态。护甲期间特定外侧来源及无来源伤害减半。"),
    _Boss("茧", 451095, 10_644_750, 800, 30, (0, 1), "首次低于75%/50%/25%生命时获得80%物法闪避，持续时间资料存疑。悲惨之雨覆盖地块时攻速减50。"),
    _Boss("鳍", 451931, 8_196_875, 600, 30, None, "持有鳍盾时按解包表减免70%物法伤，被阻挡时转换为鳍刺。电能、弹射和落雷需要地块与队伍数据。"),
)
_ENEMY_REPORT = _source("卫戍协议·规程/PRTS盟约记录/敌方资料", 456789)
_EQUIPMENT = _source("卫戍协议·规程/PRTS盟约记录/装备数据库", 458387)
_HIT_DAMAGE_CAP = 300_000
MAX_ROUND15_TRIALS_PER_PLAN_PER_BOSS = 20_000
_MAX_CHECKPOINTS = 8
_DEFAULT_DURATION_S = DEFAULT_WINDOW
_SIMULATION_PROPERTIES = next(
    tool["parameters"]["properties"] for tool in CALCULATOR_TOOLS if tool["name"] == "simulate_clementia_s3"
)
_PLAN_FIELDS = {
    field: properties for field, properties in _SIMULATION_PROPERTIES.items()
    if field not in {
        "defense", "boss_round", "erosion_threshold", "erosion_resistance_percent", "elemental_resistance_percent",
        "physical_evasion_percent", "physical_reduction_percent", "trials", "seed",
        "battle_duration_s", "battle_checkpoints_s",
    }
}
_PLAN_SCHEMA = {
    "type": "object",
    "description": "克莱门莎的面板、吞噬、盟约、辅助及首开时间。敌方参数由隐秘核心资料统一给出。",
    "properties": _PLAN_FIELDS,
    "required": ["base_attack"],
    "additionalProperties": False,
}
_STATE_FLAGS = {
    "gun_adds_present": "铳的碎铳之簧或其他铳全程在场，固定物理减伤80%，默认开启。",
    "machine_outer_armor": "械全程保持护甲，伤害来源位置满足减伤，固定伤害减半，默认关闭。",
    "fin_shield_active": "鳍全程持有鳍盾，固定物理减伤70%，默认关闭。",
}
_SCOPE_BY_BOSS_SCHEMA = {
    "type": "object",
    "description": "只有测得双方中点距离全程超过3格时才为对应领袖与方案设 true。缺项按未覆盖模拟。",
    "properties": {
        boss.alias: {
            "type": "object", "additionalProperties": False,
            "properties": {side: {"type": "boolean"} for side in ("A", "B")},
        } for boss in _BOSSES
    },
    "additionalProperties": False,
}
ROUND15_BOSS_TOOL = {
    "type": "function",
    "name": "compare_round15_clementia_bosses",
    "description": (
        "对终极模拟第15回合隐秘核心胄、铳、管、械、茧、鳍分别仿真两套克莱门莎配置。"
        "提供逐头结果。按隐秘核心基础防御和所选固定状态模拟单体，第一轮 S3 加技能前后普攻。"
        f"每方案每头默认 {DEFAULT_CLEMENTIA_TRIALS:,} 次。"
    ),
    "strict": False,
    "parameters": {
        "type": "object",
        "properties": {
            "plan_a": _PLAN_SCHEMA,
            "plan_b": _PLAN_SCHEMA,
            "battle_duration_s": {**_SIMULATION_PROPERTIES["battle_duration_s"], "default": _DEFAULT_DURATION_S},
            "battle_checkpoints_s": {
                "type": "array", "maxItems": _MAX_CHECKPOINTS,
                "items": _SIMULATION_PROPERTIES["battle_checkpoints_s"]["items"],
            },
            "trials": {"type": "integer", "minimum": 1, "maximum": MAX_ROUND15_TRIALS_PER_PLAN_PER_BOSS},
            "seed": _SIMULATION_PROPERTIES["seed"],
            "aggregate": {"type": "boolean", "description": "仅在用户要求跨领袖平均时开启，六领袖各占 1/6。"},
            "scope_coverage_by_boss": _SCOPE_BY_BOSS_SCHEMA,
            **{name: {"type": "boolean", "description": text} for name, text in _STATE_FLAGS.items()},
        },
        "required": ["plan_a", "plan_b"],
        "additionalProperties": False,
    },
}
ROUND15_REFERENCE_TOOL = {
    "type": "function",
    "name": "lookup_round15_bosses",
    "description": "查终极模拟第15回合隐秘核心六领袖的血量、基础防抗、判定框与阶段机制。此工具不运行伤害仿真。",
    "strict": True,
    "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
}


def _validate_plan(plan: dict, *, scope_applies: bool) -> None:
    if not isinstance(plan, dict) or plan.keys() - _PLAN_FIELDS.keys() or "base_attack" not in plan:
        raise ValueError("两个方案都须给出基础攻击 base_attack，敌方参数和共同时间在工具层确定。")
    for name, value in plan.items():
        _validate_argument(name, value, _PLAN_FIELDS[name])

    maximum_attack = (
        plan["base_attack"] * (1 + plan.get("attack_percent_bonus", 0) / 100)
        + plan.get("swallowed_attack", 0) + plan.get("inspiration_attack", 0)
        + plan["base_attack"] * _support_steps(plan.get("ulpi_an_tier", "off"), plan.get("aegir_layers", 0)) / 100
    )
    multipliers = _CLEMENTIA_DAMAGE_MULTIPLIERS[plan.get("elite", True)]
    crit = 1.5 if plan.get("upgraded_talent", False) else 1.35
    scope = plan.get("scope_damage_multiplier", 1) if scope_applies else 1
    peak = maximum_attack * scope * max(multipliers["shell_physical_multiplier"] * crit, multipliers["shell_elemental_multiplier"])
    if peak >= _HIT_DAMAGE_CAP:
        raise ValueError("单段伤害上界可能触发领袖30万限制，请用保留限伤结算的通用工具。")


def _scope_coverage(values: dict[str, dict[str, bool]] | None) -> dict[str, dict[str, bool]]:
    values = {} if values is None else values
    aliases = _SCOPE_BY_BOSS_SCHEMA["properties"]
    if not isinstance(values, dict) or values.keys() - aliases.keys():
        raise ValueError("狙击镜覆盖须按六头领袖的单字简称填写。")
    for mapping in values.values():
        if not isinstance(mapping, dict) or mapping.keys() - {"A", "B"} or any(type(value) is not bool for value in mapping.values()):
            raise ValueError("狙击镜覆盖须按各方案 A、B 给出 true 或 false。")
    return {alias: {side: values.get(alias, {}).get(side, False) for side in ("A", "B")} for alias in aliases}


def _profile(boss: _Boss, flags: dict[str, bool]) -> dict:
    physical_reduction = 0
    all_damage_reduction = 0
    state = "基础防御、持续可选目标"
    if boss.alias == "铳" and flags["gun_adds_present"]:
        physical_reduction = 80
        state = "其他铳或碎铳之簧全程在场"
    elif boss.alias == "械" and flags["machine_outer_armor"]:
        physical_reduction = all_damage_reduction = 50
        state = "全程维持护甲，按符合减伤的外侧来源"
    elif boss.alias == "鳍" and flags["fin_shield_active"]:
        physical_reduction = 70
        state = "全程持有鳍盾"

    hitbox = None if boss.hitbox_offset is None else {
        "width": 4.95, "height": 2.95,
        "offset_right": boss.hitbox_offset[0], "offset_up": boss.hitbox_offset[1],
    }
    return {
        "alias": boss.alias,
        "name": boss.title,
        "round15_hp": boss.round15_hp,
        "hidden_core_base_defense": boss.defense,
        "hidden_core_base_arts_resistance": boss.arts_resistance,
        "hidden_core_base_elemental_resistance": 0,
        "hidden_core_base_impairment_resistance": 0,
        "hitbox": hitbox,
        "modeled_state": state,
        "physical_reduction_percent": physical_reduction,
        "all_damage_reduction_percent": all_damage_reduction,
        "phase_notes": boss.mechanics,
        "source": _source(boss.title, boss.revision),
    }


def lookup_round15_bosses() -> dict:
    """Return sourced profiles without scheduling any calculations."""
    profiles = [
        _profile(boss, {"gun_adds_present": True, "machine_outer_armor": False, "fin_shield_active": False})
        for boss in _BOSSES
    ]
    return {
        "mode": "终极模拟",
        "round": 15,
        "enemy_set": "隐秘核心",
        "boss_status_immunities": {"freeze_immune": True, "cold_immunity_listed": False},
        "leader_erosion": "规程领袖可受侵蚀，基础阈值2000。",
        "bosses": profiles,
        "scope": "血量取第15回合资料表。防抗和判定框取每头领袖的隐秘核心基础表，所列固定状态为比较工具的默认设置。",
        "sources": [_ENEMY_REPORT, *(profile["source"] for profile in profiles)],
    }


_SKILL_FIELDS = (
    "mean_dps", "dps_standard_error", "mean_damage", "mean_seconds", "mean_erosion_bursts",
    "mean_ammo_fired", "completed_trials", "first_s3_timeline",
)
_WINDOW_FIELDS = (
    "mean_damage", "mean_dps", "dps_standard_error", "mean_normal_damage_before_s3", "mean_first_s3_damage",
    "mean_normal_damage_after_s3", "duration_s", "timeline", "incomplete_trials",
)


def _compact(result: dict) -> dict:
    return {
        **{key: result[key] for key in _SKILL_FIELDS if key in result},
        "battle_window": {key: result["battle_window"][key] for key in _WINDOW_FIELDS},
    }


def _differences(left: dict, right: dict) -> dict:
    battle_a, battle_b = left["battle_window"], right["battle_window"]
    battle_complete = not (battle_a["incomplete_trials"] or battle_b["incomplete_trials"])
    return {
        "mean_dps_delta_a_minus_b": round(left["mean_dps"] - right["mean_dps"], 2),
        "mean_damage_delta_a_minus_b": round(left["mean_damage"] - right["mean_damage"], 2),
        "battle_dps_delta_a_minus_b": round(battle_a["mean_dps"] - battle_b["mean_dps"], 2) if battle_complete else None,
        "battle_damage_delta_a_minus_b": round(battle_a["mean_damage"] - battle_b["mean_damage"], 2) if battle_complete else None,
    }


def _equal_timeline(timelines: list[list[dict]]) -> list[dict]:
    return [
        {"battle_time_s": points[0]["battle_time_s"],
         "mean_cumulative_damage": round(fmean(point["mean_cumulative_damage"] for point in points), 2)}
        for points in zip(*timelines, strict=True)
    ]


def _equal_mean(plans: list[dict], duration: float) -> dict:
    windows = [plan["battle_window"] for plan in plans]
    result = {key: round(fmean(plan[key] for plan in plans), 2) for key in _SKILL_FIELDS if key.startswith("mean_")}
    if "first_s3_timeline" in plans[0]:
        result["first_s3_timeline"] = _equal_timeline([plan["first_s3_timeline"] for plan in plans])
    result["completed_trials"] = sum(plan["completed_trials"] for plan in plans)
    result["battle_window"] = {
        **{key: round(fmean(window[key] for window in windows), 2) for key in _WINDOW_FIELDS if key.startswith("mean_")},
        "duration_s": duration,
        "timeline": _equal_timeline([window["timeline"] for window in windows]),
        "incomplete_trials": sum(window["incomplete_trials"] for window in windows),
    }
    return result


def compare_round15_clementia_bosses(
    *, plan_a: dict, plan_b: dict, battle_duration_s: float = _DEFAULT_DURATION_S,
    trials: int = DEFAULT_CLEMENTIA_TRIALS, seed: int = 1, battle_checkpoints_s: list[float] | None = None,
    gun_adds_present: bool = True, machine_outer_armor: bool = False, fin_shield_active: bool = False,
    scope_coverage_by_boss: dict[str, dict[str, bool]] | None = None, aggregate: bool = False,
) -> dict:
    """Run six paired fixed-window profiles with opt-in averaging."""
    coverage = _scope_coverage(scope_coverage_by_boss)
    _validate_plan(plan_a, scope_applies=any(boss["A"] for boss in coverage.values()))
    _validate_plan(plan_b, scope_applies=any(boss["B"] for boss in coverage.values()))
    schema = ROUND15_BOSS_TOOL["parameters"]["properties"]
    _validate_argument("battle_duration_s", battle_duration_s, schema["battle_duration_s"])
    _validate_argument("trials", trials, schema["trials"])
    _validate_argument("seed", seed, schema["seed"])
    _validate_argument("aggregate", aggregate, schema["aggregate"])
    checkpoints = (
        sorted({0, battle_duration_s} | {t for t in (60,120,180,210) if t <= battle_duration_s})
        if battle_checkpoints_s is None else battle_checkpoints_s
    )
    _validate_argument("battle_checkpoints_s", checkpoints, schema["battle_checkpoints_s"])
    if any(second > battle_duration_s for second in checkpoints):
        raise ValueError("累计伤害的时间点不能晚于固定作战窗。")
    flags = {
        "gun_adds_present": gun_adds_present, "machine_outer_armor": machine_outer_armor, "fin_shield_active": fin_shield_active,
    }
    for key, value in flags.items():
        _validate_argument(key, value, schema[key])

    profiles = [_profile(boss, flags) for boss in _BOSSES]
    scope_multipliers = {
        alias: {
            side: plan.get("scope_damage_multiplier", 1) if applied[side] else 1
            for side, plan in (("A", plan_a), ("B", plan_b))
        } for alias, applied in coverage.items()
    }
    pairs = [
        dict(
            plan, defense=profile["hidden_core_base_defense"],
            physical_reduction_percent=profile["physical_reduction_percent"],
            elemental_resistance_percent=profile["all_damage_reduction_percent"],
            scope_damage_multiplier=scope_multipliers[profile["alias"]][side],
            battle_duration_s=battle_duration_s, battle_checkpoints_s=checkpoints, trials=trials, seed=seed,
        )
        for profile in profiles for side, plan in (("A", plan_a), ("B", plan_b))
    ]
    results = [_compact(result) for result in run_simulation_batches(_simulate_scenario, pairs)]
    left, right = results[::2], results[1::2]
    aggregation = {}
    if aggregate:
        average_a, average_b = _equal_mean(left, battle_duration_s), _equal_mean(right, battle_duration_s)
        # Shared seeds correlate results; the sum of standard errors is conservative.
        se_bound = round(fmean(
            a["battle_window"]["dps_standard_error"] + b["battle_window"]["dps_standard_error"]
            for a, b in zip(left, right, strict=True)
        ), 2) if trials > 1 else None
        aggregation = {"equal_mean": {
            "plan_a": average_a, "plan_b": average_b, **_differences(average_a, average_b),
            "battle_dps_difference_se_upper_bound": se_bound,
            "weights": {boss.alias: 1 / len(_BOSSES) for boss in _BOSSES},
        }}
    return {
        "mode": "终极模拟",
        "round": 15,
        "enemy_set": "隐秘核心",
        "battle_duration_s": battle_duration_s,
        "plans": {"A": plan_a, "B": plan_b},
        "seed": seed,
        "trials_per_plan_per_boss": trials,
        "total_trials": 2 * len(profiles) * trials,
        "target_conditions": flags,
        "bosses": [
            {"boss": profile, "plan_a": a, "plan_b": b, "scope_coverage": coverage[profile["alias"]],
             "scope_applied_multipliers": scope_multipliers[profile["alias"]], **_differences(a, b)}
            for profile, a, b in zip(profiles, left, right, strict=True)
        ],
        **aggregation,
        "scope": [
            "血量为终极模拟第15回合隐秘核心表值。防御与抗性来自对应隐秘核心基础表，未证实的额外防御修正不写入模拟。",
            "固定单体全程在范围内，零秒部署，只开一次 S3。技能外按普通攻击模型，目标生命不下降到切换阶段。"
            "护甲与鳍盾按显式选项固定，铳的条件减伤默认按碎铳之簧始终存活处理。",
            "未建模走位、地块状态、附属敌人、受击区域与登场、减伤或闪避随血量变化。"
            "精准狙击镜只在指定领袖的方案覆盖明确为真时乘入，依据双方中点距离全程大于3格。"
            "可能触及单段30万限制的高面板需另行模拟。",
            "作战窗有未完成试次时，伤害是已知下界，差值留空。",
            *(["六头各占1/6权重。"] if aggregate else []),
        ],
        "sources": [_ENEMY_REPORT, MODE, CLEMENTIA, EROSION, _EQUIPMENT, *(profile["source"] for profile in profiles)],
    }
