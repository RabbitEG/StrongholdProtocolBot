"""Two successive shared-shop buyers with optional sales before a roll or after seeing it."""
from collections import Counter
from functools import cache
from math import fsum, isclose

from .pool_state import promotion_copies
from .sale_plan import sale_price
from .shop_budget import _hit

SPARE = {
    "type": "object", "additionalProperties": False, "required": ["name"],
    "description": "这位玩家愿卖的一张常驻手牌，不能是自己的目标。普通占1份，正常合成的精锐3份（含星极）。"
                   "仅支持正常占池的牌。给待售牌时每人最多四个目标，预算含卖价加免费次数最多120。",
    "properties": {
        "name": {"type":"string"}, "elite": {"type":"boolean"},
        "sell_price": {"type":"integer","minimum":0,"maximum":120,
                       "description":"实际面板卖价。宴和海沫必填，否则默认按常规售价。"},
    },
}


def _spares(pool, players, occupied):
    result, held, ready = {}, Counter(), {}
    rows = {r["name"]: r for r in pool.rows}
    for seat, player in players.items():
        if len(player["alternatives"]) > 4:
            raise ValueError("比较卖牌时机时，每人最多列四个目标。")
        goals = pool.names(player["alternatives"])
        near = pool.names(player.get("one_away", []))
        if ("one_away" in player and not near) or not set(near).issubset(goals):
            raise ValueError("再来一张升精的名单请填本人要买的目标。")
        ready[seat] = {n: promotion_copies(n, rows[n]["traits"]) - 1 for n in near}
        held.update(ready[seat])
        if "spare" not in player:
            continue
        piece = player["spare"]
        if (not isinstance(piece, dict) or not {"name"} <= piece.keys() <= SPARE["properties"].keys()
                or type(piece.get("elite", False)) is not bool
                or type(piece.get("sell_price", 0)) is not int or not 0 <= piece.get("sell_price",0) <= 120):
            raise ValueError("待售手牌请给干员名、是否精锐和可选的非负整数面板卖价。")
        name, = pool.names([piece["name"]])
        if name in goals:
            raise ValueError(f"{name}是本人要买的牌，请另列一张不影响自己目标的手牌。")
        if name in ("伊桑", "吉星"):
            raise ValueError(f"卖掉{name}会触发额外招募，不能按普通回池算。")
        elite = piece.get("elite", False)
        gain = sale_price(name, elite, piece.get("sell_price"))
        copies = 3 if elite else 1
        held[name] += copies
        result[seat] = dict(name=name, elite=elite, copies=copies, gain=gain)
    for name, count in held.items():
        if occupied.setdefault(name, count) < count:
            raise ValueError(f"{name}已占份数要包含两人列出的对子和待售牌，合计至少{count}份。")
    for seat, player in players.items():
        if player["budget"] + player.get("free_refreshes", 0) + result.get(seat, {}).get("gain",0) > 120:
            raise ValueError("比较卖牌时机时，每人预算加上可卖收入和免费次数合计最多120。")
    return result, ready


def _policy(order, spare, buyer, timing):
    """Maximize joint success over sales, purchases and skips. Only a purchase hands off play."""
    everyone = "".join(sorted(spare))
    flexible = timing == "flexible"
    initial = everyone if timing == "upfront" else ""

    @cache
    def choices(sold):
        if not flexible:
            return (sold,)
        return tuple(s for s in ("", "a", "b", "ab") if set(sold) <= set(s) <= set(everyone))

    @cache
    def solve(purchase, sold, seen):
        best, mask, actions = 0., sold, ()
        for now in choices(sold):
            value, picks = roll(purchase, now, seen)
            if value > best:
                best, mask, actions = value, now, picks
        return best, mask, actions

    @cache
    def roll(purchase, sold, seen):
        seat = order[1] if purchase else order[0]
        who = buyer(seat, sold, purchase)
        w = who.window
        cash = who.budget - max(0, seen+1-w.free)*w.fee
        if cash < 0 or not w.total:
            return 0., ()
        # A sale after the draw can pay for a card without diluting this row.
        # Other sales can wait until the next refresh without changing this offer.
        credit = spare[seat]["gain"] if flexible and seat in spare and seat not in sold else 0
        candidates = []
        for name, card in who.targets.items():
            if not card["copies"] or card["price"] > cash+credit:
                continue
            sell = card["price"] > cash
            after = "".join(sorted(sold+seat)) if sell else sold
            if timing == "between":
                after = everyone
            value = 1. if purchase else solve(name, after, 0)[0]
            if value:
                candidates.append((name, card["copies"], value, sell, after))
        if not candidates and not any(c["price"] <= cash+credit for c in who.targets.values()):
            return 0., ()
        fallback = solve(purchase, sold, seen+1)[0]
        # P(first acceptable name is i) is the difference of two cumulative
        # row hits. This includes duplicates without enumerating every slot.
        prior, weight, picks, terms = 0., 0, [], [fallback]
        for name, copies, value, sell, after in sorted(candidates, key=lambda x: (-x[2], x[3])):
            if value < fallback:
                break
            weight += copies
            hit = _hit([(1,weight)], w.total, w.slots)
            terms.append((hit-prior)*(value-fallback))
            if hit > prior:
                picks.append((name, sell, after))
            prior = hit
        return min(1.,fsum(terms)), tuple(picks)

    def instructions(purchase, sold):
        steps = []
        seen = 0
        while True:
            chance, mask, picks = solve(purchase, sold, seen)
            if not chance:
                break
            before = "".join(k for k in mask if k not in sold)
            take = []
            for name, sell, after in picks:
                choice = dict(name=name, sell_to_buy=sell)
                if not purchase:
                    choice["next"] = branches.setdefault((name,after), len(branches)+1)
                take.append(choice)
            if steps and not before and steps[-1]["take"] == take:
                steps[-1]["last"] += 1
            else:
                steps.append(dict(first=seen+1, last=seen+1, sell_before=before, take=take))
            seen += 1
            sold = mask
        return steps

    chance = solve(None, initial, 0)[0]
    if not flexible:
        return chance
    branches = {}
    steps = instructions(None, initial)
    following = [dict(index=index, bought=name, sold=sold, steps=instructions(name,sold))
                 for (name,sold),index in branches.items()]
    return dict(both_buy=chance, steps=steps, following=following)


def sale_routes(pool, players, occupied, make_buyer):
    occupied = dict(occupied)
    spare, ready = _spares(pool, players, occupied)

    @cache
    def buyer(seat, sold, purchase):
        taken, customer = Counter(occupied), players[seat]
        for owner in sold:
            card = spare[owner]
            taken[card["name"]] -= card["copies"]
            if owner == seat:
                customer = dict(customer, budget=customer["budget"]+card["gain"])
        if purchase:
            # An ordinary merge tops the new elite up to three held copies,
            # even when the recipe only consumed two (Match._mergeChess).
            first = "a" if seat == "b" else "b"
            taken[purchase] += 3 - ready[first].get(purchase, 2)
        return make_buyer(pool, customer, dict(taken))[0]

    # Validate even spares that an optimal branch never sells.
    people = {seat: buyer(seat,"",None).summary() for seat in "ab"}
    orders = {}
    for order in ("ab", "ba"):
        row = _policy(order, spare, buyer, "flexible")
        for timing in ("hold", "upfront", "between"):
            row[timing] = _policy(order, spare, buyer, timing)
        if row["both_buy"] + 1e-12 < max(row[k] for k in ("hold", "upfront", "between")):
            raise ValueError("按来牌卖出的结果与固定方案矛盾，未采用。")
        orders[order[0]] = row
    a, b = (orders[k]["both_buy"] for k in "ab")
    best = "tie" if isclose(a,b,abs_tol=1e-14,rel_tol=1e-12) else "a" if a > b else "b"
    return dict(version=pool.data["version"], mode=pool.mode, ban_code=pool.code, taken=occupied,
                **people, spare=spare, one_away=ready, first=orders, prefer_first=best, gap_pp=abs(a-b)*100 if best!="tie" else 0.,
                scope="社区引擎普通共池估算，先手买一张后后手才开始刷，各自从下一整排起。以两人都买到为目标，可跳过不利的牌。"
                      "hold 都不卖，upfront 开刷前全卖，between 先手买完再全卖，both_buy 可按每排来牌决定。"
                      "steps 中 first 到 last 为第几次刷新，sell_before 在区间开头卖一次。按 take 顺序买首个出现的人，"
                      "sell_to_buy 表示看到才卖本人手牌补差价。没列出的牌跳过。买完按 next 到 following 的 index 继续。"
                      "仅按正常购买或合成占池的手牌，星极两张合成也占三份，售款归持有人，手牌有空，不领晋升奖励，不含自选、当前排、折扣、其他联动或交替刷新。")
