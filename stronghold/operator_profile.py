"""Resolve a CN operator's out-of-battle attributes and readable level-specific effects."""
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
import json
from fractions import Fraction
import re

from .operator_data import ATTRIBUTES


class ProfileError(ValueError):
    """A player-facing explanation for a combination that cannot be equipped."""


STAT_KEYS = {
    "atk": "atk", "def": "def", "max_hp": "maxHp", "cost": "cost", "respawn_time": "respawnTime",
    "magic_resistance": "magicResistance", "attack_speed": "attackSpeed", "block_cnt": "blockCnt",
}
STAT_NAMES = {
    "maxHp": "生命", "atk": "攻击", "def": "防御", "magicResistance": "法抗", "cost": "费用",
    "maxDeployCount": "部署上限", "maxDeckStackCnt": "持有上限",
    "blockCnt": "阻挡", "baseAttackTime": "基础间隔", "respawnTime": "再部署", "attackSpeed": "攻速",
}
_RECOVERY = {"INCREASE_WITH_TIME": "自动回复", "INCREASE_WHEN_ATTACK": "攻击回复",
             "INCREASE_WHEN_TAKEN_DAMAGE": "受击回复", 8: ""}
_TRIGGER = {"MANUAL": "手动触发", "AUTO": "自动触发", "PASSIVE": "被动"}
_PARAM = re.compile(r"\{(-?)([^{}:]+)(?::([^}]*))?\}")
_MARKUP = re.compile(r"<(?:[@$][^<>]*|/)>")
_MODES = {"ISW": "集成战略", "RA": "生息演算", "SO": "指定集成战略主题"}
_FAVOR = {0: 0, 2732: 50, 10070: 100}


def _number(n):
    return int(n) if int(n) == n else n


def effect(template, row):
    """Only resolve game parameter syntax. Keep visible names such as <替身>."""
    values = {x["key"].casefold(): x["value"] for x in row.get("blackboard") or []}
    if "duration" in row:
        values.setdefault("duration", row["duration"])

    def replace(m):
        neg, key, fmt = m.groups()
        value = values.get(key.casefold())
        if value is None:
            raise ProfileError("这档效果的数值资料不全，请核对国服原表。")
        value = Decimal(str(value)) * (-1 if neg else 1)
        percent = (fmt or "").endswith("%")
        if percent:
            value *= 100
        if fmt and "." in fmt:
            digits = len(fmt.rstrip("%").split(".")[1])
            return f"{value:.{digits}f}" + ("%" if percent else "")
        return format(value.normalize(), "f") + ("%" if percent else "")

    plain = _MARKUP.sub("", template or "").replace("\\n", "\n")
    return _PARAM.sub(replace, plain).strip()


def _limit(value, default, low, high, label):
    if value is None:
        return default
    if type(value) is not int or not low <= value <= high:
        raise ProfileError(f"{label}须在 {low} 至 {high} 之间。")
    return value


def _unlock(row):
    return int(row["phase"].split("_")[-1]), row["level"]


def _choose(group, state, potential):
    def priority(r):
        return _unlock(r["unlockCondition"]), r["requiredPotentialRank"]
    rows = (r for r in group.get("candidates") or [] if priority(r)[0] <= state
            and r["requiredPotentialRank"] < potential)
    return max(rows, key=priority, default=None)


def _growth(lo, hi, key, level):
    start, end = lo["data"][key], hi["data"][key]
    if start == end:
        return _number(start)
    width = hi["level"] - lo["level"]
    growth = (end - start) * (level - lo["level"])
    return start + (2 * growth + width) // (2 * width)


def _attributes(profile, state, trust, potential, module):
    elite, level = state
    lo, hi = profile["phases"][elite]["attributesKeyFrames"]
    base, favor, pots = {}, {}, {}
    for key in (*ATTRIBUTES, "attackSpeed"):
        base[key] = _growth(lo, hi, key, level)
        bonus = profile["favorKeyFrames"][-1]["data"][key]
        if bonus:
            # CN table frames go from 0 to 50. Two trust points give one step.
            favor[key] = round(Fraction(bonus * (min(trust, 100) // 2), 50))
    for rank in (profile["potentialRanks"] or [])[:potential - 1]:
        if rank["buff"]:
            for mod in rank["buff"]["attributes"]["attributeModifiers"]:
                if mod["formulaItem"] != "ADDITION":
                    raise ProfileError("新潜能的属性算法尚待核实。")
                key = STAT_KEYS[mod["attributeType"].lower()]
                pots[key] = pots.get(key, 0) + _number(mod["value"])
    values = {k: v + favor.get(k, 0) + pots.get(k, 0) + module.get(k, 0) for k, v in base.items()}
    return dict(base=base, trust=favor, potential=pots, module=module, total=values)


@lru_cache(maxsize=1)
def corrections():
    notes = Path(__file__).with_name("data") / "operator_corrections.json"
    return {(r["character"], r["skill"]): r for r in json.loads(notes.read_text(encoding="utf-8"))}


def rank_name(rank):
    return f"{rank}级" if rank <= 7 else f"专{rank - 7}"


def _skill(slot, item, skill, state, common, rank):
    elite, level = _unlock(item["unlockCond"])
    if (elite, level) > state:
        if rank is not None:
            raise ProfileError(f"{slot}技能需精{elite} {level}级解锁。")
        return dict(slot=slot, name=skill["levels"][0]["name"], locked=f"精{elite}解锁")
    reqs = [*common, *(item["levelUpCostCond"] or [])]
    limit = min(len(skill["levels"]), 1 + sum(_unlock(x["unlockCond"]) <= state for x in reqs))
    if rank is not None and (type(rank) is not int or not 1 <= rank <= limit):
        raise ProfileError(f"当前练度下，{slot}技能可选1级至{rank_name(limit)}。")
    rank = rank or limit
    row = skill["levels"][rank - 1]
    sp = row["spData"]
    info = dict(slot=slot, name=row["name"], rank=rank, rank_label=rank_name(rank), max_rank=limit,
                recovery=_RECOVERY[sp["spType"]], trigger=_TRIGGER[row["skillType"]],
                text=effect(row["description"], row), range_id=row["rangeId"])
    if row["skillType"] != "PASSIVE":
        info.update(initial=sp["initSp"], cost=sp["spCost"])
    if row["durationType"] == "AMMO":
        info["ammo"] = True
    elif row["duration"] > 0:
        info["duration"] = _number(row["duration"])
    if sp["maxChargeTime"] > 1 or "可充能" in info["text"]:
        info["charges"] = sp["maxChargeTime"]
    return info


def _module_options(form):
    options = []
    for module in form["modules"]:
        info = module["info"]
        code = info["typeName1"] + "-" + info["typeName2"]
        scope = _MODES.get(info["typeName1"], "限定模式") if info["isSpecialEquip"] else ""
        options.append(dict(code=code, name=info["uniEquipName"], scope=scope,
                            elite=int(info["unlockEvolvePhase"][-1]), level=info["unlockLevel"]))
    return options


def _find_module(options, query):
    if not options:
        raise ProfileError("该形态没有可升级模组。")
    key = str(query).upper().strip().replace("Δ", "D").replace("Α", "A").replace("Β", "B")
    hits = [i for i, o in enumerate(options)
            if key in (o["code"], o["code"].split("-")[-1], o["name"].upper())
            or (not key and len(options) == 1)]
    if len(hits) != 1:
        raise ProfileError("请指定一件模组，可选" + "、".join(o["code"] for o in options) + "。")
    return hits[0]


def _summons(form, phase, state):
    entries = []
    names = {**STAT_KEYS, "max_deck_stack_cnt": "maxDeckStackCnt", "max_deploy_count": "maxDeployCount"}
    for token, changes in phase["tokenAttributeBlackboard"].items():
        actor = form["tokens"][token]
        slot = next((i for i, s in enumerate(form["profile"]["skills"], 1) if s["overrideTokenKey"] == token), None)
        elite, level = state
        lo, hi = actor["phases"][elite]["attributesKeyFrames"]
        bonus = {names[v["key"]]: _number(v["value"]) for v in changes}
        base = {}
        for key in bonus:
            # A zero in a count field may delegate the cap to a talent or a skill.
            if key in ("maxDeckStackCnt", "maxDeployCount"):
                continue
            base[key] = _growth(lo, hi, key, level)
        entries.append(dict(name=actor["name"], skill=slot, bonus=bonus, base=base,
                            with_module={k: v + bonus[k] for k, v in base.items()}))
    return entries


def module_at(form, options, query, level, state, trust, potential):
    idx = _find_module(options, query)
    item, option = form["modules"][idx], options[idx]
    if (option["elite"], option["level"]) > state:
        raise ProfileError(f"{option['code']}要求精{option['elite']} {option['level']}级。")
    level = _limit(level, 3, 1, 3, "模组等级")
    favor = item["info"]["unlockFavors"] or {}
    need = _FAVOR[favor.get(str(level), 0)]
    if trust < need:
        raise ProfileError(f"{option['code']}升至{level}级需信赖{need}%。")
    phase = item["phases"][level - 1]
    attributes = {STAT_KEYS[b["key"]]: _number(b["value"]) for b in phase["attributeBlackboard"]}
    effects = []
    for part in phase["parts"]:
        token = part["isToken"]
        trait = _choose(part["overrideTraitDataBundle"], state, potential)
        if trait:
            for key, title in (("overrideDescripton", "特性更新"), ("additionalDescription", "特性追加")):
                if trait.get(key):
                    effects.append(dict(title=title, token=token, text=effect(trait[key], trait)))
        talent = _choose(part["addOrOverrideTalentDataBundle"], state, potential)
        if talent:
            text = talent.get("upgradeDescription") or talent.get("description")
            if text:
                effects.append(dict(title=talent.get("name") or "天赋变化", token=token,
                                    text=effect(text, talent), index=talent["talentIndex"]))
    return dict(code=option["code"], name=option["name"], scope=option["scope"],
                level=level, stats=attributes, effects=effects, summons=_summons(form, phase, state))


def profile_at(form, *, elite=None, level=None, trust=None, potential=None,
               skill=None, rank=None, module=None, module_level=None):
    """One form, one consistent build. Default to a maxed level with no duplicates or module."""
    p = form["profile"]
    mode = form["kind"] == "mode"
    last = len(p["phases"]) - 1
    elite = _limit(elite, last, 0, last, "精英阶段")
    cap = p["phases"][elite]["maxLevel"]
    state = elite, _limit(level, cap, 1, cap, f"精{elite}的等级")
    potential = _limit(potential, 1, 1, 1 + p["maxPotentialLevel"], "潜能")
    trust = _limit(trust, 0 if mode else 100, 0, 200, "信赖百分比")
    if mode and trust:
        raise ProfileError("模式专属角色只列资料基础值，不推定局内信赖。")
    options = _module_options(form)
    chosen = None
    if module or module_level is not None:
        chosen = module_at(form, options, module or "", module_level, state, trust, potential)
    stats = _attributes(p, state, trust, potential, chosen["stats"] if chosen else {})
    traits = _choose(p["trait"] or {}, state, potential) or {}
    trait = effect(traits.get("overrideDescripton") or p["description"], traits)
    talents = []
    for index, talent in enumerate(p["talents"] or []):
        row = _choose(talent, state, potential)
        if row and not row["isHideTalent"] and row["description"]:
            talents.append(dict(index=index, title=row["name"], text=effect(row["description"], row)))
    if not form["skills"] and (skill is not None or rank is not None):
        raise ProfileError(f"{form['name']}没有可升级的技能。")
    _limit(skill, None, 1, len(form["skills"]), "技能序号")
    skills = []
    for slot, (item, raw) in enumerate(zip(p["skills"], form["skills"], strict=True), start=1):
        if skill is None or slot == skill:
            result = _skill(slot, item, raw, state, p["allSkillLvlup"] or [],
                            rank if skill or _unlock(item["unlockCond"]) <= state else None)
            if skill and "locked" in result:
                raise ProfileError(f"{slot}技能{result['locked']}。")
            note = corrections().get((form["char_id"], item["skillId"]))
            if note and note["original"] in result.get("text", ""):
                result["correction"] = note
            skills.append(result)
    return dict(id=form["char_id"], name=form["name"], kind=form["kind"],
                stars=int(p["rarity"][-1]), profession=form["profession"], branch=form["branch"],
                en=p["appellation"], position="远程位" if p["position"] == "RANGED" else "近战位",
                tags=p["tagList"] or [], elite=elite, level=state[1], trust=trust, potential=potential,
                stats=stats, trait=trait, talents=talents, skills=skills, module=chosen, options=options,
                potential_steps=[effect(r["description"], r) for r in p["potentialRanks"] or []],
                range_id=traits.get("rangeId") or p["phases"][elite]["rangeId"])
