"""Analytical comparison of three secondary-covenant loadouts."""

from decimal import Decimal
import json
from math import fsum, isfinite
import re

from .battle_inputs import BattleInputs
from .battle_scope import layer_turns
from .calculator import RULESET
from .combat_rules import calculate_combat_attribute, calculate_damage_packet
from .covenants import evaluate_covenant
from .equipment_rules import EQUIPMENT_SOURCE, HELP_SOURCE, evaluate_equipment
from .question_edits import layer_delta, member_counts
from .round15_bosses import lookup_round15_bosses


_ICE = "谢拉格不融冰"
_HAMMER = "维式重锤"
_FORM = "变形同构体"
_LAYER_SWEEP = (50, 100, 200)
_COLD_SWEEP = tuple(Decimal(value) for value in ("0", "0.25", "0.5", "0.75", "0.8", "1"))
_ICE_ROLL_EXAMPLES = (3, 5, 6, 7, 10, 11)
_ONE = Decimal(1)


CONVERSION_ANALYSIS_TOOL = {
    "type": "function",
    "name": "compare_secondary_conversion",
    "description": (
        "比较同一主C不转职、转谢拉格、转维多利亚的解析收益与寒冷伤害覆盖临界。"
        "附带示例不能作为干员技能或面板默认值。已知单次攻击参数时用hit_profile重算重锤。"
        "不知道寒冷占比时省略，工具返回区间、扫描及单件不融冰的触发算例。仅给同口径的条件结果。"
    ),
    "strict": False,
    "parameters": {
        "type": "object",
        "properties": {
            "primary_members": {"type": "integer", "minimum": 0, "maximum": 24},
            "primary_layers": {"type": "integer", "minimum": 0, "maximum": 10000},
            "kjerag_members": {"type": "integer", "minimum": 0, "maximum": 24},
            "victoria_members": {"type": "integer", "minimum": 0, "maximum": 24},
            "kjerag_layers": {"type": "integer", "minimum": 0, "maximum": 10000},
            "victoria_layers": {"type": "integer", "minimum": 0, "maximum": 10000},
            "kjerag_member": {"type": "boolean", "description": "该方案主C具有谢拉格盟约。"},
            "victoria_member": {"type": "boolean", "description": "该方案主C具有维多利亚盟约。"},
            "victoria_equipped": {"type": "boolean", "description": "维方案主C实际携带生效装备。"},
            "deployment_limit": {"type": "integer", "minimum": 1, "maximum": 24},
            "kjerag_partner_quality": {"type": "string", "enum": ["基础", "进阶"]},
            "victoria_partner_quality": {"type": "string", "enum": ["基础", "进阶"]},
            "cold_damage_share": {
                "type": "number", "minimum": 0, "maximum": 1,
                "description": "寒冷或冻结期间命中的可受益伤害占比，按施加该副盟约增伤前的伤害加权。",
            },
            "eligible_damage_share": {
                "type": "number", "minimum": 0, "maximum": 1,
                "description": "可受两种副盟约基础倍率影响的同口径伤害占比。默认比较该伤害分量。",
            },
            "baseline_damage": {
                "type": "number", "minimum": 0, "maximum": 10**15,
                "description": "相同目标和窗口下，不转职的已算或实测累计伤害。与单次攻击的hit_profile互斥。",
            },
            "hit_profile": {
                "type": "object", "description": "按已知原始攻击和防抗比较一击。默认把重锤加进攻击力。",
                "properties": {
                    "base_attack": {"type": "number", "minimum": 1, "maximum": 10**8},
                    "attack_bonus_percent": {"type": "number", "minimum": -99, "maximum": 10000,
                                             "description": "基线已有的攻击加算百分数，重锤另计。"},
                    "damage_type": {"type": "string", "enum": ["physical", "arts"]},
                    "mitigation_stat": {"type": "number", "minimum": 0, "maximum": 10**8},
                    "attack_multiplier": {"type": "number", "minimum": 0.01, "maximum": 100},
                },
                "required": ["base_attack", "damage_type", "mitigation_stat"],
                "additionalProperties": False,
            },
            "kjerag_output_multiplier": {
                "type": "number", "minimum": 0, "maximum": 100,
                "description": "除谢拉格基础伤害倍率外，该换装对同口径伤害的实测或题设倍率。",
            },
            "victoria_output_multiplier": {
                "type": "number", "minimum": 0, "maximum": 100,
                "description": "除维多利亚基础伤害倍率外的已知换装实伤倍率。填值时用该值，避免再重复计算重锤。",
            },
        },
        "additionalProperties": False,
    },
}


def _check_range(value: int | float, key: str, maximum: int, *, integer: bool = False) -> None:
    accepted = (int,) if integer else (int, float)
    if type(value) not in accepted or not 0 <= value <= maximum or not isfinite(value):
        raise ValueError(f"{key} 需为 0 至 {maximum} 内的{'整数' if integer else '数值'}。")


def _value(value: Decimal) -> float:
    return float(round(value, 8))


def _crossover(calm: Decimal, cold: Decimal, victoria: Decimal) -> dict:
    if cold < victoria:
        status = "victoria_always_higher"
    elif calm > victoria:
        status = "kjerag_always_higher"
    elif calm == cold:
        status = "tie_all"
    else:
        share = (victoria - calm) / (cold - calm)
        status = "tie_at_zero" if share == 0 else "tie_at_one" if share == 1 else "threshold"
        return {"status": status, "cold_damage_share": _value(share)}
    return {"status": status, "cold_damage_share": None}


def _modeled_case(name: str, title: str, lower: Decimal, upper: Decimal, estimate: Decimal | None,
                  baseline_damage: Decimal | None) -> dict:
    row = {
        "id": name,
        "label": title,
        "multiplier": _value(estimate) if estimate is not None else None,
        "bounds": {"min": _value(lower), "max": _value(upper)},
        "relative_gain_pct": _value((estimate - 1) * 100) if estimate is not None else None,
    }
    if baseline_damage is not None:
        row["damage"] = _value(estimate * baseline_damage) if estimate is not None else None
        row["damage_bounds"] = {"min": _value(lower * baseline_damage), "max": _value(upper * baseline_damage)}
    return row


def _conversion(partner: str, quality: str) -> dict:
    equipment = evaluate_equipment(
        wearer_covenants=["叙拉古"], equipped=[{"name": _FORM}, {"name": partner, "quality": quality}],
    )
    return {
        "gear": equipment["equipped"],
        "slots_used": equipment["slots_used"],
        "weapon_effect_parameters": equipment["item_effects"][1]["verified_terms"],
        "wearer_covenants_after_conversion": equipment["conversion"]["covenants_after_equipping"],
        "adds_covenant": equipment["conversion"]["granted_covenant"],
    }


def _hit_damage_pair(
    *, base_attack: float, attack_bonus_percent: float, damage_type: str, mitigation_stat: float,
    hit_weights: tuple[tuple[float, float], ...], hammer_bonus: int,
) -> tuple[float, float, Decimal, Decimal]:
    panels = [calculate_combat_attribute(
        attribute="attack", base=base_attack, direct_percent=[attack_bonus_percent, added],
    )["value"] for added in (0, hammer_bonus)]
    damages = []
    for panel in panels:
        amount = fsum(weight * calculate_damage_packet(
            damage_type=damage_type, attack=panel, attack_multiplier=multiplier, mitigation_stat=mitigation_stat,
        )["amount"] for weight, multiplier in hit_weights)
        damages.append(Decimal(str(amount)))
    return panels[0], panels[1], damages[0], damages[1]


def _attack_profile(profile: dict, hammer_bonus: int) -> tuple[dict, Decimal, Decimal]:
    required = {"base_attack", "damage_type", "mitigation_stat"}
    allowed = required | {"attack_bonus_percent", "attack_multiplier"}
    if not isinstance(profile, dict) or not required <= profile.keys() or profile.keys() - allowed:
        raise ValueError("hit_profile 需要原始攻击、伤害类别和目标防抗。")
    base_attack = profile["base_attack"]
    damage_type = profile["damage_type"]
    mitigation_stat = profile["mitigation_stat"]
    bonus = profile.get("attack_bonus_percent", 0)
    multiplier = profile.get("attack_multiplier", 1)
    if damage_type not in ("physical", "arts"):
        raise ValueError("hit_profile 只接受物理或法术伤害。")
    _check_range(base_attack, "base_attack", 10**8)
    _check_range(mitigation_stat, "mitigation_stat", 100 if damage_type == "arts" else 10**8)
    _check_range(multiplier, "attack_multiplier", 100)
    if base_attack < 1 or multiplier < 0.01 or type(bonus) not in (int, float) or not -99 <= bonus <= 10000:
        raise ValueError("hit_profile 输入的攻击、倍率或加算超出范围。")
    base_panel, vic_panel, before, after = _hit_damage_pair(
        base_attack=base_attack, attack_bonus_percent=bonus, damage_type=damage_type, mitigation_stat=mitigation_stat,
        hit_weights=((1, multiplier),), hammer_bonus=hammer_bonus,
    )
    return {
        **profile,
        "baseline_attack": base_panel,
        "victoria_attack": vic_panel,
        "victoria_attack_percent_add": hammer_bonus,
        "baseline_hit_damage": _value(before),
        "victoria_hit_damage_before_covenant": _value(after),
    }, before, after


def _worked_examples(
    calm: Decimal, cold: Decimal, victoria: Decimal, scenario: dict,
    share: Decimal, hammer_bonus: int,
) -> tuple[dict, dict]:
    target = next(boss for boss in lookup_round15_bosses()["bosses"] if boss["alias"] == "胄")
    primary_layers = 300 if scenario["primary_layers"] is None else scenario["primary_layers"]
    defense = target["hidden_core_base_defense"]
    resistance = target["hidden_core_base_arts_resistance"]
    examples = (
        # Elite roster rev 456741, R7 Bellone rev 446394, R7 Lappland rev 446481.
        # Zero Assault for Bellone. Lappland uses a normal S2 drone hit after ramping to 110%.
        ("贝洛内三技能单次平均伤害", "physical", defense, 140 + primary_layers // 2 * 2, ((0.6, 1), (0.4, 1.5))),
        ("荒芜拉普兰德二技能叠满后，浮游单元单次伤害", "arts", resistance, 80, ((1, 1.1),)),
    )
    rows = []
    for label, damage_type, mitigation, bonus, weights in examples:
        base_panel, vic_panel, base, hammer = _hit_damage_pair(
            base_attack=1000, attack_bonus_percent=bonus, damage_type=damage_type, mitigation_stat=mitigation,
            hit_weights=weights, hammer_bonus=hammer_bonus,
        )
        victoria_damage = hammer * victoria
        crossover = _crossover(calm, cold, victoria_damage / base)
        coverage = {
            _value(sample): _value(base * (calm + (cold - calm) * sample))
            for sample in (Decimal(0), share, _ONE)
        }
        if (crossing_share := crossover["cold_damage_share"]) is not None:
            coverage[crossing_share] = _value(victoria_damage)
        rows.append({
            "label": label,
            "baseline_attack": base_panel,
            "victoria_attack": vic_panel,
            "victoria_attack_percent_add": hammer_bonus,
            "damage": {
                "no_conversion": _value(base),
                "kjerag": _value(base * (calm + (cold - calm) * share)),
                "victoria": _value(victoria_damage),
            },
            "crossover": crossover,
            "coverage": [
                {"cold_damage_share": sample, "kjerag_damage": damage, "victoria_damage": _value(victoria_damage)}
                for sample, damage in sorted(coverage.items())
            ],
        })
    return {
        "primary_layers": primary_layers,
        "cold_damage_share": _value(share),
        "conditions": (
            f"叙拉古 {scenario['primary_members']} 人、{primary_layers} 层，"
            f"谢拉格 {scenario['kjerag_members']} 人、{scenario['kjerag_layers']} 层，"
            f"维多利亚 {scenario['victoria_members']} 人、{scenario['victoria_layers']} 层。"
            "干员均为精锐，基础攻击力设为 1,000，贝洛内的突袭设为 0 层。"
            f"目标为隐秘核心·胄，防御力 {defense:,}，法术抗性 {resistance}。"
            f"只比较副盟约能提高的单次伤害。维多利亚方案已计入维式重锤的 +{hammer_bonus}% 攻击力。"
            "占比按寒冷或冻结期间打出的可受益基准伤害计算。叙拉古六人效果的真实伤害、命中时段和被替换的装备需另算。"
        ),
        "rows": rows,
    }, target["source"]


def compare_secondary_conversion(
    *,
    primary_members: int = 6,
    primary_layers: int | None = None,
    kjerag_members: int = 3,
    victoria_members: int = 3,
    kjerag_layers: int = 100,
    victoria_layers: int = 100,
    kjerag_member: bool = True,
    victoria_member: bool = True,
    victoria_equipped: bool = True,
    deployment_limit: int | None = None,
    kjerag_partner_quality: str = "基础",
    victoria_partner_quality: str = "基础",
    cold_damage_share: float | None = None,
    eligible_damage_share: float = 1.0,
    baseline_damage: float | None = None,
    kjerag_output_multiplier: float = 1.0,
    victoria_output_multiplier: float | None = None,
    hit_profile: dict | None = None,
) -> dict:
    """Compare eligible damage under one shared roster and damage scope assumption."""
    for key, number in (("primary_members", primary_members), ("kjerag_members", kjerag_members),
                        ("victoria_members", victoria_members)):
        _check_range(number, key, 24, integer=True)
    if deployment_limit is not None:
        _check_range(deployment_limit, "deployment_limit", 24, integer=True)
        if deployment_limit == 0:
            raise ValueError("deployment_limit 必须大于 0。")
    for key, number in (("primary_layers", primary_layers), ("kjerag_layers", kjerag_layers),
                        ("victoria_layers", victoria_layers)):
        if number is not None or key != "primary_layers":
            _check_range(number, key, 10000, integer=True)
    for key, number, maximum in (
        ("cold_damage_share", cold_damage_share, 1),
        ("eligible_damage_share", eligible_damage_share, 1),
        ("baseline_damage", baseline_damage, 10**15),
        ("kjerag_output_multiplier", kjerag_output_multiplier, 100),
        ("victoria_output_multiplier", victoria_output_multiplier, 100),
    ):
        if number is not None or key not in ("cold_damage_share", "baseline_damage", "victoria_output_multiplier"):
            _check_range(number, key, maximum)
    if any(type(flag) is not bool for flag in (kjerag_member, victoria_member, victoria_equipped)):
        raise ValueError("盟约归属与装备是否生效需要布尔值。")
    if any(quality not in ("基础", "进阶") for quality in (kjerag_partner_quality, victoria_partner_quality)):
        raise ValueError("搭档装备品质应为基础或进阶。")

    primary = evaluate_covenant(covenant="叙拉古", layers=primary_layers or 0, member_count=primary_members)
    kjerag = evaluate_covenant(covenant="谢拉格", layers=kjerag_layers, member_count=kjerag_members)
    victoria = evaluate_covenant(covenant="维多利亚", layers=victoria_layers, member_count=victoria_members)
    kjerag_active = bool(kjerag["activation_met"] and kjerag_member)
    victoria_active = bool(victoria["activation_met"] and victoria_member and victoria_equipped)
    eligible_share = Decimal(str(eligible_damage_share))
    k_loadout = Decimal(str(kjerag_output_multiplier))
    v_loadout = _ONE if victoria_output_multiplier is None else Decimal(str(victoria_output_multiplier))
    base_damage = Decimal(str(baseline_damage)) if baseline_damage is not None else None
    victoria_equipment = _conversion(_HAMMER, victoria_partner_quality)
    hammer_bonus = victoria_equipment["weapon_effect_parameters"]["attack_percent_add"] if victoria_equipped else 0
    profile_result = None
    if hit_profile is not None:
        if baseline_damage is not None or eligible_damage_share != 1:
            raise ValueError("hit_profile 计算单次适用伤害，累计伤害或混合伤害请单独建模。")
        modeled_bonus = hammer_bonus if victoria_output_multiplier is None else 0
        profile_result, base_damage, hammer_damage = _attack_profile(hit_profile, modeled_bonus)
        if victoria_output_multiplier is None:
            v_loadout = hammer_damage / base_damage
        profile_result["victoria_output_multiplier_provided"] = victoria_output_multiplier is not None

    def secondary_factors(kjerag_rules: dict, victoria_rules: dict) -> tuple[Decimal, Decimal, Decimal]:
        k = kjerag_rules["base"]
        v = victoria_rules["base"]
        calm_pct = Decimal(str(k["damage_multiplier_percent"])) if kjerag_active else Decimal(100)
        cold_pct = Decimal(str(k["damage_multiplier_against_cold_or_frozen_percent"])) if kjerag_active else Decimal(100)
        vic_pct = Decimal(str(v["damage_multiplier_with_equipment_percent"])) if victoria_active else Decimal(100)
        return (
            k_loadout * (1 + eligible_share * (calm_pct / 100 - 1)),
            k_loadout * (1 + eligible_share * (cold_pct / 100 - 1)),
            v_loadout * (1 + eligible_share * (vic_pct / 100 - 1)),
        )

    calm, cold, equipped = secondary_factors(kjerag, victoria)
    kjerag_equipment = _conversion(_ICE, kjerag_partner_quality)
    ice = kjerag_equipment["weapon_effect_parameters"]
    miss_probability = 1 - Decimal(ice["cold_on_damage_nominal_chance_pct"]) / 100
    known_share = Decimal(str(cold_damage_share)) if cold_damage_share is not None else None
    k_estimate = calm + (cold - calm) * known_share if known_share is not None else (calm if calm == cold else None)
    coverage_points = sorted(set(_COLD_SWEEP) | ({known_share} if known_share is not None else set()))
    level_points = dict.fromkeys(
        [(level, victoria_layers) for level in _LAYER_SWEEP]
        + [(kjerag_layers, level) for level in _LAYER_SWEEP]
    )
    layer_results = []
    for k_layers, v_layers in level_points:
        if (k_layers, v_layers) == (kjerag_layers, victoria_layers):
            continue
        new_k = evaluate_covenant(covenant="谢拉格", layers=k_layers)
        new_v = evaluate_covenant(covenant="维多利亚", layers=v_layers)
        layer_results.append({
            "kjerag_layers": k_layers, "victoria_layers": v_layers,
            **_crossover(*secondary_factors(new_k, new_v)),
        })
    slots = {
        "kjerag": primary_members + kjerag_members - int(primary_members > 0 and kjerag_members > 0 and kjerag_member),
        "victoria": primary_members + victoria_members - int(
            primary_members > 0 and victoria_members > 0 and victoria_member and victoria_equipped
        ),
    }
    result = {
        "method": "analytical_same_damage_scope",
        "ruleset": RULESET,
        "scenario": {
            "primary": "叙拉古", "primary_members": primary_members, "primary_layers": primary_layers,
            "primary_six_active": primary["threshold"]["met"],
            "kjerag_members": kjerag_members, "kjerag_layers": kjerag_layers,
            "kjerag_member": kjerag_member, "kjerag_bonus_active": kjerag_active,
            "kjerag_cold_wave_active": kjerag["threshold"]["met"],
            "victoria_members": victoria_members, "victoria_layers": victoria_layers,
            "victoria_member": victoria_member, "victoria_equipped": victoria_equipped, "victoria_bonus_active": victoria_active,
            "eligible_damage_share": eligible_damage_share, "cold_damage_share": cold_damage_share,
        },
        "equipment": {
            "kjerag": kjerag_equipment,
            "victoria": victoria_equipment,
            "equipment_effects_and_opportunity_cost": {
                "kjerag": kjerag_output_multiplier, "victoria": _value(v_loadout),
                "note": "单次攻击模型按面板和防抗算重锤。显式给出换装倍率时直接用该倍率。"
                        "缺实伤输入时，通用倍率只显示副盟约，默认干员算例另计重锤。",
            },
        },
        "roster_constraints": {
            "slots_if_only_carry_overlaps": slots,
            "deployment_limit": deployment_limit,
            "fits_if_only_carry_overlaps": None if deployment_limit is None else {
                side: count <= deployment_limit for side, count in slots.items()
            },
            "given_activation_counts_assumed": True,
        },
        "modeled_cases": [
            _modeled_case("no_conversion", "不转职", _ONE, _ONE, _ONE, base_damage),
            _modeled_case("kjerag", "转谢拉格", calm, cold, k_estimate, base_damage),
            _modeled_case("victoria", "转维多利亚", equipped, equipped, equipped, base_damage),
        ],
        "crossover": _crossover(calm, cold, equipped),
        "sensitivity": {
            "coverage": [
                {"cold_damage_share": _value(share), "kjerag_multiplier": _value(calm + (cold - calm) * share),
                 "victoria_multiplier": _value(equipped)}
                for share in coverage_points
            ],
            "layers": layer_results,
            "ice_hit_window": {
                "nominal_duration_s": ice["cold_seconds"],
                "scope": "假设单件不融冰、目标可受寒冷且不进入冻结，没有其他挂冷来源。"
                         "按本次伤害结算前的状态估算，前窗内每次有效伤害独立判定。"
                         "样例表示至少一次触发的概率。整场伤害覆盖需用实际命中时序与伤害权重。",
                "examples": [
                    {"prior_eligible_rolls": rolls, "chance_of_cold_at_hit": _value(1 - miss_probability ** rolls)}
                    for rolls in _ICE_ROLL_EXAMPLES
                ],
            },
        },
        "assumptions": [
            "同一主C、敌人、时间窗及可受两种盟约基础倍率增益的伤害范围。寒冷覆盖按受益伤害加权。",
            "副盟约人数为转职后的给定人数。转职需要变形同构体和搭档装备两个槽，并保留叙拉古。",
            "对每个方案只比较适用伤害倍率，出手、属性结算与换装收益由输入控制。",
        ],
        "limitations": [
            "此比较是解析算例。缺实测基线、岗位装备代价或队伍输出时，无法得出完整Boss战绝对伤害或阵容净收益。",
            "三谢拉格未开启六人寒冷波。寒冷覆盖需由装备、干员或其他实战来源建立。",
            "未仿真主C技能轴、敌人寒冷抗性、谢拉格不融冰触发覆盖、叙拉古共享伪随机计数器、单段限伤或六维按装备加攻。",
            "只有主C两属的站位人数是条件计算。实际落位、可用装备、其他双盟约干员及格位需核验。",
        ],
        "sources": [*kjerag["sources"], EQUIPMENT_SOURCE, HELP_SOURCE],
    }
    if known_share is not None and base_damage != 0:
        result["damage_share_margin"] = _margin(k_estimate, equipped)
    if profile_result is not None:
        result["hit_profile"] = profile_result
    elif baseline_damage is None and victoria_output_multiplier is None and kjerag_output_multiplier == eligible_damage_share == 1:
        worked, source = _worked_examples(
            calm, cold, equipped, result["scenario"],
            Decimal("0.8") if known_share is None else known_share, hammer_bonus,
        )
        result["worked_examples"] = worked
        result["sources"].append(source)
    return result


_LAYER_KEYS = {"叙拉古": "primary_layers", "谢拉格": "kjerag_layers", "维多利亚": "victoria_layers"}


def requested_conversion_layers(question, previous_questions=()):
    return _conversion_inputs(question, previous_questions)[0]


def _conversion_inputs(question, previous_questions):
    """Merge explicit player inputs from the selected question chain, never answer or preview text."""
    layers, members = {}, {}
    for text in layer_turns(question, previous_questions, secondary=("谢拉格", "维多利亚")):
        if reset := re.fullmatch(r"取消(.+?)层数", text):
            layers.pop(reset[1], None)
            continue
        delta = layer_delta(text)
        if delta:
            value = delta.apply(layers.pop(delta.name, None))
            if value is not None:
                layers[delta.name] = value
            continue
        if re.search(r"(?<!不)(?<!别)(?<!没)(?:层数|条件|设定|数据).{0,6}(?:清空|重置|不用了|恢复默认)", text):
            layers.clear()
            members.clear()
        # “只剩2谢” gives a total, not a tier. A bare 三谢/六谢 keeps its usual tier meaning.
        counted = re.sub(r"(只有|仅有|只剩|一共|恰好|刚好)([零一二两三四五六七八九0-9])([谢维叙])(?=[，,。？！?!]|呢|吗|$)",
                         lambda m: m[1]+m[2]+"名"+{"谢":"谢拉格","维":"维多利亚","叙":"叙拉古"}[m[3]], text)
        counts = {name: count for name, count in member_counts(counted).items() if name in _LAYER_KEYS}
        for name, count in counts.items():
            if count is None:
                members.pop(name, None)
            else:
                members[name] = count
        if counts and not re.search(r"层|扫描|范围|多档", re.sub(r"层数(?:不变|照旧|沿用)", "", text)):
            continue
        current = _literal_layers(re.sub(r"([叙谢维])(?:还是|仍是|仍为)(?=\d+层)", r"\1", text))
        if not current and re.search(r"层|叙拉古|谢拉格|维多利亚|[叙谢维]\s*\d|\d{2,}\s*[叙谢维]", text):
            # A new range or unresolved change must not inherit the old point.
            layers.clear()
        layers.update(current)
    return layers, members


def _literal_layers(question):
    text = re.sub(r"\s+", "", question)
    if "层" not in text or re.search(
        r"取消|排除|忽略|不(?:要|是|按|用|算|取|看|带|考虑)|暂不|原来|之前|上次|原先|假如|"
        r"扫描|范围|每层|多档|分别|不同层|左右|以上|以下|至少|至多|超过|不到|"
        r"\d+层?(?:[/／、,，~～至到–—-]|和|与|或|还是|对比|变成?)\d+层|\d+层[+＋]",
        text,
    ):
        return {}
    explicit = {int(x) for x in re.findall(r"(?<![\d.])([0-9]{1,5})层", text)}
    if not explicit:
        return {}
    parsed = BattleInputs.parse(text.replace("改到", "改成").replace("、", "，")).layers
    layers = {name: parsed[name][0] for name in _LAYER_KEYS if name in parsed}
    # Extra values may be an unnamed second sample, or an edit to a different unit.
    return layers if set(layers.values()) == explicit else {}


_COLD = r"(?:寒冷|冻结|挂冷)"
_PORTION = r"(?<![\d.\-负])(?:一半|半数|[一二两三四五六七八九十1-9]成(?:半|[一二三四五六七八九1-9])?|(?:100|\d{1,2})(?:\.\d+)?[%％])"
_RATIO_CHANGE = re.compile(r"寒冷|冻结|挂冷|占比|基准伤害|全程.*冷|谢拉格|维多利亚|转[谢维]|[叙谢维]\d+层|"
                           r"[一二两三四五六七八九十\d]+[人位名谢维叙层]|可受益伤害|命中次数|(?:改成|改为)" + _PORTION)
_NEW_SCOPE = re.compile(r"另问|新问题|换一题|不沿用|取消前提|重置|整场|全场|总伤|实战|全队|领袖伤害|攻击轴|"
                        r"装备.{0,6}(?:也算|不再抵消|不抵消)|改算面板|计入重锤|算上重锤|实测|模拟|刷谁|商店|换局|"
                        r"(?:没|未|不)(?:有)?(?:加入|属于|是.{0,5}成员|吃到盟约)|换阵容|不同的阵容")


def _fraction(token):
    if token in ("一半", "半数"):
        return 0.5
    if token.endswith(("%", "％")):
        return float(Decimal(token[:-1]) / 100)
    parts = token.replace("两", "二").translate(str.maketrans("一二三四五六七八九", "123456789"))
    whole, tail = parts.replace("十", "10").split("成")
    return (10 * int(whole) + int(tail.replace("半", "5") or 0)) / 100


def _ratio_conditions(question, previous):
    """For a pure multiplier comparison only. Never infer damage share from uptime."""
    from .decision_flow import conversion_ratio
    if not re.search(r"倍率|基准伤害|抵消", "".join((*previous,question))):
        return {}
    if previous and not (conversion_ratio(question) or _RATIO_CHANGE.search(question)):
        return {}
    turns = layer_turns(question, previous, secondary=("谢拉格", "维多利亚"))
    first = next((i for i,t in enumerate(turns) if conversion_ratio(t)), None)
    if first is None:
        return {}
    turns = ["".join(t.split()) for t in turns[first:]]
    if any(_NEW_SCOPE.search(t) or re.search(r"[位名人](?:谢拉格|叙拉古|维多利亚)?(?:和|与|或|还是|对比|、)[一二两三四五六七八九\d]+[位人名]", t)
           or len(re.findall(_PORTION, t)) > 1 and re.search(r"各算|分别|到|至|之间|还是|和|对比|、", t)
           for t in turns):
        return {}
    text = "。".join(turns)
    if not re.search(r"只(?:看|比较?|算)(?:两边|副)?(?:盟约|转职)?(?:伤害|增伤)?倍率|纯倍率|装备.{0,8}抵消", text):
        return {}
    args = dict(kjerag_output_multiplier=1, victoria_output_multiplier=1, kjerag_member=True, victoria_member=True)
    for turn in turns:
        if re.search(r"不带装备|未装备|没(?:有)?装备|卸下装备", turn):
            args["victoria_equipped"] = False
        elif re.search(r"已(?:经)?装备|有装备|带了装备", turn):
            args["victoria_equipped"] = True
        if re.search(r"各段都|每段都|全(?:部|都)能吃|全(?:部)?伤害都", turn):
            args["eligible_damage_share"] = 1
        if re.search(r"部分|不能吃|吃不到|只有.{0,6}(?:受益|能吃)", turn):
            args.pop("eligible_damage_share", None)
        if eligible := re.search(r"可受益伤害(?:占比)?(?:只有|为|有|占|改成|改为)" + "(" + _PORTION + ")", turn):
            if 0 <= (fraction := _fraction(eligible[1])) <= 1:
                args["eligible_damage_share"] = fraction
        shares = set()
        if (correction := re.fullmatch(r"(?:改成|改为)(" + _PORTION + r")(?:呢|吗)?[。?？]?", turn)):
            if "cold_damage_share" in args:
                shares.add(_fraction(correction[1]))
        if re.search(r"全程(?:都)?(?:不冷|不寒冷|没有寒冷|无寒冷|不挂冷)", turn):
            shares.add(0)
        if re.search(r"(?<!不)(?<!非)(?<!不是)全程(?:都|保持|处于)?"+_COLD, turn):
            shares.add(1)
        if re.search(r"时间占|持续时间|命中次数|按次数|按时间|时间覆盖|覆盖时间|未知|不确定|不清楚|各算|分别算|不是全程|非全程|不能全程", turn):
            args.pop("cold_damage_share", None)
            continue
        for part in re.split("[,，。；;？！?!]", turn):
            if not (re.search(_COLD,part) and re.search(r"基准伤害|伤害占比",part)):
                continue
            if re.search(r"至少|最多|大约|左右|不到|不是|超过|不超过|原来|以前|之前|少于|高于", part):
                args.pop("cold_damage_share", None)
                continue
            shares.update(_fraction(m[0]) for m in re.finditer(_PORTION, part))
        if len(shares) == 1 and 0 <= min(shares) <= 1:
            args["cold_damage_share"] = shares.pop()
        elif shares or (re.search(_COLD, turn) and (re.search(_PORTION, turn) or re.search(r"[%％成]", turn))):
            args.pop("cold_damage_share", None)
    return args


def _margin(kjerag, victoria):
    if kjerag is None or kjerag == victoria:
        return ""
    high, low = sorted((kjerag, victoria), reverse=True)
    if low <= 0:
        return ""
    winner, other = ("谢拉格", "维多利亚") if kjerag > victoria else ("维多利亚", "谢拉格")
    amount = high / low - 1
    margin = f"{amount:.2%}" if amount >= Decimal("0.00005") else "不到 0.01%"
    return f"按该占比，转{winner}比转{other}高 {margin}。"


class ConversionTrials:
    """Track whole layer combinations. A sensitivity point is not a full comparison table."""

    def __init__(self, question, previous_questions=()):
        self.requested, self.members = _conversion_inputs(question, previous_questions)
        self.conditions = _ratio_conditions(question, previous_questions)
        self.condition_gap = False
        self.observed = []
        self.matched = False

    def arguments(self):
        if not self.conditions:
            return {}
        args = dict(self.conditions)
        args.update({_LAYER_KEYS[n]: x for n,x in self.requested.items()})
        args.update({_LAYER_KEYS[n].replace("_layers", "_members"): c.number for n,c in self.members.items()})
        return args

    def bind(self, raw):
        """Fill omissions for this comparison only. Preserve explicit trials."""
        try:
            args = json.loads(raw)
        except (TypeError, ValueError):
            return raw
        if not self.conditions or not isinstance(args, dict) or args.get("hit_profile"):
            return raw
        return json.dumps({**self.arguments(), **args},ensure_ascii=False)

    def guide(self):
        if not self.conditions:
            return ""
        return ("按玩家本次条件用 compare_secondary_conversion 核对 " + json.dumps(self.arguments(),ensure_ascii=False)
                + "。人数简写只约束激活档位。占比按增益前可受益伤害加权，时间或命中次数不能替代。"
                  "未给伤害占比时列范围和持平条件。只比倍率，不另套干员面板示例。")

    def _condition_match(self, result):
        if not self.conditions:
            return True
        if result.get("worked_examples") or result.get("hit_profile"):
            return False
        if "cold_damage_share" not in self.conditions and result["scenario"]["cold_damage_share"] is not None:
            return False
        gear = result["equipment"]["equipment_effects_and_opportunity_cost"]
        measured = dict(result["scenario"], kjerag_output_multiplier=gear["kjerag"],
                        victoria_output_multiplier=gear["victoria"])
        return all(measured.get(k) == v for k,v in self.conditions.items())

    def observe(self, result):
        """Return whether this table matches the current input, or None if it can't be checked."""
        if not (self.requested or self.members or self.conditions) or result.get("method") != "analytical_same_damage_scope" or result.get("error"):
            return None
        scenario = result["scenario"]
        worked = result.get("worked_examples", {})
        values = {name: worked.get(key, scenario.get(key)) for name, key in _LAYER_KEYS.items()
                  if name in self.requested}
        counts = {name: scenario.get(_LAYER_KEYS[name].replace("_layers", "_members")) for name in self.members}
        if not self._condition_match(result):
            self.condition_gap = True
            return False
        if values == self.requested and all(request.matches(counts[name]) for name, request in self.members.items()):
            self.matched = True
            return True
        if None in values.values() or None in counts.values():
            return None
        if (values, counts) not in self.observed:
            self.observed.append((values, counts))
        return False

    def note(self):
        if not self.matched and self.condition_gap:
            return "当前计算的占比、装备或适用条件与本题不符。" + self.guide()
        if self.matched or not self.observed:
            return ""

        def describe(levels, counts):
            parts = [f"{name} {level} 层" for name, level in levels.items()]
            parts.extend(f"{name} {n} 人" for name, n in counts.items())
            return "、".join(parts)

        expected = describe(self.requested, {n: c.number for n, c in self.members.items()})
        actual = "或".join(describe(*row) for row in self.observed[:3])
        if len(self.observed) > 3:
            actual += f"等 {len(self.observed)} 组"
        return f"本问指定{expected}。转职比较表采用{actual}，没有一组与题设相符。"


def threshold_text(crossing):
    share = crossing.get("cold_damage_share")
    if share is not None and 0 <= share <= 1:
        return f"寒冷或冻结期间的伤害占比达到 {share:.2%} 时，两种转职持平"
    return {"victoria_always_higher": "转维多利亚始终更高", "kjerag_always_higher": "转谢拉格始终更高",
            "tie_all": "两种转职在所有占比下都持平"}.get(crossing.get("status"), "")


def boundary_text(result):
    """Preview the same comparison the model and player will see in the table."""
    s = result["scenario"]
    worked = result.get("worked_examples", {})
    level = worked.get("primary_layers", s.get("primary_layers"))
    layers = "" if level is None else f"{level}层"
    setup = (f"{s['primary']}{s['primary_members']}人{layers}，谢拉格{s['kjerag_members']}人{s['kjerag_layers']}层，"
             f"维多利亚{s['victoria_members']}人{s['victoria_layers']}层")
    if worked.get("rows"):
        lines = [f"{row['label']}，{text}" for row in worked["rows"]
                 if (text := threshold_text(row["crossover"]))]
        if not lines:
            return ""
        scope = "单次伤害示例" + ("，已计重锤加攻" if worked["rows"][0]["victoria_attack_percent_add"] else "")
        finding = "。".join(lines)
    else:
        if result["modeled_cases"][0].get("damage") == 0:
            return f"初算 · {setup}。基准伤害为 0，三种方案的估算伤害都为 0。接下来核对基准条件。"
        finding = result.get("damage_share_margin", "") + threshold_text(result["crossover"])
        if not finding:
            return ""
        if profile := result.get("hit_profile"):
            target = "防御" if profile["damage_type"] == "physical" else "法抗"
            scope = f"单次攻击，面板 {profile['baseline_attack']:g}，目标{target} {profile['mitigation_stat']:g}"
            if profile["victoria_attack_percent_add"]:
                scope += f"，重锤加攻 {profile['victoria_attack_percent_add']:g}%"
        else:
            loadout = result["equipment"]["equipment_effects_and_opportunity_cost"]
            scope = ("只比副盟约倍率，未另计重锤加攻" if loadout["kjerag"] == loadout["victoria"] == 1
                     else "按本次换装倍率估算")
    fits = result["roster_constraints"]["fits_if_only_carry_overlaps"] or {}
    limit = "若仅主力同时属于两个盟约，部署位不足。" if False in fits.values() else ""
    return (f"初算 · {setup}。{scope}。占比按寒冷或冻结期间打出的可受益基准伤害计算。"
            f"{finding}。{limit}未模拟整场战斗，接下来核对配装与适用条件。")
