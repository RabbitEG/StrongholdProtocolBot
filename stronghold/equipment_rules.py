"""Versioned equipment, acquisition and geometry rules for sequence I."""

from dataclasses import asdict, dataclass
from math import floor, prod

from .operator_aliases import EQUIPMENT_ALIASES
from .store import KnowledgeStore


EQUIPMENT_SOURCE = {"title": "PRTS 装备数据库", "url": "https://prts.wiki/index.php?oldid=458387"}
HELP_SOURCE = {"title": "PRTS 卫戍协议帮助·装备", "url": "https://prts.wiki/index.php?oldid=458435#装备"}
CLIENT_SOURCE = {
    "title": "序列Ⅰ 1.0.1 客户端装备配置镜像",
    "url": "https://github.com/sganggs/Stronghold-Protocol/blob/master/data/versions/act3autochess-v3_1_1/items.json",
}
EQUIPMENT_SLOTS = 2
_MORPH = "变形同构体"
_SCOPE = "精准狙击镜"
_MERGEABLE = frozenset((
    "维式重锤 坚守盾牌 盟约之币 随身身份牌 源石溶剂 虹彩活血饮料 雪祀之衣 不屈弹射器 紧急调度券 战栗维式重锤 "
    "萨尔贡浓茶 精打细算玩偶 简易通讯机 见钱眼开玩偶 卫戍推荐信 聚合急救箱 灵巧涡轮手套 叙拉古正装 精准狙击镜 炎国短刀 "
    "迅捷作战粮 歌利亚头盔 阿戈尔重刃 奥术法阵 坚固维式重锤 加速维式重锤 突袭手雷 驮兽储蓄罐 乌萨斯呼吸器 多功能补剂 "
    "伊比利亚骨刺刀 蜂鸣器 伪装服 卡西米尔竞技旗 灼燃维式重锤 护盾无人机 M3茧甲 莱塔尼亚小鼓 谢拉格不融冰 可靠怀表 "
    "一次性促销券 双模机械臂 博士投影 电流维式重锤 佣兵名牌 瓶装烈性反应"
).split())
_FUSIONS = {
    frozenset(("不退者之盾", "不退者力场")): "不退者卫护系统",
    frozenset(("驱逐者警棍", "驱逐者瓦斯")): "驱逐者防暴装备",
    frozenset(("动能单手弩", "动能加速器")): "动能轰击弩",
    frozenset(("汲取者之喙", "汲取者之心")): "汲取者之镰",
    frozenset(("天马之盔", "天马之枪")): "天马之耀",
}
_NONMERGEABLE = frozenset((
    "定期存折 不退者之盾 寻呼模块 驱逐者警棍 动能单手弩 汲取者之喙 信标 拟态物质 天马之盔 投机骰子 "
    "人事部记录 不退者力场 驱逐者瓦斯 天马之枪 人事部文档 变形同构体 动能加速器 汲取者之心 终极维式重锤"
).split()).union(_FUSIONS.values())
_COVENANT_PARTNERS = {
    "维式重锤": "维多利亚", "战栗维式重锤": "维多利亚", "坚固维式重锤": "维多利亚", "加速维式重锤": "维多利亚",
    "灼燃维式重锤": "维多利亚", "电流维式重锤": "维多利亚", "终极维式重锤": "维多利亚",
    "坚守盾牌": "坚守", "不屈弹射器": "不屈", "萨尔贡浓茶": "萨尔贡", "聚合急救箱": "聚合",
    "灵巧涡轮手套": "灵巧", "叙拉古正装": "叙拉古", _SCOPE: "精准", "炎国短刀": "炎", "迅捷作战粮": "迅捷",
    "阿戈尔重刃": "阿戈尔", "奥术法阵": "奥术", "突袭手雷": "突袭", "乌萨斯呼吸器": "乌萨斯",
    "伊比利亚骨刺刀": "伊比利亚", "卡西米尔竞技旗": "卡西米尔", "莱塔尼亚小鼓": "莱塔尼亚", "谢拉格不融冰": "谢拉格",
}
_NO_SHADOW = {_MORPH, "卫戍推荐信", "突袭手雷"}
_CONSUMED_ON_EQUIP = frozenset((
    "盟约之币 随身身份牌 紧急调度券 精打细算玩偶 简易通讯机 见钱眼开玩偶 驮兽储蓄罐 定期存折 寻呼模块 "
    "一次性促销券 拟态物质 人事部记录 投机骰子 人事部文档"
).split())

_ITEM_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "quality": {"type": "string", "enum": ["基础", "进阶"]}},
    "required": ["name"],
    "additionalProperties": False,
}
_LIST_LIMITS = {"equipped": EQUIPMENT_SLOTS, "reserve": 24, "acquired": 8, "shadow_equipped": 8}
_EQUIPMENT_PROPERTIES = {
    name: {"type": "array", "maxItems": limit, "items": _ITEM_SCHEMA} for name, limit in _LIST_LIMITS.items()
}
_EQUIPMENT_PROPERTIES["equipped"]["description"] = "同一干员原先真实佩戴的装备。"
_EQUIPMENT_PROPERTIES["reserve"]["description"] = "同一玩家原先尚未装备的库存。"
_EQUIPMENT_PROPERTIES["acquired"]["description"] = "依获得顺序加入的装备。自动合并或合成产物留在整备区，不假设重新佩戴。"
_EQUIPMENT_PROPERTIES["shadow_equipped"]["description"] = "已由其他明确的规则提供、且题设确定生效的影子装备。"
_EQUIPMENT_PROPERTIES.update({
    "wearer_covenants": {
        "type": "array", "maxItems": 8, "items": {"type": "string"},
        "description": "携带者原有盟约，检查转职增加的盟约是否重复。未知时省略。",
    },
    "target_center_distance": {
        "type": "number", "minimum": 0, "maximum": 1000,
        "description": "本次伤害时，装备持有者和敌人中点间的直线格距。未知时输出条件。",
    },
    "same_covenant_allies": {
        "type": "integer", "minimum": 0, "maximum": 24,
        "description": "部署时确认可计入的同盟约其他干员数量，不包含装备者。",
    },
    "seconds_since_actual_deploy": {
        "type": "number", "minimum": 0, "maximum": 1200,
        "description": "战斗内实际部署后经过秒数；休整期预摆不传此值。",
    },
    "wearer_lost_hp_since_deploy": {
        "type": "boolean", "description": "实际部署至取样时是否经受造成生命值下降的伤害。",
    },
})
EQUIPMENT_TOOL = {
    "type": "function",
    "name": "evaluate_equipment",
    "description": (
        "按卫戍协议装备来源核对普通两槽、获得时合并/具名合成、变形同构体转职与搭档的装备效果。"
        "给出精准狙击镜在指定中心距离下的乘算，及已核实的初动与面板条件。缺站位或实战轨迹时仅给条件。"
    ),
    "strict": False,
    "parameters": {"type": "object", "properties": _EQUIPMENT_PROPERTIES, "additionalProperties": False},
}


@dataclass(frozen=True)
class _Gear:
    name: str
    quality: str

    @property
    def advanced(self) -> bool:
        return self.quality == "进阶"


def _read_items(value: list[dict] | None, field: str) -> list[_Gear]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > _LIST_LIMITS[field]:
        raise ValueError(f"{field}需为最多 {_LIST_LIMITS[field]} 件装备的列表。")
    items = []
    for row in value:
        if not isinstance(row, dict) or row.keys() - _ITEM_SCHEMA["properties"].keys():
            raise ValueError("每件装备仅支持 name 和 quality。")
        name = row.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40:
            raise ValueError("请填写装备名称。")
        name = EQUIPMENT_ALIASES.get(name.strip(), name.strip())
        quality = row.get("quality", "进阶" if name in _FUSIONS.values() else "基础")
        if quality not in ("基础", "进阶") or (name in _FUSIONS.values() and quality != "进阶"):
            raise ValueError("装备品质应使用基础或进阶，已合成装备按进阶处理。")
        items.append(_Gear(name, quality))
    return items


def _find_reference(store: KnowledgeStore, name: str) -> dict | None:
    return next((hit for hit in store.search(name, limit=8) if hit["kind"] == "equipment" and hit["subject"] == name), None)


def _apply_acquisitions(equipped: list[_Gear], reserve: list[_Gear], acquired: list[_Gear]) -> list[dict]:
    transitions = []
    order_unknown = False
    for incoming in acquired:
        if order_unknown:
            transitions.append({"acquired": asdict(incoming), "event": "前序未确定"})
            continue
        candidates = []
        for bag_name, bag in (("equipped", equipped), ("reserve", reserve)):
            for index, existing in enumerate(bag):
                fusion = _FUSIONS.get(frozenset((incoming.name, existing.name)))
                if fusion:
                    candidates.append((bag_name, index, _Gear(fusion, "进阶"), "具名合成"))
                elif incoming == existing and not incoming.advanced and incoming.name in _MERGEABLE:
                    candidates.append((bag_name, index, _Gear(incoming.name, "进阶"), "同名合并"))
        outcomes = {(bag_name, product, kind) for bag_name, _, product, kind in candidates}
        unknown_duplicate = (not incoming.advanced and incoming.name not in _MERGEABLE and incoming.name not in _NONMERGEABLE
                             and incoming in equipped + reserve)
        if len(outcomes) > 1 or unknown_duplicate:
            order_unknown = True
            transitions.append({"acquired": asdict(incoming), "event": "触发顺序待确认"})
            continue
        if not candidates:
            reserve.append(incoming)
            transitions.append({"acquired": asdict(incoming), "event": "送至整备区"})
            continue
        bag_name, index, product, kind = candidates[0]
        bag = equipped if bag_name == "equipped" else reserve
        consumed = bag.pop(index)
        reserve.append(product)
        transitions.append({
            "acquired": asdict(incoming), "event": kind, "consumed_existing": asdict(consumed),
            "consumed_existing_from": bag_name, "product_in_reserve": asdict(product),
        })
    return transitions


_OWN_STATS = {
    "阿戈尔重刃": {"attack_percent_add": (40, 60), "attack_speed_add": (-10, -10)},
    "维式重锤": {"attack_percent_add": (15, 25)},
    "战栗维式重锤": {"attack_percent_add": (20, 35)},
    "坚守盾牌": {"defense_percent_add": (20, 35)},
    "奥术法阵": {"resistance_add": (20, 30), "silence_seconds": (5, 5)},
    "萨尔贡浓茶": {"natural_sp_per_s_add": (0.15, 0.25)},
    "叙拉古正装": {"attack_speed_add": (15, 25), "adjacent_ally_attack_speed_add": (10, 15)},
    "谢拉格不融冰": {"cold_on_damage_nominal_chance_pct": (12, 20), "cold_seconds": (1.5, 1.5)},
    "天马之耀": {"attack_percent_add": (50, 50), "max_hp_percent_add": (60, 60),
                "heal_max_hp_percent_per_s": (8, 8), "extra_true_damage_percent_of_attack": (30, 30)},
    "双模机械臂": {"attack_percent_add": (30, 50)},
}


def _item_bonus(gear: _Gear, *, allies, elapsed, lost_hp) -> dict:
    rank = int(gear.advanced)
    stats = {field: qualities[rank] for field, qualities in _OWN_STATS.get(gear.name, {}).items()}
    if gear.name == _SCOPE:
        stats["damage_multiplier_beyond_3_tiles"] = (1.3, 1.5)[rank]
    elif gear.name == "迅捷作战粮":
        self_sp = (3, 6)[rank]
        stats.update({"deploy_sp_self": self_sp, "deploy_sp_per_matching_other": self_sp,
                      "deploy_sp_total": self_sp * (1 + allies) if allies is not None else None})
    elif gear.name == "灵巧涡轮手套":
        rate = (2, 3)[rank]
        stats.update({"attack_speed_per_second": rate, "attack_speed_bonus_cap": rate * 20})
        if lost_hp is True:
            stats["attack_speed_current_bonus"] = 0
        elif lost_hp is False and elapsed is not None:
            stats["attack_speed_current_bonus"] = rate * min(20, floor(elapsed))
    return stats


def _bounded(value, name: str, maximum: int, *, integer: bool = False) -> None:
    types = (int,) if integer else (int, float)
    if value is not None and (type(value) not in types or not 0 <= value <= maximum):
        raise ValueError(f"{name}必须在 0 到 {maximum} 之间，并符合参数类型。")


def evaluate_equipment(
    *, equipped: list[dict] | None = None, reserve: list[dict] | None = None,
    acquired: list[dict] | None = None, shadow_equipped: list[dict] | None = None,
    wearer_covenants: list[str] | None = None, target_center_distance: float | None = None,
    same_covenant_allies: int | None = None, seconds_since_actual_deploy: float | None = None,
    wearer_lost_hp_since_deploy: bool | None = None,
) -> dict:
    """Resolve verified inventory updates and conditional effects for one wearer."""
    worn = _read_items(equipped, "equipped")
    storage = _read_items(reserve, "reserve")
    incoming = _read_items(acquired, "acquired")
    shadows = _read_items(shadow_equipped, "shadow_equipped")
    _bounded(target_center_distance, "中点距离", 1000)
    _bounded(same_covenant_allies, "同盟约其他干员数量", 24, integer=True)
    _bounded(seconds_since_actual_deploy, "部署后秒数", 1200)
    if wearer_lost_hp_since_deploy is not None and type(wearer_lost_hp_since_deploy) is not bool:
        raise ValueError("是否受到导致生命值下降的伤害须为布尔值。")
    if wearer_covenants is not None and (not isinstance(wearer_covenants, list) or len(wearer_covenants) > 8
            or not all(isinstance(name, str) and 1 <= len(name.strip()) <= 20 for name in wearer_covenants)):
        raise ValueError("原有盟约需为最多 8 项的盟约名列表。")

    transitions = _apply_acquisitions(worn, storage, incoming)
    store = KnowledgeStore()
    # Only source active pieces and items that changed in the modeled acquisition sequence.
    names = dict.fromkeys([gear.name for gear in worn + shadows + incoming] + [
        transition["product_in_reserve"]["name"] for transition in transitions if "product_in_reserve" in transition
    ])
    reference = {name: _find_reference(store, name) for name in names}
    active = worn + [gear for gear in shadows if gear.name not in _NO_SHADOW]
    item_effects = [
        {**asdict(gear), "origin": origin, "effect_can_apply": origin == "equipped" or gear.name not in _NO_SHADOW,
         "verified_terms": _item_bonus(gear, allies=same_covenant_allies, elapsed=seconds_since_actual_deploy,
                                       lost_hp=wearer_lost_hp_since_deploy)}
        for origin, items in (("equipped", worn), ("shadow", shadows)) for gear in items
    ]
    scope_count = sum(gear.name == _SCOPE for gear in active)
    scoped_multiplier = round(prod((1.5 if gear.advanced else 1.3) for gear in active if gear.name == _SCOPE), 10)
    scope_active = target_center_distance > 3 if target_center_distance is not None else None
    actual_multiplier = (scoped_multiplier if scope_active else 1) if scope_active is not None or not scope_count else None

    wearer_bonds = None if wearer_covenants is None else list(dict.fromkeys(name.strip() for name in wearer_covenants))
    partner = next((gear for gear in worn if gear.name != _MORPH), None) if any(gear.name == _MORPH for gear in worn) else None
    granted = _COVENANT_PARTNERS.get(partner.name) if partner else None
    resolved = None if wearer_bonds is None else list(dict.fromkeys(wearer_bonds + ([granted] if granted else [])))

    warnings = []
    for gear in set(worn):
        if not gear.advanced and gear.name in _MERGEABLE and worn.count(gear) >= 2:
            warnings.append(f"两件基础{gear.name}获得时会自动合并；重复效果仅展示假定同时生效的倍率。")
        if gear.name in _CONSUMED_ON_EQUIP or (gear.name == "博士投影" and gear.advanced):
            warnings.append(f"{gear.name}穿戴时即销毁，不能当作持续占用的实际佩戴装备。")
    if any(transition["event"] == "触发顺序待确认" for transition in transitions):
        warnings.append("获得后可能有多种消耗位置或产物，或资料未确认合并条件。库存推演停在上一次确定的状态。")
    return {
        "equipped": [asdict(gear) for gear in worn],
        "reserve": [asdict(gear) for gear in storage],
        "slot_capacity": EQUIPMENT_SLOTS,
        "slots_used": len(worn),
        "acquisitions": transitions,
        "item_effects": item_effects,
        "conversion": {
            "partner": asdict(partner) if partner else None,
            "granted_covenant": granted,
            "original_covenants": wearer_bonds,
            "covenants_after_equipping": resolved,
            "separate_slot_count": 2 if granted else None,
            "partner_retains_own_effects": True if granted else None,
            "notes": "转职把对应盟约加给佩戴者，同时保留两件装备。盟约人数按实际在场与不同名规则统计。",
        },
        "precision_scope": {
            "number_of_scopes": scope_count,
            "target_center_distance": target_center_distance,
            "condition": "伤害结算时双方中点直线距离严格大于3格，且本段确实命中目标。",
            "combined_multiplier_if_active": scoped_multiplier,
            "actual_damage_multiplier": None if warnings else actual_multiplier,
            "position_note": "较大的碰撞范围可能让部分攻击在中心距超过3格时仍能命中。增伤按实际命中时的中心距逐次判断。",
        },
        "equipment_references": reference,
        "warnings": warnings,
        "timing_rules": [
            "休整期执行穿戴与库存调整。战场区预摆是初始站位，在实际作战部署时才结算部署效果。",
            "装备效果可对整备区干员生效，装备属性加成在战斗中生效。已装备物品在干员离开或升级合并时回整备区。",
            "穿满后替换会销毁被选装备。采集合并成品留在整备区，由玩家重新佩戴才能享受其效果。",
            "同名装备通常独立叠加。精准狙击镜乘算，茧甲和怀表技力降低等例外看对应装备的备注。",
        ],
        "sources": [EQUIPMENT_SOURCE, HELP_SOURCE, CLIENT_SOURCE],
    }
