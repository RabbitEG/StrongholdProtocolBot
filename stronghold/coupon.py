"""One coupon. Uniform distinct names, then stock filtering and player choices."""
from collections import Counter
from fractions import Fraction
from functools import lru_cache
from math import comb

from .cancellation import check_cancelled
from .equipment_rules import _CONSUMED_ON_EQUIP, _FUSIONS, slot_capacity
from .gear_picks import Inventory, read_inventory, _item, _label, TOOL as PICKS
from .operator_aliases import EQUIPMENT_ALIASES
from .pool_state import snapshot

NAME = "plan_coupon"
_NAMES = {"type":"array", "items":{"type":"string"}}
TOOL = {
    "type":"function","name":NAME,"strict":False,
    "description":"一次性促销券何时开。普通三选一，金券六选二。算不同本数拿到任意目标组合或让几人穿齐的机会。"
                  "已亮出时按实物找点选顺序、先穿哪件能腾格。只算单张券，不算刷券或连续开券。",
    "parameters":{"type":"object","additionalProperties":False,"required":["levels"],
                  "properties":{
        "levels":{"type":"array","minItems":1,"maxItems":6,"items":{"type":"integer","minimum":1,"maximum":6},
                  "description":"开券时可选的本数。亮出后只给当时那一本。"},
        "grade":{"type":"string","enum":["普通","金","对比"],"description":"默认普通。对比会分别算一张普通和一张金券。"},
        "targets":{"type":"array","items":dict(_NAMES,minItems=1,maxItems=2),"minItems":1,"maxItems":12,
                   "description":"只问拿到的基础件时，组内要一起拿，各组满足任一即可。和 wearers 二选一。"},
        "wearers":PICKS["parameters"]["properties"]["wearers"],
        "keep_on":dict(_NAMES,maxItems=8,description="wearers 中这些人的装备全程不能被拿去合成，拿回同款也不行。"),
        "reserve":dict(_NAMES,maxItems=4,description="配合 wearers，已闲置的常驻装备，不计券本身。"),
        "occupied":{"type":"integer","minimum":0,"maximum":4,"description":"除券和 reserve 外不能动、不参与合成的装备区占格数。"},
        "depleted":dict(_NAMES,maxItems=61,description="开券抽取时已彻底拿空的基础件。未拿空不用填。"),
        "shown":dict(_NAMES,minItems=1,maxItems=6,description="已经开券且还没取件，按顺序列出当前全部可选基础件。"),
    }},
}
_SKIP = _CONSUMED_ON_EQUIP | {"信标", "博士投影"}


def _winning_count(n, draw, routes):
    """Count unordered menus covered by at least one size-zero, one or two route."""
    total = comb(n, draw)
    if any(not r for r in routes):
        return total
    wins = {r[0] for r in routes if len(r)==1}
    pairs = frozenset(frozenset(r) for r in routes if len(r)==2 and not wins.intersection(r))

    @lru_cache(None)
    def misses(count, k, edges):
        if count < k:
            return 0
        if k<2 or not edges:
            return comb(count, k)
        check_cancelled()
        vertex = Counter(a for edge in edges for a in edge).most_common(1)[0][0]
        adj = set().union(*(edge for edge in edges if vertex in edge))
        # With the vertex, exclude all its neighbours. Without it, their edges to it vanish.
        return (misses(count-1, k, frozenset(e for e in edges if vertex not in e)) +
                misses(count-len(adj), k-1, frozenset(e for e in edges if adj.isdisjoint(e))))
    result = total - misses(n-len(wins), draw, pairs)
    misses.cache_clear()
    return result


def _early_equips(inv, goals):
    """Make one free slot by putting a required item on its final wearer between picks."""
    for who, want in goals.items():
        worn = inv.worn[who]
        if len(worn) >= 2:
            continue
        for item in Counter(want)-Counter(worn):
            if item not in inv.loose:
                continue
            loose = list(inv.loose)
            loose.remove(item)
            updated = Inventory({**inv.worn,who:(*worn,item)},tuple(loose))
            yield updated, dict(name=who, equip=_label(item))


def _orders(inv, goals, available, occupied, max_picks, keep_on):
    initial = inv.finish(goals)
    if initial["feasible"]:
        return [dict(take=[],steps=[],**initial)]
    # A minimal pick either supplies a required piece or frees a worn slot.
    relevant = {item.name for row in (*goals.values(), *inv.worn.values()) for item in row}
    for pair, product in _FUSIONS.items():
        if product in relevant or relevant.intersection(pair):
            relevant.update(pair)
    options = {a:_item(a) for a in available if a in relevant and a not in _SKIP}
    output = []
    def visit(current, taken, steps, early):
        check_cancelled()
        if taken:
            result = current.finish(goals)
            if result["feasible"]:
                record = dict(take=taken, steps=steps, **result)
                if early:
                    record["between"]=early
                output.append(record)
                return
        if len(taken) >= max_picks:
            return
        if occupied+len(current.loose)>=5:
            if not early and len(taken)==1:
                for updated, action in _early_equips(current,goals):
                    visit(updated,taken,steps,action)
            return
        for name, item in options.items():
            if name in taken:
                continue
            moved=current.acquire(item)
            if moved is None:
                raise ValueError("多位干员穿着同名合成原料，无法确认先消耗谁的。请先核对佩戴者顺序。")
            updated, step = moved
            if step.get("lost_by") in keep_on:
                continue
            visit(updated,[*taken,name],[*steps,step],early)
    visit(inv,[],[],None)
    return output


def _preference(route):
    return (len(route["take"]),sum("lost_by" in step for step in route.get("steps",[])),
            "between" in route,route["take"])


def plan_coupon(*, levels, grade="普通", targets=None, wearers=None, reserve=None, occupied=0,
                depleted=None, shown=None, keep_on=None):
    if (not isinstance(levels,list) or not 1<=len(levels)<=6 or
            not all(type(v) is int and 1<=v<=6 for v in levels) or len(set(levels))!=len(levels)
            or grade not in ("普通","金","对比")):
        raise ValueError("请列出不重复的开券本数（1 到 6），并说明是普通券、金券还是两种对比。")
    if (targets is None)==(wearers is None) or (wearers is None and (reserve is not None or keep_on is not None)):
        raise ValueError("拿到指定基础件用 targets。要看现装合成和最后穿齐用 wearers，可另列 reserve。")
    catalog = {k:v["tier"] for k,v in snapshot("1.0.1")["ultimate_shop"]["equipment"].items()
               if not v.get("excluded")}
    def names(raw, lo, hi):
        if not isinstance(raw,list) or not lo<=len(raw)<=hi or not all(isinstance(v,str) for v in raw):
            raise ValueError(f"一组应给 {lo} 到 {hi} 个装备名。")
        group=[EQUIPMENT_ALIASES.get(v.strip(),v.strip()) for v in raw]
        if not all(k in catalog for k in group):
            raise ValueError("券只出商店可售基础件。要算金装、具名成品或合成冲突请给 wearers。")
        if len(set(group))!=len(group):
            raise ValueError("同一张券不重复出同一件，名称请去重。")
        return group

    empty = names([] if depleted is None else depleted,0,len(catalog))
    if shown is not None:
        if len(levels)!=1 or grade=="对比" or depleted is not None:
            raise ValueError("已亮出时只填当时的一个本数、一种券和实际选项。后续库存不影响取件。")
        shown=names(shown,1,6 if grade=="金" else 3)
        if any(catalog[a]>levels[0] for a in shown):
            raise ValueError("已亮出选项超出开券时的调度中心等级。")
    if type(occupied) is not int or not 0<=occupied<=4:
        raise ValueError("除券以外的装备区占用应在 0 到 4 格。")
    modes=[("普通",3,1),("金",6,2)]
    modes=[m for m in modes if grade in (m[0],"对比")]
    choices=shown or sorted(k for k,v in catalog.items() if v<=max(levels) and k not in empty)
    free=5-occupied
    keep_on = [] if keep_on is None else keep_on
    if wearers is None:
        if not isinstance(targets,list) or not 1<=len(targets)<=12:
            raise ValueError("请列出 1 到 12 组目标，组内同时拿到，任一组达成即可。")
        targets=[names(row,1,2) for row in targets]
        routes=[dict(take=group) for group in targets if len(group)<=free]
    else:
        inv, goals = read_inventory(wearers,reserve)
        if any(slot_capacity(who)!=2 for who in inv.worn):
            raise ValueError("开券穿齐目前仅核对普通两格干员。多格干员可先按基础件算拿取。")
        if not isinstance(keep_on,list) or len(keep_on)>8 or not all(isinstance(n,str) and n in inv.worn for n in keep_on):
            raise ValueError("要求装备全程留在身上的人，请使用对应佩戴者名。")
        free-=len(inv.loose)
        if free<1:
            raise ValueError("券本身需要占一格。请核对其他占用和闲置装备。")
        routes=_orders(inv,goals,choices,occupied,max(m[2] for m in modes),keep_on)
    routes.sort(key=_preference)
    best={}
    for route in routes:
        best.setdefault(frozenset(route["take"]),route)
    plans=list(best.values())
    result=dict(levels=levels,grade=grade,targets=targets,wearers=wearers,reserve=reserve or [],occupied=occupied,
                free_after_use=free,depleted=empty,shown=shown,keep_on=keep_on)
    if shown is not None:
        picks=modes[0][2]
        legal=[r for r in routes if len(r["take"])<=picks and set(r["take"])<=set(shown)]
        openings={}
        for r in legal:
            r["indices"]=[shown.index(k)+1 for k in r["take"]]
            if r["indices"]:
                openings.setdefault(r["indices"][0],r)
        result.update(plan=legal[0] if legal else None,openings=list(openings.values()),
                      reason="" if legal else "这排按券的可取件数、空格和指定条件，不能凑齐。")
    else:
        rows=[]
        for lv in levels:
            pool={k for k,v in catalog.items() if v<=lv}
            for mode,draw,picks in modes:
                n=len(pool)
                allowed=pool.difference(empty)
                good=[r for r in plans if len(r["take"])<=picks and set(r["take"])<=allowed]
                total=comb(n,draw)
                wins=_winning_count(n,draw,[r["take"] for r in good])
                p=Fraction(wins,total)
                row=dict(level=lv,grade=mode,draw=draw,picks=picks,pool=n,available=len(allowed),wins=wins,
                         total=total,fraction=str(p),probability=float(p),routes=len(good),plan=good[0] if good else None)
                if not wins:
                    if targets and all(len(t)>picks for t in targets):
                        row["reason"]="一张普通券只能拿一件。"
                    elif targets and all(len(t)>free for t in targets):
                        row["reason"]="装备区空格不够，若能中途穿上，请按佩戴者和目标配装计算。"
                    elif targets and not any(set(t)<=pool for t in targets):
                        row["reason"]="所需装备还没全部解锁。"
                    elif targets and not any(set(t)<=allowed for t in targets):
                        row["reason"]="目标组合有装备已拿空。"
                    else:
                        row["reason"]="按这个本数、可取件数、装备区和自动合成，不能穿齐。"
                rows.append(row)
        result.update(rows=rows)
    result["scope"]=("社区引擎按本数内全部可售基础件等可能不重复抽取，然后剔除已拿空的项，不补抽。"
                     "已亮出的可以照取。普通三选一，金券六选二，允许放弃剩余选择。只算一张券。"
                     "假设有安全位置用券，无暂存、额外触发或再开券，其他占用不参与合成。")
    result["scope"]+=("只问拿到这些基础件，不检查拿完是否自动合成。取完前不腾格。" if targets else
                      "按两格常驻装备，闲置原料优先，成品库存足。仅在中间缺格时允许把所需装备穿给目标干员。")
    return result
