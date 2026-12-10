"""Analytical comparison of three secondary-covenant loadouts."""

from decimal import Decimal
from math import fsum, isfinite

from .calculator import RULESET
from .combat_rules import calculate_combat_attribute, calculate_damage_packet
from .covenants import evaluate_covenant
from .equipment_rules import EQUIPMENT_SOURCE, HELP_SOURCE, evaluate_equipment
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
        "默认给贝洛内S3和荒芜拉普兰德S2的实算武器收益。已知单次攻击参数时用hit_profile重算重锤。"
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
        "cold_damage_share": _value(share),
        "conditions": (
            f"叙拉古 {scenario['primary_members']} 人、{primary_layers} 层，"
            f"谢拉格 {scenario['kjerag_members']} 人、{scenario['kjerag_layers']} 层，"
            f"维多利亚 {scenario['victoria_members']} 人、{scenario['victoria_layers']} 层。"
            "干员均为精锐，基础攻击力设为 1,000，贝洛内的突袭设为 0 层。"
            f"目标为隐秘核心·胄，防御力 {defense:,}，法术抗性 {resistance}。"
            f"只比较副盟约能提高的单次伤害。维多利亚方案已计入维式重锤的 +{hammer_bonus}% 攻击力。"
            "寒冷覆盖按基准伤害占比计算。叙拉古六人效果的真实伤害、命中时段和被替换的装备需另算。"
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
