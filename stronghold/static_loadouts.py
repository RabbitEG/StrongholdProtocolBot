"""Describe explicit, versioned operator loadouts for static calculations.

The selected module's stored attributes and talents apply at its stored level.
An unsupported/ambiguous request is deliberately returned without a single
attack or talent value, so a default cannot masquerade as the requested one.
"""

import json
import re

from .loadout_evidence import _code, _modules, _potentials, _scoped_conditions


def _talent_at(talent, rank):
    out = {k: v for k, v in talent.items() if k not in ("potMin", "potBelow")}
    node = talent
    while isinstance(node.get("potBelow"), dict) and rank < node.get("potMin", 0):
        node = node["potBelow"]
        out.update({k: v for k, v in node.items() if k not in ("potMin", "potBelow")})
    return out


def _talents(unit, module, potential, default):
    rank = potential - 1
    if default:
        return [_talent_at(t, rank) for t in unit.get("talents", [])]
    result = [_talent_at(t, rank) for t in unit.get("talentsBase", unit.get("talents", []))]
    for original in (module or {}).get("talentChanges", []):
        change = _talent_at(original, rank)
        index = change.pop("talentIndex", -1)
        match = next((i for i, t in enumerate(result) if t.get("index") == index and index >= 0), None)
        if match is None:
            result.append({"index": index, **change})
        else:
            old = result[match]
            merged = {**old, **change, "index": index}
            for key in ("name", "desc", "descRaw", "rangeGrid", "tokenKey"):
                if change.get(key) is None:
                    merged[key] = old.get(key)
            for key in ("bb", "bbStr"):
                merged[key] = {**(old.get(key) or {}), **(change.get(key) or {})}
            result[match] = merged
    # Optional module records may contain empty slots. Keep nameless
    # parameter-only effects but drop placeholders exactly as the engine does.
    return [row for row in result if any(row.get(k) for k in ("name", "desc", "bb", "tokenKey"))]


def _base_at(unit, potential):
    base = (unit.get("statsBase") or unit.get("stats") or {}).get("atk")
    if type(base) not in (int, float):
        return None
    rank = potential - 1
    for step in range(4, rank - 1, -1):
        changes = (unit.get("potDown") or {}).get(str(step), {})
        if "statsBase.atk" in changes:
            base = changes["statsBase.atk"]
        elif not unit.get("statsBase") and "stats.atk" in changes:
            base = changes["stats.atk"]
    return base if type(base) in (int, float) else None


def _cultivation(question, folder):
    q = re.sub(r"\s+", "", question)
    if re.search(
        r"(?:不同|对比|比较|任意|不限|不固定|不明确|不满|未满|没有满|低|高)练度|"
        r"练度(?:不定|不限|对比|未知|不明|待定|不清楚)|没有满练|不满练|未满练|低练",
        q,
    ):
        return None, None
    found = set()
    for m in re.finditer(r"练度(?:档位)?(?:为|是|设为|改为|改成)?([0-3])(?!\d)", q):
        found.add(int(m[1]))
    if re.search(r"(?:不加|无|没有|不计|不算|取消)(?:自持)?(?:练度|养成)|自持(?:未精|精零|精0)", q):
        found.add(0)
    if re.search(r"自持(?:精一|精1)(?!\d)", q):
        found.add(1)
    if re.search(r"自持(?:精二|精2)(?:[1-5]?\d级|未满级|不满级)", q) and not re.search(
        r"自持(?:精二|精2)60级", q
    ):
        found.add(2)
    if re.search(r"自持(?:精二|精2)60级|精二满级|(?<!不)(?<!未)(?<!非)满练|练度拉满", q):
        found.add(3)
    if re.search(r"自持(?:精二|精2)", q) and not found:
        return None, None
    if len(found) > 1:
        return None, None
    tier = next(iter(found), 3)
    try:
        effects = json.loads((folder / "effects.json").read_text(encoding="utf8"))
        buffs = effects[f"aceffect_char_{tier + 1}"]["buffs"]
        buff = next(b for b in buffs if b.get("key") == "char_attribute_mul")
        value = buff.get("bb", {}).get("atk", 1)
        return (tier, value) if type(value) in (float, int) and value > 0 else (None, None)
    except (OSError, ValueError, KeyError, StopIteration, TypeError):
        return None, None


def _name_key(name):
    return re.sub(r"[\s“”‘’《》「」()（）]", "", name or "").lower()


def _local_question(unit, question, folder, roster):
    try:
        if roster is None:
            data = json.loads((folder / "chess.json").read_text(encoding="utf8"))
            roster = {v.get("name") for v in data.values() if isinstance(v, dict)}
        names_text = question
        # A module name can itself contain another operator's name, e.g.
        # 帕拉斯「故乡的山岩」 contains 山. It is not a second subject.
        for mod in unit.get("modules") or ():
            name = mod.get("name") or ""
            for spelling in (name, re.sub(r"[“”‘’《》「」]", "", name)):
                if spelling:
                    names_text = names_text.replace(spelling, " " * len(spelling))
        names = {name for name in roster if name and name in names_text}
    except (OSError, ValueError, TypeError, AttributeError):
        names = set()
    # Do not mistake 斯卡蒂 inside 浊心斯卡蒂 for an extra actor.
    names = {n for n in names if not any(n != other and n in other for other in names)}
    if len(names) <= 1:
        return question, False
    return _scoped_conditions(question, unit.get("name", ""), names), True


def _selections(unit, q):
    available = unit.get("modules") or []
    default = unit.get("module") or {}
    # Ordinary rows can carry an inactive future-module ID at level 0.
    default_id = (default.get("id") if default.get("active") else None) or "none"
    by_id = {m.get("uniEquipId"): m for m in available if m.get("uniEquipId")}
    selected = set()
    module_choices = _modules(q)
    if "none" in module_choices:
        selected.add("none")
    if "default" in module_choices:
        selected.add(default_id)
    for mod in available:
        names = {mod.get("uniEquipId", ""), mod.get("name", ""), mod.get("typeName", "")}
        if any(len(_name_key(name)) > 1 and _name_key(name) in _name_key(q) for name in names):
            selected.add(mod["uniEquipId"])
        if _code(mod.get("typeName", "")) in module_choices:
            selected.add(mod["uniEquipId"])
    if re.search(r"有无模组|带不带模组|装不装模组|是否(?:带|装|使用)模组", q):
        selected.update(("none", default_id))
    unknown = bool(module_choices - {"none", "default"} - {_code(m.get("typeName", "")) for m in available})
    if re.search(
        r"不同模组|各种模组|任意模组|不限模组|不限制模组|不指定模组|"
        r"模组(?:对比|比较|任选|不限|不限制|不指定|不明|未知|不清楚|不确定|待定)",
        q,
    ):
        selected.update(["none", *by_id])
    if not selected and re.search(r"(?:带|用|使用|选择|装备|换成|指定)[^，。；]{1,14}模组", q):
        unknown = True
    if not selected and not unknown:
        selected.add(default_id)
    # An explicitly requested level must match the single level in this version's data.
    levels = {
        int(m[1]) for m in re.finditer(r"(?:模组(?:为|是|等级)?|模组等级)([1-3])级?|([1-3])级模组", q) if m[1]
    }
    levels.update(int(m[1]) for m in re.finditer(r"([1-3])级模组", q))
    levels.update(int(m[1]) for m in re.finditer(r"([1-3])级[^，。；]{0,12}模组", q))
    levels.update(int(m[1]) for m in re.finditer(r"模组(?:等级)?(?:为|是)?([1-3])级", q))
    if levels and any(
        key == "none" or key not in by_id or by_id[key].get("level") not in levels for key in selected
    ):
        unknown = True
    return sorted(selected), by_id, default_id, unknown


def describe(chess_unit, question, folder, *, roster=None):
    """Return the resolved panel, trait and talents, or explicitly unresolved choices."""
    unit, q = chess_unit, re.sub(r"\s+", "", question or "")
    local, multiple_actors = _local_question(unit, q, folder, roster)
    modules, by_id, default_id, unknown_module = _selections(unit, local)
    potential_values = _potentials(local)
    potential_unclear = (
        len(potential_values) > 1
        or bool(
            re.search(
                r"不同潜|潜能?(?:不限|不明|未知|对比|比较)|低潜|不满潜|"
                r"(?:[1-6一二三四五六]潜(?:到|至|/|、|和|~|～|-)[1-6一二三四五六满]|"
                r"潜能?[1-6一二三四五六](?:到|至|/|、|和|~|～|-)[1-6一二三四五六满]|"
                r"[1-6一二三四五六](?:到|至|/|、|和|~|～|-)[1-6一二三四五六满]潜)",
                local,
            )
        )
        or ("潜" in local and not potential_values and not re.search(r"默认潜|潜能?默认", local))
    )
    potential = (
        next(iter(potential_values))
        if len(potential_values) == 1 and not potential_unclear
        else (6 if not potential_unclear else None)
    )
    cultivate, multiplier = _cultivation(local, folder)
    # An unscoped condition in a multi-operator question is not a default.
    if multiple_actors and not local and re.search(r"模组|潜能|[一二三四五六1-6]潜|练度|满练", q):
        unknown_module = True
        potential = cultivate = multiplier = None
    out = {
        "基础攻击": None,
        "满练攻击未计局内加成": None,
        "当前练度攻击未计局内加成": None,
        "模组": None,
        "特性": None,
        "模组特性": None,
        "满潜天赋及已计潜能参数": None,
        "当前潜能天赋及已计潜能参数": None,
    }
    if unknown_module or len(modules) != 1 or potential is None or cultivate is None or multiplier is None:
        out["配置待核验"] = "模组、模组等级、潜能或练度有多个选择或无法唯一确认；不得用默认面板和天赋代替。"
        out["可选模组"] = [
            "无模组" if key == "none" else by_id[key].get("name")
            for key in modules
            if key == "none" or key in by_id
        ]
        if not unknown_module and potential is not None and cultivate is not None and multiplier is not None:
            base = _base_at(unit, potential)
            if base is not None:
                candidates = []
                for key in modules:
                    mod = None if key == "none" else by_id.get(key)
                    if key != "none" and mod is None:
                        continue
                    attack = base + ((mod or {}).get("attr") or {}).get("atk", 0)
                    candidates.append(
                        {
                            "模组": mod.get("name") if mod else "无模组",
                            "模组等级": mod.get("level") if mod else None,
                            "基础攻击": attack,
                            "当前练度攻击未计局内加成": round(attack * multiplier, 6),
                        }
                    )
                out["各模组面板候选"] = candidates
                out["候选说明"] = "各候选需分别核对对应特性和天赋，不能套用默认模组天赋。"
        return out
    key = modules[0]
    mod = None if key == "none" else by_id.get(key)
    if key != "none" and mod is None:
        out["配置待核验"] = "所需模组不在版本数据中。"
        return out
    base = _base_at(unit, potential)
    if base is None:
        out["配置待核验"] = "当前潜能的基础攻击无法从版本数据核验。"
        return out
    attack = base + ((mod or {}).get("attr") or {}).get("atk", 0)
    trait = (mod or {}).get("traitOverride") or unit.get("traitBase") or unit.get("trait") or {}
    if key == default_id:
        trait = unit.get("trait") or trait
    talents = _talents(unit, mod, potential, key == default_id)
    details = [(re.sub(r"（[+＋]\d+(?:\.\d+)?%?）", "", t.get("desc") or ""), t.get("bb")) for t in talents]
    out.update(
        {
            "基础攻击": attack,
            "当前练度攻击未计局内加成": round(attack * multiplier, 6),
            "满练攻击未计局内加成": round(attack * multiplier, 6) if cultivate == 3 else None,
            "模组": mod.get("name") if mod else "无模组",
            "模组等级": mod.get("level") if mod else None,
            "潜能": potential,
            "练度档位": cultivate,
            "练度攻击倍率": multiplier,
            "特性": trait.get("desc"),
            "模组特性": trait.get("moduleDesc"),
            "当前潜能天赋及已计潜能参数": details,
            "满潜天赋及已计潜能参数": details if potential == 6 else None,
            "配置说明": "基础攻击已含所选模组、潜能，不含局内加成；当前练度攻击另外乘入自持练度倍率。",
        }
    )
    return out
