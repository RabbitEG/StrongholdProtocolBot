"""Check explicit, fixed player equipment against measured battle rosters."""

from collections import Counter
from functools import lru_cache
from pathlib import Path
import json
import re


_CHOICE = re.compile(
    r"选哪件装备|装备(?:怎么|如何)(?:选|配)|"
    r"有无装备|带不带|带与不带|带和不带|装备(?:排行|排名)|"
    r"(?:所有|全部|不同|任意|随机)(?:的)?(?:装备|配装|组合)|"
    r"(?:扫描|遍历|穷举)(?:.{0,6})(?:装备|配装)"
)
_NEGATED = re.compile(r"(?:不|没|无|别|不要|无需|不再)(?:要|用|带|装|佩戴|携带|穿戴)?$")
_WEAR = re.compile(r"(?:带上|戴上|装上|穿上|携带|佩戴|穿戴|装备|配备|带|戴|穿|装)")
_EMPTY = re.compile(
    r"(?:不带|不装|不穿|没有|无|空|零)(?:任何|全部|额外)?(?:装备|配装)|"
    r"(?:装备|配装)(?:为空|为零|为0|清空|全无)|裸装|空装"
)


def _catalog(root):
    path = Path(root) / "data/versions/act3autochess-v3_1_1/items.json"
    try:
        stat = path.stat()
    except (OSError, ValueError, TypeError):
        return {}, {}
    return _read_catalog(str(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=8)
def _read_catalog(path, _modified, _size):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}, {}
    records = raw.values() if isinstance(raw, dict) else raw if isinstance(raw, list) else ()
    by_name, by_id = {}, {}
    for row in records:
        if not isinstance(row, dict) or row.get("itemType") != "EQUIP":
            continue
        name, item_id = row.get("name"), row.get("id")
        if not isinstance(name, str) or not name or not isinstance(item_id, str):
            continue
        golden = row.get("isGolden")
        if type(golden) is not bool:
            continue
        by_name.setdefault(name, {}).setdefault(golden, set()).add(item_id)
        by_id[item_id] = (name, golden)
    return by_name, by_id


def _clauses(question, operators):
    names = sorted((n for n in operators if isinstance(n, str) and n), key=len, reverse=True)
    if not names:
        return
    names_re = re.compile("|".join(map(re.escape, names)))
    for clause in re.split(r"[，,。；;！？?!\n]", re.sub(r"\s+", "", question)):
        occurrences = list(names_re.finditer(clause))
        if not occurrences:
            if len(names) == 1:
                yield names[0], clause
            continue
        first_verb = _WEAR.search(clause)
        if (
            len(occurrences) > 1
            and first_verb
            and first_verb.start() >= occurrences[-1].end()
            and not re.search(r"谁|哪个|哪位|分别|各自", clause[: first_verb.start()])
            and re.search(r"都|均|每人|各带", clause[occurrences[-1].end() : first_verb.end()])
        ):
            for actor in dict.fromkeys(match.group() for match in occurrences):
                yield actor, clause
            continue
        for i, match in enumerate(occurrences):
            end = occurrences[i + 1].start() if i + 1 < len(occurrences) else len(clause)
            # Include the prefix for “给甲带…” but never borrow another actor's conditions.
            start = 0 if i == 0 else match.start()
            yield match.group(), clause[start:end]


def _requirements(question, operators, catalog):
    requirements = {}
    item_re = (
        re.compile("|".join(map(re.escape, sorted(catalog, key=len, reverse=True)))) if catalog else None
    )
    for actor, clause in _clauses(question, operators):
        if not clause or _CHOICE.search(clause):
            continue
        item_matches = list(item_re.finditer(clause)) if item_re else []
        # Only choices between the equipment itself relax this constraint.
        # Comparing S1 vs S3 with one fixed item is still a fixed loadout.
        if len(item_matches) > 1 and any(
            re.search(r"还是|或者|或", clause[left.end() : right.start()])
            for left, right in zip(item_matches, item_matches[1:])
        ):
            continue
        if re.search(
            r"(?:金装|金色装备|进阶装备).{0,5}(?:还是|或者|或).{0,6}(?:普通|白|无装备|空装)", clause
        ):
            continue
        # Comparisons between equipped and unequipped cases are an axis, not a fixed condition.
        if item_matches and re.search(r"不(?:带|装|穿)|无装备|空装", clause):
            continue
        if _EMPTY.search(clause) and not re.search(r"(?:其他|别的|其余|额外)装备", clause):
            requirements.setdefault(actor, []).append(("empty", None, None, 0))
            continue
        if item_matches:
            first = item_matches[0]
            before = clause[: first.start()]
            verbs = list(_WEAR.finditer(before))
            reversed_assignment = (
                not verbs
                and not re.search(r"不(?:把|将)", before)
                and bool(re.search(r"(?:给|配给|装给)" + re.escape(actor), clause[first.end() :]))
            )
            if not reversed_assignment and (not verbs or _NEGATED.search(before[: verbs[-1].start()])):
                continue
            # “带 A 和 B 分别测试” expresses alternatives; “带 A 和 B” is a loadout.
            if len(item_matches) > 1 and re.search(r"分别|各自|对比|对照", clause):
                continue
            for i, match in enumerate(item_matches):
                start = (verbs[-1].end() if verbs else 0) if i == 0 else item_matches[i - 1].end()
                modifier = clause[start : match.start()]
                if re.search(r"不(?:带|装|穿)|(?:还是|或者|或)", modifier):
                    continue
                gold = (
                    True
                    if re.search(r"(?:金色|金|进阶|升级|精锐)(?:的)?$", modifier)
                    else (False if re.search(r"(?:普通|白色|白|初始|基础)(?:的)?$", modifier) else None)
                )
                count = (
                    2
                    if re.search(
                        r"(?:两|二|2|双)(?:件|个|把)?(?:金色|金|进阶|普通|白色|白|基础)?(?:的)?$", modifier
                    )
                    else 1
                )
                requirements.setdefault(actor, []).append(("item", match.group(), gold, count))
        elif re.search(r"(?:金装|金色装备|进阶装备)", clause) and not re.search(
            r"不(?:带|装|穿)|不要|无金装", clause
        ):
            count = 2 if re.search(r"(?:两|二|2|双)(?:件|个)?(?:金装|金色装备|进阶装备)", clause) else 1
            requirements.setdefault(actor, []).append(("gold", None, True, count))
    return requirements


def _alternative_loadouts(piece, item_re):
    """A slash may separate loadouts, but also skills or layers of one fixed loadout."""
    if not item_re or not re.search(r"[/／]", piece):
        return False
    parts = re.split(r"[/／]", piece)
    equipped = sum(bool(item_re.search(p)) for p in parts)
    return equipped > 1 or (equipped == 1 and any(
        not item_re.search(p) and re.search(
            r"空装|裸装|无装备|不带装备|什么都不(?:带|做)|(?:^|只|不)转(?:职|[\u4e00-\u9fff])", p
        ) for p in parts
    ))


def _inherited_requirements(question, operators, catalog, previous):
    """Merge only supplied player turns; unknown equipment remains unconstrained."""
    state = {}
    item_re = (
        re.compile("|".join(map(re.escape, sorted(catalog, key=len, reverse=True)))) if catalog else None
    )
    names = {n for n in operators if isinstance(n, str) and n}
    for turn in (*previous, question):
        if not isinstance(turn, str):
            continue
        touched = set()
        for clause in re.split(r"[，,。；;！？?!\n]", re.sub(r"\s+", "", turn)):
            if not clause:
                continue
            # Team-wide conditions have their own lifecycle in roster_gap;
            # never turn them into an individual equipment requirement.
            if re.search(r"全员|全队|全体|所有人|所有干员|全部干员|每个干员", clause):
                continue
            named = {name for name in names if name in clause}
            # A nameless follow-up can refer to the one previously specified wearer,
            # but cannot choose between multiple wearers.
            candidates = names if named or len(names) == 1 else set(state) if len(state) == 1 else names
            pieces = list(_clauses(clause, candidates))
            if not pieces:
                continue
            for actor, piece in pieces:
                matches = list(item_re.finditer(piece)) if item_re else []
                item_names = [m.group() for m in matches]
                variable = bool(
                    _CHOICE.search(piece)
                    or _alternative_loadouts(piece, item_re)
                    or (
                        len(matches) > 1
                        and (
                            re.search(r"分别|各自|对比|对照", piece)
                            or any(
                                re.search(r"还是|或者|或", piece[a.end() : b.start()])
                                for a, b in zip(matches, matches[1:])
                            )
                        )
                    )
                    or re.search(
                        r"(?:金装|金色装备|进阶装备).{0,5}(?:还是|或者|或).{0,6}(?:普通|白|无装备|空装)",
                        piece,
                    )
                    or item_names
                    and re.search(r"不(?:带|装|穿)|无装备|空装", piece)
                    and re.search(r"还是|或者|比较|对比|差多少|有无", piece)
                )
                if variable:
                    # Alternative equipment is no longer an invariant. Preserve
                    # other named items only when this isn't an unspecified replacement.
                    if re.search(r"换|替|改", piece) or not item_names:
                        state.pop(actor, None)
                    else:
                        state[actor] = [
                            r for r in state.get(actor, ()) if r[0] == "item" and r[1] not in item_names
                        ]
                        if not state[actor]:
                            state.pop(actor, None)
                    touched.add(actor)
                    continue
                remove = re.search(r"(?:卸下|移除|摘下|脱下|拿掉|去掉|不再带|不再装|不带|不装|不穿)", piece)
                if remove:
                    if not item_names and re.search(r"(?:其他|别的|其余|额外)装备", piece):
                        continue
                    if not item_names and re.search(r"装备|配装|全部|所有", piece):
                        state[actor] = [("empty", None, None, 0)]
                    else:
                        current = [
                            r for r in state.get(actor, ()) if r[0] != "empty" and r[1] not in item_names
                        ]
                        current.extend(("absent", name, None, 0) for name in dict.fromkeys(item_names))
                        if current:
                            state[actor] = current
                        else:
                            state.pop(actor, None)
                    touched.add(actor)
                    continue
                change = re.search(r"换成|换为|改成|改为|改带|改用|替换成|替换为", piece)
                added = re.search(
                    r"再(?:加|带|装|给|配)|(?:加|带|装|补)(?:上)?(?:一|1|第二|第2)件|第二件(?:装备)?(?:带|装|用|换成|改成)",
                    piece,
                )
                parsed_piece = piece
                old_names = []
                if change and item_names:
                    old_names = [m.group() for m in matches if m.end() <= change.start()]
                    parsed_piece = actor + "带" + piece[change.end() :]
                elif added and item_names and not _WEAR.search(piece[: matches[0].start()]):
                    parsed_piece = actor + "带" + piece[added.end() :]
                incoming = _requirements(parsed_piece, {actor}, catalog).get(actor, [])
                if not incoming:
                    continue
                if change and old_names:
                    retained = [r for r in state.get(actor, ()) if r[0] != "empty" and r[1] not in old_names]
                    state[actor] = retained + incoming
                elif added:
                    retained = [r for r in state.get(actor, ()) if r[0] != "empty"]
                    if re.search(r"第二件|第2件", piece) and len(retained) > 1:
                        retained = []  # no reliable slot identity in an unordered roster
                    state[actor] = retained + incoming
                elif actor in touched and not any(r[0] == "empty" for r in incoming):
                    # Repeated explicit clauses in one user turn can specify
                    # both equipment slots; mere repetition is not two copies.
                    retained = [r for r in state.get(actor, ()) if r[0] != "empty"]
                    state[actor] = retained + [r for r in incoming if r not in retained]
                else:
                    state[actor] = incoming
                touched.add(actor)
    return state


def requested_items_hint(question: str, operators: set[str], engine_root, *, previous=()) -> str:
    return fixed_equipment(question, operators, engine_root, previous=previous)[0]


def fixed_equipment(question: str, operators: set[str], engine_root, *, previous=()):
    """Describe only the fixed equipment constraints inherited from player turns."""
    if not isinstance(question, str) or not engine_root:
        return "", {}
    catalog, _ = _catalog(engine_root)
    requirements = _inherited_requirements(question, operators, catalog, previous)
    parts = []
    bindings = {}
    for actor, rows in requirements.items():
        labels = []
        names = Counter(name for _, name, _, _ in rows)
        for kind, name, gold, count in rows:
            if kind == "empty":
                labels.append("空装")
            elif kind == "absent":
                labels.append("不带" + name)
            elif kind == "gold":
                labels.append(f"{count}件金装")
            else:
                labels.append(
                    f"{count}件" + ("金色" if gold is True else "普通" if gold is False else "") + name
                )
                ids = catalog.get(name, {}).get(gold, ())
                if gold is not None and len(ids) == 1 and names[name] == 1:
                    key = next(iter(ids))
                    labels[-1] += f"（{key}）"
                    variants = set().union(*catalog[name].values())
                    bindings.setdefault(actor, {})[name] = (key, count, variants)
        if labels:
            parts.append(actor + "：" + "、".join(labels))
    return "；".join(parts), bindings


def bind_item_grades(submitted, bindings, aliases=None):
    """Disambiguate bare item names in fixed slots. Never add or replace an explicit ID."""
    plans = submitted.get("plans")
    if not bindings or not isinstance(plans, list) or submitted.get("matrix"):
        return False
    changed = False
    for plan in plans:
        if not isinstance(plan, dict) or not isinstance(plan.get("units"), list):
            continue
        for unit in plan["units"]:
            if not isinstance(unit, dict) or not isinstance(unit.get("name"), str):
                continue
            items = unit.get("items")
            if not isinstance(items, list) or not all(isinstance(v, str) for v in items):
                continue
            actor = unit["name"]
            try:
                if aliases:
                    actor = aliases.name_for_tool(actor, kind="operator")
                if actor not in bindings:
                    continue
                names = [aliases.name_for_tool(v, kind="equipment") for v in items] if aliases else items[:]
            except ValueError:
                continue  # The tool reports the ambiguous alias.
            for name, (key, count, variants) in bindings[actor].items():
                if name not in names or sum(v == name or v in variants for v in names) != count:
                    continue
                for i, value in enumerate(names):
                    if value == name:
                        items[i] = key
                        changed = True
    return changed


def _resolve_gear(gear, catalog, by_id):
    resolved = []
    for item in gear:
        key = item.get("id") if isinstance(item, dict) else item
        if isinstance(key, str) and key in by_id:
            resolved.append(by_id[key])
        elif (
            isinstance(item, dict)
            and item.get("name") in catalog
            and type(item.get("isGolden")) is bool
        ):
            resolved.append((item["name"], item["isGolden"]))
        elif isinstance(key, str) and key in catalog:
            # A compact name proves the item, not which upgrade it has.
            grades = catalog[key]
            resolved.append((key, next(iter(grades)) if len(grades) == 1 else None))
        else:
            resolved.append((None, None))
    return resolved


def measured_gear(gear, engine_root):
    """Return an observed equipment description only when every slot is identifiable."""
    if not isinstance(gear, list):
        return ""
    if not gear:
        return "空装"
    if not engine_root:
        return ""
    pieces = _resolve_gear(gear, *_catalog(engine_root))
    if any(not name or golden is None for name, golden in pieces):
        return ""
    return "、".join(("金色" if golden else "普通") + name for name, golden in pieces)


def align_equipment_labels(result, engine_root):
    """Reconcile literal equipment names with a single wearer's measured slot.

    A free-form plan title, a team, or a matrix cannot be interpreted this way.
    Keep comparison operands attached to their original measured plans.
    """
    if not engine_root or not result.get("complete") or result.get("matrix") or result.get("error"):
        return result
    plans = result.get("plans", ())
    if not plans or not all(isinstance(p.get("label"), str) for p in plans):
        return result
    labels = [p["label"] for p in plans]
    if len(set(labels)) != len(labels):
        return result
    catalog, by_id = _catalog(engine_root)
    changes = {}
    for plan, label in zip(plans, labels):
        roster = plan.get("roster", ())
        if len(roster) != 1 or plan.get("focus") != [roster[0].get("uid")]:
            continue
        gear = roster[0].get("items")
        if not isinstance(gear, list) or len(gear) != 1:
            continue
        prefix = re.match(r"^(普通|金色|进阶|基础)", label)
        named = label[prefix.end():] if prefix else label
        if named not in catalog:
            continue
        (actual, gold), = _resolve_gear(gear, catalog, by_id)
        if not actual or gold is None:
            continue
        if actual == named and (not prefix or (prefix[1] in ("金色", "进阶")) == gold):
            continue
        changes[label] = (("金色" if gold else "普通") if prefix else "") + actual
    if not changes:
        return result
    # Preserve an existing name when two different setups use the same item.
    used = set(labels) - changes.keys()
    for index, label in enumerate(labels, 1):
        if label in changes:
            while changes[label] in used:
                changes[label] += f"（方案 {index}）"
            used.add(changes[label])
    data = dict(result, plans=[dict(p, label=changes.get(p["label"], p["label"])) for p in plans],
                corrected_equipment_labels=changes)
    if "comparisons" in result:
        data["comparisons"] = [
            {key: changes.get(value, value) if key in ("left", "right") else value
             for key, value in pair.items()} for pair in result["comparisons"]
        ]
    return data


def requested_items_gap(question: str, operators: set[str], result: dict, engine_root, *, previous=()) -> str:
    """Return an actionable gap only for explicit fixed loadouts, not selection problems.

    Each supplied plan containing a constrained operator must meet the stated
    condition; unnamed gear stays free unless the player asks for an empty set.
    """
    if not isinstance(question, str) or not isinstance(result, dict) or not engine_root:
        return ""
    catalog, by_id = _catalog(engine_root)
    requirements = _inherited_requirements(question, operators, catalog, previous)
    if not requirements:
        return ""
    plans = result.get("plans")
    if not isinstance(plans, list) or not plans:
        return "题设指定了装备，但实测阵容缺失，无法核对。"
    # In a reassignment request the explicitly listed starting gear must
    # match the measured baseline. Unrelated fixed wearers still apply to
    # every alternative. Merely supplying owners cannot relax a fixed request.
    allocation = (result.get("matrix") or {}).get("allocation") or {}
    movement = allocation.get("movement") or {}
    base = movement.get("baseline")
    moving = set()
    if (base and movement.get("by_target")
            and re.search(r"挪|重分|重新分配|对调|换给|换人穿|让给|调给|移给|(?:改动|移|动|调)几?([一二两三四五六1-6])?件", question)
            and not re.search(r"锁定|固定(?:带|穿|戴)|始终|全程(?:带|穿|戴)|必须(?:带|穿|戴|留)|不(?:能|许|要)(?:挪|动|换|卸)", question)):
        moving = set(allocation["slots"])
    observed = set()
    for plan in plans:
        if not isinstance(plan, dict) or not isinstance(plan.get("roster"), list):
            return "题设指定了装备，但实测阵容缺失，无法核对。"
        for unit in plan["roster"]:
            if not isinstance(unit, dict) or unit.get("name") not in requirements:
                continue
            actor = unit["name"]
            if unit.get("uid") in moving and plan.get("label") != base:
                continue
            observed.add(actor)
            gear = unit.get("items")
            if not isinstance(gear, list):
                return f"题设指定了{actor}的装备，但实测装备栏缺失，无法核对。"
            resolved = _resolve_gear(gear, catalog, by_id)
            # Repeated requests consume distinct equipment slots.
            remaining = Counter(resolved)
            # Allocate restricted grades first, so an unspecified item does not
            # consume the only slot that can satisfy a later explicit grade.
            ordered = sorted(requirements[actor], key=lambda req: req[0] == "item" and req[2] is None)
            for kind, name, gold, count in ordered:
                if kind == "empty":
                    if gear:
                        return f"题设要求{actor}空装，实测装备栏不为空。"
                    continue
                if kind == "gold":
                    if sum(n for (_, g), n in remaining.items() if g is True) < count:
                        return f"题设要求{actor}携带{count}件金装，实测不足或品质无法确认。"
                    continue
                if kind == "absent":
                    if any(item_name == name and amount for (item_name, _), amount in remaining.items()):
                        return f"题设要求{actor}卸下{name}，实测仍携带。"
                    if any(item_name is None and amount for (item_name, _), amount in remaining.items()):
                        return f"题设要求{actor}卸下{name}，实测装备无法辨认。"
                    continue
                possible = [key for key in remaining if key[0] == name and (gold is None or key[1] == gold)]
                for key in sorted(possible, key=lambda value: value[1] is True):
                    used = min(count, remaining[key])
                    remaining[key] -= used
                    count -= used
                if count:
                    grade = "金色" if gold is True else "普通" if gold is False else ""
                    return f"题设要求{actor}携带{grade}{name}，实测装备或件数不符。"
    missing = set(requirements) - observed
    if missing:
        return "题设指定装备的干员未出现在实测阵容：" + "、".join(sorted(missing)) + "。"
    return ""
