"""Two open shops. An affordable displayed slot can wait while the teammate rolls."""
from collections import Counter
from dataclasses import replace
from fractions import Fraction
from math import nextafter

from .joint_sales import _spares


OFFERS = {
    "type": "array", "items": {"type": "string"}, "maxItems": 5,
    "description": "当前已展示、未买的相关牌，可重复。任一人给 offers 就比较现在买、等队友刷、拿替代和刷掉。"
                   "两边从下一排开始又想看延后购买时传空列表。每人至多四目标，预算与免费次数之和最多120，不与卖牌同算。",
}


def stock_from_remaining(pool, taken, remaining, selling):
    """Only the lower bound on occupation is known when public stock reads zero."""
    if not isinstance(remaining,dict) or (taken is not None and not isinstance(taken,dict)):
        raise ValueError("剩余和已占份数请按干员名字分别填写。")
    known = taken or {}
    occupied = dict(zip(pool.names(list(known)),known.values(),strict=True))
    stock = dict(zip(pool.names(list(remaining)),remaining.values(),strict=True))
    rows = {u["name"]:u for u in pool.rows}
    for name,count in stock.items():
        row = rows[name]
        if reason := pool.blocked(row):
            raise ValueError(f"{name}{reason}，请核对本局的剩余名单。")
        cap = pool.data["ultimate_shop"]["pool_copies"][str(row["tier"])]
        if type(count) is not int or not 0 <= count <= cap:
            raise ValueError(f"{name}的剩余份数应为0至{cap}的整数。")
        if name in occupied:
            raise ValueError(f"{name}只填剩余或已占中的一种，避免重复扣除。")
        if not count and selling:
            raise ValueError(f"卖牌时{name}剩余0份还可能有超额占用，请改给实际已占总份数。")
        occupied[name] = cap-count
    return occupied,stock


def _shown(pool, buyer, values):
    if not isinstance(values, list) or len(values) > buyer.window.slots:
        raise ValueError("当前展示请给商店中还没买的干员名列表，不能超过当前格数。")
    rows = {r["name"]:r for r in pool.rows}
    local = replace(pool,level=buyer.level)
    seen = []
    for value in values:
        name, = local.names([value])
        if reason := local.blocked(rows[name]):
            raise ValueError(f"当前排的{name}{reason}，请核对禁用和本数。")
        seen.append(name)
    return seen


def _affordable(buyer, shown):
    # A displayed card remains purchasable with zero remaining copies.
    return [n for n,c in buyer.targets.items() if n in shown and buyer.budget >= c["price"]]


def _funds(buyer):
    w = buyer.window
    for i in range(1,w.free + buyer.budget // w.fee + 1):
        yield buyer.budget - max(0,i-w.free)*w.fee


def _hit(weight,total,slots):
    return 1 - Fraction(total-weight,total)**slots if total and weight else Fraction(0)


def _prob(value):
    # Keep a nonzero chance of failure distinct from a guaranteed purchase.
    return min(float(value),nextafter(1.,0.)) if value < 1 else 1.


def _hits(buyer):
    w = buyer.window
    for funds in _funds(buyer):
        weight = sum(v for k,v in w.by_price.items() if k <= funds)
        yield _hit(weight,w.total,w.slots)


def _timing(before, after, already):
    """After j misses, pay now or preserve the slot through the next roll."""
    if already:
        return dict(now=1,wait=1,best=1,wait_rows=0)
    old, new = list(_hits(before)), list(_hits(after))
    if len(old) != len(new):
        raise ValueError("队友的刷新次数发生了未计入的变化。")
    # Only a miss reaches the next decision. A hit can be bought by both
    # players in either order. Keep exact fractions until the last comparison.
    pending = paid = delayed = Fraction(0)
    until = len(old)
    for i in reversed(range(len(old))):
        paid = new[i] + (1-new[i])*paid
        delayed = old[i] + (1-old[i])*delayed
        pending = old[i] + (1-old[i])*pending
        if paid >= pending:
            pending = paid
            until = i
    return dict(now=paid,wait=delayed,best=pending,wait_rows=until)


def _policy(buyer, values, shown):
    """Maximize joint completion on every reveal, including a paid-for current row."""
    w = buyer.window
    listed = list(buyer.targets)
    priority = sorted(values,key=lambda n:(-values[n]["best"],buyer.targets[n]["price"],listed.index(n)))
    fallback = Fraction(0)
    decisions = []
    for index, cash in reversed(list(enumerate(_funds(buyer),1))):
        weight, prior = 0, Fraction(0)
        take, terms = [], [fallback]
        for name in priority:
            card, reward = buyer.targets[name], values[name]["best"]
            if reward < fallback or not reward:
                break
            if not card["copies"] or card["price"] > cash:
                continue
            weight += card["copies"]
            hit = _hit(weight,w.total,w.slots)
            terms.append((hit-prior)*(reward-fallback))
            if hit > prior:
                take.append(name)
            prior = hit
        fallback = sum(terms)
        if not fallback:
            continue
        if decisions and decisions[-1]["take"] == take:
            decisions[-1]["first"] = index
        else:
            decisions.append(dict(first=index,last=index,take=take))
    ready = _affordable(buyer, shown)
    choice = next((n for n in priority if n in ready),None)
    immediate = values[choice]["best"] if choice else 0
    pick = choice if immediate >= fallback else None
    return dict(both_buy=max(immediate,fallback), pick=pick, refresh=fallback,
                steps=decisions[::-1], by_purchase=values)


def display_routes(pool, players, occupied, make_buyer):
    if any("spare" in p for p in players.values()):
        raise ValueError("比较已展示牌和延后购买时暂不同时卖人。请分别给两人的余额和能接受的目标。")
    if any(len(p["alternatives"]) > 4 or p["budget"]+p.get("free_refreshes",0) > 120 for p in players.values()):
        raise ValueError("比较已展示牌时每人最多列四个目标，预算和免费刷新次数之和最多120。")
    occupied = dict(occupied)
    _, ready = _spares(pool,players,occupied)
    customers, people, shown = {}, {}, {}
    for seat,p in players.items():
        who = make_buyer(pool,p,occupied)[0]
        customers[seat] = who
        offers = _shown(pool,who,p.get("offers",[]))
        shown[seat] = offers
        people[seat] = dict(who.summary(),offers=offers,available=_affordable(who,offers))
        if people[seat]["alone"] == 1 and not who.window.reaches(who.budget,1):
            people[seat]["alone"] = nextafter(1.,0.)
    orders = {}
    for first,second in ("ab","ba"):
        a,b = customers[first],customers[second]
        values = {}
        for name,card in a.targets.items():
            if card["price"] > a.budget or not (card["copies"] or name in shown[first]):
                continue
            taken = Counter(occupied)
            # Ordinary promotion always ends at three occupied copies.
            delta = 3-ready[first].get(name,2)
            taken[name] += delta
            after = make_buyer(pool,players[second],dict(taken))[0]
            values[name] = dict(_timing(b,after,people[second]["available"]),
                                price=card["price"], added=delta, left=max(0,card["copies"]-delta))
        orders[first] = _policy(a,values,shown[first])
    pa,pb = (v["both_buy"] for v in orders.values())
    best = "tie" if pa == pb else "a" if pa > pb else "b"
    for order in orders.values():
        for field in ("both_buy","refresh"):
            order[field] = _prob(order[field])
        for item in order["by_purchase"].values():
            for field in ("best","now","wait"):
                item[field] = _prob(item[field])
    return dict(version=pool.data["version"],mode=pool.mode,ban_code=pool.code,taken=occupied,
                **people,one_away=ready,first=orders,prefer_first=best,gap_pp=float(abs(pa-pb)*100),
                scope="社区引擎同一次休整，普通共池各买一张，先手选定一张后可以留在店里等后手刷。"
                      "当前排已付费，展示不扣库存，双方已看到同一张时各自都能买。先手等待时保留买价、原排和手牌空位，不再刷新。"
                      "offers 是当前排，available 是其中能买的目标。alone 只看未来刷新。"
                      "first 为谁先选，pick 是保留的当前牌，空表示改刷。refresh 是放弃当前排重刷时双方都买到率，"
                      "steps 按第几次新刷新给同排优先级，没列出的跳过。by_purchase 按选择列现在买 now、等到底 wait 和最佳 best。"
                      "wait_rows 为队友若连续未买到，等他刷满几排再支付。队友提前见到买得起的牌就直接各买。"
                      "added 为正常占用增量，含已说明的升精，left 是支付后即时可刷新份数。"
                      "不计跨轮、卖牌、额外收益、自选、机变、折扣、升本及交替刷新。未列占用按只持有已声明的份数。")
