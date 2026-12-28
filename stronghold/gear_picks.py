"""Search pickup sequences before committing a multi-wearer equipment plan."""
from collections import Counter
from dataclasses import dataclass

from .cancellation import check_cancelled
from .equipment_rules import (
    _CONSUMED_ON_EQUIP, _FUSIONS, _MERGEABLE, _MORPH, _NONMERGEABLE, _apply_acquisitions, _read_items,
)


NAME = "plan_equipment_picks"
_ITEMS = {"type": "array", "items": {"type": "string"},
          "description": "装备名列表。基础件写名称，进阶件加前缀金，具名合成品直接写成品名。"}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "普通休整期，在可拿的几件装备中选哪些、先拿谁、哪些会合掉身上的装备。"
                   "反推最少拿几件才能满足多人最终佩戴要求。按即时自动合成、两格、不销毁换装、最后再穿。"
                   "不算掉落、消耗品、延迟合成、战斗伤害。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["wearers", "offers"],
        "properties": {
            "wearers": {"type": "array", "minItems": 1, "maxItems": 8,
                        "items": {"type": "object", "additionalProperties": False, "required": ["name"],
                                  "properties": {"name": {"type": "string", "description": "唯一的干员名或位置名。"},
                                                 "equipped": dict(_ITEMS, maxItems=2, description="身上已有的装备。"),
                                                 "want": dict(_ITEMS, maxItems=2, description="最终要穿的具体品质，省略即保住现装，空列表不要求。")}}},
            "reserve": dict(_ITEMS, maxItems=24, description="目前未穿戴的装备，和身上已有的一起参与合成。"),
            "offers": dict(_ITEMS, minItems=1, maxItems=6, description="可拿到的 1 至 6 件装备，同名多份重复列出。"),
            "fixed_order": {"type": "boolean", "description": "按给出的先后顺序选择或跳过。默认可自由确定顺序。"},
            "min_take": {"type": "integer", "minimum": 0, "maximum": 6, "description": "至少拿几件，默认可全部跳过。"},
            "max_take": {"type": "integer", "minimum": 0, "maximum": 6, "description": "最多拿几件，默认不限。必选一件时两项均填 1。"},
        },
    },
}
_PARTNER = {a: b for pair in _FUSIONS for a in pair for b in pair if a != b}


_PREFIXES = (("金色", "进阶"), ("金", "进阶"), ("进阶", "进阶"), ("基础", "基础"))


def resolve_alias(text, aliases):
    text = text.strip()
    prefix = next((p for p, _ in _PREFIXES if text.startswith(p)), "")
    return prefix + aliases.name_for_tool(text[len(prefix):].lstrip(" ·"), kind="equipment")


def _item(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("请给出具体的装备名，进阶件可写金加装备名。")
    text = text.strip()
    row = {"name": text}
    for prefix, quality in _PREFIXES:
        if text.startswith(prefix):
            row = {"name": text[len(prefix):].lstrip(" ·"), "quality": quality}
            break
    gear, = _read_items([row], "reserve")
    if gear.name not in _MERGEABLE | _NONMERGEABLE:
        raise ValueError(f"没有核对过{gear.name}的合成规则。")
    if gear.advanced and gear.name not in _MERGEABLE and gear.name not in _FUSIONS.values():
        raise ValueError(f"{gear.name}没有独立的进阶件。")
    if gear.name in _CONSUMED_ON_EQUIP or gear.name in ("博士投影", "信标"):
        raise ValueError(f"{gear.name}有消耗或特殊穿戴规则，不能当作常驻装备选取。")
    return gear


def _label(item):
    return ("金" if item.advanced and item.name not in _FUSIONS.values() else "") + item.name


def _read(values, limit):
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError(f"请核对装备列表，最多 {limit} 件。")
    items = tuple(_item(v) for v in values)
    if limit == 2 and sum(i.name == _MORPH for i in items) > 1:
        raise ValueError("暂不处理同一人穿两件变形同构体。")
    return items


@dataclass(frozen=True)
class Inventory:
    worn: dict
    loose: tuple

    def acquire(self, incoming):
        # The community engine uses temp/hand before equipped components.
        # Where two different wearers could lose an identical component, the
        # provided names alone do not encode the engine's holder iteration order.
        partner = _PARTNER.get(incoming.name)
        worn = dict(self.worn)
        loose = list(self.loose)
        spare = partner and any(g.name == partner for g in loose)
        owners = [name for name, items in worn.items()
                  if any(g.name == partner or (g == incoming and not g.advanced and g.name in _MERGEABLE)
                         for g in items)]
        if not spare and len(owners) > 1:
            return None
        owner = owners[0] if owners and not spare else None
        bag = list(worn[owner]) if owner else []
        event, = _apply_acquisitions(bag, loose, [incoming])
        step = dict(take=_label(incoming), event=event["event"])
        if "product_in_reserve" in event:
            step["product"] = _label(loose[-1])
            step["consumed"] = event["consumed_existing"]["name"]
            if owner:
                worn[owner] = tuple(bag)
                step["lost_by"] = owner
            else:
                step["used_reserve"] = True
            if spare and owners:
                step["spare_first"] = True
        return Inventory(worn, tuple(loose)), step

    def finish(self, goals):
        need, blocked = {}, {}
        missing = Counter()
        for name, target in goals.items():
            extra = list((Counter(target) - Counter(self.worn[name])).elements())
            if extra:
                need[name] = [_label(i) for i in extra]
                missing.update(extra)
            shortage = len(self.worn[name]) + len(extra) - 2
            if shortage > 0:
                blocked[name] = shortage
        missing -= Counter(self.loose)
        if missing or blocked:
            return dict(feasible=False, missing=[_label(i) for i in missing.elements()], short_slots=blocked)
        return dict(feasible=True, equip_after=need,
                    final={n: [_label(i) for i in items] + need.get(n, []) for n, items in self.worn.items()})


def read_inventory(wearers, reserve=None):
    if not isinstance(wearers, list) or not 1 <= len(wearers) <= 8:
        raise ValueError("请列 1 至 8 人的现装和目标。")
    worn, goals = {}, {}
    for row in wearers:
        if not isinstance(row, dict) or row.keys() - {"name", "equipped", "want"}:
            raise ValueError("每位只填 name、equipped 和 want。")
        name = row.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 24 or not name.isprintable() or name.strip() in worn:
            raise ValueError("每位佩戴者需要不重复的短名称。")
        name = name.strip()
        worn[name] = _read(row.get("equipped", []), 2)
        goals[name] = _read(row["want"], 2) if "want" in row else worn[name]
    loose = _read([] if reserve is None else reserve, 24)
    original = [*loose, *(i for group in worn.values() for i in group)]
    if (any(not i.advanced and i.name in _MERGEABLE and n >= 2 for i, n in Counter(original).items())
            or any(pair <= {i.name for i in original} for pair in _FUSIONS)):
        raise ValueError("当前库存已有会立即合成的组合，请核实合成后的现装。暂不支持延迟合成。")
    return Inventory(worn, loose), goals


def plan_equipment_picks(*, wearers, offers, reserve=None, fixed_order=False, min_take=0, max_take=None):
    inv, goals = read_inventory(wearers, reserve)
    worn, loose = inv.worn, inv.loose
    items = _read(offers, 6)
    maximum = len(items) if max_take is None else max_take
    if not items or type(fixed_order) is not bool or type(min_take) is not int or type(maximum) is not int or not (
            0 <= min_take <= maximum <= len(items)):
        raise ValueError("请列 1 至 6 件候选，选取范围不能超过件数，fixed_order 需为布尔值。")

    best, first, uncertain = None, {}, set()

    def visit(inv, indices, steps):
        nonlocal best
        check_cancelled()
        if len(indices) >= min_take:
            outcome = inv.finish(goals)
            stripped = sum("lost_by" in step for step in steps)
            score = (not outcome["feasible"], len(outcome.get("missing", [])) + sum(outcome.get("short_slots", {}).values()),
                     len(indices), stripped, indices)
            record = dict(indices=list(indices), take=[s["take"] for s in steps], steps=list(steps), **outcome)
            if best is None or score < best[0]:
                best = (score, record)
            if indices and (indices[0] not in first or score < first[indices[0]][0]):
                first[indices[0]] = (score, record)
        if len(indices) >= maximum:
            return
        for i, item in enumerate(items, 1):
            if i in indices:
                continue
            if fixed_order and ((indices and i <= indices[-1]) or len(indices)+1+len(items)-i < min_take):
                continue
            move = inv.acquire(item)
            if move is None:
                uncertain.add(indices[0] if indices else i)
                continue
            updated, step = move
            visit(updated, (*indices, i), (*steps, step))

    visit(inv, (), ())
    branches = []
    for i, gear in enumerate(items, 1):
        pick = first.get(i)
        branch = dict(index=i, first=_label(gear))
        if pick:
            plan = pick[1]
            branch.update(plan)
            branch["open"] = plan["steps"][0]
        if i in uncertain:
            branch["unresolved"] = True
            if not branch.get("feasible"):
                branch["feasible"] = None
        elif not pick:
            branch.update(feasible=False, reason="按取件顺序和件数限制不能先拿。")
        branches.append(branch)
    solution = best[1] if best else None
    feasible = bool(solution and solution["feasible"])
    result = dict(feasible=feasible if feasible or not uncertain else None, plan=solution, choices=branches,
                  reserve=[_label(i) for i in loose],
                  wearers=[dict(name=n, equipped=[_label(i) for i in worn[n]],
                                want=[_label(i) for i in goals[n]]) for n in worn],
                  fixed_order=fixed_order, min_take=min_take, max_take=maximum, unresolved=sorted(uncertain),
                  scope="普通休整期，假定所列可获得且合成品库存足够。即时合成，先消耗闲置搭档按社区引擎假设。"
                        "按普通两格、最终指定品质，不拆借或销毁，全部拿完再穿。未列入的装备不参与。"
                        "先少拿，再少消耗现装。未比较伤害、价格和刷新。")
    if feasible and not uncertain:
        result["minimum_take"] = len(solution["take"])
    if uncertain:
        result["warning"] = "多人的同名散件都可能被消耗，缺少取用优先级。仅列可核对的路线，不断言全局最优或绝对无解。"
    elif not feasible:
        result["reason"] = "在给定件数、栏位和品质下无法同时穿齐。缺件和空位按示例路线列出。"
    return result
