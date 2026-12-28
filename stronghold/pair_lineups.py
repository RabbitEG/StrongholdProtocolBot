"""Allocate mutually exclusive recruits to two boards under one known Ban."""
from itertools import combinations

from .ban_codes import CORE
from .cancellation import check_cancelled
from .lineup_search import BOARD, CAP, TOOL as SINGLE_TOOL, _counts
from .match_pool import MATCH_FIELDS, NAMES, match_pool
from .pool_state import shop_price

NAME = "plan_pair_lineups"
_FIELDS = SINGLE_TOOL["parameters"]["properties"]
_SIDE = {"type": "object", "additionalProperties": False, "required": ["owned", "slots", "targets"],
         "properties": {
             **{k: _FIELDS[k] for k in ("owned", "slots", "targets", "level", "exclude", "candidates")},
             "budget": {"type": "integer", "minimum": 0, "description": "本人的买牌费上限，不含刷新、升本或出售。"},
         }}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "按同局已知禁用、两边现有阵容、空位和开约目标，一起反推补人。比较最后一份给谁、"
                   "两人都不买能否一起达成。只限制玩家明确约定错开或只剩一张的名字。无转职、自选或换人，不转送商品。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["a", "b", "scarce"],
                   "properties": {
                       "a": _SIDE, "b": _SIDE,
                       "scarce": dict(NAMES, maxItems=8, description="只准一方新买的干员，最多8名。已有不占这份。其他人允许各新买一份。"),
                       **{k: MATCH_FIELDS[k] for k in ("ban_code", "banned_covenants")},
                   }},
}


def _one(pool, side, scarce, bonds, prices):
    if not isinstance(side, dict) or side.keys() - _SIDE["properties"].keys() or not set(_SIDE["required"]) <= side.keys():
        raise ValueError("双方各给已有干员、剩余空位和目标人数。只支持保留现有队员，不含外援或转职。")
    owned, slots, targets = pool.names(side["owned"]), side["slots"], side["targets"]
    if type(slots) is not int or not 0 <= slots <= CAP - len(owned):
        raise ValueError("空位为非负整数，每路总人数最多八人。")
    if (not isinstance(targets, dict) or not 1 <= len(targets) <= 3
            or any(k not in BOARD or type(v) is not int or not 1 <= v <= CAP for k,v in targets.items())):
        raise ValueError("每路给一至三个按场上不同名计数的盟约和所需人数。")
    if "budget" in side and (type(side["budget"]) is not int or side["budget"] < 0):
        raise ValueError("每人的买牌钱请用非负整数。")
    budget = side.get("budget", CAP * max(prices.values()))
    excluded = set(pool.names(side.get("exclude", [])))
    if excluded.intersection(owned):
        raise ValueError("已在场的干员不能同时排除。")
    selected = set(pool.names(side["candidates"])) if "candidates" in side else set(bonds)
    blocked = {}
    for row in pool.rows:
        name = row["name"]
        reason = ("已经上阵" if name in owned else pool.blocked(row) or
                  ("已排除" if name in excluded else "不在备选中" if name not in selected else ""))
        if reason:
            blocked[name] = reason
    available = selected - blocked.keys()
    ordinary = sorted(available.difference(scarce))
    # Keep the cheapest completion per size, capped native counts and harmony.
    # Processing each name once makes its identity irrelevant to all later additions.
    goal = tuple(targets.values())
    initial = tuple(min(t, sum(k in bonds[n] for n in owned)) for k,t in targets.items())
    harmony = any("调和" in bonds[n] for n in owned)
    states = {(0,initial,harmony): (0,())}
    for name in ordinary:
        check_cancelled()
        adds = tuple(int(k in bonds[name]) for k in targets)
        extra = "调和" in bonds[name]
        if not extra and not any(adds):
            continue
        after = states.copy()
        for (used, counts, active),(cost, buys) in states.items():
            price = cost + prices[name]
            if used == slots or price > budget:
                continue
            updated = tuple(min(cap, v+a) for v,a,cap in zip(counts,adds,goal))
            if counts == updated and (active or not extra):
                continue
            key = used+1, updated, active or extra
            value = price, buys+(name,)
            if key not in after or value < after[key]:
                after[key] = value
        states = after
    # For each exact subset of contested recruits, retain the best ordinary
    # completion. Another board can constrain only this subset, never the rest.
    choices = {}
    allowed = [n for n in scarce if n in available]
    for size in range(min(slots,len(allowed))+1):
        for group in combinations(allowed, size):
            check_cancelled()
            total = sum(prices[n] for n in group)
            if total > budget:
                continue
            adds = tuple(sum(k in bonds[n] for n in group) for k in targets)
            extra = any("调和" in bonds[n] for n in group)
            best = None
            for (used,counts,active),(cost,buys) in states.items():
                if used+size > slots or cost+total > budget:
                    continue
                if any(v+a+int((active or extra) and v+a>0 and k in CORE) < t
                       for k,t,v,a in zip(targets,goal,counts,adds)):
                    continue
                score = used+size, cost+total, tuple(sorted(buys+group))
                if best is None or score < best:
                    best = score
            if best is not None:
                choices[frozenset(group)] = best
    details = dict(owned=list(owned), level=pool.level, slots=slots, budget=side.get("budget"),
                   current=_counts(owned,targets,bonds), targets=targets,
                   blocked={k:blocked[k] for k in scarce if k in blocked},
                   feasible_alone=bool(choices), needs=sorted(frozenset.intersection(*choices)) if choices else [])

    def describe(score):
        _,cost,buy = score
        return dict(buy=list(buy),cost=cost,counts=_counts(owned+buy,targets,bonds))
    if choices:
        details["alone"] = describe(min(choices.values()))
    return choices, details, describe


def plan_pair_lineups(store=None, *, a, b, scarce, ban_code=None, banned_covenants=None):
    if not isinstance(a,dict) or not isinstance(b,dict) or not isinstance(scarce,list) or len(scarce)>8:
        raise ValueError("给甲乙两队和最多八名不能同时新买的人选。")
    pa = match_pool(store,ban_code,banned_covenants,a.get("level",6),None)
    pb = match_pool(store,pa.code,None,b.get("level",6),None)
    scarce = pa.names(scarce)
    bonds = {r["name"]:frozenset(r["covenants"]) for r in pa.rows}
    prices = {r["name"]:shop_price(pa.data["ultimate_shop"], r["name"], r["tier"]) for r in pa.rows}
    left, first, show_a = _one(pa,a,scarce,bonds,prices)
    right, second, show_b = _one(pb,b,scarce,bonds,prices)
    choices = {}
    for x, one in left.items():
        check_cancelled()
        for y, two in right.items():
            if not x.isdisjoint(y):
                continue
            score = (one[0]+two[0], one[1]+two[1], one, two)
            for key in [None, *((n, "a" if n in x else "b" if n in y else "neither") for n in scarce)]:
                if key not in choices or score < choices[key]:
                    choices[key] = score

    def outcome(key):
        if key not in choices:
            return {"feasible":False}
        count,cost,one,two = choices[key]
        return dict(feasible=True, additions=count, cost=cost, a=show_a(one), b=show_b(two))

    result = dict(version=pa.data["version"],ban_code=pa.code, scarce=list(scarce), sides=dict(a=first,b=second),
                  best=outcome(None), compare=[dict(name=n, **{k:outcome((n,k)) for k in ("a","b","neither")}) for n in scarce],
                  scope="按玩家指定，两人最多一方新买争用的每个名字。已有不占这份，其余允许各买一名。"
                        "比较指定谁买并上场或双方都不买时，两边能否一起满足。先少占总空位，再比总买价。"
                        "按常驻不同名和调和，保留已有队员，不转职、不含外援、折扣、刷新费或实际库存推断，不转交商品。")
    if not choices:
        if not left or not right:
            failed = "、".join(k for k,v in (("甲",left),("乙",right)) if not v)
            result["reason"] = f"{failed}单独拿牌也无法满足，请核对本数、空位、可选名单和买牌钱。"
        else:
            clash = set(first["needs"]) & set(second["needs"])
            result["reason"] = ("双方都必须新买" + "、".join(sorted(clash)) + "，但这些人各只有一份。"
                                if clash else "两边单独都能达成，但所有可行组合都至少撞一张。")
    return result
