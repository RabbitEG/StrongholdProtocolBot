"""Conditional numerical parameters for Regimen I covenants."""

from dataclasses import dataclass

from .calculator import COVENANTS, DAMAGE, RULESET


ACTIVATION_COUNTS = {
    "炎": 3, "萨尔贡": 3, "维多利亚": 3, "谢拉格": 3, "阿戈尔": 3,
    "叙拉古": 3, "卡西米尔": 3, "乌萨斯": 3, "伊比利亚": 3, "莱塔尼亚": 3,
    "精准": 2, "迅捷": 2, "灵巧": 2, "坚守": 2, "助力": 2,
    "远见": 2, "奇迹": 2, "投资人": 3, "突袭": 2, "不屈": 2,
    "调和": 1, "协防干员": 2, "独行": 1, "绝技": 2, "聚合": 2, "奥术": 2,
}
DEPLOY_TYPES = ("近战位", "远程位", "全部位")

COVENANT_TOOL = {
    "type": "function",
    "name": "evaluate_covenant",
    "description": "按规程序列Ⅰ计算当前全部26个盟约的条件数值、层数收益和门槛。涉及战斗或整备时点的触发条件只作说明。",
    "strict": False,
    "parameters": {
        "type": "object",
        "properties": {
            "covenant": {"type": "string", "enum": list(ACTIVATION_COUNTS)},
            "layers": {"type": "integer", "minimum": 0, "maximum": 1_000_000, "description": "盟约层数。"},
            "member_count": {
                "type": "integer", "minimum": 0,
                "description": "按该盟约口径统计可计数的干员数，通常是不同名的干员。特殊口径见工具结果。未知时省略。",
            },
            "threshold_member_count": {
                "type": "integer", "minimum": 0,
                "description": "仅用于助力三人门槛。同名的初始和精锐可各计一次；未知时省略。",
            },
            "target_is_member": {
                "type": "boolean", "description": "受益对象在本局是否具有该盟约；未知时省略。",
            },
            "target_deploy_type": {
                "type": "string", "enum": list(DEPLOY_TYPES), "description": "用于判断三精准的受益对象。",
            },
            "target_in_agility_aura": {
                "type": "boolean", "description": "对象是否在按当前灵巧层数确定的光环内。",
            },
        },
        "required": ["covenant", "layers"],
        "additionalProperties": False,
    },
}


@dataclass(frozen=True)
class LayerValue:
    base: float
    per_layer: float

    def evaluate(self, layers: int) -> float:
        return round(self.base + self.per_layer * layers, 6)


# PRTS Regimen I covenant report. Event conditions are text; parameters below
# are values for events in a scenario where their conditions have already been met.
OTHER_COVENANTS = {
    "炎": {
        "base": {"attack_increase_percent": LayerValue(23, 0.9), "target_scope": "炎干员"},
        "threshold": {"minimum_members": 6, "random_elemental_injury_attack_percent": 20,
                      "enemy_elemental_recovery_speed_increase_percent": LayerValue(80, 1.5)},
        "event_rules": ["攻击附带随机元素损伤。敌方恢复加速会改变凋亡和狂躁的爆发间隔。"],
    },
    "萨尔贡": {
        "base": {"attack_speed_per_skill_activation": 12, "attack_speed_bonus_cap": 300,
                 "attack_speed_duration_s": LayerValue(5, 0.22), "target_scope": "萨尔贡干员"},
        "threshold": {"minimum_members": 6, "slow_percent": LayerValue(20, 0.025),
                      "slow_during_skill_percent": LayerValue(40, 0.05),
                      "periodic_arts_damage": LayerValue(5000, 25), "periodic_interval_s": 5,
                      "bind_s": 1, "arts_damage_per_second_during_skill": LayerValue(1200, 8)},
        "event_rules": ["盟约成员开技能时加攻速并在攻击范围内生成流沙。流沙周期束缚，技能期间强化；与可露希尔的迟钝取高。"],
    },
    "维多利亚": {
        "base": {"damage_multiplier_with_equipment_percent": LayerValue(125, 0.8),
                 "layers_per_random_hammer": 25, "target_scope": "携带装备的维多利亚干员"},
        "threshold": {"minimum_members": 6, "attack_increase_per_equipment_percent": 40,
                      "attack_increase_per_elite_equipment_percent": 80},
        "event_rules": ["跨越层数里程碑时发放带随机效果的维式重锤；加攻按每件装备的进阶档位计算。"],
    },
    "谢拉格": {
        "base": {"damage_multiplier_percent": 125,
                 "damage_multiplier_against_cold_or_frozen_percent": LayerValue(135, 1),
                 "layers_per_ice": 100, "target_scope": "谢拉格干员"},
        "threshold": {"minimum_members": 6, "cold_wave_interval_s": 25,
                      "enemy_cold_duration_s": LayerValue(20, 0.1)},
        "event_rules": ["根据目标寒冷或冻结状态选择伤害倍率。盟约达标后按周期给战场敌人施加寒冷。"],
    },
    "卡西米尔": {
        "base": {"attack_increase_per_deployment_percent": 20,
                 "attack_increase_cap_percent": LayerValue(50, 1), "target_scope": "卡西米尔干员"},
        "threshold": {"minimum_members": 6, "true_damage_attack_percent": 55,
                      "true_damage_window_after_deployment_or_skill_s": 30},
        "event_rules": ["每次干员部署为卡西米尔干员叠加战斗内攻击。六人时盟约成员部署或开技能后的符合条件攻击附带真伤，附加伤害不能触发；地面盟约成员被击倒后会接替为整备区最右侧盟约干员。"],
    },
    "乌萨斯": {
        "base": {"attack_increase_percent": LayerValue(35, 0.75),
                 "health_increase_percent": LayerValue(10, 0.3), "temporary_layers_per_defeat": 2,
                 "target_scope": "乌萨斯干员"},
        "threshold": {"minimum_members": 6, "incoming_damage_converted_to_health_loss_percent": LayerValue(15, 0.05),
                      "converted_health_loss_duration_s": 10, "temporary_layers_per_defeat": 4,
                      "arts_damage_per_second_to_blocked_enemy_attack_percent": LayerValue(50, 0.25)},
        "event_rules": ["盟约干员击倒单位时增加临时层数。延迟生命流失跳过真伤，在伤害来源被击倒后停止；阻挡时对被阻挡敌人造成周期伤害。"],
    },
    "伊比利亚": {
        "base": {"arts_damage_per_second_attack_percent": LayerValue(11, 0.06),
                 "damage_duration_s": 10, "damage_stack_cap_per_operator": 10,
                 "target_scope": "伊比利亚干员及可追溯到其来源的炼金伤害"},
        "threshold": {"minimum_members": 6, "arts_damage_per_second_attack_percent": LayerValue(22, 0.12),
                      "move_speed_reduction_percent_per_stack": 4, "move_speed_reduction_cap_percent": 80,
                      "slow_duration_s": 10, "splash_radius": 1.7, "splash_chance_percent": 20,
                      "splash_arts_damage_attack_percent": 300},
        "event_rules": ["持续伤害分来源叠层，减速共用上限；叠层时刷新持续时间。盟约干员在场时持续伤害按法术流失处理。六人额外弹射依目标位置判定。"],
    },
    "莱塔尼亚": {
        "base": {"attack_increase_percent": LayerValue(30, 1), "summon_cap": 10,
                 "target_scope": "莱塔尼亚干员及指定召唤物"},
        "threshold": {"minimum_members": 6, "raw_upgraded_summon_chance_percent": LayerValue(30, 0.1),
                      "attack_speed_bonus_while_upgraded_summon_present": 20, "summon_cap": 20},
        "event_rules": ["敌方被击倒时附近召唤一个小节；六人时加入我方干员被击倒、概率换成一个乐部和在场加攻速的效果。"],
    },
    "坚守": {
        "base": {"health_increase_percent": LayerValue(25, 1.2), "target_scope": "所有干员"},
        "threshold": {"minimum_members": 3, "damage_share_percent": 40, "retaliation_arts_damage": LayerValue(850, 10),
                      "retaliation_period_limit_s": 0.2, "fragility_percent": 40, "fragility_duration_s": 5},
        "event_rules": ["非坚守干员受伤时，存活的同玩家坚守干员分担指定比例的真实伤害；坚守受伤时先施加脆弱再反伤。"],
    },
    "助力": {
        "base": {"defense_increase_percent": LayerValue(15, 1.2), "redeploy_reduction_percent": 30,
                 "layers_per_active_covenant": 2, "target_scope": "面板增益覆盖所有干员，层数作用于所有已激活盟约"},
        "threshold": {"minimum_members": 3, "layers_per_active_covenant": 4},
        "count_basis": "激活时同名视为同一名；三人门槛允许同名的初始与精锐各计一次。两处应按各自口径判断。",
        "event_rules": ["在休整期结束时触发叠层。"],
    },
    "远见": {
        "base": {"layers_per_fund_grant": 10, "funds_per_layer_milestone": 2,
                 "target_scope": "购买价格效果覆盖远见干员"},
        "threshold": {"minimum_layers": 80, "first_purchase_price_reduction": 1,
                      "second_milestone_layers": 150, "additional_purchase_price_reduction": 1},
        "count_basis": "整备区远见干员可参与激活。",
        "event_rules": ["服务器记录首次达到价格里程碑；单凭当前层数无法重建历史发放资金。"],
    },
    "奇迹": {
        "base": {"raw_free_next_refresh_chance_percent": LayerValue(18, 0.25),
                 "target_scope": "调度中心"},
        "threshold": {"minimum_layers": 100, "minimum_current_tier_units_per_refresh": 1},
        "count_basis": "整备区奇迹干员可参与激活。",
        "event_rules": ["刷新时判定下一次是否免费；首次达到指定层数后给刷新池增加本级等阶保底。"],
    },
    "投资人": {
        "base": {"acquisition_trait_triggers": 2, "target_scope": "获得时触发的干员特质"},
        "threshold": {"minimum_layers": 100, "acquisition_trait_triggers": 3},
        "count_basis": "整备区投资人干员可参与激活。",
        "event_rules": ["在干员获得事件内按档位重复触发获得时类特质。"],
    },
    "突袭": {
        "base": {"combat_idle_trigger_s": 10,
                 "attack_and_health_increase_percent_during_redeploy": LayerValue(25, 1), "target_scope": "突袭干员"},
        "threshold": {"minimum_layers": 50, "all_operators_attack_speed_bonus": 50},
        "event_rules": ["长时间未攻击或技能就绪，且范围内无敌人时，选择地面敌人附近再部署并保留技力。"],
    },
    "不屈": {
        "base": {"raw_immediate_redeploy_chance_percent": LayerValue(18, 0.4), "target_scope": "地面干员"},
        "threshold": {"minimum_members": 3, "all_deployed_operators_sp_per_ground_defeat": 5},
        "event_rules": ["地面干员被击倒时判定立刻再部署；三人时同一击倒事件给在场干员回技。"],
    },
    "调和": {
        "base": {"core_covenant_effective_member_bonus": 1, "target_scope": "核心盟约人数和调和干员的盟约受益范围"},
        "event_rules": ["调和参与核心盟约人数核算，调和干员享受当前已激活的核心盟约效果。"],
    },
    "协防干员": {
        "base": {"all_operators_incoming_physical_and_arts_reduction_percent": 20,
                 "member_damage_multiplier_percent": 120, "elite_member_damage_multiplier_percent": 140,
                 "target_scope": "减伤覆盖所有干员；增伤覆盖协防干员"},
        "event_rules": ["结算时需按受击伤害类型和输出者精锐状态判断各项收益。"],
    },
    "独行": {
        "base": {"requires_exactly_distinct_members": 1, "attack_and_health_increase_percent": 60,
                 "initial_sp_bonus": 15, "target_scope": "独行干员"},
        "event_rules": ["场上出现第二个不同名的独行干员时失效。"],
    },
    "绝技": {
        "base": {"attack_increase_percent": 30, "target_scope": "精锐干员"},
        "threshold": {"minimum_members": 5, "sp_cost_reduction_percent": 30,
                      "minimum_sp_cost": 1, "sp_cost_rounding": "向上取整"},
        "count_basis": "统计在场精锐干员，同名精锐也可分别计数。",
        "event_rules": ["达到对应在场精锐人数后，精锐干员才享受攻击和技力效果。"],
    },
    "聚合": {
        "base": {"heal_per_s_attack_percent": LayerValue(16, 0.12),
                 "elemental_heal_per_s_attack_percent": LayerValue(8, 0.06),
                 "target_scope": "聚合干员攻击范围内的我方单位"},
        "threshold": {"minimum_members": 3, "sanctuary_percent": LayerValue(15, 0.08)},
        "event_rules": ["多名聚合干员的缓慢恢复可叠加，离场终止。庇护作用于其攻击范围内的干员。"],
    },
    "奥术": {
        "base": {"additional_arts_damage_attack_percent": LayerValue(20, 0.4), "target_scope": "奥术干员"},
        "threshold": {"minimum_members": 3, "enemy_resistance_reduction_per_damage": 1,
                      "enemy_resistance_reduction_cap": LayerValue(30, 0.05)},
        "event_rules": ["附加伤害不会触发额外法伤；元素伤害不会触发降法抗。对奥术干员范围内的敌人解除隐匿效果。"],
    },
}


_EXISTING_FORMULAS = {"阿戈尔", "灵巧", "精准", "叙拉古", "迅捷"}
COVENANT_FORMULAS = _EXISTING_FORMULAS | {
    name for name, details in OTHER_COVENANTS.items()
    if any(isinstance(value, LayerValue) for branch in ("base", "threshold")
           for value in details.get(branch, {}).values())
}


def _evaluate_fields(fields: dict, layers: int) -> dict:
    return {key: value.evaluate(layers) if isinstance(value, LayerValue) else value
            for key, value in fields.items()}


def _eligible(first: bool | None, second: bool | None) -> bool | None:
    if first is True or second is True:
        return True
    if first is None or second is None:
        return None
    return False


def evaluate_covenant(
    *,
    covenant: str,
    layers: int,
    member_count: int | None = None,
    threshold_member_count: int | None = None,
    target_is_member: bool | None = None,
    target_deploy_type: str | None = None,
    target_in_agility_aura: bool | None = None,
) -> dict:
    """Return formula values and their eligibility in the supplied scenario."""
    if not isinstance(covenant, str) or covenant not in ACTIVATION_COUNTS:
        raise ValueError("Unknown covenant.")
    if type(layers) is not int or not 0 <= layers <= 1_000_000:
        raise ValueError("Covenant layers must be an integer between 0 and 1,000,000.")
    if member_count is not None and (type(member_count) is not int or member_count < 0):
        raise ValueError("Member count must be a nonnegative integer.")
    if threshold_member_count is not None and (
        covenant != "助力" or type(threshold_member_count) is not int or threshold_member_count < 0
    ):
        raise ValueError("Threshold member count is a nonnegative integer for 助力 only.")
    if target_deploy_type is not None and target_deploy_type not in DEPLOY_TYPES:
        raise ValueError("Unknown target deployment type.")
    if target_is_member is not None and type(target_is_member) is not bool:
        raise ValueError("Target membership must be a boolean.")
    if target_in_agility_aura is not None and type(target_in_agility_aura) is not bool:
        raise ValueError("Target aura coverage must be a boolean.")

    minimum = ACTIVATION_COUNTS[covenant]
    active = member_count >= minimum if member_count is not None else None
    result = {
        "ruleset": RULESET,
        "covenant": covenant,
        "layers": layers,
        "member_count": member_count,
        "minimum_members": minimum,
        "activation_met": active,
        "sources": [COVENANTS],
        "coverage": "conditional_parameters_only",
        "numeric_coverage": "layer_formula" if covenant in COVENANT_FORMULAS else "fixed_parameters_and_thresholds",
    }

    if covenant == "阿戈尔":
        result["base"] = {
            "health_increase_percent": 35 + layers,
            "target_eligible": target_is_member,
            "target_scope": "阿戈尔干员",
            "swallow": "战斗开始时按顺序标记身前一格；获得所标记者的基础攻击力（最终加算）及阻挡数。",
            "swallow_physical_hp_loss": 5000,
            "swallow_layer_gain": "每名被吞噬干员仅一次，等于该干员等阶。",
        }
        result["threshold"] = {
            "minimum_members": 6,
            "met": member_count >= 6 if member_count is not None else None,
            "first_defeats_affected": 3,
            "effect": "前三名阿戈尔干员首次被击倒触发复活效果，下一次部署冷却和费用归零。",
        }
        result["event_rules"] = ["吞噬标记传播、格位顺序、伤害与复活依照实战事件结算。"]
    elif covenant == "灵巧":
        result["base"] = {
            "attack_speed_bonus": 10 + layers,
            "target_eligible": _eligible(target_is_member, target_in_agility_aura),
            "target_scope": "灵巧干员及其覆盖范围内的干员",
            "neighbor_tiles": 8 if layers >= 40 else 4,
            "expanded_coverage_minimum_layers": 40,
            "total_attack_speed_cap": 600,
        }
        result["sources"].append(DAMAGE)
        result["event_rules"] = ["光环随部署和站位变化，攻速按干员全部修正后判断上限。"]
    elif covenant == "精准":
        expanded = member_count >= 3 if member_count is not None else None
        ranged = target_deploy_type in DEPLOY_TYPES[1:] if target_deploy_type is not None else None
        expanded_eligible = _eligible(target_is_member, ranged)
        eligible = expanded_eligible if expanded else target_is_member
        if expanded is None and eligible != expanded_eligible:
            eligible = None
        result["base"] = {
            "attack_increase_percent": (100 + 12 * layers) / 10,
            "target_eligible": eligible,
            "target_scope": "两精准覆盖精准干员；三精准另覆盖可部署在远程位或全部位的干员。",
        }
        result["threshold"] = {
            "minimum_members": 3,
            "met": expanded,
            "target_eligible_if_met": expanded_eligible,
            "defense_ignored_percent": 30,
            "resistance_ignored_percent": 30,
        }
        result["event_rules"] = ["是否享受穿透按实际部署类型与盟约归属分别判断。"]
    elif covenant == "叙拉古":
        duration = (320 + 4 * layers) / 10
        true_damage = 5000 + 50 * layers
        result["base"] = {
            "attack_speed_bonus": (250 + 8 * layers) / 10,
            "attack_speed_duration_s": duration,
            "target_eligible": target_is_member,
            "target_scope": "叙拉古干员，部署时生效。",
            "total_attack_speed_cap": 600,
        }
        result["threshold"] = {
            "minimum_members": 6,
            "met": member_count >= 6 if member_count is not None else None,
            "stealth_duration_s": duration,
            "proc_grace_after_stealth_s": 10,
            "nominal_proc_percent": 3,
            "true_damage_per_proc": true_damage,
            "nominal_long_run_mean_damage_per_eligible_event": true_damage * 3 / 100,
            "fear_duration_s": 3,
            "proc_rule": "隐匿期间及脱离隐匿后的加成窗口内，仅普通伤害参与；叙拉古干员共享计数器，触发后清零。",
            "prd_base_percent": 0.139,
            "prd_increase_percentage_points_on_miss": 0.139,
            "prd_guaranteed_by_attempt": 720,
        }
        result["sources"].append(DAMAGE)
        result["event_rules"] = ["隐匿与脱离隐匿后的时间窗，以及多名干员共用的触发计数器，需要按事件顺序推进。"]
    elif covenant == "迅捷":
        raw_chance = (2000 + 35 * layers) / 100
        chance = min(100, raw_chance)
        result["base"] = {
            "sp_per_proc": 12,
            "trigger_chance_percent": chance,
            "raw_formula_percent": raw_chance,
            "target_eligible": target_is_member,
            "target_scope": "迅捷干员技能结束时，回复无视阻回。",
            "guaranteed_from_layers": 229,
        }
        result["threshold"] = {
            "minimum_layers": 40,
            "layers_met": layers >= 40,
            "sp_per_proc": 15,
            "trigger_chance_percent": chance,
            "target_scope": "所有干员技能结束时可获得的额外回复。",
            "effect": "PRTS 给出两项同概率效果，未说明两项判定是否共用同一次随机结果。",
        }
        result["event_rules"] = ["需要等各干员技能结束事件才进行回技判定。"]
    else:
        documented = OTHER_COVENANTS[covenant]
        result["base"] = _evaluate_fields(documented["base"], layers)
        result["event_rules"] = list(documented["event_rules"])
        if "count_basis" in documented:
            result["count_basis"] = documented["count_basis"]
        if "threshold" in documented:
            threshold = _evaluate_fields(documented["threshold"], layers)
            if "minimum_members" in threshold:
                count = member_count
                if covenant == "助力":
                    if threshold_member_count is not None:
                        count = threshold_member_count
                    elif member_count == 2:
                        count = None
                threshold["met"] = count >= threshold["minimum_members"] if count is not None else None
            else:
                threshold["layers_met"] = layers >= threshold["minimum_layers"]
                if "second_milestone_layers" in threshold:
                    threshold["second_milestone_layers_met"] = layers >= threshold["second_milestone_layers"]
            result["threshold"] = threshold
        if covenant == "独行" and member_count is not None:
            result["base"]["single_distinct_member_condition_met"] = member_count == 1

    result["interpretation"] = "数值按各分支条件成立计算。触发、随机事件、效果叠加和跨回合历史需另行按实战时序结算。"
    return result
