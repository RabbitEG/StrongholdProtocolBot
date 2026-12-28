"""Buy one complete route across successive ordinary shops, with whole-row locks."""
import re
from collections import defaultdict
from dataclasses import replace
from functools import cache
from math import fsum, nextafter
from typing import NamedTuple

from .cancellation import check_cancelled
from .level_route import _integer
from .match_pool import match_pool
from .shop_budget import shop_window
from .shop_finish import prepare_routes


class State(NamedTuple):
    turn: int
    level: int
    quote: int
    money: int
    free: int
    cap: int
    held: int = 0
    pending: bool = False


class Move(NamedTuple):
    probability: float
    action: str
    after: State
    visible: int = 0
    empty: int = 0
    fresh: int = 0
    buy: int = 0


def _bits(mask):
    while mask:
        bit = mask & -mask
        yield bit
        mask ^= bit


def _policy(p, limits, markets, details, routes, offers, empty_slots, freeze,
            purchase_limit=2, boost=None, coupons=None):
    """The row is observed before choosing. A purchase, not a display, removes stock."""
    names = {1 << i: n for i, n in enumerate(sorted(details))}
    index = {n: bit for bit, n in names.items()}
    prices = {b: details[n]["price"] for b, n in names.items()}
    goals = [sum(index[n] for n in route) for route in routes]
    all_bits = sum(names)
    unit = all_bits + 1
    # Low bits represent distinct useful names. The high part counts ALL slots
    # of the guaranteed covenant, including non-targets and duplicate names.
    source, family, family_stock = boost or (None, set(), {})
    trigger = index.get(source)
    gifts = coupons or {}

    @cache
    def useful(held):
        mask = 0
        for goal in goals:
            if (held | goal).bit_count() <= purchase_limit:
                mask |= goal & ~held
        return mask

    def join(old, new):
        return ((old | new) & all_bits) + (old // unit + new // unit) * unit

    def label(mask):
        return [names[b] for b in _bits(mask & all_bits)]

    def spent(mask):
        return sum(prices[b] for b in _bits(mask))

    def open_turn(r, lv, quote, cash, free, held=0):
        step = p.turns.get(r, {})
        cash += p.credited(r) - step.get("due", 0)
        if cash < 0 or lv < step.get("opening_level", 1):
            return None
        cash += step.get("late", 0) - step.get("spend", 0)
        return State(r, lv, quote, cash, free + step.get("free", 0), limits[r], held)

    @cache
    def guard(r, lv, quote):
        # Mandatory payments and upgrades must remain feasible on every path,
        # including after a successful buy. No mandatory rolls in this problem.
        return min(((up + p.floor(r, end, nxt, 0), end, up, nxt)
                    for end, up, nxt in p.upgrades(r, lv, quote)), default=(float("inf"), lv, 0, 0))

    @cache
    def stock(level, held):
        total, _, copies = markets[level]
        removed = [names[b] for b in _bits(held) if copies[names[b]]]
        return total - len(removed), family_stock.get(level, 0) - sum(n in family for n in removed)

    @cache
    def patterns(level, held, fresh, force):
        total, family_size = stock(level, held)
        copies = markets[level][2]
        if not fresh or not total:
            return ((0, 1.),)
        # After the one possible guarantee, membership is no longer needed.
        track = bool(trigger and not held & trigger)
        force = force and family_size > 0
        split = track or force
        weights = {}
        for bit in _bits(useful(held)):
            n = names[bit]
            if copies[n]:
                weights[(bit, split and n in family)] = copies[n]
        for member, size in ((True, family_size if split else 0), (False, total-family_size if split else total)):
            other = size - sum(w for (b, flag), w in weights.items() if flag == member)
            if other > 0:
                weights[(0, member)] = other
        # The engine replaces the final fresh slot iff the whole row has no
        # qualifying name. Equivalently draw that slot from the filtered pool
        # whenever none of the preceding or locked slots qualify.
        mass = {0: 1.}
        for pos in range(fresh):
            nxt = defaultdict(float)
            for seen, chance in mass.items():
                restricted = force and pos == fresh-1 and seen < unit
                denom = family_size if restricted else total
                for (bit, member), weight in weights.items():
                    if restricted and not member:
                        continue
                    key = (seen | bit) + (unit if member else 0)
                    if not track and pos == fresh-1:
                        key &= all_bits
                    nxt[key] += chance * (weight / denom)
            mass = nxt
        return tuple(mass.items())

    def revealed(s, locked, fresh):
        return patterns(s.level, s.held, fresh, s.pending and locked < unit)

    def cleared(s, locked):
        if s.pending:
            return s._replace(pending=False), locked & all_bits
        return s, locked

    @cache
    def draw(state, locked, fresh):
        values = []
        certain = True
        after, keep = cleared(state, locked)
        empty = 0 if stock(state.level, state.held)[0] else fresh
        for mask, weight in revealed(state, locked, fresh):
            v = best(after, join(keep, mask), empty).probability
            values.append(weight * v)
            certain &= v == 1.
        return 1. if certain else min(nextafter(1., 0.), fsum(values))

    @cache
    def complete(held, row):
        choices = {g & ~held for g in goals if g & (row | held) == g and (held | g).bit_count() <= purchase_limit}
        return min(choices, key=lambda b: (spent(b), b), default=0)

    def actions(s, row, holes, *, compare=False):
        r, lv, quote, cash, free, cap, held, pending = s
        slots = markets[lv][1]
        available = cash - guard(r, lv, quote)[0]
        win = complete(held, row)
        if win and spent(win) <= available:
            earned = sum(gifts.get(n, 0) for n in label(win))
            yield Move(1., "买齐", s._replace(money=cash-spent(win), free=s.free+earned), buy=win)
            if not compare:
                return
        step = p.turns.get(r, {})
        if lv >= step.get("end_level", 1) and cash >= step.get("reserve", 0):
            if r == p.end:
                yield Move(0., "收手", s)
            else:
                nxt = open_turn(r+1, lv, max(0, quote-1), p.carry(cash), free, held)
                if nxt and nxt.money >= guard(nxt.turn, lv, nxt.quote)[0]:
                    nxt = nxt._replace(pending=pending)
                    yield Move(draw(nxt, 0, slots), "过轮", nxt, fresh=slots)
                    if freeze and (row & all_bits or (pending and holes and row < unit)):
                        yield Move(draw(nxt, row, holes), "锁店", nxt, row, fresh=holes)
        if held.bit_count()+1 < purchase_limit:
            for bit in _bits(row & all_bits):
                if complete(held, bit) or prices[bit] > available:
                    continue
                nxt = s._replace(money=cash-prices[bit], held=held | bit,
                                 free=free+gifts.get(names[bit], 0), pending=pending or bit == trigger)
                other = max(0, row // unit - int(names[bit] in family))
                keep = (row & useful(nxt.held)) + other * unit
                yield Move(best(nxt, keep, holes+1).probability, "买", nxt, keep, holes+1, buy=bit)
        if lv < min(p.target, step.get("ceiling", 6)) and cash - quote >= guard(r, lv+1, p.prices[lv+1])[0]:
            nxt = State(r, lv+1, p.prices[lv+1], cash-quote, free, cap, held, pending)
            empty = holes + markets[lv+1][1] - slots
            yield Move(best(nxt, row, empty).probability, "升本", nxt, row, empty)
        fee = 0 if free else p.fee
        if cap and fee <= available:
            nxt = State(r, lv, quote, cash-fee, max(0, free-1), cap-1, held, pending)
            yield Move(draw(nxt, 0, slots), "手刷", nxt, fresh=slots)

    # Equal odds favour completion now, then conserving resources. Comparing
    # exact values here preserves extremely unlikely but attainable routes.
    def rank(move):
        return (move.probability, move.action == "买齐", move.action in ("收手", "过轮"),
                move.action == "锁店", move.action == "买", move.action == "手刷")

    visited = 0

    @cache
    def best(s, row, holes):
        nonlocal visited
        visited += 1
        if visited % 256 == 0:
            check_cancelled()
        if visited > 150000:
            raise ValueError("可选分支太多。请缩短期限、限制每轮手刷次数或缩小候选名单。")
        return max(actions(s, row, holes), key=rank)

    def describe(move):
        text = move.action
        if move.buy:
            text = "买" + "和".join(label(move.buy))
        return dict(action=text, probability=move.probability, buy=label(move.buy))

    def play(s, move):
        """Replay the recommendation without further hits, retaining frozen cards."""
        ledger = []
        sample = None
        while True:
            r = s.turn
            step = p.turns.get(r, {})
            if not ledger or ledger[-1]["round_no"] != r:
                ledger.append(dict(round_no=r, opening=s.money + step.get("due", 0) - step.get("late", 0)
                                   + step.get("spend", 0), due=step.get("due", 0), late=step.get("late", 0),
                                   spend=step.get("spend", 0), reserve=step.get("reserve", 0),
                                   free_start=s.free, before=s.level, actions=[]))
            entry = ledger[-1]
            moves = entry["actions"]
            nxt = move.after
            if move.action == "手刷":
                if not moves or "rolls" not in moves[-1]:
                    moves.append(dict(rolls=0, paid=0, level=s.level))
                moves[-1]["rolls"] += 1
                moves[-1]["paid"] += int(not s.free)
            elif move.action == "升本":
                moves.append(dict(to=nxt.level, cost=s.quote))
            elif move.buy:
                moves.append(dict(buy=label(move.buy), cost=spent(move.buy), complete=move.action == "买齐"))
            elif move.action in ("过轮", "锁店"):
                moves.append(dict(action=move.action, keep=label(move.visible), refill=move.fresh))
            end = s if s.turn != nxt.turn else nxt
            entry.update(closing=end.money, free_left=end.free, after=end.level)
            if move.action == "收手":
                break
            if move.action == "买齐":
                # Finish the required upgrades and subsequent commitments.
                while True:
                    _, lv, up, quote = guard(r, nxt.level, nxt.quote)
                    if lv > nxt.level:
                        moves.append(dict(to=lv, cost=up))
                    entry.update(closing=nxt.money-up, after=lv)
                    if r == p.end:
                        break
                    r += 1
                    opening = p.carry(entry["closing"]) + p.credited(r)
                    nxt = open_turn(r, lv, quote, p.carry(entry["closing"]), nxt.free)
                    step = p.turns.get(r, {})
                    moves = []
                    entry = dict(round_no=r, opening=opening, due=step.get("due", 0), late=step.get("late", 0),
                                 spend=step.get("spend", 0), reserve=step.get("reserve", 0), before=lv,
                                 free_start=nxt.free, free_left=nxt.free, actions=moves)
                    ledger.append(entry)
                break
            if move.fresh and sample is None:
                sample = dict(round_no=nxt.turn, level=nxt.level, money=nxt.money, fresh=move.fresh,
                              locked=label(move.visible), alone={})
                after, keep = cleared(nxt, move.visible)
                for mask, weight in revealed(nxt, move.visible, move.fresh):
                    bit = mask & all_bits
                    if weight and bit.bit_count() == 1 and not bit & keep:
                        choice = best(after, join(keep, mask), 0)
                        name = names[bit]
                        prior = sample["alone"].get(name)
                        if prior and prior != describe(choice):
                            sample["alone"][name] = dict(action="还要看同排其他盟约牌")
                        elif not prior:
                            sample["alone"][name] = describe(choice)
            s, row, holes = nxt, move.visible, move.empty
            if move.action in ("手刷", "过轮", "锁店"):
                s, row = cleared(s, row)
                if not stock(s.level, s.held)[0]:
                    holes = move.fresh
            move = best(s, row, holes)
        return ledger, sample

    try:
        start = open_turn(p.start, p.level, p.quote, p.budget, p.free)
        if not start or start.money < guard(p.start, p.level, p.quote)[0]:
            return dict(feasible=False, reason="即使不买也无法按时付钱、留款或达到规定本数。")
        if not routes:
            return dict(feasible=True, probability=0., reason="本局禁用、库存、本数和候选范围内没有可买齐的组合。")
        if () in routes:
            return dict(feasible=True, probability=1., already_met=True, reason="保留阵容已达标，无需再补。")
        visible = sum(index[n] for n in set(offers) if n in index)
        visible += sum(n in family for n in offers) * unit
        first = list(actions(start, visible, empty_slots, compare=True))
        choice = max(first, key=rank)
        ledger, sample = play(start, choice)
        result = dict(feasible=True, probability=choice.probability, best_first=describe(choice)["action"],
                      first=[describe(m) for m in first], dry_route=ledger, next_row=sample)
        if not choice.probability:
            result["reason"] = "计入可用排数和各轮付款限制后，期限内无法买齐。"
        return result
    except RecursionError as exc:
        raise ValueError("连续可刷次数过多，请给每轮手刷上限或缩短期限。") from exc
    finally:
        for fn in (best, patterns, draw, guard, complete, useful, stock):
            fn.cache_clear()


def plan_finish(p, limits, store, ban_code, banned_covenants, picks, taken, freeze, goal, *,
                empty_slots=0, on_gain=True, purchase_limit=2, caps=None, **kwargs):
    if not p.has_level:
        raise ValueError("跨轮补位需要当前本数和完整的对局禁用。")
    if type(on_gain) is not bool:
        raise ValueError("请说明是否计入获得时的刷新效果。")
    pool = match_pool(store, ban_code, banned_covenants, p.level, picks)
    window, valid, info = prepare_routes(pool, max_level=p.target, taken=taken, **kwargs)
    _integer(empty_slots, 0, window.slots-len(info["offers"]), "当前已售或空格数")
    _integer(purchase_limit, 1, 4, "全程最多购买张数")
    valid = [route for route in valid if len(route) <= purchase_limit]
    info["routes"] = [list(route) for route in valid]
    names = sorted(set().union(*valid))
    info["details"] = {n:info["details"][n] for n in names}
    if len(names) > 10:
        raise ValueError("跨轮补位的有效候选超过十人，请限定想比较的候选名单。")
    markets = {}
    for level in range(p.level, p.target+1):
        shop, inventory, _ = shop_window(replace(pool, level=level), names, info["taken"], 0, allow_empty=True)
        markets[level] = shop.total, shop.slots, {n: v["copies"] for n, v in inventory.items()}
    result = dict(version=pool.data["version"], mode=pool.mode, **p.income_details(), **info,
                  ban_code=pool.code, picks=pool.picks, economy=p.economy, budget=p.budget, level=p.level,
                  round_no=p.start, deadline=p.end, target=goal, max_level=p.target,
                  empty_slots=empty_slots, allow_freeze=freeze, initial_free=p.free, refresh_price=p.fee,
                  rows={lv:dict(total=t, slots=k, copies=c) for lv,(t,k,c) in markets.items()})
    effects = {}
    boost = None
    coupons = {}
    for row in pool.rows:
        name = row["name"]
        if not on_gain or name not in names:
            continue
        trait = (row.get("traits") or [""])[0]
        bond = re.fullmatch(r"<获得时>获得一次特殊刷新，下次刷新至少出现一名(.+?)干员", trait)
        gift = re.match(r"<获得时>获得([0-9]+)次免费刷新", trait)
        if bond and any(len(r) > 1 and name in r for r in valid):
            if boost:
                raise ValueError("暂不支持多种特殊刷新同时排队。")
            family = {r["name"] for r in pool.rows if bond[1] in r["covenants"]}
            stock = {}
            for lv in markets:
                _, group, _ = shop_window(replace(pool, level=lv), sorted(family), info["taken"], 0, allow_empty=True)
                stock[lv] = sum(t["copies"] for t in group.values())
            boost = name, family, stock
            effects[name] = dict(covenant=bond[1], copies_before_purchase=stock,
                                 condition="初始获得后下一次开店或手刷生效一次。整排已有该约就不换，否则仅替换最后一个可补格。"
                                           "当前排未列其他牌按不含该约，未计已有待触发次数。社区模型，非实机权重。")
        elif gift:
            coupons[name] = int(gift[1])
            effects[name] = dict(free=coupons[name], condition="按本次初始获得计，不含历史触发升级。")
    result.update(purchase_limit=purchase_limit, on_gain=on_gain, gain_effects=effects, caps=caps)

    def solve(lock, limit=purchase_limit, gain=True):
        return _policy(p, limits, markets, info["details"], valid, info["offers"], empty_slots, lock,
                       limit, boost if gain else None, coupons if gain else None)

    main = solve(freeze)
    result.update(main)
    if freeze and main.get("first"):
        other = solve(False)
        result["without_freeze"] = {k:v for k,v in other.items() if k in ("probability", "best_first", "first")}
    if effects and main.get("first"):
        result["ordinary_only"] = solve(freeze, gain=False)["probability"]
    if (purchase_limit == 2 and "owned" not in info and 3 <= len(names) <= 5
            and sum(len(g) == 2 for g in valid) > 1 and main.get("first")):
        other = solve(freeze, 3)
        result["if_third_allowed"] = {k:v for k,v in other.items() if k in ("probability", "best_first", "first")}
    result["scope"] = (f"按社区引擎估算，买齐任意完整一组才算成功。全程最多买{purchase_limit}张不同名，"
                       "逐格按剩余份数有放回抽，看到整排再行动。只在实际买走时扣库存。当前排已知，不再计刷新费。"
                       "锁整排仅补已售和空位，过轮重锁，手刷解锁，升本只加空位。免费次数先用，可留到下轮。"
                       "dry_route只假设以后没有新目标，锁住的仍在。next_row为第一次新出牌只出某一目标时的动作。"
                       "first只固定首步。if_third_allowed为另有空间多买一张再改追另一组，仍须完成原组合。按固定买价、有空位、无其他玩家买卖及未列额外效果。未列占用按场上初始各一份、"
                       "精锐三份，其他满池。第15轮需已进隐藏。")
    return result
