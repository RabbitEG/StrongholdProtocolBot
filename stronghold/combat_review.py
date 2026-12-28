"""Review the observed opening and trigger counts, independent of the proposed route."""

import json
import re


def default_devour(question: str) -> bool:
    """A player prior for unspecified endgame Aegir teams, never a flat ATK bonus."""
    text = re.sub(r"\s+", "", question)
    # Eating an aura and equipping no gear say nothing about the Aegir chain.
    explicit = re.search(
        r"吞(?:噬)?(?:掉|了|下)?(?:[0-9零一两二三四五六]+|谁|鱼|队友|干员|加攻|攻击力|给|几个|多少|乌|红蒂|深巡|归鲨|斯卡蒂)|"
        r"(?:不|未|禁止|别|无|不算|不计|禁用|不考虑|不用|没有|只|仅)吞|"
        r"吃(?:掉|下|了)?(?:[0-9零一两二三四五六]+(?:人|个|名|位)|鱼|队友|乌尔比安|红蒂|归鲨|深巡|斯卡蒂|"
        r"浊心斯卡蒂|克莱门莎|归溟幽灵鲨)|"
        r"单人|单挂|单独|独自|裸(?:打|上阵)|(?:不带|不含|不算|禁用|没有|无|不考虑|排除|去掉)(?:其他|任何|其余)?"
        r"(?:阿戈尔|队友|辅助|干员|乌尔比安|红蒂|归鲨|深巡|斯卡蒂|浊心斯卡蒂|归溟幽灵鲨)|"
        r"(?:只带|仅带|限定)(?![^，。？]{0,5}(?:装备|成品|层数|时间|目标|领袖))|"
        r"站位|阵容如下|阵容[为是：:]|固定阵容|队友[为是：:]|攻击力\+|"
        r"[0-5零一两二三四五]人阿|(?<![0-9十百])[0-5零一两二三四五]阿|阿戈尔[0-5零一两二三四五]人", text)
    return bool(
        "克莱门莎" in text
        and re.search(r"阿戈尔|[0-9一二三四五六七八九十百]+阿|阿[0-9]|灵巧|\d+层?灵|追精锐|升精锐", text)
        and not explicit
    )


DEVOUR_GUIDE = (
    "未指定吞噬条件的终局阿戈尔克莱门莎，按玩家经验先测六阿吞五人，乌尔比安相邻。"
    "可用相对格(行,列,dir)依次为克莱门莎(10,7,RIGHT)、乌尔比安(10,8,UP)、斯卡蒂(11,8,LEFT)、"
    "深巡(11,7,LEFT)、归溟幽灵鲨(11,6,UP)、浊心斯卡蒂(12,6,LEFT)。"
    "若比较灵巧投资，可再用霜叶(9,6,RIGHT)和卡达(12,7,RIGHT)。普通40灵和精锐20灵无覆盖保持这套位置，"
    "精锐20灵有覆盖仅把霜叶移到(10,6,RIGHT)。仅在玩家未指定时采用，阿戈尔可先取400层。"
    "以实际 devour_targets 和 devour.atkFinal 验算，约4000只是经验量级，严禁另加。"
    "核对乌尔比安特质的生效时窗，不能给吞噬最终加攻再乘一次。说明吞谁、加多少、换掉了哪位辅助。"
    "玩家明示的阵容、方向和人数优先。"
)

TRIGGER_GUIDE = (
    "核对技能等级、实际消耗 effective_sp_cost、回技及开技次数。"
    "若多数开技由冻河在操作冷却中触发，须用同阵容、目标、窗口、种子单独补测顶层参数"
    " tocka_respects_cooldown=true，分别标注两种假设及排序。不要把每6帧尝试等同于保证能开。"
    "如果精锐减耗后能回满而普通不能，未指定精锐时补测该输出位 elite=false，其余不变。"
)


def _control_key(result, plan, point, fight, slot):
    # Labels and other plans in a batch can change. Everything that affects
    # this unit's team, target, time and refund regime must stay fixed.
    target = fight["target"]
    return json.dumps([
        result.get("model"), result.get("window_s"), result.get("seeds"), result.get("lock_layers"),
        {k: v for k, v in result.get("rules", {}).items() if k != "tocka_respects_cooldown"},
        target, result.get("targets", {}).get(target, {}).get("stats"), slot,
        plan.get("roster"), plan.get("placements", {}).get(target), plan.get("layers"),
        plan.get("output_windows_s"), point.get("x"), point.get("bonds"),
    ], sort_keys=True, ensure_ascii=False)


class CombatReview:
    def __init__(self, question, model):
        self.devour = default_devour(question)
        self.model = model
        self.short = set()
        self.fed = set()
        self.bypass = {}
        self.controls = set()

    def observe(self, result):
        if not result.get("complete") or result.get("model") != self.model:
            return
        control = result.get("rules", {}).get("tocka_respects_cooldown")
        for plan in result.get("plans", []):
            for point in plan.get("points", []):
                for fight in point.get("fights", []):
                    if fight.get("warnings"):
                        continue
                    panels = fight.get("panels_first_seed", {})
                    for slot in plan.get("focus", []):
                        panel = panels.get(slot, {})
                        name = panel.get("name", slot)
                        if self.devour and name == "克莱门莎":
                            # Repositioning the same roster to repair the chain is allowed.
                            # Swapping gear, teammates, aura coverage or seeds is not.
                            roster = [{k:v for k,v in u.items() if k not in {"row","col","dir"}}
                                      for u in plan.get("roster", [])]
                            case = _control_key(result, dict(plan, roster=roster, placements={}),
                                                point, fight, slot), panel.get("elite"), panel.get("agility_covered")
                            victims = panel.get("devour_targets", ())
                            places = plan.get("placements", {}).get(fight["target"], {})
                            pos = places.get(slot)
                            adjacent = any(
                                pos and (other := places.get(key)) and other_panel.get("name") == "乌尔比安"
                                and abs(pos[0] - other[0]) + abs(pos[1] - other[1]) == 1
                                for key, other_panel in panels.items()
                            )
                            buff = (panel.get("devour") or {}).get("atkFinal")
                            fed = (len({t.get("slot") for t in victims if t.get("slot")}) >= 5 and adjacent
                                   and any(t.get("name") == "乌尔比安" for t in victims)
                                   and buff and buff == sum(t.get("attack", 0) for t in victims))
                            (self.fed if fed else self.short).add(case)
                        stats = fight.get("units", {}).get(slot, {}).get("skill_stats") or {}
                        casts = stats.get("casts", 0)
                        forced = stats.get("tocka_s2_casts_during_cooldown", 0)
                        if control and casts and not forced:
                            self.controls.add(_control_key(result, plan, point, fight, slot))
                        elif forced > casts / 2 and casts >= 3:
                            self.bypass[_control_key(result, plan, point, fight, slot)] = (
                                f"{plan['label']}的{name}场均开技{casts:g}次，{forced:g}次发生在个人操作冷却内。"
                            )

    def gap(self):
        notes = []
        if self.short - self.fed:
            notes.append("克莱门莎缺少默认吞五人且乌尔比安相邻的同目标对照。保留现有结果，补测并核对实际吞噬名单。")
        for key, note in self.bypass.items():
            if key not in self.controls:
                notes.append(note + "缺少同条件限制冻河触发的对照，暂不能认定实战排名。")
                break
        return "".join(notes)
