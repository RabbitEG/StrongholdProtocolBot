"""Reference formulas for explicit, scoped Arknights combat calculations."""

from math import fsum, isfinite, prod
from urllib.parse import quote

from .battle_clock import BOSS_FPS, NORMAL_FPS


def _source(title: str, revision: int, section: str = "") -> dict:
    url = f"https://prts.wiki/index.php?oldid={revision}"
    if section:
        url += f"#{quote(section)}"
    return {"title": title, "revision": revision, "url": url, "section": section}


ATTRIBUTE_SOURCE = _source("游戏数据基础", 455974, "属性基本公式")
RUNE_SOURCE = _source("游戏数据基础", 455974, "符文运算")
LIMITS_SOURCE = _source("数值范围", 444062)
DAMAGE_SOURCE = _source("游戏数据基础", 455974, "伤害")
ORDER_SOURCE = _source("作战机制", 458414, "伤害及其处理")
HIT_EFFECT_SOURCE = _source("作战机制", 458414, "伤判效果与生命流失")
TERMS_SOURCE = _source("术语释义", 456779, "状态")
ATTACK_INTERVAL_SOURCE = _source("游戏数据基础", 455974, "攻击间隔公式")
NEAREST_SOURCE = _source("就近取整", 455876)
FRAME_REFERENCE = _source("作战机制/sandbox", 331012, "帧对齐机制对攻速的影响")
DODGE_SOURCE = _source("游戏数据基础", 455974, "闪避公式")
DODGE_FORMULA_SOURCE = _source("游戏数据基础/en", 457315, "闪避公式")
BUFF_SOURCE = _source("Buff的持续时间衰减率", 429893)
SKILL_SOURCE = _source("技能", 455956, "技力需求")

# Penetration and hit rate attributes are ratios. Resistance attributes use percentage points.
ATTRIBUTE_LIMITS = {
    "attack": (0, None), "defense": (0, None), "max_hp": (1, None),
    "arts_resistance": (0, 100), "elemental_resistance": (0, 100),
    "impairment_resistance": (0, 100), "attack_speed": (20, None),
    "base_attack_interval": (0, None), "move_speed": (0.1, None),
    "natural_sp_recovery": (0, None), "natural_sp_multiplier": (0, None),
    "natural_hp_recovery": (0, None), "max_hp_recovery_ratio": (0, 1),
    "deployment_cost": (0, None), "redeploy_seconds": (0, None), "block_count": (0, None),
    "physical_penetration_fixed": (0, None), "arts_penetration_fixed": (0, None),
    "physical_penetration_ratio": (0, 1), "arts_penetration_ratio": (0, 1),
    "physical_hitrate": (0, 1), "arts_hitrate": (0, 1), "aggro": (-2, 2),
    "status_duration_multiplier": (0.001, 1000), "impairment_recovery_speed": (0, None),
    "generic": (None, None),
}
DAMAGE_TYPES = ("physical", "arts", "true", "elemental", "impairment", "healing")
INCOMING_KINDS = ("multiplier", "barrier", "shield")
SP_TYPES = ("natural", "on_attack", "on_received_attack", "none")
STACKING_EFFECTS = (
    "inspiration", "fragile", "physical_fragile", "arts_fragile", "elemental_fragile",
    "sanctuary", "anti_air_sanctuary", "weakening", "resistance", "dodge",
)


def _number(description: str, minimum=None, maximum=None) -> dict:
    result = {"type": "number", "description": description}
    if minimum is not None:
        result["minimum"] = minimum
    if maximum is not None:
        result["maximum"] = maximum
    return result


def _array(description: str, items: dict | None = None) -> dict:
    return {"type": "array", "description": description, "items": items or {"type": "number"}, "maxItems": 64}


def _enum(description: str, values) -> dict:
    return {"type": "string", "description": description, "enum": list(values)}


def _tool(name: str, description: str, required: tuple[str, ...], **properties) -> dict:
    return {
        "type": "function", "name": name, "description": description, "strict": False,
        "parameters": {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False},
    }


COMBAT_TOOLS = [
    _tool(
        "calculate_combat_attribute",
        "计算明日方舟战斗面板。分别输入符文、直接加算、直接乘算、最终加算、最终乘算。每项需先按来源确认乘区。",
        ("attribute", "base"),
        attribute=_enum("属性。攻击速度面板基础100，百分比穿透与命中率属性使用0到1，其余抗性用百分数。", ATTRIBUTE_LIMITS),
        base=_number("未套用本次输入符文或修饰器的原始属性。"),
        rune_flat=_array("直接作用于原始属性的关卡符文加法。"),
        rune_multipliers=_array("关卡符文乘数，例如1.3，彼此相乘。"),
        collectible_flat=_array("特殊藏品符文前置加法。"),
        collectible_percent=_array("特殊藏品符文前置百分比，如30代表+30%，彼此相加。"),
        collectible_final_multipliers=_array("特殊藏品符文后置乘数，例如0.7。负值按引擎原值加1转换。"),
        direct_flat=_array("直接加算，整数或小数属性点。"),
        direct_percent=_array("直接乘算的变化百分数，+30%与−40%填[30,-40]。"),
        final_flat=_array("最终加算，例如已经求出的鼓舞值或阿戈尔吞噬加攻。"),
        final_multipliers=_array("实际最终乘数，例如0.6表示剩余60%。负数按引擎原值加1，例如−0.4等同0.6。"),
        minimum_override=_number("确有已知机制覆写下限时填写。"),
        maximum_override=_number("确有已知机制覆写上限时填写。"),
    ),
    _tool(
        "calculate_damage_packet",
        "计算单次物理、法术、真实、元素伤害、损伤或治疗。护盾和屏障只按显式已知的伤判顺序处理。",
        ("damage_type", "attack"),
        damage_type=_enum("伤害分类。impairment 为元素损伤条，elemental 为扣生命值的元素伤害。", DAMAGE_TYPES),
        attack=_number("实际面板攻击力，或该条伤害/治疗用于替代攻击力的其他数值。", 0),
        attack_multiplier=_number("本次攻击或治疗的攻击力倍率。提高至200%填2。", 0),
        attack_multiplier_boosts=_array("已知在本次攻击倍率上独立叠乘的乘数。", {"type": "number", "minimum": 0}),
        added_attack=_number("攻击倍率后、本次防抗计算前的附加攻击值。", 0),
        mitigation_stat=_number("物理传实际防御，法术传实际法抗，元素传元素抗性，损伤传损伤抵抗。无相应抗性也应填0。", 0),
        flat_penetration=_number("本次伤害的固定穿透，物理和法术适用。", 0),
        penetration_percent=_number("本次伤害的百分比穿透，30表示30%，在固定穿透之后。", 0, 100),
        outgoing_multipliers=_array("已核实按顺序在防抗后乘入的倍率。治疗填的是治疗倍率。", {"type": "number", "minimum": 0}),
        incoming_effects=_array(
            "按已核实的伤判顺序输入。相同机制的取最高应在这里之前完成。",
            {
                "type": "object", "properties": {
                    "kind": _enum("multiplier 处理伤害倍率，barrier 处理屏障，shield 以一层护盾挡下本包。", INCOMING_KINDS),
                    "value": _number("倍率乘数、屏障剩余量或护盾层数。", 0),
                },
                "required": ["kind", "value"], "additionalProperties": False,
            },
        ),
    ),
    _tool(
        "calculate_attack_interval",
        "计算攻击冷却与攻速折算。若已指定帧对齐方案，可另算名义帧数。动画、前摇、弹道与实际命中间隔独立。",
        ("base_interval_seconds", "attack_speed"),
        base_interval_seconds=_number("已结算间隔修饰器的基础攻击间隔，秒。", 0),
        attack_speed=_number("已结算的攻速面板（普通基础100）。"),
        boss_round={"type":"boolean", "description":"领袖轮传 true，每战斗秒20帧。普通轮默认30帧。"},
        frame_rounding=_enum("默认只算连续时间。可按情景指定 nearest_even（就近取整、五成双）或 half_up。", ("continuous", "nearest_even", "half_up")),
        minimum_attack_speed_override=_number("已确认会覆写攻速属性下限的情况下指定。公式自身另有10的计算下限。", 0),
    ),
    _tool(
        "calculate_effect_stacking",
        "按单个效果组处理鼓舞、脆弱、庇护、虚弱、抵抗、单独的概率闪避。不同效果的适用条件需先核实。",
        ("effect", "rates_percent"),
        effect=_enum("同组效果种类。", STACKING_EFFECTS),
        rates_percent=_array("有效来源的百分数，例如[34,40]。抵抗可省数值，固定50%。"),
        provider_values=_array("仅鼓舞用，与倍率一一对应的来源当前对应属性。"),
    ),
    _tool(
        "calculate_buff_duration",
        "计算已明确、恒定衰减参数下的Buff名义时长。事件、生效条件或阶段改变必须由来源给出。",
        ("base_duration_seconds",),
        base_duration_seconds=_number("原始计时时长，秒。", 0),
        status_duration_multiplier=_number("若可受状态抵抗，填一减状态抵抗率。如术语抵抗生效填0.5。", 0.001, 1000),
        abnormal_resistance_percent=_number("适用异常抵抗率的最高值。", 0, 100),
        elemental_recovery_speed=_number("仅元素爆发Buff适用的损伤冷却恢复速度。普通速度为1。", 0),
        heavy_mobility_flags=_number("对重量大于3的敌人，生效的浮空/缚地类标记数：0、1或2。", 0, 2),
        slowdown_multiplier=_number("已确认对该效果生效的迟钝乘数。", 0, 1),
    ),
    _tool(
        "calculate_sp_readiness",
        "计算距下一次满足技力门槛的时间或有效回技事件数。使用独立的技力门槛，不将技能消耗、蓄力上限和开技条件混同。",
        ("recovery_type", "required_sp", "current_sp"),
        recovery_type=_enum("自然回复、按攻击回复、按受击回复或无这三种来源。", SP_TYPES),
        required_sp={"type": "integer", "minimum": 0, "description": "技能门槛，例如普通释放所需技力。"},
        current_sp={"type": "integer", "minimum": 0, "description": "实际当前整数技力，包括已结算的初始或额外技力。"},
        natural_ticks_per_second=_number("恒定有效的自然回技冷却速率，默认1次/秒，每次+1 SP。", 0),
        seconds_until_first_tick=_number("已知首个自然回技冷却还剩的秒数。省略按完整一个冷却算。", 0),
        paused_seconds=_number("首个门槛达成之前、自然回技槽暂停的总秒数。", 0),
        sp_per_event={"type": "integer", "minimum": 1, "description": "每次已确认符合攻击/受击回复条件的事件所给技力，默认1。"},
    ),
]


def _clamp(value: float, lower: float | None, upper: float | None) -> float:
    if lower is not None:
        value = max(lower, value)
    if upper is not None:
        value = min(upper, value)
    return value


def _final_product(modifiers) -> float:
    return prod(item + 1 if item < 0 else item for item in modifiers)


def calculate_combat_attribute(
    *, attribute: str, base: float, rune_flat=(), rune_multipliers=(), collectible_flat=(),
    collectible_percent=(), collectible_final_multipliers=(), direct_flat=(), direct_percent=(),
    final_flat=(), final_multipliers=(), minimum_override=None, maximum_override=None,
) -> dict:
    lower, upper = ATTRIBUTE_LIMITS[attribute]
    lower = lower if minimum_override is None else minimum_override
    upper = upper if maximum_override is None else maximum_override
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("属性下限不能高于上限")
    original = (base + fsum(rune_flat)) * prod(rune_multipliers)
    original_with_collectibles = (original + fsum(collectible_flat)) * (1 + fsum(collectible_percent) / 100)
    original_with_collectibles *= _final_product(collectible_final_multipliers)
    after_direct_add = original_with_collectibles + fsum(direct_flat)
    direct_factor = max(0, 1 + fsum(direct_percent) / 100)
    after_direct_multiply = after_direct_add * direct_factor
    after_final_add = after_direct_multiply + fsum(final_flat)
    final_factor = _final_product(final_multipliers)
    unclamped = after_final_add * final_factor
    return {
        "attribute": attribute, "after_stage_runes": original, "original_attribute": original_with_collectibles,
        "after_direct_add": after_direct_add, "direct_factor": direct_factor,
        "after_direct_multiply": after_direct_multiply, "after_final_add": after_final_add,
        "final_factor": final_factor, "before_bounds": unclamped, "value": _clamp(unclamped, lower, upper),
        "bounds": {"minimum": lower, "maximum": upper},
        "scope": "输入各项已经确认乘区及生效。同名筛选和快照时点需要逐项查证。",
        "sources": [RUNE_SOURCE, ATTRIBUTE_SOURCE, LIMITS_SOURCE],
    }


def calculate_damage_packet(
    *, damage_type: str, attack: float, attack_multiplier: float = 1, attack_multiplier_boosts=(),
    added_attack: float = 0, mitigation_stat: float | None = None, flat_penetration: float = 0,
    penetration_percent: float = 0, outgoing_multipliers=(), incoming_effects=(),
) -> dict:
    if damage_type in {"physical", "arts", "elemental", "impairment"} and mitigation_stat is None:
        raise ValueError("请给出目标适用的防御、抗性或抵抗，已知为零时填0")
    if damage_type not in {"physical", "arts"} and (flat_penetration or penetration_percent):
        raise ValueError("本工具的穿透参数仅为物理和法术穿透")
    if damage_type in {"true", "healing"} and mitigation_stat is not None:
        raise ValueError("真实伤害与治疗无需输入目标防御或抗性")
    if damage_type == "impairment" and (attack_multiplier != 1 or attack_multiplier_boosts or added_attack or outgoing_multipliers):
        raise ValueError("损伤请传入机制算出的原始损伤。本公式只结算目标损伤抵抗")
    if damage_type in {"impairment", "healing"} and incoming_effects:
        raise ValueError("此处的伤判效果仅用于扣生命的伤害")
    if damage_type == "healing" and added_attack:
        raise ValueError("治疗基础数值为攻击力乘治疗的攻击力倍率")

    effective_attack_multiplier = attack_multiplier * prod(attack_multiplier_boosts)
    raw = attack * effective_attack_multiplier + added_attack
    effective_mitigation = mitigation_stat
    floor_amount = None
    if damage_type in {"physical", "arts"}:
        effective_mitigation = max(0, (mitigation_stat - flat_penetration) * (1 - penetration_percent / 100))
    if damage_type == "physical":
        floor_amount = raw * 0.05
        after_mitigation = max(floor_amount, raw - effective_mitigation)
    elif damage_type in {"arts", "elemental", "impairment"}:
        floor_amount = raw * 0.05
        after_mitigation = max(floor_amount, raw * (1 - effective_mitigation / 100))
    else:
        after_mitigation = raw

    result = after_mitigation * prod(outgoing_multipliers)
    after_outgoing = result
    applied = []
    outcome = "landed" if result > 0 else "zero"
    for effect in incoming_effects:
        if not result:
            break
        kind, value = effect["kind"], effect["value"]
        trace = {"kind": kind, "value": value, "before": result}
        if kind == "multiplier":
            result *= value
            if not result:
                outcome = "zero"
        elif kind == "barrier":
            absorbed = min(result, value)
            result -= absorbed
            trace["remaining"] = value - absorbed
            if not result:
                outcome = "blocked"
        elif value:
            if int(value) != value:
                raise ValueError("护盾层数必须是整数")
            trace["remaining"] = value - 1
            result = 0
            outcome = "blocked"
        applied.append({**trace, "after": result})
    return {
        "damage_type": damage_type, "attack_multiplier": effective_attack_multiplier, "raw": raw,
        "effective_mitigation_stat": effective_mitigation, "floor_at_mitigation": floor_amount,
        "after_mitigation": after_mitigation, "after_outgoing_multipliers": after_outgoing,
        "incoming_trace": applied, "amount": result, "packet_outcome": outcome,
        "scope": "单包数值。仅按给定时序处理已知伤判，不推定命中、免疫、闪避、反伤、关卡上限、生命变化或后续触发。",
        "sources": [DAMAGE_SOURCE, ORDER_SOURCE, HIT_EFFECT_SOURCE],
    }


def calculate_attack_interval(
    *, base_interval_seconds: float, attack_speed: float, frame_rounding: str = "continuous",
    minimum_attack_speed_override: float | None = None, boss_round: bool = False,
) -> dict:
    minimum = 20 if minimum_attack_speed_override is None else minimum_attack_speed_override
    panel = max(minimum, attack_speed)
    effective = _clamp(panel, 10, 600)
    seconds = base_interval_seconds * 100 / effective
    fps = BOSS_FPS if boss_round else NORMAL_FPS
    frames = seconds * fps
    result = {
        "panel_attack_speed": panel, "cooldown_attack_speed": effective, "cooldown_seconds": seconds,
        "fps": fps, "unrounded_frames_at_1x": frames, "continuous_attack_rate": 1 / seconds if seconds else None,
        "scope": "名义攻击冷却。攻击速度超过600仍可能显示在面板上，攻击冷却计算取600。索敌、动画和弹道另计。",
        "sources": [ATTACK_INTERVAL_SOURCE, LIMITS_SOURCE],
    }
    if frame_rounding != "continuous":
        result["rounding_assumption"] = frame_rounding
        result["estimated_frames_at_1x"] = round(frames) if frame_rounding == "nearest_even" else int(frames + 0.5)
        result["sources"] = [*result["sources"], FRAME_REFERENCE, NEAREST_SOURCE]
    return result


def calculate_effect_stacking(*, effect: str, rates_percent, provider_values=()) -> dict:
    if any(rate < 0 for rate in rates_percent):
        raise ValueError("请输入非负的效果强度百分数")
    if provider_values and effect != "inspiration":
        raise ValueError("只有鼓舞需要来源属性")
    if effect in {"dodge", "sanctuary", "anti_air_sanctuary", "weakening", "resistance"} and any(rate > 100 for rate in rates_percent):
        raise ValueError("概率或减免幅度不能超过100%")
    if effect == "dodge":
        return {
            "effect": effect, "dodge_percent": 100 * (1 - prod(1 - rate / 100 for rate in rates_percent)),
            "scope": "仅多个适用的独立概率闪避，无其他伤判或共享伪随机。",
            "sources": [DODGE_SOURCE, DODGE_FORMULA_SOURCE, HIT_EFFECT_SOURCE],
        }
    if effect == "resistance" and any(rate != 50 for rate in rates_percent):
        raise ValueError("同名术语抵抗固定50%。其他异常抵抗另算")

    strongest = max(rates_percent, default=50 if effect == "resistance" else 0)
    indices = [index for index, rate in enumerate(rates_percent) if rate == strongest]
    result = {"effect": effect, "effective_percent": strongest, "max_indices": indices, "sources": [TERMS_SOURCE]}
    if effect == "inspiration":
        if len(rates_percent) != len(provider_values) or any(value < 0 for value in provider_values):
            raise ValueError("给出与鼓舞倍率一一对应的非负来源属性")
        candidates = [provider_values[index] * strongest / 100 for index in indices]
        distinct = set(candidates)
        result["candidate_final_flat"] = candidates
        result["final_flat"] = (candidates[0] if candidates else 0) if len(distinct) <= 1 else None
        result["scope"] = "同一属性鼓舞按倍率选择。并列倍率若产生不同数值，需确认实际生效来源。"
    elif effect.endswith("fragile"):
        result["incoming_multiplier"] = 1 + strongest / 100
        result["applies_to"] = {
            "fragile": ["physical", "arts", "true"],
            "physical_fragile": ["physical"], "arts_fragile": ["arts"], "elemental_fragile": ["elemental"],
        }[effect]
    elif effect in {"sanctuary", "anti_air_sanctuary"}:
        result["incoming_multiplier"] = 1 - strongest / 100
        result["applies_to"] = ["physical", "arts"]
        if effect == "anti_air_sanctuary":
            result["scope"] = "仅符合飞行单位来源或弹道来源条件。"
    elif effect == "weakening":
        result["final_attack_multiplier"] = 1 - strongest / 100
    else:
        result["status_duration_multiplier"] = 1 - strongest / 100
        result["scope"] = "仅可受术语抵抗的异常状态。层数型状态按单独机制处理。"
    return result


def calculate_buff_duration(
    *, base_duration_seconds: float, status_duration_multiplier: float = 1,
    abnormal_resistance_percent: float = 0, elemental_recovery_speed: float = 1,
    heavy_mobility_flags: int = 0, slowdown_multiplier: float = 1,
) -> dict:
    if heavy_mobility_flags not in (0, 1, 2):
        raise ValueError("适用的浮空和缚地标记个数必须为0、1或2")
    combined_resistance_multiplier = max(0.001, status_duration_multiplier * (1 - abnormal_resistance_percent / 100))
    decay_rate = elemental_recovery_speed * 2**heavy_mobility_flags * slowdown_multiplier / combined_resistance_multiplier
    return {
        "combined_resistance_multiplier": combined_resistance_multiplier, "decay_rate": decay_rate,
        "nominal_duration_seconds": base_duration_seconds / decay_rate if decay_rate else None,
        "timer_stopped": decay_rate == 0,
        "scope": "恒定衰减下的连续时间。实际按帧计时，不同Buff的适用条件、触发间隔和过期优先级需另核对。",
        "sources": [BUFF_SOURCE, LIMITS_SOURCE],
    }


def calculate_sp_readiness(
    *, recovery_type: str, required_sp: int, current_sp: int, natural_ticks_per_second: float = 1,
    seconds_until_first_tick: float | None = None, paused_seconds: float = 0, sp_per_event: int = 1,
) -> dict:
    missing = max(0, required_sp - current_sp)
    result = {
        "missing_sp": missing, "threshold_met_now": missing == 0,
        "nominal_seconds": 0 if not missing else None,
        "qualified_events_needed": 0 if not missing else None,
        "sources": [SKILL_SOURCE],
    }
    if missing and recovery_type == "natural" and natural_ticks_per_second > 0:
        tick_period = 1 / natural_ticks_per_second
        first_tick = tick_period if seconds_until_first_tick is None else seconds_until_first_tick
        result["natural_ticks_needed"] = missing
        result["nominal_seconds"] = first_tick + (missing - 1) * tick_period + paused_seconds
    elif missing and recovery_type in {"on_attack", "on_received_attack"}:
        result["qualified_events_needed"] = (missing + sp_per_event - 1) // sp_per_event
    result["scope"] = "计算满足技力门槛的连续时间或所需有效事件。帧时点、索敌、手动开技和技能特例需另行提供。"
    return result


def _validate(value, schema: dict, field: str) -> None:
    kind = schema["type"]
    if kind in {"number", "integer"}:
        allowed_types = (int,) if kind == "integer" else (int, float)
        if type(value) not in allowed_types or abs(value) > 1e15 or not isfinite(value):
            raise ValueError(f"{field} 必须是有限数值")
        if value < schema.get("minimum", -1e15) or value > schema.get("maximum", 1e15):
            raise ValueError(f"{field} 超出支持的范围")
    elif kind == "boolean":
        if type(value) is not bool:
            raise ValueError(f"{field} 必须为布尔值")
    elif kind == "string":
        if value not in schema["enum"]:
            raise ValueError(f"{field} 的选项无效")
    elif kind == "array":
        if not isinstance(value, list) or len(value) > schema["maxItems"]:
            raise ValueError(f"{field} 需要数组，最多 {schema['maxItems']} 项")
        for item in value:
            _validate(item, schema["items"], field)
    else:
        fields = schema["properties"]
        if not isinstance(value, dict) or value.keys() - fields.keys() or set(schema["required"]) - value.keys():
            raise ValueError(f"{field} 缺少必要参数或含未知参数")
        for key, item in value.items():
            _validate(item, fields[key], key)


_RULES = {
    function.__name__: function for function in (
        calculate_combat_attribute, calculate_damage_packet, calculate_attack_interval,
        calculate_effect_stacking, calculate_buff_duration, calculate_sp_readiness,
    )
}
_PARAMETERS = {tool["name"]: tool["parameters"] for tool in COMBAT_TOOLS}


def run_combat_rule(name: str, arguments: dict) -> dict:
    """Validate a tool call against its published schema and return cited results."""
    if name not in _RULES:
        raise ValueError(f"未知战斗规则工具 {name}")
    _validate(arguments, _PARAMETERS[name], "参数")
    try:
        result = _RULES[name](**arguments)
    except OverflowError as error:
        raise ValueError("计算超出数值范围") from error
    if any(type(value) is float and not isfinite(value) for value in result.values()):
        raise ValueError("计算超出数值范围")
    return result
