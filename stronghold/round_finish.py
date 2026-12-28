"""Buy one complete route across successive ordinary shops, with whole-row locks."""
import re
from collections import defaultdict
from dataclasses import replace
from functools import cache
from math import fsum, nextafter
from typing import NamedTuple

from . import round_choice, round_funding, round_gift, round_levels, round_paid, round_paid_goal, round_sale, round_spares, round_share, round_spend, round_stock, round_timing, round_value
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
            purchase_limit=2, boost=None, coupons=None, played=None, compare_pair=False, missed_rows=0, late_free=0,
            spend_confidence=None, brief=False, scores=None, grant=None, merge_cost=None, merge_start=None, spare=None, pair_sales=None, checkpoint=None, paid_limit=None,
            paid_confidence=None, choice=None):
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

    def open_turn(r, lv, quote, cash, free, held=0, plan=p):
        step = plan.turns.get(r, {})
        cash += plan.credited(r) - step.get("due", 0)
        if cash < 0 or lv < step.get("opening_level", 1):
            return None
        cash += step.get("late", 0) - step.get("spend", 0)
        return State(r, lv, quote, cash, free + step.get("free", 0), limits[r], held)

    @cache
    def guard(r, lv, quote, plan=p):
        # Mandatory payments and upgrades must remain feasible on every path,
        # including after a successful buy. No mandatory rolls in this problem.
        return min(((up + plan.floor(r, end, nxt, 0), end, up, nxt)
                    for end, up, nxt in plan.upgrades(r, lv, quote)), default=(float("inf"), lv, 0, 0))

    @cache
    def stock(level, held):
        total, _, copies = markets[level]
        removed = [names[b] for b in _bits(held) if copies[names[b]]]
        return total - len(removed), family_stock.get(level, 0) - sum(n in family for n in removed)

    @cache
    def patterns(level, held, fresh, force, returned=0):
        total, family_size = stock(level, held)
        total += returned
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

    def upgrade(s, holes):
        lv = s.level
        if lv >= min(p.target, p.turns.get(s.turn, {}).get("ceiling", 6)):
            return None
        nxt = s._replace(level=lv+1, quote=p.prices[lv+1], money=s.money-s.quote)
        if nxt.money >= guard(s.turn,nxt.level,nxt.quote)[0]:
            return nxt, holes + markets[lv+1][1] - markets[lv][1]

    def possibilities(s, locked, fresh, returned=0):
        after,keep = cleared(s,locked)
        empty = 0 if stock(s.level,s.held)[0]+returned else fresh
        variants = patterns(s.level,s.held,fresh,False,returned) if returned else revealed(s,locked,fresh)
        for mask,weight in variants:
            yield weight,after,join(keep,mask),empty

    def actions(s, row, holes, *, compare=False, defer=False):
        r, lv, quote, cash, free, cap, held, pending = s
        slots = markets[lv][1]
        available = cash - guard(r, lv, quote)[0]
        # An affordable cheaper pair need not be the more valuable pair.
        # The score optimizer needs all legal moves, without assigning the
        # continuation probability of the ordinary buy-any-pair strategy.
        if defer:
            for goal in goals:
                win = goal & ~held
                if (win and win & row == win and (goal|held).bit_count()<=purchase_limit
                        and spent(win)<=available):
                    yield Move(1., "买齐", s._replace(money=cash-spent(win)),buy=win)
        else:
            win = complete(held,row)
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
                    yield Move(0. if defer else draw(nxt, 0, slots), "过轮", nxt, fresh=slots)
                    if freeze and (row & all_bits or (pending and holes and row < unit)):
                        yield Move(0. if defer else draw(nxt, row, holes), "锁店", nxt, row, fresh=holes)
        if held.bit_count()+1 < purchase_limit:
            for bit in _bits(row & all_bits):
                if complete(held, bit) or prices[bit] > available:
                    continue
                nxt = s._replace(money=cash-prices[bit], held=held | bit,
                                 free=free+gifts.get(names[bit], 0), pending=pending or bit == trigger)
                other = max(0, row // unit - int(names[bit] in family))
                keep = (row & useful(nxt.held)) + other * unit
                yield Move(0. if defer else best(nxt, keep, holes+1).probability, "买", nxt, keep, holes+1, buy=bit)
        if raised := upgrade(s,holes):
            nxt, empty = raised
            yield Move(0. if defer else best(nxt, row, empty).probability, "升本", nxt, row, empty)
        fee = 0 if free else p.fee
        if cap and fee <= available:
            nxt = State(r, lv, quote, cash-fee, max(0, free-1), cap-1, held, pending)
            yield Move(0. if defer else draw(nxt, 0, slots), "手刷", nxt, fresh=slots)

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

    paired = len(routes)==2 and len(names)==4 and all(len(route)==2 for route in routes)

    required = set.intersection(*map(set,routes)) if len(routes)>1 and all(len(r)==2 for r in routes) else set()
    show_lineup = (len(required)==1 and not offers and not empty_slots and p.level==p.target
                   and not boost and not coupons and p.start<p.end and purchase_limit==2)

    def compare_lone(s, bit):
        moves = list(actions(s,bit,0))
        buy = next((m for m in moves if m.buy),None)
        wait = max((m for m in moves if not m.buy),key=rank)
        return dict(buy=buy.probability if buy else None, left=buy.after.money if buy else None,
                    instead=wait.action,wait=wait.probability)

    def compare_pairs(s, eligible):
        """Compare both purchase orders against keeping the wallet intact."""
        anchor, = required
        # Without on-gain effects, alternate partners at the same price are
        # interchangeable. Once one is bought, only the anchor can finish the
        # pair. A purchase removes exactly one copy from the common denominator.
        buckets = defaultdict(list)
        for name in eligible:
            buckets[(name != anchor, prices[index[name]])].append(name)
        groups = [buckets[k] for k in sorted(buckets)]
        outcomes = []
        for i, left in enumerate(groups):
            for right in groups[i:]:
                if left is right and len(left) < 2:
                    continue
                a, b = index[left[0]], index[right[int(left is right)]]
                options = list(actions(s, a | b, 0, compare=True))
                wait = max((m for m in options if not m.buy), key=rank)
                buys = {m.buy:m for m in options if m.buy}
                both = buys.get(a | b)
                # When both orders are certain, prefer closing now or securing
                # the other purchase at the next opening, not an extra redraw.
                pick = both or max((buys.get(a), buys.get(b), wait),
                                   key=lambda m: m.probability if m else -1)
                then = ""
                next_paid = False
                balance = s.money
                if not pick.probability:
                    what = "无解"
                elif pick.buy:
                    balance = pick.after.money
                    if both:
                        what = "买齐"
                    else:
                        what = "买前者" if pick.buy == a else "买后者"
                        if left is right:
                            what = "任选一人"
                        follow = best(pick.after, pick.visible, pick.empty)
                        then = follow.action
                        if then == "锁店":
                            t = follow.after
                            other = complete(t.held, follow.visible)
                            next_paid = bool(other and t.money >= spent(other) + guard(t.turn,t.level,t.quote)[0])
                else:
                    what = wait.action
                outcomes.append(dict(groups=[left,right],
                                     buy=[buys[k].probability if k in buys else None for k in (a,b)],
                                     wait=wait.probability, instead=wait.action, action=what,
                                     then=then, left=balance, next_paid=next_paid))
        return outcomes

    def first_choices(s, locked, fresh):
        """Condition on each distinct set in the first fresh slots, before acting."""
        after, keep = cleared(s, locked)
        outcomes = {}
        weights = defaultdict(float)
        for mask, weight in revealed(s, locked, fresh):
            if not weight:
                continue
            new = (mask & all_bits) & ~keep
            weights[new] += weight
            option = best(after, join(keep,mask), 0)
            ledger, last = play(after, option, stop_at_shop=True)
            row = dict(steps=ledger[0]["actions"], left=ledger[0]["closing"],
                       probability=option.probability)
            # Only promise a purchase that is possible with the kept cards
            # alone, whatever the new slots contain after the lock.
            if last.action == "锁店":
                nxt = last.after
                buy = complete(nxt.held,last.visible)
                if buy and nxt.money >= spent(buy) + guard(nxt.turn,nxt.level,nxt.quote)[0]:
                    row["next_buy"] = label(buy)
            if new in outcomes and outcomes[new] != row:
                # Equal relevant names can hide a different guarantee state.
                outcomes[new] = {}
            else:
                outcomes[new] = row
        return [dict(seen=label(bits), mass=weights[bits], **outcomes[bits])
                for bits in sorted(outcomes,key=lambda b:(b.bit_count(),b))]

    windows = []
    show_hits = (len(names)==2 and p.start+1==p.end and p.level==p.target
                 and p.economy=="普通" and not offers and not empty_slots
                 and all(limits[r]<=4 for r in (p.start,p.end)))

    def play(s, move, *, stop_at_shop=False):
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
            if stop_at_shop and move.action in ("手刷", "锁店", "过轮", "收手"):
                return ledger, move
            if move.action == "收手":
                break
            if move.action == "买齐":
                # Finish the required upgrades and subsequent commitments.
                while True:
                    _, lv, up, quote = guard(r, nxt.level, nxt.quote)
                    if lv > nxt.level:
                        moves.append(dict(to=lv, cost=up))
                    entry.update(closing=nxt.money-up, after=lv)
                    if stop_at_shop:
                        return ledger, move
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
            if show_hits and move.fresh and not nxt.held and not move.visible:
                # Follow the no-hit path only. Each row below branches immediately
                # on its first hit, consuming any free roll before paying cash.
                options = [x for x in first_choices(nxt,0,move.fresh) if x["seen"]]
                if options:
                    windows.append(dict(round_no=nxt.turn,money=nxt.money,manual=move.action=="手刷",
                                        index=limits[nxt.turn]-nxt.cap,free=bool(s.free) and move.action=="手刷",
                                        reserve=p.turns.get(nxt.turn,{}).get("reserve",0), choices=options))
            if move.fresh and sample is None:
                sample = dict(round_no=nxt.turn, level=nxt.level, money=nxt.money, fresh=move.fresh,
                              locked=label(move.visible), alone={})
                if paired:
                    sample.update(held=label(nxt.held),manual=move.action=="手刷",
                                  choices=first_choices(nxt,move.visible,move.fresh))
                after, keep = cleared(nxt, move.visible)
                if show_lineup and not nxt.held and not move.visible and nxt.turn<p.end:
                    sample.update(required=next(iter(required)),manual=move.action=="手刷",
                                  buy_or_wait={name:compare_lone(after,bit) for bit,name in names.items()
                                               if markets[nxt.level][2][name]>0})
                    if move.fresh >= 2 and sample["required"] in sample["buy_or_wait"]:
                        sample["two_targets"] = compare_pairs(after, sample["buy_or_wait"])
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

    def partner_draws(first_move):
        """Replay misses when every way to win is to find one affordable partner."""
        if (not first_move.probability or p.start+1 != p.end or p.level != p.target
                or first_move.action not in ("买", "锁店") or any(g.bit_count() != 2 for g in goals)):
            return []
        anchor = first_move.buy or (first_move.visible & all_bits)
        if (anchor.bit_count() != 1 or anchor == trigger or names[anchor] in gifts
                or ((not first_move.buy or purchase_limit > 2) and any(not (g & anchor) for g in goals))):
            return []
        targets = {g ^ anchor for g in goals if g & anchor}
        move = first_move
        if move.buy:
            move = best(move.after, move.visible, move.empty)
            if move.action != "过轮":
                return []
        parts = []
        miss = 1.
        free_before = 0
        while move.action in ("过轮", "锁店", "手刷"):
            state = move.after
            if state.turn != p.end or (state.held or (move.visible & all_bits)) != anchor:
                return []
            if move.fresh:
                # No future income or upgrades. At this point a hit must pay
                # for both the retained card (if unpaid) and its partner.
                budget = state.money - guard(state.turn,state.level,state.quote)[0]
                if not state.held:
                    budget -= prices[anchor]
                copies = markets[state.level][2]
                total = stock(state.level,state.held)[0]
                good = [names[b] for b in targets if prices[b]<=budget and copies[names[b]]]
                count = sum(copies[n] for n in good)
                if not count or count > total:
                    return []
                origin = {"过轮":"自然开店","锁店":"锁店补位"}.get(move.action)
                if not origin:
                    origin = "免费刷" if free_before else "付费刷"
                row = dict(source=origin, anchor=names[anchor], paid=bool(state.held),
                           targets=sorted(good), copies=count, total=total)
                if parts and all(parts[-1][k] == v for k,v in row.items()):
                    parts[-1]["fresh"] += move.fresh
                else:
                    parts.append(dict(row,fresh=move.fresh))
                miss *= (1-count/total)**move.fresh
                if not miss:
                    break
            # The missed row contains no useful new name. An unaffordable
            # partner cannot become cheaper later in this final round.
            free_before = state.free
            move = best(state,move.visible,0)
            if move.action == "买" and move.buy == anchor:
                free_before = move.after.free
                move = best(move.after,move.visible,move.empty)
        if abs(1 - miss - first_move.probability) > 1e-12:
            return []
        return parts

    def remaining_shop(s, first, missed):
        """Follow the final shop only while each new row fails to offer a payable partner."""
        anchor, = label(s.held)
        candidates = useful(s.held)
        total = stock(s.level,s.held)[0]
        _,slots,weights = markets[s.level]
        reserve = guard(s.turn,s.level,s.quote)[0]
        available = s.money-reserve
        stocked = [b for b in _bits(candidates) if weights[names[b]]]
        minimum = min((prices[b] for b in stocked),default=None)
        batches = []
        move = first
        before = s
        while move.action in ("过轮","手刷"):
            after = move.after
            funds = after.money-reserve
            good = [b for b in stocked if prices[b]<=funds]
            if not good:
                break
            count = sum(weights[names[b]] for b in good)
            source = "自然开店" if move.action=="过轮" else ("免费刷" if before.free else "付费刷")
            visible = sorted(names[b] for b in good)
            lost = sorted(names[b] for b in stocked if funds<prices[b]<=before.money-reserve) if move.action=="手刷" else []
            if batches and (batches[-1]["source"],batches[-1]["targets"])==(source,visible):
                batches[-1]["fresh"] += slots
                batches[-1]["end_funds"] = funds
            else:
                batches.append(dict(source=source,anchor=anchor,paid=True,targets=visible,
                                    copies=count,total=total,fresh=slots,funds=funds,end_funds=funds,lost=lost,
                                    remaining=move.probability))
            # A one-shot guarantee only affects this row. Subsequent misses
            # can be followed under normal draws, without replacing its odds.
            if after.pending:
                mask = sum(good)
                batches[-1]["special_hit"] = fsum(w for row,w in revealed(after,0,slots) if row & mask)
            before,_ = cleared(after,0)
            move = best(before,0,0)
            batches[-1]["after"] = move.probability
        return dict(anchor=anchor,available=available,minimum=minimum,slots=slots,free=s.free,
                    money=s.money,reserve=reserve,missed=missed,total=total,draws=batches,
                    cap=s.cap,fee=p.fee)

    def spending(result, state, row, holes):
        if spend_confidence is None:
            return result
        def evaluate(cash):
            if result.get("already_met"):
                return 1.,"已达标"
            if not routes:
                return 0.,"无可买组合"
            move = best(state._replace(money=cash),row,holes)
            return move.probability,describe(move)["action"]
        floor = guard(state.turn,state.level,state.quote)[0]
        result["spend_limit"] = round_spend.limit(spend_confidence,state.turn,state.money,floor,evaluate)
        return result

    def after_empty(start, resume):
        """Replay known blank rows without pricing those draws a second time."""
        opening = open_turn(p.end,start.level,max(0,start.quote-1),p.carry(start.money),start.free,start.held)
        if not opening or opening.money<guard(p.end,start.level,opening.quote)[0]:
            raise ValueError("过轮后无法支付约定开销或留款，请核对题设。")
        opening = opening._replace(pending=start.pending)
        seen_rolls = missed_rows-1
        # A newly offered voucher cannot refund a refresh that has already been paid for.
        original_free = opening.free-late_free
        consumed = min(seen_rolls,original_free)
        paid = seen_rolls-consumed
        cash = opening.money-paid*p.fee
        if seen_rolls>opening.cap or cash<guard(p.end,opening.level,opening.quote)[0]:
            raise ValueError("已报的手刷次数超过上限或余额不足，请核对免费次数、留款和开店后的手刷次数。")
        slots = markets[start.level][1]
        if not any(w and not mask & useful(start.held) for mask,w in revealed(opening,0,slots)):
            raise ValueError("按当前库存和刷新效果，开店一定会见到搭档，无法按全空计算。")
        actual = opening._replace(money=cash,cap=opening.cap-seen_rolls,free=opening.free-consumed,pending=False)
        pick = best(actual,0,0)
        shop = remaining_shop(actual,pick,missed_rows)
        shop.update(paid_used=paid,free_used=consumed)
        choice = describe(pick)
        choice["partner_draws"] = shop["draws"]
        result = dict(feasible=True,probability=pick.probability,best_first=pick.action,first=[choice],
                      resume=resume,last_shop=shop,missed_rows=missed_rows)
        return spending(result,actual,0,0)

    def partner_search(start, visible, first):
        """Compare a forced pass after buying one with continued play."""
        if (p.start+1 != p.end or p.level != p.target or len(goals)!=1 or len(names)!=2
                or goals[0]!=all_bits or (not start.held and visible & all_bits != all_bits)):
            return
        if start.held:
            bought = [start]
        else:
            if any(move.action=="买齐" for move in first):
                return
            bought = [move.after for move in first if move.action=="买"]
        for s in bought:
            other = all_bits ^ s.held
            target = names[other]
            now = open_turn(p.end, s.level, max(0,s.quote-1), p.carry(s.money), s.free, s.held)
            if not now:
                continue
            now = now._replace(pending=s.pending)
            available = now.money - guard(now.turn,now.level,now.quote)[0]
            if available < 0:
                continue
            _, slots, counts = markets[now.level]
            total, group = stock(now.level,now.held)
            copies = counts[target]
            spare = available-prices[other]
            free = min(now.cap,now.free) if spare>=0 else 0
            paid = min(now.cap-free,max(0,spare)//p.fee)
            # Only the opening shop can spend a pending guarantee. A target
            # outside the guaranteed group can even be displaced in slot n.
            natural = 1-(1-copies/total)**slots if total else 0.
            hit = fsum(prob for mask,prob in revealed(now,0,slots) if mask & other)
            entry = dict(bought=names[s.held],target=target,cost=prices[other],available=available,
                         copies=copies,total=total,slots=slots,first_seen=hit,free=free,paid=paid,
                         direct=draw(now,0,slots))
            if s.pending and group:
                entry.update(source=source, family_stock=group, first_change=hit-natural)
            # After an opening miss there is no relevant card to keep.
            # Consume any one-off guarantee before considering manual rolls.
            after, _ = cleared(now,0)
            possible = any(prob and not mask & other for mask,prob in revealed(now,0,slots))
            entry["after_miss"] = best(after,0,0).probability if possible else None
            if not visible & other:
                entry["unseen"] = True
            elif freeze:
                entry["locked"] = float(spare>=0)
            yield entry

    def opening(s, first_move, reached):
        """Follow this first decision only until the next shop, before any new roll is seen."""
        until, last = play(s, first_move, stop_at_shop=True)
        entry = until[0]
        route = dict(actions=entry["actions"], left=entry["closing"], level=entry["after"])
        if last.action not in ("锁店", "过轮", "手刷"):
            return route
        state = last.after
        total, family_left = stock(state.level, state.held)
        route.update(fresh=last.fresh, round_no=state.turn, money=state.money)
        if (played or grant is not None or merge_cost is not None) and last.action == "锁店":
            needed = complete(state.held,last.visible)
            if needed and state.money >= spent(needed) + guard(state.turn,state.level,state.quote)[0]:
                route["next_buy"] = label(needed)
        if state.pending and last.fresh and family_left and last.visible < unit:
            route["guarantee"] = dict(source=source, copies=family_left, total=total)
            # A specific partner can be found naturally or via the last-slot
            # replacement. The two events are disjoint; neither repeats.
            missing = useful(state.held)
            if missing.bit_count()==1 and names[missing] in family:
                partner = names[missing]
                count = markets[state.level][2][partner]
                natural = 1-(1-count/total)**last.fresh
                bonus = (1-family_left/total)**last.fresh * count/family_left
                route["partner_draw"] = dict(name=partner,natural=natural,extra=bonus)
        # Only identical draw states justify "same result either way". The same
        # rounded chance can also arise with different money or frozen cards.
        if first_move.probability:
            key = (last, entry["closing"], entry["free_left"])
            if key in reached:
                route["same_as"] = reached[key]
            else:
                reached[key] = describe(first_move)["action"]
        return route

    def replay(start, holes):
        """Consume known same-turn events exactly once, including off-policy moves."""
        s = start
        seen = [n for n in offers if n in index]
        family_count = sum(n in family for n in offers)
        done = False
        # The other goal may still have been active after the first purchase.
        # Replay all reported costs and offers under both stopping rules.
        either = len(goals)==2 and len(names)==2 and all(g.bit_count()==1 for g in goals)
        history = []
        rolls = 0
        for i, event in enumerate(played,1):
            if not isinstance(event,dict) or set(event)-{"left"} not in ({"buy"},{"roll"},{"roll","used_free"},{"to"}):
                raise ValueError("实况每步只填买下的名字 buy、升一级后的本数 to 或手刷后看到的目标列表 roll。")
            if done and "to" not in event and not (compare_pair and either and s.held!=all_bits):
                raise ValueError("已买齐一组，后续操作请另起目标。")
            if "to" in event:
                if type(event["to"]) is not int or event["to"] != s.level+1:
                    raise ValueError(f"第{i}步从{s.level}本起，每次只升一级，请逐次填写升完的本数。")
                raised = upgrade(s,holes)
                if not raised:
                    raise ValueError(f"第{i}步不能升到{event['to']}本，请核对升本上限、面板价和必付开销。")
                cost = s.quote
                s, holes = raised
            elif "buy" in event:
                name = event["buy"]
                if not isinstance(name,str) or name not in seen:
                    raise ValueError(f"第{i}步要买的目标不在当时的这一排。")
                bit = index[name]
                if s.held & bit or s.held.bit_count() >= purchase_limit:
                    raise ValueError(f"第{i}步重复买同名或超过累计可买人数。")
                cost = prices[bit]
                s = s._replace(money=s.money-cost, held=s.held|bit, pending=s.pending or bit==trigger,
                               free=s.free+gifts.get(name,0))
                seen.remove(name)
                family_count -= int(name in family)
                holes += 1
                done = any(s.held & g == g for g in goals)
            else:
                if not s.cap:
                    raise ValueError(f"第{i}步已超过本轮手刷上限，免费手刷也算一次。")
                if "used_free" in event and event["used_free"] is not bool(s.free):
                    raise ValueError(f"第{i}步前有{s.free}次免费刷，按规则先用免费次数，请核对本步是否付费。")
                row = event["roll"]
                slots = markets[s.level][1]
                stock_here = markets[s.level][2]
                if (not isinstance(row,list) or len(row)>slots or any(not isinstance(n,str) or n not in index
                        or stock_here[n] <= int(bool(s.held & index[n])) for n in row) or len(row)!=len(set(row))):
                    raise ValueError(f"第{i}步请只列该排实际有库存的目标，每个名字只列一次。")
                full = stock(s.level,s.held)[0]
                if not full:
                    raise ValueError("此时可抽库存已空，不能继续手刷。")
                seen = row.copy()
                family_count = sum(n in family for n in seen)
                holes = 0
                cost = 0 if s.free else p.fee
                rolls += 1
                s = s._replace(money=s.money-cost, free=max(0,s.free-1), cap=s.cap-1, pending=False)
            if s.money < guard(s.turn,s.level,s.quote)[0]:
                raise ValueError(f"第{i}步钱不够，或操作后无法完成必付、留款和升本。请按操作前余额填写。")
            if "left" in event and (type(event["left"]) is not int or event["left"]!=s.money):
                raise ValueError(f"按操作前余额和手刷次数，第{i}步后应剩{s.money}块，和实报不一致。请核对免费刷、买价和额外花费。")
            history.append(dict(**event,cost=cost,money=s.money,free=s.free,level=s.level,empty=holes))
        active = useful(s.held) if not done else 0
        remaining = [label(g & ~s.held) for g in goals if (s.held|g).bit_count()<=purchase_limit]
        visible = sum(index[n] for n in set(seen)) & active
        required_cash = guard(s.turn,s.level,s.quote)[0]
        spendable = s.money - required_cash
        can_roll = min(s.cap,s.free + spendable//p.fee)
        report = dict(money=s.money, free=s.free, rolls_used=rolls, rolls_left=s.cap,
                      can_roll_now=0 if done else can_roll, held=label(s.held),
                      slots_left=purchase_limit-s.held.bit_count(), seen=sorted(seen), empty=holes,
                      remaining=[] if done else remaining, total=stock(s.level,s.held)[0],history=history)
        report.update(level=s.level, slots=markets[s.level][1], required_cash=required_cash)
        if s.level < p.target:
            report["upgrade_price"] = s.quote
            # Minimum compulsory level this turn. A cheaper optional upgrade
            # chosen by guard can also serve a later requirement.
            due_level = max(p.turns.get(s.turn,{}).get("end_level",1),
                            p.turns.get(s.turn+1,{}).get("opening_level",1))
            if due_level > s.level:
                report["required_level"] = due_level
        if (p.start+1 == p.end and p.economy=="普通" and not done and not visible and not can_roll
                and s.level==p.target and len(remaining)==1):
            # Only one shop round left. Plain income cannot carry savings
            # forward. Quote the shortfall even with both names in that shop.
            opening = open_turn(p.end,s.level,max(0,s.quote-1),0,s.free,s.held)
            if opening:
                funds = opening.money - guard(p.end,opening.level,opening.quote)[0]
                need = sum(prices[index[n]] for n in remaining[0])
                if need > funds:
                    report["last_shortfall"] = dict(funds=funds, cost=need, gap=need-funds)
        if s.pending:
            report["pending"] = source
        return s, visible + family_count*unit, holes, report, done

    try:
        start = open_turn(p.start, p.level, p.quote, p.budget, p.free)
        if not start or start.money < guard(p.start, p.level, p.quote)[0]:
            return dict(feasible=False, reason="即使不买也无法按时付钱、留款或达到规定本数。")
        if choice is not None or paid_limit is not None or paid_confidence is not None:
            visible = sum(index[n] for n in set(offers) if n in index)
            visible += sum(n in family for n in offers)*unit
            used = 0
            done = () in routes
            if played:
                if done or not routes:
                    raise ValueError("实况续算需有操作前可追的组合。请检查购买名额、禁用和库存。")
                start,visible,empty_slots,resume,done = replay(start,empty_slots)
                used = sum("roll" in e and e["cost"]>0 for e in resume["history"])
                if choice is None:
                    resume["paid_used"] = used
            settled = True if done else False if not routes or not useful(start.held) else None
            if choice is not None:
                terms,base,vouchers = choice

                def eligible(state):
                    # The two noncash plans have identical mandatory expenses.
                    return state.money >= guard(state.turn,state.level,state.quote,base)[0]

                def alternate(state,move,free):
                    # Reopen from pre-settlement funds. A late receipt must
                    # never rescue a due payment that was already missed.
                    nxt = open_turn(state.turn+1,state.level,move.after.quote,p.carry(state.money),
                                    state.free,state.held,vouchers if free else base)
                    if nxt and nxt.money>=guard(nxt.turn,nxt.level,nxt.quote)[0]:
                        return nxt._replace(pending=state.pending)

                result = round_choice.optimize(start,visible,empty_slots,actions,possibilities,label,
                                               eligible,alternate,terms,settled)
                if played:
                    resume.pop("last_shortfall",None)
                    result["resume"] = resume
                return result
            result = round_paid.optimize(start,visible,empty_slots,actions,possibilities,label,
                                         paid_limit,used,settled,paid_confidence)
            if played:
                available = (paid_limit-used if paid_limit is not None
                             else result["paid_requirement"]["minimum"])
                if available is not None:
                    resume["paid_left"] = available
                    resume["can_roll_now"] = min(resume["can_roll_now"],start.free+available)
                result["resume"] = resume
            return result
        if checkpoint is not None:
            if not routes or () in routes:
                return round_timing.settled(p.start,p.end,checkpoint,() in routes)
            visible = sum(index[n] for n in set(offers) if n in index)
            visible += sum(n in family for n in offers)*unit
            return round_timing.optimize(start,p.end,checkpoint,visible,empty_slots,actions,possibilities,label)
        if pair_sales is not None:
            visible = sum(index[n] for n in set(offers) if n in index)
            return round_spares.optimize(pair_sales,start,visible,empty_slots,actions,possibilities,label)
        if spare is not None:
            visible = sum(index[n] for n in set(offers) if n in index)
            strategy = round_sale.optimize(spare,start,visible,empty_slots,actions,possibilities,label,guard)
            chosen = strategy["flex"]
            return dict(feasible=True,probability=chosen["probability"],
                        best_first=chosen["action"],
                        sale_strategy=strategy,first=[dict(action=title,probability=strategy[key]["probability"])
                                                       for key,title in round_sale.RULES])
        if grant is not None or merge_cost is not None:
            claimed = dict(feasible=True)
            if merge_cost is not None:
                if merge_start=="check":
                    # Reserve future obligations at the new level as well. The
                    # first quote is paid once, from the actual opening wallet.
                    lv = start.level+1
                    minimum = guard(start.turn,lv,p.prices[lv])[0]
                    allowed = lv<=p.turns.get(start.turn,{}).get("ceiling",6) and minimum!=float("inf")
                    cash = start.money-start.quote
                    claimed["upgrade_first"] = dict(allowed=allowed,level=lv,price=start.quote,
                        cash_before=cash,available=cash-minimum if allowed else None,
                        extra_slots=markets[lv][1]-markets[lv-1][1])
                elif merge_start=="raised":
                    # Validate the visible row at the ORIGINAL level before
                    # paying. A newly opened slot stays empty until a redraw.
                    raised = upgrade(start,empty_slots)
                    if not raised:
                        return dict(feasible=False,reason="本轮暂时不能先升本。")
                    start,empty_slots = raised
                # Opening dues and late income come before optional purchases.
                available = start.money-guard(start.turn,start.level,start.quote)[0]
                if merge_cost>available:
                    return dict(feasible=False,reason="留够必付和升本费用后，余额不够碰精。")
                claimed.update(available=available,cash_before=start.money)
                start = start._replace(money=start.money-merge_cost)
            if grant is not None:
                # Taking a reward never spends cash or opens another shop slot.
                start = start._replace(held=index[grant],free=start.free+gifts.get(grant,0),pending=grant==source)
            claimed.update(stock_after={lv:stock(lv,start.held)[0] for lv in markets},
                           free_after=start.free,pending=source if start.pending else None)
            if not routes:
                return dict(**claimed,probability=0.,best_first="无可行组",first=[])
            if any(g & start.held == g for g in goals):
                return dict(**claimed,probability=1.,best_first="已成组",first=[])
            visible = sum(index[n] for n in set(offers) if n in index) & useful(start.held)
            visible += sum(n in family for n in offers)*unit
            moves = list(actions(start,visible,empty_slots,compare=True))
            selected = max(moves,key=rank)
            return dict(**claimed,probability=selected.probability,best_first=describe(selected)["action"],
                        opening=opening(start,selected,{}) if selected.probability else {},
                        first=[describe(m) for m in moves])
        if missed_rows and (not played or not routes or p.start+1!=p.end or p.level!=p.target):
            raise ValueError("开店落空续算只支持相邻两轮、本数不变、已买共同目标后还差一人。")
        if not routes:
            blocked = dict(feasible=True, probability=0., reason="本局禁用、库存、本数和候选范围内没有可买齐的组合。")
            if played and details:
                # A partner being sold out cannot undo a verified purchase.
                # Retain the receipts without turning that purchase into a win.
                start, _, _, resume, _ = replay(start,empty_slots)
                resume["remaining"] = [sorted(set(details)-set(resume["held"]))]
                blocked["resume"] = resume
            if scores:
                blocked["route_strategy"] = round_value.settled(scores,[])
            return spending(blocked,start,0,0)
        if () in routes:
            done = dict(feasible=True, probability=1., already_met=True, reason="保留阵容已达标，无需再补。")
            return spending(done,start,0,0)
        visible = sum(index[n] for n in set(offers) if n in index)
        visible += sum(n in family for n in offers) * unit
        if played:
            start, visible, empty_slots, resume, done = replay(start,empty_slots)
            if missed_rows:
                if (done or start.held.bit_count()!=1 or visible & all_bits
                        or any(g.bit_count()!=2 or not g & start.held for g in goals)):
                    raise ValueError("请确认已买一名共同目标，原排没有其他目标，过轮后所有搭档都没出现。")
                return after_empty(start,resume)
            if done:
                either = len(routes)==2 and all(len(route)==1 for route in routes)
                result = dict(feasible=True,probability=1.,already_met=True,first=[],
                              best_first="已达成" if either else "已买齐",
                              reason="已买到其中一人。" if either else "这次实况中已经买齐一组。",resume=resume)
                if scores:
                    result["route_strategy"] = round_value.settled(scores,resume["held"])
                return spending(result,start,visible,empty_slots)
        if brief:
            choice = best(start,visible,empty_slots)
            return choice.probability,describe(choice)["action"]
        first = list(actions(start, visible, empty_slots, compare=True))
        choice = max(first, key=rank)
        ledger, sample = play(start, choice)
        decisions = []
        reached = {}
        for move in first:
            item = describe(move)
            if move.probability or move.action == "锁店" or played:
                item["opening"] = opening(start, move, reached)
            if move.buy:
                # A sold-out name can still be present on this already displayed row.
                # Use the same count as the next draw, including an upgrade before it.
                item["stock_after_buy"] = {lv:stock(lv, start.held|move.buy)[0] for lv in markets}
            if not start.held and (draws := partner_draws(move)):
                item["partner_draws"] = draws
            decisions.append(item)
        result = dict(feasible=True, probability=choice.probability, best_first=describe(choice)["action"],
                      first=decisions, dry_route=ledger, next_row=sample)
        if scores:
            result["route_strategy"] = round_value.optimize(scores,start,visible,empty_slots,actions,possibilities,label)
        if (played and len(goals)>1 and p.start+1==p.end and p.level==p.target and start.held.bit_count()==1
                and all(g.bit_count()==2 and g & start.held for g in goals)
                and len(first)==1 and choice.action=="过轮" and not visible & all_bits):
            result["last_shop"] = remaining_shop(choice.after,choice,0)
            decisions[0]["partner_draws"] = result["last_shop"]["draws"]
        if search := list(partner_search(start,visible,first)):
            result["partner_search"] = search
        if played:
            result["resume"] = resume
        if windows and choice.probability:
            result["hit_windows"] = windows
        if not choice.probability:
            result["reason"] = "计入可用排数和各轮付款限制后，期限内无法买齐。"
        return spending(result,start,visible,empty_slots)
    except RecursionError as exc:
        raise ValueError("连续可刷次数过多，请给每轮手刷上限或缩短期限。") from exc
    finally:
        for fn in (best, patterns, draw, guard, complete, useful, stock):
            fn.cache_clear()


def _visible_payments(plan, result, funding_times=False):
    """Price each split of two visible cards without relying on another draw."""
    routes = result["routes"]
    if (not result["allow_freeze"] or plan.end != plan.start + 1
            or plan.target != plan.level or len(routes) != 1 or len(routes[0]) != 2
            or not set(routes[0]).issubset(result["offers"])):
        if funding_times:
            raise ValueError("只比较眼前两人都要买、可锁店、到下轮末为止且不升本的补钱时点。")
        return []
    if not result.get("first") and not funding_times:
        return []
    a, b = routes[0]
    first, last = (plan.turns.get(r, {}) for r in (plan.start, plan.end))
    wallet = plan.budget - first.get("due", 0) + first.get("late", 0) - first.get("spend", 0)
    income = plan.credited(plan.end)
    due, late = last.get("due", 0), last.get("late", 0)
    spend, reserve = last.get("spend", 0), last.get("reserve", 0)

    def price(names):
        return sum(result["details"][n]["price"] for n in names)

    options = []
    for now, later in (([],[a,b]), ([a],[b]), ([b],[a]), ([a,b],[])):
        cost, remaining = price(now), price(later)
        # The amount due must already be available before the late reward.
        need = due + max(0, spend + reserve + remaining - late)
        keep = max(first.get("reserve", 0), plan.before_carry(need - income))
        row = dict(now=now, later=later, cost=cost, later_cost=remaining,
                   keep=None if keep == float("inf") else keep, failed_at="", shortfall=0)
        options.append(row)
        left = wallet - cost
        if funding_times:
            # Each column adds money at ONE instant only. A current grant
            # changes interest, a later grant cannot fix a missed payment.
            gap = first.get("due",0) - plan.budget
            today = None if row["keep"] is None else max(0, gap, keep-left)
            early = after = None
            if gap <= 0 and left >= first.get("reserve",0):
                funds = plan.carry(left) + income
                early = max(0, need-funds)
                if funds >= due:
                    after = early
            row["extra"] = [today,early,after]
        if left < first.get("reserve", 0):
            row.update(failed_at="本轮", shortfall=first.get("reserve", 0)-left)
            continue
        opening = plan.carry(left) + income
        row.update(left=left, opening=opening, interest=max(0, opening-income-left))
        if opening < due:
            row.update(failed_at="先付", shortfall=due-opening)
            continue
        cash = opening - due + late
        if cash < spend + reserve:
            row.update(failed_at="必付和留款", shortfall=spend+reserve-cash)
            continue
        row["available"] = cash - spend - reserve
        if row["available"] < remaining:
            row.update(failed_at="补买", shortfall=remaining-row["available"])
        else:
            row["spare"] = left - keep
    return options


def _payment_gap(plan, route, details):
    """Prove a two-round cash shortfall even if both cards were always visible."""
    if plan.end != plan.start + 1 or len(route) != 2 or plan.target != plan.level:
        return ""
    first, last = (plan.turns.get(r, {}) for r in (plan.start, plan.end))
    wallet = plan.budget - first.get("due", 0) + first.get("late", 0) - first.get("spend", 0)
    available = wallet - first.get("reserve", 0)
    minimum, expensive = sorted(details[n]["price"] for n in route)
    opening = plan.carry(wallet) + plan.credited(plan.end)
    due, late = last.get("due", 0), last.get("late", 0)
    after = opening - due + late - last.get("spend", 0) - last.get("reserve", 0)
    total = minimum + expensive
    if available < minimum:
        why = f"本轮最多能花{available}块，最便宜的一张也要{minimum}块。"
    else:
        remaining = plan.carry(wallet - minimum) + plan.credited(plan.end)
        if remaining < due:
            why = (f"本轮先买最便宜的一张要{minimum}块，下轮开头最多只有{remaining}块，"
                   f"付不起先交的{due}块。")
        elif available < total and after < minimum:
            return (f"两张共需{total}块，本轮最多能花{available}块。"
                    f"下轮即使不计刷新费也至多能花{after}块，买不起剩下的一张。")
        else:
            return ""
    if after >= total:
        return ""
    parts = [f"第{plan.end}轮起手{opening}块"]
    for key, action in (("due", "先交"), ("late", "再领"), ("spend", "另花"), ("reserve", "还要留")):
        if amount := last.get(key):
            parts.append(f"{action}{amount}块")
    return why + "本轮不买，" + "，".join(parts) + f"，可用{after}块。两张共需{total}块，差{total-after}块。"


def plan_finish(p, limits, store, ban_code, banned_covenants, picks, taken, freeze, goal, *,
                empty_slots=0, on_gain=True, purchase_limit=2, caps=None, next_trials=(), funding_times=False, played=None, compare_pair=False,
                missed_rows=None, spend_confidence=None, occupancy_limit=None, route_scores=None, grant=None, merge_cost=None, merge_start=None, spare=None,
                spares=None, max_sales=None, compare_timing=None, paid_limit=None, paid_confidence=None, choice=None, **kwargs):
    if missed_rows is not None:
        _integer(missed_rows,1,201,"含下一轮开店在内的连续空排")
        if not played or compare_pair:
            raise ValueError("续算开店落空请填写本轮已买的实况，不要同时改购买目标。")
    if played is not None and (not isinstance(played,list) or not 1<=len(played)<=209 or funding_times):
        raise ValueError("请按顺序给出本轮实际买人、升本和手刷，补钱时点另从原排比较。")
    if not p.has_level:
        raise ValueError("跨轮补位需要当前本数和完整的对局禁用。")
    if type(on_gain) is not bool:
        raise ValueError("请说明是否计入获得时的刷新效果。")
    pool = match_pool(store, ban_code, banned_covenants, p.level, picks)
    _integer(purchase_limit, 1, 4, "全程最多购买张数")
    pair_sales = None
    if spares is not None:
        pair_sales,taken = round_spares.prepare(pool,p,spares,max_sales,taken,dict(kwargs,on_gain=on_gain))
        if caps is None:
            cards,maximum = pair_sales
            extra = sum(sorted((max(c["prices"]) for c in cards),reverse=True)[:maximum])
            limits = {r:n+extra for r,n in limits.items()}
    if spare is not None:
        spare,taken = round_sale.prepare(pool,p,spare,taken,dict(kwargs,on_gain=on_gain))
        if caps is None:
            limits = {r:n+max(spare["prices"]) for r,n in limits.items()}
    window, valid, info = prepare_routes(pool, max_level=p.target, taken=taken,
                                         purchase_limit=purchase_limit, **kwargs)
    if (spare is not None or pair_sales) and () in valid:
        raise ValueError("现有阵容已达标，不需要卖牌补人。")
    if grant is not None:
        if merge_cost is not None:
            # This question caps paid target purchases, excluding the reward.
            purchase_limit += 1
        valid = round_gift.routes_after(pool,p.target,kwargs,info,grant,purchase_limit)
    scores = (round_value.prepare(pool,route_scores,kwargs.get("routes"),purchase_limit)
              if route_scores is not None else None)
    if occupancy_limit is not None:
        who, = pool.names([occupancy_limit["operator"]])
        if (p.level!=p.target or info.get("slots",1)!=1 or any(len(r)!=1 for r in kwargs.get("routes") or valid)
                or ((who,) not in valid and info["unavailable"].get(who)!="库存已空")):
            raise ValueError("倒推同池占用需要固定本数，只差一人。请指定能补这一格的普通商店候选。")
        capacity = round_share.capacity(pool,who)
        occupied = info["taken"].get(who,0)
    _integer(empty_slots, 0, window.slots-len(info["offers"]), "当前已售或空格数")
    valid = [route for route in valid if len(route) <= purchase_limit]
    info["routes"] = [list(route) for route in valid]
    if raw := kwargs.get("routes"):
        # Filtering can remove entire pairs, never just the unavailable member.
        # Preserve the player's named goal for comparison with later probes.
        if len(valid) != len(raw):
            requested = sorted({tuple(sorted(pool.names(route))) for route in raw})
            if requested != valid:
                info["requested_routes"] = [list(route) for route in requested]
    names = sorted(set().union(*valid,{grant} if grant else set()))
    info["details"] = {n:info["details"][n] for n in names}
    requested = info.get("requested_routes",[])
    if (played and not valid and len(requested)==1 and len(requested[0])==2 and purchase_limit>=2
            and set(info["unavailable"].values())=={"库存已空"}):
        names = requested[0]
        _, info["details"], _ = shop_window(replace(pool,level=p.target),names,info["taken"],0,
                                            purchase_prices=info.get("purchase_prices"))
    if len(names) > 10+int(merge_cost is not None and grant is not None):
        raise ValueError("跨轮补位的有效候选超过十人，请限定想比较的候选名单。")
    markets = {}
    for level in range(p.level, p.target+1):
        shop, inventory, _ = shop_window(replace(pool, level=level), names, info["taken"], 0, allow_empty=True)
        markets[level] = shop.total, shop.slots, {n: v["copies"] for n, v in inventory.items()}
    result = dict(version=pool.data["version"], mode=pool.mode, **p.income_details(), **info,
                  ban_code=pool.code, picks=pool.picks, economy=p.economy, budget=p.budget, level=p.level,
                  round_no=p.start, deadline=p.end, target=goal, max_level=p.target,
                  empty_slots=empty_slots, allow_freeze=freeze, initial_free=p.free, refresh_price=p.fee,
                  credits={str(r):p.credited(r) for r in range(p.start+1,p.end+1)},
                  rows={lv:dict(total=t, slots=k, copies=c) for lv,(t,k,c) in markets.items()})
    result.update(round_levels.details(p))
    if p.bonus or any(s.get("extra") for s in p.turns.values()):
        result["base_credits"] = {
            str(r): p.credited(r) - p.turns.get(r, {}).get("extra", 0) - p.bonus.get(r, 0)
            for r in range(p.start + 1, p.end + 1)
        }
    if extra := {str(r):step["extra"] for r,step in p.turns.items() if step.get("extra")}:
        result["extra_credits"] = extra
    if extra_free := {str(r): step["free"] for r, step in p.turns.items() if step.get("free")}:
        result["free_grants"] = extra_free
    effects = {}
    boost = None
    coupons = {}
    for row in pool.rows:
        name = row["name"]
        if name not in names:
            continue
        trait = (row.get("traits") or [""])[0]
        bond = re.fullmatch(r"<获得时>获得一次特殊刷新，下次刷新至少出现一名(.+?)干员", trait)
        gift = re.match(r"<获得时>获得([0-9]+)次免费刷新", trait)
        active = bond and (name==grant or any(len(r) > 1 and name in r for r in valid))
        if not on_gain:
            if active or gift:
                result.setdefault("disabled_gain",[]).append(name)
            continue
        if active:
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
        if choice is not None:
            terms,cash,vouchers,bound = choice
            return _policy(cash,bound,markets,info["details"],valid,info["offers"],empty_slots,lock,
                           limit,boost,coupons,played,choice=(terms,p,vouchers))
        return _policy(p, limits, markets, info["details"], valid, info["offers"], empty_slots, lock,
                       limit, boost if gain else None, coupons if gain else None, played, compare_pair, missed_rows,
                       spend_confidence=spend_confidence if gain and limit==purchase_limit else None,
                       scores=scores if gain else None,grant=grant,merge_cost=merge_cost,merge_start=merge_start,spare=spare,pair_sales=pair_sales,checkpoint=compare_timing,
                       paid_limit=paid_limit,paid_confidence=paid_confidence)

    main = solve(freeze)
    result.update(main)
    if choice is not None and not main["feasible"]:
        raise ValueError("即使选择下轮额外现金也无法完成必付、留款或升本，请先核对收支。")
    if spare is not None or pair_sales:
        if not main["feasible"]:
            raise ValueError("闲牌只作为可选资金，请先保证不靠卖牌也能付清必付开销与留款。")
        if pair_sales:
            result.update(spares=pair_sales[0],max_sales=pair_sales[1],scope=round_spares.SCOPE)
        else:
            result.update(spare=spare,scope=round_sale.SCOPE)
        if freeze:
            result["without_freeze"] = solve(False)
        return result
    if grant is not None or merge_cost is not None:
        if freeze and main["feasible"]:
            result["without_freeze"] = solve(False)["probability"]
        return result
    if played:
        if "resume" not in main:
            raise ValueError("原条件下无法执行这组实况，请核对候选、库存与必付开销。")
        result["played"] = played
        if caps is None:
            main["resume"]["rolls_left"] = None
            if "last_shop" in main:
                main["last_shop"]["cap"] = None
    if next_trials:
        baseline = main.get("probability")
        cap = limits[p.start+1] if caps is not None else None
        options = [round_funding.next_result({},p,cap,main,baseline)]
        for delta,trial,bound in next_trials:
            check_cancelled()
            other = _policy(trial,bound,markets,info["details"],valid,info["offers"],empty_slots,
                            freeze,purchase_limit,boost,coupons,played,missed_rows=missed_rows,late_free=delta.get("free",0))
            cap = bound[p.start+1] if caps is not None else None
            options.append(round_funding.next_result(delta,trial,cap,other,baseline))
        result["next_options"] = options
    if not played and (options := _visible_payments(p, result, funding_times)):
        if funding_times:
            result["funding_times"] = [dict(now=r["now"],cost=r["cost"],extra=r.pop("extra")) for r in options]
        if main.get("first"):
            result["payment_options"] = options
    if main["feasible"] and "blocked_lineup" in result:
        result["reason"] = round_stock.lineup_reason(result)
    if not main["feasible"]:
        # Minimum cash for the mandatory plan alone. Satisfying that floor
        # does not mean the player can also pay for the desired operators.
        minimum = p.start_need()
        if minimum < float("inf"):
            result.update(minimum_budget=minimum, shortfall=minimum-p.budget)
            result["reason"] = (f"即使不买人，本轮起手也至少要{minimum}块。"
                                f"目前有{p.budget}块，还差{minimum-p.budget}块。")
        else:
            result["reason"] = "即使不买人，只加本轮资金也无法满足各轮付款、留款或升本要求。"
    # A plan may fail its first mandatory payment before producing a ledger.
    if not main.get("dry_route"):
        payments = {str(r): {key: s[key] for key in ("due", "late", "spend", "reserve") if s.get(key)}
                    for r, s in p.turns.items() if any(s.get(key) for key in ("due", "late", "spend", "reserve"))}
        if payments:
            result["payments"] = payments
    if choice is not None:
        result.update(choose_next=choice[0],scope=round_choice.SCOPE)
        if freeze:
            result["without_freeze"] = solve(False)
        return result
    if paid_limit is not None or paid_confidence is not None:
        if paid_confidence is not None:
            result.update(paid_confidence=paid_confidence,scope=round_paid_goal.SCOPE)
        else:
            result.update(paid_limit=paid_limit,scope=round_paid.SCOPE)
        if freeze and main["feasible"]:
            result["without_freeze"] = solve(False)
        return result
    if compare_timing is not None:
        result.update(compare_timing=compare_timing,scope=round_timing.SCOPE)
        if freeze and main["feasible"]:
            result["without_freeze"] = solve(False)
        return result
    if not played and main.get("first") and not main["probability"] and len(valid) == 1:
        if gap := _payment_gap(p, valid[0], info["details"]):
            result["payment_gap"] = gap
    if freeze and main.get("first"):
        other = solve(False)
        result["without_freeze"] = {k:v for k,v in other.items() if k in ("probability","best_first","first","spend_limit","route_strategy")}
    if occupancy_limit is not None and main["feasible"]:
        # Hold the observed row fixed. Only new draws lose those copies.
        # Every useful purchase ends this single-slot search immediately.
        total,slots,stock = markets[p.level]
        def bound(lock,baseline):
            def trial(delta):
                counts = {**stock,who:stock[who]-delta}
                adjusted = {p.level:(total-delta,slots,counts)}
                return _policy(p,limits,adjusted,info["details"],valid,info["offers"],empty_slots,
                               lock,purchase_limit,brief=True)
            first = baseline["probability"],baseline.get("best_first","无可行组合")
            return round_share.limit(who,occupancy_limit["confidence"],occupied,capacity,first,trial)
        result["occupancy_limit"] = bound(freeze,main)
        if freeze:
            control = result.setdefault("without_freeze",dict(probability=0.))
            control["occupancy_limit"] = bound(False,control)
    if effects and main.get("first") and not played:
        result["ordinary_only"] = solve(freeze, gain=False)["probability"]
        if freeze:
            result["without_freeze"]["ordinary_only"] = solve(False, gain=False)["probability"]
    if (not missed_rows and purchase_limit == 2 and "owned" not in info and 3 <= len(names) <= 5
            and sum(len(g) == 2 for g in valid) > 1 and main.get("first")):
        other = solve(freeze, 3)
        result["if_third_allowed"] = {k:v for k,v in other.items() if k in ("probability", "best_first", "first","route_strategy")}
        if played:
            result["if_third_allowed"].update(resume=other["resume"],purchase_limit=3)
            if caps is None:
                other["resume"]["rolls_left"] = None
        if (other.get("next_row") or {}).get("choices"):
            result["if_third_allowed"].update(next_row=other["next_row"],purchase_limit=3)
    result["scope"] = (f"按社区引擎估算，买齐任意完整一组才算成功。全程最多买{purchase_limit}张不同名，"
                       "逐格按剩余份数有放回抽，看到整排再行动。只在实际买走时扣库存。当前排已知，不再计刷新费。"
                       "锁整排仅补已售和空位，过轮重锁，手刷解锁，升本只加空位。免费次数先用，可留到下轮。"
                       "dry_route只假设以后没有新目标，锁住的仍在。next_row为首次新来牌，alone仅一种新目标，choices按新目标集合列条件买齐率和行动，mass为出现概率。"
                       "buy_or_wait为首次只来一种目标后的条件概率，buy为当场买，left为买后余额，instead和wait为不立即买的最佳动作和概率。"
                       "two_targets指首次恰好两种不同目标同排，各从groups两侧取一人。buy按前后者分别先买，空值为付不起。"
                       "wait和instead是先不买的最佳概率和行动，then是买一人后下一步，next_paid表示锁下后下轮够买齐。"
                       "first只固定首步。partner_draws按前面没中列末轮能买齐的每批新格，paid指已买下anchor，每格命中率为copies/total。"
                       "opening是从该首步到首次换排、锁店或买齐的操作，left为本轮当时余钱，"
                       "fresh是新抽格数，money是换排后扣除当轮必付可动用的现金。same_as表示下一排状态相同。"
                       "if_third_allowed为另有空间多买一张再改追另一组，仍须完成原组合。按固定买价、有空位、无其他玩家买卖及未列额外效果。未列占用按场上初始各一份、"
                       "精锐三份，其他满池。第15轮需已进隐藏。")
    if scores:
        result["scope"] = ("按分值选行动看route_strategy，best为最高期望分走法，first为各首步。probabilities按其中routes的组序列出互斥买齐率。"
                           "miss为都没买齐。opening列到下次看排前的操作。未加权的best_first、first和dry_route只对照任意一组买齐率。")+result["scope"]
    if result.get("last_shop"):
        result["scope"] += ("last_shop为已买一人后的末轮。draws按前排未中列可买搭档，每批从funds花到end_funds，remaining是看这批前的买齐率，after是整批未中的剩余机会。")
    if result.get("partner_search"):
        result["scope"] += ("partner_search为先拿一人后本轮不再买刷，direct是不锁店直接过轮的买齐率，locked是锁住搭档的买齐率。"
                            "first_seen为不锁首排见到搭档的概率，含可能为负的特殊刷新变化first_change。free和paid为留出买价后最多再刷次数。after_miss只算下轮开店未出目标后剩余的买齐率，空值为开店必出。")
    if missed_rows:
        result["scope"] = ("已从末轮开店起看过missed_rows排，均未见任何搭档。概率与下一步只算余下手刷。resume是过轮前，last_shop才是现在。"
                           "paid_used与free_used为下轮已经用掉的付费与免费次数。资源对照只改变余下机会，不退之前的费用。") + result["scope"]
    elif played:
        result["scope"] = ("已按played顺序结清本轮操作，概率从resume当前排开始。budget、level、offers、caps、initial_free为操作前条件，rows分本数列出原池。"
                           "resume中money为当前余额，rolls_left为本轮剩余手刷上限，空值表示未限。can_roll_now为暂不买人时还刷得起的次数。level为实际本数，empty含升本新增空位，required_cash为本轮要留给后续硬性要求的钱。已买、已升本和刷新费均不可再扣。") + result["scope"]
    return result
