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
# act3autochess-v3_1_1/bonds.json, noStack. An exempt ban slot does not imply noStack.
NO_STACK = frozenset({"调和", "协防干员", "独行", "绝技"})
# shared/constants.js layerGainRoom, server/match/player/economy.js addLayers.
FIXED_LAYER_CAP = 999

DEPLOY_TYPES = ("近战位", "远程位", "全部位")

# Keep short reference answers consistent with regulation_rules and the
# simulator defaults. These are controller assumptions, not skill costs.
MANUAL_CAST_RULE = (
    "卫戍手动触发技能由系统代开。规程模拟按机制草稿，普通操作对同一干员暂取2战斗秒冷却"
    "（上游引擎默认3秒，敏感时用 manual_cooldown_s=3 对照），同队普通操作间距另按至少0.2秒近似。"
    "个人冷却限制下一次普通开技，满技力、有剩余充能也要等。它不延迟技能结束回技，不是命中、叠层的冷却。"
    "等待补技力和等操作冷却可重叠，还须满足目标及动作条件。自动触发技能不套用，额外代开另查。"
    "该时距是仿真假设，不能据此确定实机间隔。"
)

COVENANT_TOOL = {
    "type": "function",
    "name": "evaluate_covenant",
    "description": "计算26个盟约的数值、门槛和固定层上限。fixed_layers 标明局内余量，区别于公式外推。静态题按题设现值，问一跳或变化时给 after_event，返回事件前后数值和差分。触发量须先核实。",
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


_PROPERTIES = COVENANT_TOOL["parameters"]["properties"]
_EVENT_INPUTS = {k: v for k, v in _PROPERTIES.items() if k not in ("covenant", "layers")}
_PROPERTIES["after_event"] = {
    "type": "object", "minProperties": 1, "additionalProperties": False,
    "description": "题目要求计算一次变化时使用。layer_delta 是这次净增层数，其余字段填事件后的状态，未填沿用题设。",
    "properties": {**_EVENT_INPUTS, "layer_delta": {"type": "integer"}},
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
        "event_rules": [
            "盟约干员击倒单位或击倒自己时增加临时层数。六人时每秒按阻挡者当前攻击力对每个仍被阻挡的敌人结算一跳法伤。加攻和每跳倍率都随层数变化。若只看叠层多出的伤害，比较两档各自的攻击力乘当档倍率和附伤之和，再相减。按当前层数的整跳增幅不能代替这个差值。",
            # 8c3c6696 bonds/regulation.js installUrsus. The local HP-loss patch leaves this loop intact.
            "当前模拟器把这跳记作阻挡者本人的周期法伤（periodic），没有附加伤害标记。判定其他效果时检查阻挡者的盟约归属、目标存活与触发条件。承伤转化的生命流失另算。",
            "六人时每次非真伤分开转化。来源被击倒只停止该来源的流失。元素损伤条不作扣血。",
            "引擎暂按减伤和屏障后分摊，每秒结算一次，无来源伤害也可分摊。",
        ],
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
        "event_rules": ["社区仿真先扣本次费用或已有的免费次数，换排后免费次数为零才判定下一次是否免费，不返还本次费用。首次达到指定层数后给刷新池增加本级等阶保底。"],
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
        "event_rules": [
            # 8c3c6696 bonds/addon/battle.js, bonds/regulation.js arcaneRider and installArcaneExtra.
            "当前模拟器按奥术成员造成的有效伤害逐段追加法伤。已取消的伤害、生命流失、附加伤害不触发。周期伤害本身不排除，符合条件时按触发时攻击力在下一帧追加，目标须仍存活。",
            "三人档降法抗另判，非成员的有效伤害也能叠。元素伤害、生命流失不叠。每段结算后才改变后续法抗，未叠满时不能全程按上限算。三人档可解除奥术成员范围内敌人的隐匿。",
        ],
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


def _event_comparison(before: dict, after: dict) -> dict:
    def overview(result):
        return {k: result[k] for k in ("layers", "member_count", "activation_met", "base", "threshold") if k in result}

    changes = {}
    if before["activation_met"] != after["activation_met"]:
        changes["activation_met"] = {"before": before["activation_met"], "after": after["activation_met"]}
    for group in ("base", "threshold"):
        for key, new in after.get(group, {}).items():
            old = before[group].get(key)
            if old == new:
                continue
            item = {"before": old, "after": new}
            if type(old) in (int, float) and type(new) in (int, float):
                item["delta"] = round(new - old, 8)
            changes[f"{group}.{key}"] = item
    return {
        "before": overview(before), "after": overview(after), "parameter_changes": changes,
        "interpretation": "差分仅为公式参数变化，百分比差用百分点。先判断激活、门槛和受益资格，再计算实际收益。"
                          "不自动重放开场、经营或前轮效果。",
    }


def evaluate_covenant(
    *,
    covenant: str,
    layers: int,
    member_count: int | None = None,
    threshold_member_count: int | None = None,
    target_is_member: bool | None = None,
    target_deploy_type: str | None = None,
    target_in_agility_aura: bool | None = None,
    after_event: dict | None = None,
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

    # Static comparisons also allow theoretical layer counts. Keep those
    # values intact and report what can actually be credited separately.
    stackable = covenant not in NO_STACK
    cap = FIXED_LAYER_CAP if stackable else 0
    fixed = result["fixed_layers"] = {
        "stackable": stackable, "cap": cap, "remaining": max(0, cap - layers),
        "within_cap": layers <= cap,
        "rule": ("社区引擎按每个盟约单独封顶。问开战时的固定层数只计开战前已到账的增量，超过剩余空间的部分不再增加。"
                 "单条特质的触发上限、临时层、未激活条件另核。超限的公式参数仅作理论对比。"
                 if stackable else "规程中该盟约不叠层。"),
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
            "proc_rule": "隐匿期间和脱隐后 10 秒内，普通伤害参与判定。同一战斗共享失败计数，触发后清零。",
            "grace_refresh": "窗口内干员自身异常效果或异常免疫发生变化时，重新计时 10 秒。",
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
        result["event_rules"] = [
            "技能结束时回技无视阻回。40 层起成员两项暂按独立判定。满技力仍需满足技能触发条件。",
            "40层起，非成员单次最多回15，成员两笔都触发最多回27。回技能跨多个充能档，实际到账以剩余容量为限。查普通释放和蓄满门槛，自动技能也可受益。",
            "普通充能每次用一份。重岳S1满三份才全耗并打三段，斥罪S1蓄满强化一击。一次施放只结算一次技能结束，强化看下次开技前的存量。",
            MANUAL_CAST_RULE,
            "比较连发时保持迅捷激活，核对不带冻河、冻河S3和S2。S2额外每6帧尝试开启手动技能，自动技能只受攻速等影响。"
        ]
    else:
        documented = OTHER_COVENANTS[covenant]
        result["base"] = _evaluate_fields(documented["base"], layers)
        result["event_rules"] = list(documented["event_rules"])
        if "count_basis" in documented:
            result["count_basis"] = documented["count_basis"]
        if "threshold" in documented:
            threshold = _evaluate_fields(documented["threshold"], layers)
            if covenant == "乌萨斯":
                key = "incoming_damage_converted_to_health_loss_percent"
                threshold[key] = min(100, threshold[key])
            if covenant == "奥术":
                key = "enemy_resistance_reduction_cap"
                threshold[key] = min(100, threshold[key])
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
    if after_event is not None:
        if not isinstance(after_event, dict) or not after_event or after_event.keys() - _EVENT_INPUTS.keys() - {"layer_delta"}:
            raise ValueError("请明确一跳的 layer_delta 或改变后的成员、覆盖条件。")
        delta = after_event.get("layer_delta", 0)
        if type(delta) is not int:
            raise ValueError("layer_delta 必须是整数。")
        state = dict(member_count=member_count, threshold_member_count=threshold_member_count,
                     target_is_member=target_is_member, target_deploy_type=target_deploy_type,
                     target_in_agility_aura=target_in_agility_aura)
        state.update({k: v for k, v in after_event.items() if k in _EVENT_INPUTS})
        after = evaluate_covenant(covenant=covenant, layers=layers + delta, **state)
        if delta >= 0 and fixed["within_cap"]:
            gained = min(delta, fixed["remaining"])
            fixed["if_eligible_fixed_gain"] = {"credited": gained, "total": layers + gained}
        result["event"] = _event_comparison(result, after)
        result["interpretation"] = result["event"]["interpretation"]
    return result
