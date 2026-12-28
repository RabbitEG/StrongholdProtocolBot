"""Expand a model's independent experiments locally, preserving the engine's validators."""
import json
from math import hypot, prod
from collections import Counter
from itertools import combinations_with_replacement, product

from .battle_workers import matrix_batches, reusable_parts
from . import gear_moves
from .equipment_rules import _CONSUMED_ON_EQUIP, _FUSIONS

# Bound work before materializing the cartesian product. A full two-slot equipment
# scan fits in one wave with two paired seeds across all 15 states.
MAX_PLANS = 5000
MAX_CELLS = 72000
MAX_SAMPLES = 160000
MAX_GRID_CELLS = 2400

_NAMES = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 128}
MATRIX_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "整批展开模板。layers、elite_slots、equipment、allocation 四选一，不填 compare。",
    "properties": {
        "elite_slots": dict(_NAMES, maxItems=8, description="各模板指定槽位分别测普通、精锐的全部组合。"),
        "layers": {"type": "object", "additionalProperties": {
            "type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 999}},
            "description": "各盟约层数的笛卡尔积，交叉全部 plans，可另用 sweep 找交点。"},
        "allocation": {"type": "object", "additionalProperties": False, "required": ["slots", "items"],
            "description": "一个模板的2–4个空装备栏干员之间分配给定的2–6件具体装备，每件必须分配。自动检查槽位及合成。",
            "properties": {"slots": dict(_NAMES, minItems=2, maxItems=4),
                           "items": dict(_NAMES, minItems=2, maxItems=6), **gear_moves.FIELDS}},
        "equipment": {"type": "object", "additionalProperties": False, "required": ["slot", "pool", "choose"],
            "description": "仅一个模板，指定空栏 slot。pool=all 全库或装备名/ID列表，自动枚举不计顺序的成品，逐状态排名。不可叠加 sweep。",
            "properties": {
                "slot": {"type": "string"}, "pool": {"anyOf": [{"type": "string", "enum": ["all"]}, _NAMES]},
                "choose": {"type": "integer", "enum": [1, 2]},
                "distinct": {"type": "boolean", "description": "每种成品只有一件或禁止重复时设为 true，默认按游戏合成规则允许同款。"},
                "top": {"type": "integer", "minimum": 1, "maximum": 50, "description": "报告每状态前几名，默认5"},
                "equivalent": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                    "required": ["items", "reason"], "properties": {"items": _NAMES, "reason": {"type": "string"}}},
                    "description": "只填已核验在本场所有状态输出机制相同的装备组和依据，作为假设，仅在实测后归组。"},
                "tolerance_pct": {"type": "number", "minimum": 0, "maximum": 100,
                                  "description": "同机制相对代表的最大损失百分数，默认0。"},
            }},
    },
}


def _layer_grid(plans, axes, sweep):
    if not isinstance(axes, dict) or not axes or len(axes) > 8:
        raise ValueError("matrix.layers 需要 1–8 个盟约层数轴")
    if sweep and sweep["bond"] in axes:
        raise ValueError("sweep 和 matrix.layers 不可重复扫描同一盟约")
    for values in axes.values():
        if (not isinstance(values, list) or not values or any(type(v) is not int or not 0 <= v <= 999 for v in values)
                or len(set(values)) != len(values)):
            raise ValueError("层数轴须为不重复的 0–999 整数列表")
    size = len(plans) * prod(map(len, axes.values()))
    if size > MAX_PLANS:
        raise ValueError(f"展开后有 {size} 个方案，请按层数分组提交")
    rows = []
    for values in product(*axes.values()):
        levels = dict(zip(axes, values))
        for plan in plans:
            if set(levels).intersection(plan.get("layers", {})):
                raise ValueError("扫描盟约请仅写在 matrix.layers，模板 layers 只填固定条件")
            suffix = " ".join(f"{key}{val}" for key, val in levels.items())
            rows.append(dict(plan, label=f"{plan['label']} {suffix}", layers={**plan.get("layers", {}), **levels}))
    return rows, {"layers": axes}


def _shop_parts(shop, key, item):
    """Cost a final item from ordinary shop components, never its gold record price."""
    name = item["name"]
    base = shop.get(name)
    if base and base["upgrade"] == key:
        parts = [name] * base["copies"]
    elif base and not item.get("golden"):
        parts = [name]
    else:
        parts = next((sorted(pair) for pair, product in _FUSIONS.items() if product == name), [])
    if parts and all(n in shop and type(shop[n]["price"]) is int and shop[n]["price"] >= 0 for n in parts):
        return [[n, shop[n]["price"]] for n in parts]
    return None


def _equipment_grid(engine, payload, plans, spec):
    keys = set(MATRIX_SCHEMA["properties"]["equipment"]["properties"])
    if not isinstance(spec, dict) or set(spec) - keys or len(plans) != 1 or payload["input"].get("sweep"):
        raise ValueError("matrix.equipment 需单一模板，不可附加 sweep 或未定义的参数")
    template, count, top = plans[0], spec["choose"], spec.get("top", 5)
    if type(count) is not int or count not in (1, 2) or type(top) is not int or not 1 <= top <= 50:
        raise ValueError("choose 填 1 或 2，top 填 1–50")
    distinct = spec.get("distinct", False)
    if type(distinct) is not bool:
        raise ValueError("distinct 只接受布尔值")
    groups, tolerance = spec.get("equivalent", []), spec.get("tolerance_pct", 0)
    if (type(tolerance) not in (float, int) or not 0 <= tolerance <= 100 or not isinstance(groups, list)
            or len(groups) > 64 or (tolerance and not groups)):
        raise ValueError("合并需先指定同机制分组，损失百分数须在 0–100")
    check = engine._invoke(dict(payload, operation="equipment_pool",
                                input=dict(plan=template, slot=spec["slot"], pool=spec["pool"], groups=groups)))
    if "error" in check:
        raise ValueError(check["error"])
    catalog, index = check["items"], check["index"]
    if count > check["capacity"]:
        raise ValueError("超过该干员装备栏位")
    equivalents = {}
    for group in check["groups"]:
        for key in group:
            if key not in catalog or key in equivalents:
                raise ValueError("同机制组只能包含候选池中的装备，不能重复或交叉")
            equivalents[key] = group[0]
    excluded = Counter()
    excluded_items = Counter()
    excluded_combinations = Counter()
    def legal(items):
        inventory = [*check["fixed"], *items]
        for key, copies in Counter(inventory).items():
            if distinct and key in items and copies > 1:
                return "超出单件库存"
            item = check["inventory"][key]
            if item["combine"] and copies >= item["combine"]:
                return "同名自动升阶"
        names = {check["inventory"][key]["name"] for key in inventory}
        if any(recipe <= names for recipe in _FUSIONS):
            return "异名自动合成"
        return None

    if reason := legal([]):
        raise ValueError("固定队友装备冲突，" + reason)
    pool = []
    for key, meta in catalog.items():
        if meta["consumed"] or meta["name"] in _CONSUMED_ON_EQUIP:
            excluded["消耗品"] += 1
            excluded_items["消耗品"] += 1
        elif meta["forbidden"]:
            excluded["穿戴限制"] += 1
            excluded_items["穿戴限制"] += 1
        else:
            pool.append(key)
    variants, rows = {}, []
    for combo in combinations_with_replacement(pool, count):
        if reason := legal(combo):
            excluded[reason] += 1
            excluded_combinations[reason] += 1
            continue
        units = list(template["units"])
        units[index] = dict(units[index], items=list(combo))
        label = f"E{len(rows)+1:04d}"
        rows.append(dict(template, label=label, units=units))
        variants[label] = list(combo)
    if not rows:
        raise ValueError(f"没有可用的装备组合，排除原因 {dict(excluded)}")
    return rows, dict(equipment=dict(slot=spec["slot"], distinct=distinct, pool_size=len(pool), all_items=spec["pool"] == "all",
                  scopes=[key for key in check.get("scope_items", []) if key in pool],
                  names={key: catalog[key]["display"] for key in pool}, excluded=dict(excluded), variants=variants,
                  excluded_items=dict(excluded_items), excluded_combinations=dict(excluded_combinations),
                  shop_parts={key: _shop_parts(check.get("shop", {}), key, catalog[key]) for key in pool},
                  equivalent=equivalents, reasons=[g["reason"] for g in groups], tolerance_pct=tolerance, top=top))


def allocation_variants(slots, items, capacities):
    """Enumerate unique, unordered per-wearer inventories using every item."""
    if (not isinstance(slots, (list, tuple)) or not 2 <= len(slots) <= 4
            or not all(isinstance(s, str) and s for s in slots) or len(set(slots)) != len(slots)
            or not isinstance(items, (list, tuple)) or not 2 <= len(items) <= 6
            or not all(isinstance(item, str) and item for item in items)
            or not isinstance(capacities, (list, tuple)) or len(capacities) != len(slots)
            or any(type(c) is not int or c < 0 for c in capacities)):
        raise ValueError("分配需要2–4个不同槽位、2–6件装备及每人的非负整数空栏数")
    variants = set()
    for assignment in product(range(len(slots)), repeat=len(items)):
        if any(assignment.count(index) > capacities[index] for index in range(len(slots))):
            continue
        variants.add(tuple(tuple(sorted(item for item, owner in zip(items, assignment) if owner == index))
                           for index in range(len(slots))))
    return sorted(variants)


def _allocation_grid(engine, payload, plans, spec):
    if (len(plans) != 1 or payload["input"].get("sweep") or not isinstance(spec, dict)
            or not {"slots", "items"} <= spec.keys() <= {"slots", "items", *gear_moves.FIELDS}):
        raise ValueError("matrix.allocation 需一个模板，填写 slots、items 和可选的换装条件，不可附加 sweep")
    slots, requested = spec["slots"], spec["items"]
    # Fail early before invoking the catalog, with the same input limits as
    # the standalone verifier.
    allocation_variants(slots, requested, [2] * len(slots) if isinstance(slots, list) else [])
    movement = gear_moves.limits(spec)
    template = plans[0]
    checks = []
    for slot in slots:
        check = engine._invoke(dict(payload, operation="equipment_pool",
                                    input=dict(plan=template, slot=slot, pool=requested, groups=[])))
        if "error" in check:
            raise ValueError(check["error"])
        checks.append(check)
    if len({check["index"] for check in checks}) != len(slots):
        raise ValueError("分配槽位必须是模板内不同的干员")
    first = checks[0]
    if any(check["fixed"] != first["fixed"] for check in checks[1:]):
        raise ValueError("装备库存预检不一致")

    def resolve(item):
        entries = first["items"]
        if item in entries:
            return item
        matches = [key for key, row in entries.items() if row["display"] == item]
        if len(matches) == 1:
            return matches[0]
        # Aliases are resolved by the same engine as actual combat.
        check = engine._invoke(dict(payload, operation="equipment_pool",
                                    input=dict(plan=template, slot=slots[0], pool=[item], groups=[])))
        if "error" in check:
            raise ValueError(check["error"])
        if len(check["items"]) != 1:
            raise ValueError("无法唯一解析装备 " + item)
        return next(iter(check["items"]))

    resolved = first.get("resolved_items")
    if isinstance(resolved, list) and len(resolved) == len(requested):
        keys = resolved
    else:
        keys = [resolve(item) for item in requested]
    inventory = first["inventory"]
    if any(key not in inventory for key in keys):
        raise ValueError("装备解析结果与库存不一致")
    all_items = [*first["fixed"], *keys]
    for key, count in Counter(all_items).items():
        item = inventory[key]
        if item["consumed"] or item["name"] in _CONSUMED_ON_EQUIP:
            raise ValueError("消耗品不能作为装备分配：" + item["name"])
        if item["combine"] and count >= item["combine"]:
            raise ValueError("同名基础装备会自动升阶，请先使用合成后的库存")
    if any(recipe <= {inventory[key]["name"] for key in all_items} for recipe in _FUSIONS):
        raise ValueError("库存包含会自动合成的装备，请先使用合成后的库存")
    capacities = [check["capacity"] for check in checks]
    rows, variants, excluded = [], {}, 0
    if movement:
        before = gear_moves.initial(slots, keys, movement["owners"])
        movement["over_limit"] = 0
    for choice in allocation_variants(slots, keys, capacities):
        if any(checks[i]["items"][key]["forbidden"] for i, group in enumerate(choice) for key in group):
            excluded += 1
            continue
        assigned = {slot: list(group) for slot, group in zip(slots, choice)}
        if movement and len(gear_moves.changes(before, assigned)) > movement["max_moves"]:
            movement["over_limit"] += 1
            continue
        units = list(template["units"])
        for check, group in zip(checks, choice):
            index = check["index"]
            units[index] = dict(units[index], items=list(group))
        label = f"A{len(rows)+1:04d}"
        rows.append(dict(template, label=label, units=units))
        variants[label] = assigned
        if movement and assigned == before:
            movement["baseline"] = label
    if movement and "baseline" not in movement:
        raise ValueError("原穿法不符合当前干员的装备栏或穿戴要求，请核对 owners 与 items 的对应顺序。")
    if not rows:
        raise ValueError("装备库存没有满足穿戴条件和空栏数量的分配方案")
    return rows, {"allocation": {"slots": list(slots), "items": keys,
                                 **({"movement": movement} if movement else {}),
                                 "fixed_items": list(first["fixed"]),
                                 "capacities": dict(zip(slots, capacities)),
                                 "wearable_slots": {key: [slot for slot, check in zip(slots, checks)
                                                           if not check["items"][key]["forbidden"]]
                                                    for key in sorted(set(keys))},
                                 "names": {key: inventory[key]["display"] for key in sorted(set(all_items))},
                                 "variants": variants, "excluded": excluded}}


def _elite_grid(plans, slots):
    if (not isinstance(slots, list) or not 1 <= len(slots) <= 8
            or not all(isinstance(s, str) and s for s in slots) or len(set(slots)) != len(slots)
            or len(plans) * 2**len(slots) > MAX_PLANS):
        raise ValueError("elite_slots 填 1–8 个不同槽位，展开不超过 5000 个方案")
    for plan in plans:
        keys = [u.get("slot", u["name"]) for u in plan["units"]]
        if any(keys.count(s) != 1 for s in slots):
            raise ValueError("各精锐扫描槽位在每个模板中必须恰有一人")
    rows = []
    for bits in product((False, True), repeat=len(slots)):
        levels = dict(zip(slots, bits))
        suffix = "".join("精" if b else "普" for b in bits)
        for plan in plans:
            units = [dict(u, elite=levels[key]) if (key := u.get("slot", u["name"])) in levels else u
                     for u in plan["units"]]
            rows.append(dict(plan, label=f"{plan['label']} {suffix}", units=units))
    return rows, {"elite_slots": slots}


def expand(engine, payload):
    args = payload["input"]
    spec, plans = args["matrix"], args["plans"]
    if (not isinstance(plans, list) or not 1 <= len(plans) <= 32 or "compare" in args or not isinstance(spec, dict)
            or set(spec) not in ({"layers"}, {"equipment"}, {"elite_slots"}, {"allocation"})):
        raise ValueError("matrix 需要 1–32 个模板和 layers、elite_slots、equipment 或 allocation 之一，省略 compare")
    if "layers" in spec:
        rows, metadata = _layer_grid(plans, spec["layers"], args.get("sweep"))
    elif "elite_slots" in spec:
        rows, metadata = _elite_grid(plans, spec["elite_slots"])
    elif "allocation" in spec:
        rows, metadata = _allocation_grid(engine, payload, plans, spec["allocation"])
    else:
        rows, metadata = _equipment_grid(engine, payload, plans, spec["equipment"])
    if len(rows) > MAX_PLANS or len({row["label"] for row in rows}) != len(rows):
        raise ValueError("展开后超过方案上限或标签重复")
    return rows, metadata


def _rank(result):
    gear = result["matrix"]["equipment"]
    variants, mapping = gear["variants"], gear["equivalent"]
    rankings = {}
    for target in result["targets"]:
        values = [(plan["label"], plan["points"][0]["target_values"][target]["value"])
                  for plan in result["plans"]]
        representatives, ranked = {}, []
        for label, value in sorted(values, key=lambda x: -x[1]):
            key = tuple(sorted(mapping.get(item, item) for item in variants[label]))
            best = representatives.get(key)
            if best and (best["value"] - value) * 100 <= gear["tolerance_pct"] * best["value"]:
                loss = 100 * (best["value"] - value) / best["value"] if best["value"] else 0
                best["alternatives"].append([label, round(loss, 5)])
            else:
                row = dict(label=label, value=value, dps=value / result["window_s"], alternatives=[])
                ranked.append(row)
                representatives[key] = row
        rankings[target] = dict(total=len(ranked), rows=ranked[:gear["top"]])
    return rankings


def equipment_name(gear, label):
    return "＋".join(gear["names"][key] for key in gear["variants"][label])


def scope_layout(result):
    """Report the measured scope carrier in a shared equipment template."""
    gear = result["matrix"]["equipment"]
    scopes = set(gear.get("scopes", ()))
    if not scopes:
        return {}
    slot = gear["slot"]
    example = next((p for p in result["plans"] if scopes.intersection(gear["variants"][p["label"]])), None)
    if not example:
        return {}
    layout = {}
    for fight in example["points"][0]["fights"]:
        target = fight["target"]
        row, col, direction = example["placements"][target][slot]
        y, x = result["targets"][target]["position"]
        unit = fight["units"][slot]
        panel = fight["panels_first_seed"][slot]
        layout[target] = dict(dx=col-x, dy=row-y, dir=direction, distance=round(hypot(col-x, row-y), 3),
                              scope_eligible_hits=unit["scope_eligible_hits"], scope_hits=unit["scope_hits"],
                              devour_atk=(panel.get("devour") or {}).get("atkFinal", 0),
                              agility=panel.get("agility_covered"))
    return dict(slot=slot, sample=equipment_name(gear, example["label"]), positions=layout)


def _parts_store():
    from .task_context import current_run
    from .task_evidence import EvidenceStore
    run = current_run()
    if not run or not run.evidence:
        return None
    evidence = run.evidence
    return EvidenceStore(evidence.directory / "parts", evidence.task_id, evidence.version)


def full_scene(result, label):
    """Reload a single archived engine chunk, never accepting paths from the model."""
    index = result.get("matrix", {}).get("details", {}).get(label)
    if index is None:
        return result
    store = _parts_store()
    if store and (part := store.lookup("experiment_part", result["matrix"]["parts"][index])):
        return part
    raise ValueError("该批次的完整明细未能恢复，仍可按编号读取已保存的数值。")


def _slim(plan, metric):
    for point in plan["points"]:
        for row in point["target_values"].values():
            row.pop("timeline", None)
        for i, f in enumerate(point["fights"]):
            point["fights"][i] = {
                **{k: f[k] for k in ("target", "warnings", "seed_values", "team_seed_values", "goal", "skill_axis",
                                     "hit_cap_cancellations") if k in f},
                "team": {metric: f["team"][metric]}, "focus": {metric: f["focus"][metric]},
                "units": {s: {k: u[k] for k in (metric, "seed_values", "first_deploy_s", "team_share",
                                                  "scope_hits", "scope_eligible_hits", "skill_times_by_seed",
                                                  *(("times_first_seed", "starts_seen", "first_start_s", "skill_stats")
                                                    if "skill_times_by_seed" in u else ())) if k in u}
                          for s, u in f["units"].items()},
                "panels_first_seed": {s: {"agility_covered": u.get("agility_covered"), "devour": u.get("devour"),
                                          **{k:u[k] for k in ("elite","module","potential","cultivation") if k in u},
                                          **({"module_info":{k:u["module_info"].get(k) for k in ("id","name","type","default")}}
                                             if u.get("module_info") else {}),
                                          "skill": (u.get("skill") if "skill_times_by_seed" in f["units"].get(s, {})
                                                    else {"number": (u.get("skill") or {}).get("number")})}
                                      for s, u in f["panels_first_seed"].items()},
                "timeline_length": len(f["timeline"]),
            }


def _opening_check(engine, batch, rows):
    """Probe the real opening on every requested target before an expensive equipment scan."""
    examples = [rows[i] for i in (0, len(rows) // 2, len(rows) - 1)]
    check = engine._execute(dict(batch, input=dict(batch["input"], plans=examples, trials=1)))
    # Only a deterministic opening failure invalidates the common setup here.
    # A generic warning, an unlucky seed or a timeout is not proof of that.
    for plan in check.get("plans", []):
        for point in plan["points"]:
            for fight in point["fights"]:
                for warning in fight.get("warnings", []):
                    if "未完成初始部署" in warning:
                        return dict(error=f"装备预检 {plan['label']} / {fight['target']}：{warning}。"
                                    "请先核对开场可部署人数和光环、吞噬条件，修正模板后再提交全量实验。"
                                    "预检仅用于定位问题，未生成排名。",
                                    failure_stage="preflight", complete=False, simulations=0,
                                    probe_simulations=check.get("simulations", 0))


def run_matrix(engine, payload):
    from .task_context import current_run

    rows, matrix = expand(engine, payload)
    args = dict(payload["input"])
    args.pop("matrix")
    # Keep complete templates together so default-skill checks see all alternatives.
    width = 32 // len(args["plans"]) * len(args["plans"])
    chunks = [rows[i:i+width] for i in range(0, len(rows), width)]
    store, run = _parts_store(), current_run()
    merged = None
    planned = completed = restored = 0
    errors = []
    gear = matrix.get("equipment")
    if gear and gear.get("scopes"):
        payload = dict(payload, layout={"slot": gear["slot"]})
    inputs = [dict(payload, input=dict(args, plans=chunk)) for chunk in chunks]
    first = inputs[0]
    probe = engine._invoke(dict(first, batch={"mode": "plan"}))
    if "error" in probe:
        return probe
    manifest = probe["batch_plan"]
    if "layout" in payload:
        for batch in inputs:
            batch["layout"] = dict(payload["layout"], positions=manifest["positions"])
    planned = manifest["simulations"] // len(chunks[0]) * len(rows)
    cells = planned // manifest["axes"]["trials"]
    cap = MAX_CELLS if "equipment" in matrix else MAX_GRID_CELLS
    if planned > MAX_SAMPLES or cells > cap:
        raise ValueError(f"预计 {cells} 个场景、{planned} 场，单组上限 {cap} 场景、{MAX_SAMPLES} 场。"
                         "分成多个独立参数区间同轮提交，勿省略条件。")
    from .research import check_scale
    for batch in inputs:
        batch["_scale_checked"] = True
    reuse = reusable_parts(inputs, store) if getattr(run, "research", None) else set()
    remaining = planned - sum(len(chunks[i]) for i in reuse) * (planned // len(rows))
    check_scale(remaining, payload.get("clock",{}).get("run_s"), args.get("target"))
    if run and hasattr(run, "matrix_progress"):
        run.matrix_progress(0, len(chunks), 0, planned, 0)
    if remaining and "equipment" in matrix and len(chunks) > 2 and planned > 5000:
        failure = _opening_check(engine, first, rows)
        if failure:
            return failure
    with matrix_batches(engine, payload, inputs, store, enabled=len(chunks)>1, reuse=reuse) as batches:
        for index, key, result, cached in batches:
            chunk = chunks[index]
            if cached:
                restored += 1
            else:
                if store and result.get("complete"):
                    try:
                        store.save("experiment_part", key, result)
                    except (OSError, ValueError):
                        run.storage_problem = True
                        store = None
            completed += result.get("simulations", 0)
            if run and hasattr(run, "matrix_progress") and index + 1 < len(chunks):
                run.matrix_progress(index + 1, len(chunks), completed, planned, len(errors) + int("error" in result))
            if "error" in result:
                errors.append(dict(first=chunk[0]["label"], last=chunk[-1]["label"], reason=result["error"],
                                   stage=result.get("failure_stage")))
                if len(errors) >= 3 and len({e["reason"] for e in errors[-3:]}) == 1:
                    break
                continue
            if merged is None:
                merged = dict(result, plans=[], comparisons=[], conditions=[], warnings=[], matrix=matrix, complete=True)
            if (merged.get("aggregation") != result.get("aggregation")
                    or any(merged[k] != result[k] for k in ("targets", "seeds", "times", "model", "metric", "sweep", "clock"))):
                raise ValueError("批次条件不一致，禁止混排")
            if store and "equipment" in matrix and cells > 500:
                matrix.setdefault("parts", []).append(key)
                for plan in result["plans"]:
                    if result["complete"]:
                        matrix.setdefault("details", {})[plan["label"]] = len(matrix["parts"]) - 1
                        _slim(plan, result["metric"])
            merged["plans"].extend(result["plans"])
            merged["layer_names"].update(result["layer_names"])
            merged["complete"] &= result["complete"]
            for field in ("warnings", "conditions"):
                merged[field] = list(dict.fromkeys([*merged[field], *result[field]]))
            merged["comparisons"].extend(result["comparisons"][:1] if "equipment" in matrix else result["comparisons"])
    progress = dict(total=len(chunks), completed=index+1-len(errors), planned_simulations=planned,
                    completed_simulations=completed, restored=restored, failed=errors)
    if run and hasattr(run, "matrix_progress"):
        run.matrix_progress(index + 1, len(chunks), completed, planned, len(errors))
    if not merged:
        return dict(error=errors[0]["reason"], failure_stage="simulation", simulations=completed, batch_progress=progress)
    merged.update(batch_progress=progress, simulations=completed)
    if (errors or planned != completed or len(merged["plans"]) != len(rows)
            or len({p["label"] for p in merged["plans"]}) != len(rows)):
        merged["complete"] = False
        merged["warnings"].append("存在缺失批次，请按失败范围补测。")
    if merged["complete"] and "equipment" in matrix:
        matrix["rankings"] = _rank(merged)
    if merged["complete"] and matrix.get("allocation", {}).get("movement"):
        gear_moves.evaluate(merged)
    return merged


def matrix_view(result, *, brief=False):
    matrix = result["matrix"]
    view = {k: result[k] for k in ("battle_result_id", "complete", "metric", "model", "window_s", "seeds",
                                     "simulations", "batch_progress", "skills_missing_for_comparison") if k in result}
    view["targets"] = {k: v.get("label", k) for k, v in result["targets"].items()}
    view["warnings"] = result["warnings"][:6]
    view["plans_measured"] = len(result["plans"])
    if aggregation := result.get("aggregation"):
        view["aggregation"] = aggregation
        if not brief:
            # A point is publishable only when all of its states passed.
            view["aggregate_columns"] = ["方案", "扫描值", "加权累计伤害"]
            rows = [
                [plan["label"], point["x"], point.get("value") if point.get("complete") else None]
                for plan in result["plans"] for point in plan["points"]
            ]
            view["aggregate_rows"] = rows[:max(1, 500 // max(1, len(view["targets"])))]
            view["aggregate_rows_total"] = len(rows)
            view["detail"] = "加权累计伤害使用列出的状态权重。空值表示该场景未通过校验。"
            if len(view["aggregate_rows"]) < len(rows):
                view["detail"] += "仅展示部分汇总行，完整数据须用计算工具读取。"
    if goal := result.get("rules", {}).get("damage_goal"):
        view["damage_goal"] = goal
        view["goal_detail"] = "用 battle_rows 中的 goal 或 read_battle_result 查各格首次达标时间及成功数。"
    view["detail"] = view.get("detail", "") + "用同一 battle_result_id 在 calculate_python 整批读精确实测数据。用 read_battle_result 按标签取单场面板。"
    if "equipment" in matrix:
        gear = matrix["equipment"]
        if not brief and (layout := scope_layout(result)):
            view["scope_layout"] = layout
        view["equipment"] = {k: v for k, v in gear.items() if k not in ("variants", "names", "equivalent", "shop_parts")}
        view["detail"] += "用 gear_budget 按基础件原价比较预算，特殊来源装备不按零元算。"
        view["ranking_columns"] = ["方案", "装备", "窗口DPS", "替代数", "累计伤害"]
        view["by_target"] = {target: dict(groups=rank["total"], best=[
            [row["label"], equipment_name(gear, row["label"]), round(row["dps"], 3), len(row["alternatives"]), row["value"]]
            for row in rank["rows"][:1 if brief else 5]]) for target, rank in matrix.get("rankings", {}).items()}
        if result["complete"]:
            view["detail"] += "完整前N名及替代损失由报告附表列出。无机制分组时仅为原始排名。"
        else:
            view["detail"] += "尚未全数通过，禁止发布完整排名。"

    else:
        view.update({k: matrix[k] for k in ("layers","elite_slots") if k in matrix})
        if allocation := matrix.get("allocation"):
            view["allocation"] = {key: allocation[key] for key in ("slots", "items", "names", "excluded",
                                                                   "fixed_items", "capacities", "wearable_slots")}
            if movement := allocation.get("movement"):
                view["allocation"]["movement"] = movement
                view["detail"] += ("movement 的 changes 按方案列出[装备ID,原持有人,新持有人]。best 可不动，"
                                   "best_change 至少动一件。minimum_to_goal 先少挪再比全队伤害。"
                                   "best_by_moves 各行依次是改动件数、方案和最高全队伤害。")
            if not brief:
                limit = max(1, 500 // max(1, len(view["targets"])))
                entries = list(allocation["variants"].items())
                view["allocation"]["variants"] = dict(entries[:limit])
                view["allocation"]["variants_total"] = len(entries)
                if len(entries) > limit:
                    view["detail"] += "分配方案仅展示部分，按方案标签读取明细。"
        view["sweep"] = result["sweep"]
        if matrix.get("layers"):
            view["detail"] += ("每行 battle_rows 的 active_layers 按盟约中文名给实际激活的各轴层数。"
                               "单人窗口 DPS = 行内 units[槽位].value / window_s，不能用多人 focus 小计。")
        if not brief:
            view["columns"] = "方案、扫描值、按目标顺序的 focus 累计伤害。超过500格用 Python 读取全表。"
            view["rows"] = [[plan["label"], p["x"], [round(p["target_values"][t]["value"], 2)
                             for t in view["targets"]] if p["complete"] else None]
                            for plan in result["plans"] for p in plan["points"]][:max(1,500//len(view["targets"]))]
    if not brief:
        view["conditions"] = result["conditions"]
        first = result["plans"][0]
        view["first_plan"] = dict(label=first["label"], focus=first["focus"], layers=first["layers"],
            units=[dict(name=u["name"], slot=u["uid"], items=u["items"],
                        skill=u["skillIndex"] + 1 if u["skillIndex"] is not None else None) for u in first["roster"]])
    return view
