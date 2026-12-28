"""Adaptive ordinary shop decisions within one preparation, including leveling."""
from dataclasses import replace
from functools import cache
from math import fsum, nextafter

from .cancellation import check_cancelled
from .shop_budget import shop_window


def climb(pool, routes, taken, offers, cash, free, quote, cap, *, purchase_prices=None):
    from .shop_finish import _LIMIT, _reveals

    names = sorted(set().union(*routes))
    if len(names) > _LIMIT:
        raise ValueError(f"能补位的名字超过 {_LIMIT} 人，请用候选名单缩小范围。")
    index = {n: i for i, n in enumerate(names)}
    start = pool.level
    base = [0, *pool.data["ultimate_shop"]["upgrade_prices"], 0]
    base[start] = quote
    markets = {}
    weights = {}
    for lv in range(start, cap + 1):
        window, info, _ = shop_window(replace(pool, level=lv), names, taken, free)
        markets[lv] = window
        weights[lv] = [info[n]["copies"] for n in names]
    prices = [(purchase_prices or {}).get(n, info[n]["price"]) for n in names]
    singles = {index[r[0]] for r in routes if len(r) == 1}
    pairs = {(index[r[0]], index[r[1]]) for r in routes if len(r) == 2}
    partners = [set(singles) for _ in names]
    for a, b in pairs:
        partners[a].add(b)
        partners[b].add(a)
    cost = {r: sum(prices[index[n]] for n in r) for r in routes}
    cheapest = min(cost.values())

    @cache
    def reveals(lv):
        w = markets[lv]
        return _reveals(w.total, w.slots, weights[lv], prices, singles, pairs)

    @cache
    def roll(lv, funds, coupons, held, limit):
        check_cancelled()
        w = markets[lv]
        left = funds if coupons else funds - w.fee
        later = max(0, coupons - 1)
        if left < 0:
            return 0.
        if not w.total:
            return future(lv, left, later, held, limit)[0]
        if held is not None:
            # After one purchase only another single or this card's partners
            # can finish the goal. A displayed card can be bought even in debt.
            total = w.total - int(weights[lv][held] > 0)
            if total <= 0:
                return future(lv, left, later, held, limit)[0]
            good = sum(weights[lv][j] for j in partners[held] if prices[j] <= left)
            miss = ((total - good) / total) ** w.slots
            later_chance = future(lv, left, later, held, limit)[0]
            if good == total or later_chance == 1:
                return 1.
            return min(nextafter(1., 0.), (1 - miss) + miss * later_chance)
        if left < cheapest:
            return 0.
        skip = future(lv, left, later, None, limit)[0]
        take = [buy(i, lv, left, later, limit) for i in range(len(names))]
        patterns, scale = reveals(lv)

        guaranteed = True

        def outcomes():
            nonlocal guaranteed
            for ids, ready, weight in patterns:
                if ready is not None and ready <= left:
                    yield weight
                    continue
                best = skip
                for i in ids:
                    if take[i] > best:
                        best = take[i]
                if best < 1:
                    guaranteed = False
                yield best * weight
        chance = fsum(outcomes()) / scale
        return 1. if guaranteed else min(nextafter(1., 0.), chance)

    def buy(i, lv, funds, coupons, limit):
        if prices[i] > funds:
            return 0.
        if i in singles:
            return 1.
        return future(lv, funds - prices[i], coupons, i, limit)[0]

    @cache
    def future(lv, funds, coupons, held, limit):
        # No cards worth keeping on the visible row. Across a level-up
        # that row is unchanged, so one can delay the roll but cannot
        # see any new name until a free or paid refresh is consumed.
        chance = roll(lv, funds, coupons, held, limit)
        if lv < limit and funds >= base[lv]:
            up = future(lv + 1, funds - base[lv], coupons, held, limit)[0]
            if up > chance:
                return up, "升本"
        return chance, "刷新" if chance else "无解"

    def actions(lv, funds, coupons, shown, limit):
        w = markets[lv]
        rows = []
        if coupons or funds >= w.fee:
            rows.append(dict(action="刷新", buy=[], pay=0 if coupons else w.fee,
                             probability=roll(lv, funds, coupons, None, limit)))
        if lv < limit and funds >= base[lv]:
            # Leveling first retains the cards. Upgrading and buying an
            # already visible card commute under ordinary, fixed prices.
            then = actions(lv + 1, funds - base[lv], coupons, shown, limit)[0]
            rows.append(dict(action="升本", buy=[], pay=base[lv], probability=then["probability"],
                             next=then["action"], next_buy=then["buy"]))
        for route in routes:
            if cost[route] <= funds and set(route) <= shown:
                rows.append(dict(action="买齐", buy=list(route), pay=cost[route], probability=1.))
        for n in sorted(shown.intersection(index)):
            i = index[n]
            if i in singles or prices[i] > funds:
                continue
            chance, step = future(lv, funds - prices[i], coupons, i, limit)
            rows.append(dict(action="买一张", buy=[n], pay=prices[i], probability=chance, next=step))
        if not rows:
            rows.append(dict(action="无解", buy=[], pay=0, probability=0.))
        for row in rows:
            row["left"] = funds - row["pay"]
        return sorted(rows, key=lambda r: (-r["probability"], r["action"] != "买齐", r["pay"],
                                           r["action"] == "升本", r["buy"]))

    shown = set(offers)
    options = actions(start, cash, free, shown, cap)
    fixed = []
    remaining = cash
    for lv in range(start, cap + 1):
        if lv > start:
            remaining -= base[lv - 1]
        if remaining < 0:
            break
        best = actions(lv, remaining, free, shown, lv)[0]
        w = markets[lv]
        fixed.append(dict(level=lv, cost=cash - remaining, balance=remaining,
                          slots=w.slots, copies=w.total, probability=best["probability"]))
    after_roll = None
    fee = 0 if free else markets[start].fee
    if cash >= fee:
        left, later = cash - fee, max(0, free - 1)
        blank = actions(start, left, later, set(), cap)[0]
        choices = []
        for i, n in enumerate(names):
            if weights[start][i] and prices[i] <= left:
                choice = actions(start, left, later, {n}, cap)[0]
                choices.append(dict(only=n, price=prices[i], best=choice,
                                    buy_probability=buy(i, start, left, later, cap)))
        after_roll = dict(balance=left, free_refreshes=later, blank=blank, singles=choices)
    return dict(upgrade_price=quote, max_level=cap, fixed=fixed, spendable=cash, options=options, best=options[0],
                probability=options[0]["probability"], after_roll=after_roll)
