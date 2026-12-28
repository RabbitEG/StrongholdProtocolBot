"""Two shoppers sharing a limit on future refreshes, with separate wallets."""

from dataclasses import replace
from decimal import Decimal, localcontext
from functools import cache
from itertools import groupby
from math import nextafter

from .cancellation import check_cancelled
from .probability import display_probability

LIMIT = {"type": "integer", "minimum": 0, "maximum": 120}
FIELDS = {
    "shared_refreshes": dict(LIMIT, description="同一轮两人合计最多手刷几排，含免刷及已报空排。"
                             "各人见到买得起的备选即买一张并停。比较余次共用、先分好和空排后换手。"),
    "missed": {"type": "object", "additionalProperties": False,
               "properties": {key: LIMIT for key in "ab"},
               "description": "合计上限内各人已经刷空的累计排数。budget、free_refreshes 仍填开刷前的值。"},
}
_ONE = Decimal(1)
_ZERO = Decimal(0)


def _after(player, used):
    w = player.window
    cash = player.budget - max(0, used - w.free) * w.fee
    if cash < 0:
        raise ValueError("空排花费超过了本人最初的钱和免刷次数。")
    if used and (not w.total or w.by_price.total() == w.total
                 and max(w.by_price) <= player.budget - (0 if w.free else w.fee)):
        raise ValueError("初始库存和买价下不可能刷空，请核对题设。")
    return replace(player, budget=cash, window=replace(w, free=max(0, w.free-used)))


def _same(x, y):
    return abs(x-y) <= min(x, y) * Decimal("1e-32")


def _prob(failure):
    # A rounded success of one is not a guarantee, even for very long runs.
    return min(nextafter(1., 0.), float(1-failure)) if failure else 1.


def _gain(failure, better):
    return 0. if _same(failure, better) else float(100 * max(_ZERO, failure-better))


def compare(pool, left, right, occupied, limit, missed):
    if type(limit) is not int or not 0 <= limit <= LIMIT["maximum"]:
        raise ValueError("两人共用的刷新次数要填 0 至 120 的整数，含免刷。")
    if missed is None:
        missed = {}
    if not isinstance(missed, dict) or missed.keys()-{"a", "b"} or any(
            type(v) is not int or v < 0 for v in missed.values()) or sum(missed.values()) > limit:
        raise ValueError("请按甲乙各自填已刷空的排数，合计不能超过总次数。")
    players = tuple(_after(b, missed.get(key, 0)) for b, key in zip((left, right), "ab"))
    with localcontext() as ctx:
        ctx.prec = 46
        shared, orders, best, gap = _solve(players, limit-sum(missed.values()))
    shared.update(limit=limit, missed=missed, now={k: dict(budget=b.budget, free_refreshes=b.window.free)
                                                  for k, b in zip("ab", players)})
    return dict(version=pool.data["version"], mode=pool.mode, ban_code=pool.code, taken=occupied,
                a=left.summary(), b=right.summary(), shared=shared, first=orders, prefer_first=best, gap_pp=gap,
                scope="按社区引擎估算。同一轮从下一排开始，免刷也占一次。各用各的钱和免刷，买得起就买一张并停。"
                      "只扣成交的一份。未报占用按满池。无当前亮牌、卖牌、锁店、升本或额外收入。")


def _solve(players, limit):
    # Before any purchase the only changes are misses. After the first
    # purchase the other player has a one-person problem with one copy gone.
    def cash(i, used):
        p = players[i]
        return p.budget - max(0, used-p.window.free) * p.window.fee

    @cache
    def targets(i, used):
        funds = cash(i, used+1)
        return tuple(n for n, card in players[i].targets.items()
                     if card["copies"] and card["price"] <= funds)

    @cache
    def solo(i, used, stop, removed, price):
        if used >= stop:
            return _ONE, 0
        p = players[i]
        total = p.window.total - removed
        weight = sum(p.targets[n]["copies"] for n in targets(i, used))
        weight -= int(price is not None and price <= cash(i, used+1))
        if not weight:
            return _ONE, 0
        if weight == total:
            return _ZERO, 1
        rest, count = solo(i, used+1, stop, removed, price)
        return rest * (Decimal(total-weight)/total)**p.window.slots, count+1

    @cache
    def shot(i, names, other_used, stop):
        p, other = players[i], players[1-i]
        outcomes = {}
        for name in names:
            removed = int(p.targets[name]["tier"] <= other.level)
            price = other.targets[name]["price"] if removed and name in other.targets else None
            outcomes[name] = solo(1-i, other_used, stop, removed, price)
        # Take the visible name leaving the least risk to the other buyer.
        # The two powers count all rows without previous higher priorities
        # and then subtract those also missing this name. Repeats are allowed.
        total, slots = p.window.total, p.window.slots
        denom = total**slots
        available, ways, failure = total, denom, _ZERO
        ordered = {}
        for n in sorted(names, key=lambda name: outcomes[name][0]):
            lost, count = outcomes[n]
            ordered[n] = dict(next_rows=count, probability=_prob(lost))
            available -= p.targets[n]["copies"]
            tail = available**slots
            failure += (ways-tail)*lost
            ways = tail
        return failure/denom, Decimal(ways)/denom, ordered

    def reveal(i, x, y, quota):
        k, u = (x, y) if i == 0 else (y, x)
        stop = quota[1-i] if quota else limit-k-1
        return shot(i, targets(i, k), u, stop)

    def plan(quota=None, first=None, *, record=False):
        @cache
        def decide(x, y):
            if (x+y >= limit-1 or (quota and (x >= quota[0] or y >= quota[1]))
                    or not targets(0, x) or not targets(1, y)):
                return _ONE, ""
            best, path = _ONE, ""
            for i in ((0, 1) if first is None else (first,)):
                lost, miss, _ = reveal(i, x, y, quota)
                more, order = decide(x+(i == 0), y+i) if miss else (_ONE, "")
                risk = lost + miss*more
                if risk < best and not _same(risk, best):
                    best = risk
                    path = "ab"[i]+order if quota is None or record else ""
            return best, path
        try:
            check_cancelled()
            return decide(0, 0)
        finally:
            decide.cache_clear()

    risks = [plan(first=i)[0] for i in (0, 1)]
    best = "tie" if _same(*risks) else "ab"[risks.index(min(risks))]
    orders = {k: dict(both_buy=_prob(r)) for k, r in zip("ab", risks)}
    risk, order = plan()
    splits = {i: plan((i, limit-i))[0] if order else _ONE for i in range(1, limit)}
    fixed_risk = min(splits.values(), default=_ONE)
    fixed = dict(best_a=[i for i, r in splits.items() if order and _same(r, fixed_risk)], both_buy=_prob(fixed_risk),
                 allocations=[dict(a=i, b=limit-i, both_buy=_prob(r)) for i, r in splits.items()])
    if fixed["best_a"]:
        a = fixed["best_a"][0]
        fixed["order"] = plan((a, limit-a), record=True)[1]
    steps, used = [], [0, 0]
    for row, key in enumerate(order, 1):
        i = "ab".index(key)
        _, _, outcomes = reveal(i, *used, None)
        used[i] += 1
        steps.append(dict(row=row, who=key, personal=used[i], cash=cash(i, used[i]),
                          free=used[i] <= players[i].window.free, left=limit-row,
                          priority=list(outcomes), if_bought=outcomes))
    reason = ""
    if limit < 2:
        reason = "剩余次数不足两排，两人各买一张至少要刷两排。"
    elif not order:
        problems = ["甲乙"[i]+("没有可刷的目标" if not p.window.by_price else "下一排扣完刷新费买不起目标")
                    for i, p in enumerate(players) if not targets(i, 0)]
        reason = "，".join(problems) if problems else "两人都只能买同一张，池里只剩一份。"
    shared = dict(left=limit, both_buy=_prob(risk), order=order, steps=steps, reason=reason,
                  fixed=fixed, share_gain_pp=_gain(fixed_risk, risk), switch_gain_pp=_gain(min(risks), risk),
                  first_vs_fixed_pp=0. if _same(fixed_risk, min(risks)) else float(100*(fixed_risk-min(risks))))
    return shared, orders, best, _gain(max(risks), min(risks))


def _person(key):
    return "甲" if key == "a" else "乙"


def _pp(n):
    return "不到 0.01" if 0 < n < .01 else f"{n:.2f}"


def route(order):
    return "，再".join(f"{_person(k)}刷{len(list(seq))}排" for k, seq in groupby(order))


def _split(shared):
    best = shared["fixed"]["best_a"]
    if not best:
        return "无解"
    return f"甲{best[0]}乙{shared['left']-best[0]}" + (" 等并列" if len(best) > 1 else "")


def tables(result):
    s = result["shared"]
    fixed, first, left = s["fixed"], result["first"], s["left"]
    context = "，".join(f"{_person(k)}现有{v['budget']}块、{v['free_refreshes']}次免刷" for k, v in s["now"].items())
    title = f"两人共用 {s['limit']} 排 · 还可刷 {left} 排"
    if s["reason"]:
        yield title, ["目标", "概率", "原因"], [["两人都买到", "0%", s["reason"]]], context+"。按社区引擎估算。"
        return
    order = route(s["order"])
    if len(order) > 30:
        order = "先"+order.split("，")[0]+"，后续见下表"
    rows = [["空排后可换人", order, display_probability(s["both_buy"])],
            ["分好后不互借", _split(s), display_probability(fixed["both_buy"])]]
    for k in "ab":
        rows.append(["买到或买不起再换", _person(k)+"先刷", display_probability(first[k]["both_buy"])])
    gain = s["share_gain_pp"]
    switch = s["switch_gain_pp"]
    share = f"合计比提前分好多 {_pp(gain)} 个百分点" if gain else "与提前分好相同"
    extra = f"只多 {_pp(switch)} 个百分点" if 0 < switch < .01 else f"多 {_pp(switch)} 个百分点" if switch else "相同"
    note = (f"按社区引擎估算。{context}。免刷也算一排，钱和免刷各用各的。"
            f"共用余次并允许换人，{share}。其中空排换人比选好先手一路刷到底{extra}。")
    yield title, ["规则", "一直没出时怎么刷", "都买到"], rows, note
    for offset in range(0, len(s["steps"]), 6):
        steps = s["steps"][offset:offset+6]
        rows = []
        for step in steps:
            options = step["if_bought"]
            counts = sorted(set(v["next_rows"] for v in options.values()))
            count = str(counts[0]) if len(counts) == 1 else f"{counts[0]} 至 {counts[-1]}"
            wallet = ("免刷，" if step["free"] else "")+str(step["cash"])+"块"
            rows.append([f"{step['row']} · {_person(step['who'])}", wallet, "、".join(step["priority"]), count+" 排"])
        yield (f"从现在算第 {offset+1} 至 {offset+len(steps)} 排 · 只在没买到时往下看",
               ["排数 · 谁刷", "刷后余额", "同排从左往右选", "买后队友最多刷"], rows,
               "见到买得起的目标就买一张并停，另一人接着刷。只扣买下的一份。若最后一步仍没出，后面已无法两人都买到。"
               if steps[-1] == s["steps"][-1] else "一旦有人买到，剩下的排数都归另一人。一直刷空才接下一表。")
    rows = [[str(v["a"]), str(v["b"]), display_probability(v["both_buy"]),
             "最优" if v["a"] in fixed["best_a"] else ""] for v in fixed["allocations"]]
    for i in range(0, len(rows), 12):
        yield ("提前分好刷新次数 · 没用完也不互借", ["甲刷几排", "乙刷几排", "都买到", "比较"],
               rows[i:i+12], "两人仍可轮流刷，各自不能超过分到的排数。示例按"+_split(s).removesuffix(" 等并列")+"分，连续落空时"+route(fixed["order"])+"。")

    outcomes = []
    for step in s["steps"]:
        for name, item in step["if_bought"].items():
            outcomes.append([f"{step['row']} · {_person(step['who'])}", name, str(item["next_rows"]),
                             display_probability(item["probability"])])
    for i in range(0, len(outcomes), 12):
        yield ("这排买了谁 · 另一人还能刷几排", ["排数 · 谁刷", "买下", "有效排数", "另一人买到"],
               outcomes[i:i+12], "已知这排成交，从剩余次数和另一人当前的钱算。扣除一份库存，刷后买不起的排数不计。")
