"""Exact board completion under a specified Regimen I Ultimate Simulation draw."""
from dataclasses import dataclass
from itertools import permutations

from .ban_codes import ADDON, CORE
from .cancellation import check_cancelled
from .equipment_rules import evaluate_equipment
from .match_pool import MATCH_FIELDS, NAMES, match_pool
from .pool_state import shop_price


# Pinned config.json economy.deployCap and bonds.json countMode = BOARD.
CAP = 8
BOARD = CORE + tuple(name for name in ADDON if name not in ("远见", "奇迹")) + ("协防干员", "调和")
NAME = "plan_lineup"
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "按本局禁用、已上阵干员和空位反推补位，比较商店先买谁，或保留指定队员最少换人转阵。"
                   "只算联合终极的不同名在场人数。留池不保证刷到。默认不转职、不加外援。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["owned", "slots"],
        "properties": {
            "owned": dict(NAMES, description="当前上阵的不同名干员，可含出池者。默认全部保留。"),
            "slots": {"type": "integer", "minimum": 0, "maximum": CAP, "description": "还能上几人，不是总人口。"},
            "targets": {"type": "object", "additionalProperties": {"type": "integer"}, "maxProperties": 3,
                        "description": "盟约全名到目标人数下限，例如谢拉格6、卡西米尔3。省略枚举全部可行的核心六加三。"},
            **MATCH_FIELDS,
            "exclude": dict(NAMES, description="无法再拿到的干员。找替换时排除原方案中的人。"),
            "candidates": dict(NAMES, description="指定时只从这些名字中补员，仍核对留池和本数。"),
            "keep": dict(NAMES, description="指定目标转阵时，必须保留的已有干员。传空列表允许换下所有人，省略则不换人。"),
            "offers": dict(NAMES, minItems=1, maxItems=5,
                           description="指定目标，逐个比较先买并上阵其中一人。其他人之后仍可再买。"),
            "transfer": {"type": "object", "additionalProperties": False, "required": ["partner"],
                         "description": "允许一套基础变形同构体与搭档，默认可选。已穿则指定 wearer 和 required=true。",
                         "properties": {"partner": {"type": "string"}, "quality": {"enum": ["基础", "进阶"], "type": "string"},
                                        "wearer": {"type": "string"}, "required": {"type": "boolean"}}},
            "locked_gear": dict(NAMES, description="无法腾出两格装备的干员。"),
        },
    },
}


@dataclass(frozen=True)
class Transfer:
    bond: str
    equipment: list
    wearer: str | None
    required: bool
    locked: frozenset


def _transfer(spec, names, locked):
    if spec is None:
        return None
    if (not isinstance(spec, dict) or spec.keys() - {"partner", "quality", "wearer", "required"}
            or type(spec.get("required", False)) is not bool):
        raise ValueError("转职只支持一套变形同构体和搭档，可指定佩戴者和是否必须使用。")
    wearer = names([spec["wearer"]])[0] if "wearer" in spec else None
    if wearer in locked:
        raise ValueError(f"{wearer}没有两个可用装备格。")
    gear = evaluate_equipment(equipped=[{"name": "变形同构体"},
                                         {"name": spec.get("partner"), "quality": spec.get("quality", "基础")}])
    bond = gear["conversion"]["granted_covenant"]
    if not bond:
        raise ValueError("该搭档不能和变形同构体组成已核实的转职。")
    return Transfer(bond, gear["equipped"], wearer, spec.get("required", False), frozenset(locked))


@dataclass(frozen=True, order=True)
class Plan:
    cost: int
    buys: tuple
    wearer: str = ""
    removed: tuple = ()


@dataclass(frozen=True)
class Paths:
    """Only trim displayed examples. Intersection covers all shortest paths."""
    required: frozenset
    examples: tuple
    must_remove: frozenset = frozenset()
    recruits: frozenset = frozenset()

    def add(self, name, price, wearer):
        return Paths(self.required | {name},
                     tuple(Plan(p.cost + price, p.buys + ((name,) if price else ()), wearer or p.wearer, p.removed)
                           for p in self.examples), self.must_remove,
                     self.recruits | {name} if price else self.recruits)

    def remove(self, name):
        return Paths(self.required, tuple(Plan(p.cost, p.buys, p.wearer, p.removed + (name,))
                                          for p in self.examples), self.must_remove | {name}, self.recruits)


def _merge(old, new, limit):
    if not old or len(new.examples[0].buys) < len(old.examples[0].buys):
        return new
    if len(new.examples[0].buys) > len(old.examples[0].buys):
        return old
    # Prefer different recruits over repeating the same board with a different wearer.
    by_team = {}
    for p in sorted(old.examples + new.examples):
        by_team.setdefault((p.buys, p.removed), p)
    return Paths(old.required & new.required, tuple(by_team.values())[:limit],
                 old.must_remove & new.must_remove, old.recruits | new.recruits)


def _counts(team, targets, bonds, grant=None):
    extra = any("调和" in bonds[n] for n in team)
    result = {}
    for k in targets:
        raw = sum(k in bonds[n] for n in team) + int(k == grant)
        result[k] = raw + int(bool(raw and extra and k in CORE))
    return result


def _explain(result, bonds):
    # Show native memberships once even when the same operator occurs in
    # many alternatives. The optional extra membership is on each plan.
    shown = set(result["owned"])
    for case in [result, *result.get("combinations", []), *result.get("offers", [])]:
        for plan in case.get("plans", []):
            shown.update(plan["buy"])
        shown.update(case.get("last_card_choices", []))
    result["native_bonds"] = {n: sorted(bonds[n]) for n in sorted(shown)}
    return result


def _solve(owned, available, targets, slots, bonds, prices, transfer, limit, *, movable=(), first=None):
    """0/1 DP over capped raw counts, harmony, equipment pair and vacated seats.

    A partial path never needs to remember who was already processed. Unprocessed
    names are disjoint and a conversion is assigned when processing its wearer.
    """
    wanted = tuple(targets.values())
    need_harmony = any(k in CORE for k in targets)
    start = (tuple(0 for _ in targets), False, False, 0)
    states = {start: Paths(frozenset(), (Plan(0, ()),))}
    can_grant = transfer and transfer.bond in targets
    # Process the bench decisions last. Only those few steps need a drop axis.
    for name in (*available, *owned):
        check_cancelled()
        buying = name not in owned
        member = bonds[name]
        harmony = need_harmony and "调和" in member
        may_wear = (transfer and (can_grant or transfer.required) and name not in transfer.locked
                    and (not transfer.wearer or transfer.wearer == name) and transfer.bond not in member)
        optional = buying and first != name
        if optional and not (harmony or may_wear or member.intersection(targets)):
            continue
        after = states.copy() if optional else {}
        gains = tuple(int(k in member) for k in targets)
        for (raw, extra, used, removed), paths in states.items():
            if name in movable:
                key = raw, extra, used, removed + 1
                after[key] = _merge(after.get(key), paths.remove(name), limit)
            for grant in ((False, True) if may_wear and not used else (False,)):
                counts = tuple(min(v + g + int(grant and transfer.bond == key), cap)
                               for key, v, g, cap in zip(targets, raw, gains, wanted))
                key = counts, extra or harmony, used or grant, removed
                if optional and key == (raw, extra, used, removed):
                    continue
                updated = paths.add(name, prices[name] if buying else 0, name if grant else "")
                after[key] = _merge(after.get(key), updated, limit)
        states = after

    fixed = (transfer and transfer.required and transfer.wearer in owned
             and transfer.bond not in bonds[transfer.wearer])
    current = _counts(owned, targets, bonds, transfer.bond if fixed else None)
    result = dict(targets=targets, current=current, gap={k: max(0, n-current[k]) for k, n in targets.items()})
    options = []
    for (raw, extra, used, removed), paths in states.items():
        if transfer and transfer.required and not used:
            continue
        deficit = tuple(max(0, n-v-int(bool(extra and v and k in CORE))) for k, v, n in zip(targets, raw, wanted))
        size = len(paths.examples[0].buys)
        rank = sum(deficit), max(0, size-slots-removed), removed, size, used
        options.append((rank, paths, deficit))
    if not options:
        return dict(result, feasible=False, reason="没有能用两格穿这套转职且新增目标盟约的佩戴者。")
    rank, _, deficit = min(options, key=lambda o: o[0])
    missing, short, removed, minimum, used = rank
    if missing:
        return dict(result, feasible=False, reason="候选用尽也凑不齐。以下为不计空位时一组最小缺口。",
                    missing=dict(zip(targets, deficit)))
    if short:
        return dict(result, feasible=False, minimum_additions=minimum, short_by=short,
                    reason=(f"换下 {removed} 人后" if removed else "") + f"至少还需 {minimum} 人，空位少 {short} 个。" +
                    ("总人数还会超过上阵上限。" if minimum + len(owned)-removed > CAP else ""))
    best = None
    for score, choice, _ in options:
        if score == rank:
            best = _merge(best, choice, limit)
    plans = []
    for p in best.examples:
        team = tuple(n for n in owned if n not in p.removed) + p.buys
        counts = _counts(team, targets, bonds, transfer.bond if used else None)
        plans.append(dict(buy=list(p.buys), cost=p.cost, counts=counts,
                          **({"remove": list(p.removed)} if p.removed else {}),
                          **({"wearer": p.wearer} if p.wearer else {})))
    if movable:
        result.update(minimum_changes=removed, must_keep=sorted(best.required.intersection(owned)),
                      must_remove=sorted(best.must_remove))
    if minimum == 1 + int(bool(first)):
        result["last_card_choices"] = sorted(best.recruits.difference({first}))
    return dict(result, feasible=True, minimum_additions=minimum, transfers=int(used),
                seats_left=slots+removed-minimum, must_buy=sorted(best.required.difference(owned)), plans=plans)


def plan_lineup(store=None, *, owned, slots, targets=None, ban_code=None, banned_covenants=None, level=6,
                exclude=None, candidates=None, picks=None, transfer=None, locked_gear=None, keep=None, offers=None):
    pool = match_pool(store, ban_code, banned_covenants, level, picks)
    rows, names, data = pool.rows, pool.names, pool.data
    owned = names(owned)
    if type(slots) is not int or slots < 0 or len(owned) + slots > CAP:
        raise ValueError(f"已有 {len(owned)} 人，空位需为非负整数，总人口不能超过 {CAP}。")
    if targets is not None and (not isinstance(targets, dict) or not 1 <= len(targets) <= 3 or any(
            k not in BOARD or type(v) is not int or not 1 <= v <= CAP for k, v in targets.items())):
        raise ValueError("请给 1 至 3 个在场不同名人数下限，暂不支持整备区、绝技或独行的特殊计数。")
    pairs = _transfer(transfer, names, names([] if locked_gear is None else locked_gear))
    skipped = names([] if exclude is None else exclude)
    if set(skipped).intersection(owned):
        raise ValueError("要保留的干员不能同时排除。")
    selected = names(candidates) if candidates is not None else None
    retained = owned if keep is None else names(keep)
    if not set(retained).issubset(owned):
        raise ValueError("指定保留的干员要在当前上阵名单里。")
    movable = set(owned).difference(retained)
    if (keep is not None or offers is not None) and not targets:
        raise ValueError("比较买牌或转阵时，请给出目标盟约和人数。")
    offered = names(offers) if offers is not None else ()
    if offers is not None and not 1 <= len(offered) <= 5:
        raise ValueError("请列出本排要比较的 1 至 5 名不同干员。")
    bonds = {r["name"]: frozenset(r["covenants"]) for r in rows}
    prices = {r["name"]: shop_price(data["ultimate_shop"], r["name"], r["tier"]) for r in rows}
    blocked = {}
    out_of_pool = []
    for row in rows:
        name = row["name"]
        if reason := pool.blocked(row):
            blocked[name] = reason
            if reason == "本局出池":
                out_of_pool.append(name)
        elif name in skipped:
            blocked[name] = "已排除"
        elif name in owned:
            blocked[name] = "已上阵"
    available = tuple(n for n in (selected if selected is not None else bonds) if n not in blocked)
    result = dict(version=data["version"], mode=pool.mode, ban_code=pool.code, owned=list(owned), slots=slots,
                  level=level, excluded=list(skipped), owned_out_of_pool=[n for n in owned if n in out_of_pool],
                  unavailable={k: blocked[k] for k in selected or () if k in blocked},
                  picks=pool.picks,
                  scope="按不同名在场计，调和给已有成员的各核心加一。Ban 只限调配池。按补员数、转职数、普通买价依次排序，"
                        "必需人选按最少补员且最少转职的全部方案求交。未计刷新、库存和折扣。")
    if pairs:
        result["transfer"] = dict(equipment=pairs.equipment, bond=pairs.bond, wearer=pairs.wearer,
                                  required=pairs.required, locked=sorted(pairs.locked), slots=2)
    if targets:
        if keep is not None:
            result.update(keep=list(retained), change_rule="先最少换下，再最少补员和转职。换下不等于卖出，不抵扣售价。")
        result.update(_solve(owned, available, targets, slots, bonds, prices, pairs, 5, movable=movable))
        if offered:
            result["offers"] = []
            result["offer_rule"] = "先买并上阵其中一人，其余人以后仍可买。人数和总买价均包含先买的人。"
            for name in offered:
                if name not in available:
                    result["offers"].append(dict(first=name, feasible=False, reason=blocked.get(name, "不在指定候选中")))
                    continue
                case = _solve(owned, available, targets, slots, bonds, prices, pairs, 1, movable=movable, first=name)
                for repeated in ("targets", "gap", "current"):
                    case.pop(repeated)
                if case["feasible"]:
                    case["example_remaining"] = [n for n in case["plans"][0]["buy"] if n != name]
                result["offers"].append(dict(first=name, first_cost=prices[name], **case))
        return _explain(result, bonds)
    # A banned core can still be represented by a multi-core piece or a held unit.
    # Prune only by an optimistic bound, never by the ban flag alone.
    upper = {k: sum(k in bonds[n] for n in owned + available) + int(bool(pairs and pairs.bond == k)) + 1
             for k in CORE}
    choices = []
    for main, secondary in permutations(CORE, 2):
        if upper[main] < 6 or upper[secondary] < 3:
            continue
        solution = _solve(owned, available, {main: 6, secondary: 3}, slots, bonds, prices, pairs, 1)
        if solution["feasible"]:
            choices.append(solution)
    choices.sort(key=lambda row: (row["minimum_additions"], row["transfers"], row["plans"][0]["cost"]))
    result.update(feasible=bool(choices), combinations=choices, combination_count=len(choices),
                  scope_search="十个核心中有序六加三，每组列一个最低代价例。指定目标可看替代。")
    if not choices:
        result["reason"] = "在当前人员、空位和允许的转职下，没有能同时开六和三的核心组合。"
    return _explain(result, bonds)
