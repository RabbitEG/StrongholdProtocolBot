"""Plan purchases up to a deadline across ordinary shops, locks and upgrades."""
from dataclasses import dataclass
from functools import lru_cache
from math import inf, log1p, expm1, nextafter

from . import round_clear, round_clear_pair, round_choice, round_gift, round_merge, round_paid, round_paid_goal, round_sale, round_spares, round_share, round_spend, round_timing, round_value
from .cancellation import check_cancelled
from .level_route import _integer
from .match_pool import MATCH_FIELDS, match_pool
from .round_budget import FIELDS, Plan, _CASH, _LEVEL, _STEP
from .shop_budget import shop_window, TOOL as BUDGET_TOOL
from .shop_finish import TOOL as FINISH_TOOL

NAME = "plan_round_hunt"
_CAP = {"type": "integer", "minimum": 0, "maximum": 200}
_GROUP = {k:v for k,v in FINISH_TOOL["parameters"]["properties"].items()
          if k in {"routes", "owned", "targets", "slots", "candidates", "offers", "elite", "purchase_prices"}}
_GROUP["purchase_prices"] = dict(_GROUP["purchase_prices"], description="按姓名填题设全程不变的买价，不再从预算扣。")
_GROUP["purchase_limit"] = {"type":"integer", "minimum":1, "maximum":4,
                            "description":"全程最多买几张不同名。默认补两张。允许买错后再转另一组可放宽到3或4。"}
_GROUP["empty_slots"] = dict(_CAP, maximum=5, description="当前排已售或空的干员格，锁店时下轮补。")
_GROUP["on_gain"] = {"type": "boolean", "description": "默认计入已核对的获得时刷新效果。只算普通排填假。"}
_GROUP["missed_rows"] = dict(_CAP,minimum=1,maximum=201,
    description="仅相邻两轮、不升本，已按played买下共同缺的一人后直接过轮。下一轮从开店起连续没见到任何搭档的排数，含开店，不含接下来想刷的一排。只缺某一个名字不算全空。")
_GROUP["played"] = {
    "type":"array", "minItems":1, "maxItems":209,
    "description":"本轮已实际执行的顺序，买一张填 buy 姓名，升一级填 to 升完的本数，手刷一次填 roll 刷后该排出现的不同目标名，没来填空数组。budget、level、upgrade_price、offers、initial_free、caps、taken 一律填第一次操作之前的值。不可把猜测的来牌填入。",
    "items":{"type":"object","additionalProperties":False,"properties":{
        "left":{"type":"integer","minimum":0,"description":"玩家明确报出的本步操作后余额，仅用于核对。"},
        "to":dict(_LEVEL,minimum=2),"used_free":{"type":"boolean","description":"玩家明确说明这次手刷是否免费时填，只核对，不改变扣费规则。"},
        "buy":{"type":"string"},"roll":{"type":"array","items":{"type":"string"},"maxItems":5}}}}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "跨轮买齐与补位。完整局给 routes，组内都要、组间任选，或按 owned 和 targets 找补法。"
                   "每组最多两人不同名，当前排填 offers。单张用 operator，题设独立整排概率用 row_chance 和 buy_price。"
                   "按逐轮收入、留款、免费刷、升本、自然开店和锁店算按时付钱买到率。单人可先买下，仍保证后面几轮的开销。",
    "parameters": {"type": "object", "required": ["round_no", "deadline", "budget"],
                   "additionalProperties": False, "properties": {
        **FIELDS, **MATCH_FIELDS, **_GROUP,
        "steps": dict(FIELDS["steps"], items=dict(FIELDS["steps"]["items"],
                      properties={k: v for k, v in _STEP.items() if k != "rolls"})),
        "operator": {"type": "string", "description": "普通商店单个目标，请另填当前level和完整整局条件。"},
        "taken": BUDGET_TOOL["parameters"]["properties"]["taken"],
        "row_chance": {"type": "number", "minimum": 0, "maximum": 1,
                       "description": "只用于玩家给定的固定独立整排概率，不能和operator或指定卡池同时使用。"},
        "buy_price": dict(_CASH, description="题设目标的单张实际买价，指定干员时默认按常规价。"),
        "compare_pair": {"type":"boolean","description":"同两人从买齐改成任一或反过来。routes填现在的目标，other_goal按同一排、同一实况和收支重算另一目标。"},
        "promotion": round_gift.PROMOTION,
        "merge_now": round_merge.MERGE,
        "clear_offer": round_clear.OFFER,
        "clear_offers": round_clear_pair.OFFERS,
        "spare": round_sale.SPARE,
        "spares": round_spares.SPARES,
        "max_sales": round_spares.MAX_SALES,
        "route_scores": round_value.SCORES,
        "compare_timing": round_timing.CHECKPOINT,
        "paid_limit": round_paid.PAID_LIMIT,
        "paid_confidence": round_paid_goal.CONFIDENCE,
        "choose_next": round_choice.CHOICE,
        "occupancy_limit": {"type":"object","additionalProperties":False,"required":["operator","confidence"],
            "description":"固定本数只剩一格，倒推同池其他人合计能占多少份某个候选。当前总占用填taken。填owned与targets或每组一人的routes。",
            "properties":{"operator":{"type":"string"},"confidence":{"type":"number","exclusiveMinimum":0,"maximum":1}}},
        "spend_confidence": {"type":"number","exclusiveMinimum":0,"maximum":1,
            "description":"反推为了保住指定买到率，现在最多能额外花几块。八成填0.8。按本轮固定收支与实况之后的余额，只扣一次，不改排面或库存。budget和steps不预扣这笔钱。"},
        "funding_times": {"type":"boolean","description":"两张目标已在眼前，可锁到下轮且不升本。比较只补一次钱时，本轮起手、下轮先交前、下轮交完后各最少要补多少。仍按未补钱的条件填写预算和收支。"},
        "compare_next": {
            "type":"object", "additionalProperties":False,
            "description":"多人买齐，比较下一轮多发现金、送免刷或放宽手刷上限。填增量，原条件仍填steps和caps。各项独立试算，允许同时获得时再设combine=true，另算全部合用。",
            "properties":{
                "cash":{"type":"integer","minimum":1,"maximum":200,"description":"先付前额外到账的块数。"},
                "free":{"type":"integer","minimum":1,"maximum":200,"description":"新送免费手刷次数，仍受上限约束。"},
                "cap":{"type":"integer","minimum":1,"maximum":200,"description":"在明确的手刷上限上加几次，不送钱或免费刷。"},
                "combine":{"type":"boolean","description":"题目另问各项同时增加时才填真。"},
            },
        },
        "buy_by": dict(FIELDS["deadline"], description="仅追一张时，最晚哪轮休整内付清。deadline 仍填最后要核账的轮次，含之后的升本和支出。"),
        "shown": {"type": "boolean", "description": "当前排明确已见目标填真，未见填假。从下一排起算。"},
        "allow_freeze": {"type": "boolean", "description": "默认允许锁到下轮，另算不锁对照。明确禁止时填假。"},
        "max_level": dict(_LEVEL, description="允许但非必须升到几本。默认只升到刚好满足题设目标。"),
        "caps": {"anyOf": [_CAP, {"type": "array", "items": _CAP, "maxItems": 15, "minItems": 1}],
                 "description": "只填玩家明确给的每轮手刷上限，含免费，不含自然排。从本轮起，标量表示各轮相同。没给请省略，按资金自动求解，可锁后再买。"},
    }},
}


@dataclass(frozen=True)
class Path:
    score: float  # negative log of the miss probability
    paid: int
    rolls: int
    count: int
    upgrade: bool
    following: object = None

    def rank(self):
        return (round(self.score, 13), -self.paid, -self.rolls, self.count, self.upgrade)


STOP = Path(0, 0, 0, 0, False)


def _chance(path):
    if path.score == inf:
        return 1.0
    return min(nextafter(1.0, 0.0), -expm1(-path.score)) if path.score else 0.0


def _distribution(plan, store, operator, ban_code, banned_covenants, picks, taken, row_chance, buy_price):
    if buy_price is not None:
        _integer(buy_price, 0, 200, "目标买价")
    if row_chance is not None:
        if any(v is not None for v in (operator, ban_code, banned_covenants, picks, taken)):
            raise ValueError("题设整排概率和实际卡池须分开计算，勿混入库存或禁用条件。")
        if type(row_chance) not in (float, int) or not 0 <= row_chance <= 1 or buy_price is None:
            raise ValueError("请同时给出整排独立概率和买价。")
        return buy_price, {lv: {"chance": row_chance} for lv in range(plan.level, plan.target + 1)}, {}
    if not plan.has_level or not operator:
        raise ValueError("请给当前本数、要买的一位干员和本局禁用，或提供题设整排概率及买价。")
    weights = {}
    for lv in range(plan.level, plan.target + 1):
        pool = match_pool(store, ban_code, banned_covenants, lv, picks)
        window, info, occupied = shop_window(pool, [operator], taken, 0)
        name, row = next(iter(info.items()))
        chance = 1 - (1 - row["copies"] / window.total) ** window.slots if window.total else 0
        weights[lv] = dict(chance=chance, copies=row["copies"], total=window.total, slots=window.slots,
                           reason=row["reason"])
    return (row["price"] if buy_price is None else buy_price), weights, dict(
        operator=name, ban_code=pool.code, taken=occupied, picks=pool.picks, ordinary_price=row["price"])


def _solve(p, price, weights, caps, freeze, shown, buy_by=None, *, brief=False, spend_confidence=None):
    # Plan.floor still covers all spending after the last shop we can use.
    stop = p.end if buy_by is None else buy_by
    # All future incomes are deterministic in this solver. After a hit, either buy
    # or hold that card. No new draw can make the single copy cheaper to acquire.
    log_gain = {lv: inf if w["chance"] == 1 else -log1p(-w["chance"]) for lv, w in weights.items()}
    count_states = 0
    edges = 0

    def payments(r):
        s = p.turns.get(r, {})
        return s.get("due", 0), s.get("late", 0), s.get("spend", 0)

    def available(r, cash):
        due, late, spend = payments(r)
        start = cash + p.credited(r)
        return start - due + late - spend if start >= due else -1

    @lru_cache(None)
    def required(r, lv, quote, hold):
        """Minimum after fixed payments, with or without a reserved copy to buy."""
        options = []
        for end, up, nxt in p.upgrades(r, lv, quote):
            keep = p.floor(r, end, nxt, 0)
            options.append((up + keep + (price if hold else 0), False, end, up, nxt))
            if hold and freeze and r < stop:
                due, late, spend = payments(r + 1)
                future = required(r + 1, end, nxt, True)[0]
                deficit = due + max(0, spend + future - late) - p.credited(r + 1)
                carry = max(p.turns.get(r, {}).get("reserve", 0), p.before_carry(deficit))
                options.append((up + carry, True, end, up, nxt))
        return min(options, default=(inf, False, lv, 0, 0))

    def opening(r, lv, quote, money):
        if r == p.start and not shown:
            return 0
        if money < required(r, lv, quote, True)[0]:
            return 0
        return inf if r == p.start else log_gain[lv]

    def follow_up(r, lv, quote, cash):
        rows = []
        while r < p.end:
            r += 1
            opening = p.carry(cash) + p.credited(r)
            cash = available(r, p.carry(cash))
            need, _, end, up, nxt = required(r, lv, quote, False)
            if cash < need:
                raise RuntimeError("后续必付金额无法复算。")
            due, late, spend = payments(r)
            cash -= up
            rows.append(dict(round_no=r, opening=opening, due=due, late=late, spend=spend,
                             after=end if p.has_level else None, upgraded=end > lv, upgrade=up, closing=cash,
                             reserve=p.turns.get(r, {}).get("reserve", 0)))
            lv, quote = end, nxt
        return rows

    def hit_plan(r, lv, quote, cash):
        moves = []
        while r <= stop:
            if cash >= price + required(r, lv, quote, False)[0]:
                need, _, end, up, nxt = required(r, lv, quote, False)
                cash -= up + price
                moves.append(dict(round_no=r, action="买", after=end if p.has_level else None, upgrade=up, closing=cash))
                if buy_by is not None:
                    moves[-1].update(keep=need - up, next_quote=nxt, upgraded=end > lv)
                return moves
            need, locked, end, up, nxt = required(r, lv, quote, True)
            if not locked or cash < need:
                raise RuntimeError("购牌保留额无法复算。")
            cash -= up
            moves.append(dict(round_no=r, action="锁店", after=end if p.has_level else None, upgrade=up, closing=cash))
            if buy_by is not None:
                moves[-1]["upgraded"] = end > lv
            lv, quote, r = end, nxt, r + 1
            cash = available(r, p.carry(cash))
        raise RuntimeError("最后一轮无法锁到下一轮。")

    def finish(result):
        if spend_confidence is not None:
            def evaluate(cash):
                if opening(p.start,p.level,p.quote,cash):
                    return 1.,hit_plan(p.start,p.level,p.quote,cash)[0]["action"]
                route = best(p.start,p.level,p.quote,cash,free_start,caps[p.start])
                return _chance(route),"手刷" if route.count else "升本" if route.upgrade else "过轮"
            result["spend_limit"] = round_spend.limit(spend_confidence,p.start,wallet,
                                                       required(p.start,p.level,p.quote,False)[0],evaluate)
        if buy_by is None or brief:
            return result
        # The last usable opportunity illustrates the tightest timing. A hit
        # on it is conditional on having missed all previous opportunities.
        moves = result.get("shown_plan")
        source, turn = "当前排", p.start
        for row in result["miss_route"]:
            if row.get("on_natural"):
                moves, source, turn = row["on_natural"], "自然排", row["round_no"]
                if log_gain[row["before"] or p.level] == inf:
                    break
            count = 0
            for step in row["actions"]:
                if "rolls" in step:
                    count += step["rolls"]
                    moves, source, turn = step["on_last_hit"], f"第{count}次手刷", row["round_no"]
        if moves:
            # Only expand this one example. Include mandatory bills even on
            # turns spent waiting for a locked card, before the eventual buy.
            detail = []
            for m in moves:
                r = m["round_no"]
                due, late, spend = payments(r)
                cash = m["closing"] + m["upgrade"] + (price if m["action"] == "买" else 0)
                detail.append(dict(m, due=due, late=late, spend=spend, before_action=cash))
            paid = moves[-1]
            later = follow_up(paid["round_no"], paid["after"] or p.level, paid["next_quote"], paid["closing"])
            result["purchase_example"] = dict(source=source, round_no=turn, moves=detail, later=later)
        return result

    def best(r, lv, quote, money, free, cap, first=""):
        # Caps above the affordable number of rolls describe the same state.
        return visit(r, lv, quote, money, free, min(cap, free + money // p.fee), first)

    @lru_cache(None)
    def visit(r, lv, quote, money, free, cap, first):
        nonlocal count_states, edges
        count_states += 1
        if count_states % 256 == 0:
            check_cancelled()
        if count_states > 120000 or edges > 650000:
            raise ValueError("本次跨轮可选操作过多。请缩短追牌期限或给出每轮手刷上限。")
        if money < required(r, lv, quote, False)[0]:
            return None
        # Enumerate the number of attempts *before* each upgrade. Hitting on
        # the last of these rows must be payable. Earlier hits have more cash.
        guard = required(r, lv, quote, True)[0]
        n = 0
        if money >= guard and log_gain[lv]:
            n = min(cap, free + (money - guard) // p.fee)
        forced_blank = first == "手刷" and cap > 0 and n == 0
        if forced_blank:
            # A legal but useless first roll still costs a charge. Keep it for
            # comparisons such as rolling below the target tier before upgrading.
            n = 1
        if first in ("升本", "过轮"):
            n = 0
        limits = p.turns.get(r, {})
        can_upgrade = lv < min(p.target, limits.get("ceiling", 6)) and first != "过轮"
        can_end = lv >= limits.get("end_level", 1) and first != "升本"
        current = None
        for k in range(int(first == "手刷"), n + 1):
            edges += 1
            paid, left = max(0, k - free), max(0, free - k)
            cash = money - paid * p.fee
            score = k * log_gain[lv] if k and not forced_blank else 0
            for up in (False, True):
                if up:
                    if not can_upgrade or cash < quote:
                        continue
                    child = best(r, lv + 1, p.prices[lv + 1], cash - quote, left, cap - k)
                    natural = 0
                else:
                    if not can_end or cash < limits.get("reserve", 0):
                        continue
                    if r == stop:
                        if stop < p.end and cash < p.floor(r, lv, max(0, quote - 1), 0):
                            continue
                        child, natural = STOP, 0
                    else:
                        nxt = max(0, quote - 1)
                        opening_cash = available(r + 1, p.carry(cash))
                        extra = p.turns.get(r + 1, {}).get("free", 0)
                        child = best(r + 1, lv, nxt, opening_cash, left + extra, caps[r + 1])
                        natural = opening(r + 1, lv, nxt, opening_cash)
                if child is not None:
                    candidate = Path(score + natural + child.score, paid + child.paid, k + child.rolls, k, up, child)
                    if current is None or candidate.rank() > current.rank():
                        current = candidate
        return current

    r, lv, quote = p.start, p.level, p.quote
    money, free = available(r, p.budget), p.free + p.turns.get(r, {}).get("free", 0)
    if money < required(r, lv, quote, False)[0]:
        result = dict(feasible=False, reason="即使不追牌也无法满足必付金额、留款或到本条件。")
        if buy_by is not None:
            minimum = p.minimum(p.start, p.level, p.quote, p.free)
            if minimum != inf:
                result.update(minimum_budget=minimum, shortfall=minimum - p.budget)
        return result
    wallet,free_start = money,free
    if shown and opening(r, lv, quote, money):
        return finish(dict(feasible=True, probability=1, shown_plan=hit_plan(r, lv, quote, money), first=[], miss_route=[]))
    path = best(r, lv, quote, money, free, caps[r])
    if not path:
        raise RuntimeError("无法重放满足硬性条件的路线。")
    if brief:
        return dict(feasible=True, probability=_chance(path),
                    best_first="手刷" if path.count else "升本" if path.upgrade else "过轮")
    options = []
    for action in ("手刷", "升本", "过轮"):
        value = best(r, lv, quote, money, free, caps[r], action)
        if value:
            options.append(dict(action=action, probability=_chance(value), first_rolls=value.count))
    result = dict(feasible=True, probability=_chance(path), first=options,
                  best_first="手刷" if path.count else "升本" if path.upgrade else "过轮", miss_route=[])
    previous = 0
    while r <= stop:
        due, late, spend = payments(r)
        row = dict(round_no=r, opening=(p.budget if r == p.start else previous + p.credited(r)), due=due, late=late,
                   spend=spend, before=lv if p.has_level else None, free_start=free, upgrade=0, actions=[])
        if r > p.start:
            row["natural_usable"] = bool(opening(r, lv, quote, money))
            if row["natural_usable"]:
                row["on_natural"] = hit_plan(r, lv, quote, money)
        while True:
            if path.count:
                k = path.count
                paid = max(0, k - free)
                threshold = money - price - required(r, lv, quote, False)[0]
                buy_now = min(k, free + threshold // p.fee) if threshold >= 0 else 0
                free = max(0, free - k)
                money -= paid * p.fee
                row["actions"].append(dict(level=lv if p.has_level else None, rolls=k, paid=paid,
                                           buy_now_first=buy_now, on_last_hit=hit_plan(r, lv, quote, money)))
            upgrade = path.upgrade
            path = path.following
            if not upgrade:
                break
            row["actions"].append(dict(to=lv + 1, cost=quote))
            row["upgrade"] += quote
            money -= quote
            lv += 1
            quote = p.prices[lv]
        row.update(after=lv if p.has_level else None, free_left=free, closing=money)
        previous = p.carry(money)
        result["miss_route"].append(row)
        if r == stop and stop < p.end:
            result["after_miss"] = follow_up(r, lv, max(0, quote - 1), money)
        r += 1
        if r <= stop:
            quote = max(0, quote - 1)
            money = available(r, previous)
            free += p.turns.get(r, {}).get("free", 0)
    return finish(result)


def plan_round_hunt(store=None, *, operator=None, ban_code=None, banned_covenants=None, picks=None, taken=None,
                    row_chance=None, buy_price=None, shown=False, allow_freeze=True, max_level=None, caps=None,
                    buy_by=None, compare_next=None, funding_times=False, compare_pair=False,
                    spend_confidence=None, occupancy_limit=None, route_scores=None, promotion=None, merge_now=None, spare=None,
                    spares=None, max_sales=None, clear_offer=None, clear_offers=None, compare_timing=None, paid_limit=None,
                    paid_confidence=None, choose_next=None, **kwargs):
    if spend_confidence is not None:
        round_spend.validate(spend_confidence)
        if compare_next is not None or funding_times or compare_pair:
            raise ValueError("反推本轮能另花多少钱时，请单独计算各种收入或购买目标。")
    group = {k:kwargs.pop(k) for k in _GROUP if k in kwargs}
    if choose_next is not None and (not (group.get("routes") or group.get("targets")) or funding_times or compare_pair
            or any(v is not None for v in (promotion,merge_now,route_scores,compare_next,spend_confidence,occupancy_limit,
                                           group.get("missed_rows"),spare,spares,clear_offer,clear_offers,
                                           compare_timing,paid_limit,paid_confidence))):
        raise ValueError("下轮奖励二选一请给 routes 或阵容目标，实况用 played，合用或其他对照请另算。")
    if paid_limit is not None or paid_confidence is not None:
        if paid_confidence is not None:
            round_paid_goal.validate(paid_confidence)
            if paid_limit is not None:
                raise ValueError("反推付费次数用 paid_confidence，指定上限用 paid_limit，分开计算。")
        else:
            _integer(paid_limit,0,200,"全程付费手刷上限")
        if (not (group.get("routes") or group.get("targets")) or funding_times or compare_pair
                or any(v is not None for v in (promotion,merge_now,route_scores,compare_next,spend_confidence,
                                               occupancy_limit,group.get("missed_rows"),spare,spares,clear_offer,
                                               clear_offers,compare_timing))):
            raise ValueError("全程付费次数请配合 routes 或阵容目标，另行计算其他对照。")
        group.update(paid_limit=paid_limit,paid_confidence=paid_confidence)
    if compare_timing is not None and (not (group.get("routes") or group.get("targets")) or funding_times or compare_pair
            or any(v is not None for v in (promotion,merge_now,route_scores,compare_next,spend_confidence,occupancy_limit,
                                           group.get("played"),group.get("missed_rows"),spare,spares,clear_offer,clear_offers))):
        raise ValueError("时点比较请给原排、routes 或阵容目标，其他对照和已执行的实况另算。")
    if clear_offer is not None and clear_offers is not None:
        raise ValueError("腾一格用 clear_offer，比较两张用 clear_offers，不能同时填。")
    if (clear_offer is not None or clear_offers is not None) and (not group.get("routes") or funding_times or compare_pair
            or any(v is not None for v in (promotion,merge_now,route_scores,compare_next,spend_confidence,
                                           occupancy_limit,group.get("played"),group.get("missed_rows"),spare,spares))):
        raise ValueError("腾格只比较当前排指定的杂牌，请用 routes 和操作前条件，其他对照另算。")
    if max_sales is not None and spares is None:
        raise ValueError("max_sales 只用于两张闲牌 spares。")
    if spares is not None and spare is not None:
        raise ValueError("一张可卖手牌用 spare，两张用 spares，不能同时填。")
    if spare is not None or spares is not None:
        if (not (group.get("routes") or group.get("targets")) or funding_times or compare_pair
                or any(v is not None for v in (promotion,merge_now,route_scores,compare_next,spend_confidence,
                                                occupancy_limit,group.get("played"),group.get("missed_rows")))):
            raise ValueError("出售闲牌请给卖前 routes 或阵容和目标。已卖请直接更新余额和占用，其他对照另算。")
        group.setdefault("on_gain",False)
        group.update(spare=spare,spares=spares,max_sales=max_sales)
    if merge_now is not None and (not group.get("routes") or funding_times or compare_pair
            or any(v is not None for v in (promotion,route_scores,compare_next,spend_confidence,
                                           occupancy_limit,group.get("played"),group.get("missed_rows")))):
        raise ValueError("碰精前比较请列 routes 和原排，其他对照另算。奖励已亮时只传 promotion。")
    if promotion is not None and (not (group.get("routes") or group.get("targets"))
            or any(v is not None for v in (route_scores,compare_next,spend_confidence,occupancy_limit,
                                           group.get("played"),group.get("missed_rows"))) or funding_times or compare_pair):
        raise ValueError("晋升补位请给 routes 或阵容目标。已选定用 promotion.chosen，买后实况和其他对照另算。")
    if route_scores is not None and (not group.get("routes") or compare_next is not None or funding_times
            or compare_pair or spend_confidence is not None or occupancy_limit is not None or group.get("missed_rows") is not None):
        raise ValueError("请用 routes 列两组双人搭配并给出分值，其他条件对照另算。")
    if occupancy_limit is not None:
        round_share.validate(occupancy_limit)
        if (not group or group.get("played") is not None or compare_next is not None or funding_times
                or compare_pair or spend_confidence is not None or group.get("missed_rows") is not None):
            raise ValueError("倒推占用请用只缺一人的当前阵容或单人组，实况请先结清，其他对照另算。")
    if row_chance is not None and (group or operator is not None):
        raise ValueError("若是单张题设整排概率，保留row_chance和buy_price，删除operator、routes、offers、"
                         "purchase_prices及其他组队参数，不填占位人名。若是实际卡池，请删row_chance。")
    if type(funding_times) is not bool or (funding_times and not group):
        raise ValueError("比较补钱时点请填布尔值并提供两张明牌和购买目标。")
    if compare_next is not None and not group:
        raise ValueError("下轮资源对照用于多人买齐，请提供 routes 或现有阵容和补位目标。")
    if type(compare_pair) is not bool or compare_pair and (
            not group.get("routes") or funding_times or compare_next is not None):
        raise ValueError("比较买齐和任一请直接列两人，其他对照请另算。")
    p = Plan(**kwargs)
    if compare_timing is not None:
        _integer(compare_timing,p.start,p.end-1,"较早的买齐轮次")
        group["compare_timing"] = compare_timing
    if buy_by is not None:
        _integer(buy_by, p.start, p.end, "最晚买下轮次")
        if group:
            raise ValueError("单独指定买下轮次仅支持追一张。多人买齐请先分清买人期限和后续支出。")
    if any(s.get("rolls") for s in p.turns.values()):
        raise ValueError("跨轮追人请用caps限制手刷上限，不支持买到后还必须刷。")
    if type(shown) is not bool or type(allow_freeze) is not bool:
        raise ValueError("请选择眼前有无目标、能否锁店。")
    goal = p.target
    if max_level is not None:
        if not p.has_level or max_level != p.level and kwargs.get("upgrade_price") is None:
            raise ValueError("允许升本时请给出当前本数与面板价。")
        p.target = _integer(max_level, p.target, 6, "可升最高本数")
    if isinstance(merge_now,dict):
        compare = merge_now.get("compare_upgrade",False)
        if type(compare) is not bool:
            raise ValueError("请明确是否要对照先升一级再碰精。")
        if compare:
            if not p.has_level or p.level>=6 or kwargs.get("upgrade_price") is None:
                raise ValueError("比较先升本再碰精，需要当前一至五本和升一级的面板价。免费请填0。")
            if max_level is not None and p.target<=p.level:
                raise ValueError("可升最高本数不允许先升一级。请核对本数上限。")
            # Expand optional actions without adding a mandatory level goal.
            p.target = max(p.target,p.level+1)
    if caps is None:
        # This is an upper bound on all resources, not a rule limiting the number of attempts.
        count = p.free + p.budget + sum(p.credited(r) + p.turns.get(r, {}).get("free", 0) +
                                      p.turns.get(r, {}).get("late", 0) + 1 for r in range(p.start, p.end + 1))
        limits = dict.fromkeys(range(p.start, p.end + 1), count)
    else:
        seq = caps if isinstance(caps, list) else [caps] * (p.end - p.start + 1)
        if len(seq) != p.end - p.start + 1:
            raise ValueError("每轮手刷上限请给一个共同数，或从当前轮开始逐轮给出。")
        limits = {i: _integer(n, 0, 200, "手刷上限") for i, n in enumerate(seq, p.start)}
    if group:
        if operator is not None or row_chance is not None or buy_price is not None or shown:
            raise ValueError("多目标请用 routes 或阵容，当前排填 offers，固定价格用 purchase_prices。勿混用单人参数。")
        from .round_finish import plan_finish
        from .round_funding import next_trials
        trials = next_trials(p, kwargs, limits, caps, compare_next) if compare_next is not None else ()
        if choose_next is not None:
            group["choice"] = round_choice.prepare(p,kwargs,limits,caps,choose_next)
        def solve(options, occupied=taken, wallet=None):
            plan, bounds = p, limits
            if wallet is not None:
                plan = Plan(**kwargs)
                plan.budget = wallet
                if caps is None and wallet>p.budget:
                    bounds = {r:n+wallet-p.budget for r,n in limits.items()}
            return plan_finish(plan, bounds, store, ban_code, banned_covenants, picks, occupied, allow_freeze, goal,
                               caps=caps, next_trials=trials, funding_times=funding_times,
                               compare_pair=compare_pair, spend_confidence=spend_confidence, occupancy_limit=occupancy_limit,
                               route_scores=route_scores, **options)

        if clear_offers is not None:
            return round_clear_pair.compare(store,ban_code,banned_covenants,picks,p,group,clear_offers,allow_freeze,solve)
        if clear_offer is not None:
            return round_clear.compare(store,ban_code,banned_covenants,picks,p,group,clear_offer,allow_freeze,solve)
        if merge_now is not None:
            return round_merge.compare(store,ban_code,banned_covenants,p.level if p.has_level else None,
                                       picks,taken,allow_freeze,group,merge_now,solve)
        if promotion is not None:
            return round_gift.compare(store,ban_code,banned_covenants,p.level if p.has_level else None,
                                      picks,group,promotion,solve)
        result = solve(group)
        if compare_pair:
            routes = result.get("requested_routes",result["routes"])
            names = sorted(set().union(*routes))
            if len(names)!=2 or routes not in ([names],[[n] for n in names]) or len(group["routes"])!=len(routes):
                raise ValueError("比较买齐和任一时，填一组两人或两个不同的单人组。")
            check_cancelled()
            alt = [names] if len(routes)==2 else [[n] for n in names]
            other = solve(dict(group,routes=alt))
            if "probability" in other:
                result["other_goal"] = dict(routes=alt,probability=other["probability"],
                                            best_first=other.get("best_first","无可行组合"),
                                            already_met=bool(other.get("already_met")),
                                            first=[dict(action=a["action"],probability=a["probability"])
                                                   for a in other.get("first",[])])
        return result
    price, weights, info = _distribution(p, store, operator, ban_code, banned_covenants, picks, taken, row_chance, buy_price)
    main = _solve(p, price, weights, limits, allow_freeze, shown, buy_by, spend_confidence=spend_confidence)
    result = dict(version="1.0.1", **p.income_details(), economy=p.economy, round_no=p.start, deadline=p.end, budget=p.budget,
                  target=goal if p.has_level else None, max_level=p.target if p.has_level else None,
                  buy_price=price, shown=shown, allow_freeze=allow_freeze, caps=caps,
                  rows=weights if p.has_level else {"题设": weights[p.level]}, **info, **main)
    if buy_by is not None:
        result["buy_by"] = buy_by
        if main["feasible"]:
            windows = []
            for end in sorted({max(p.start, buy_by - 1), buy_by, p.end}):
                trial = main if end == buy_by else _solve(p, price, weights, limits, allow_freeze, shown, end, brief=True)
                action = trial["shown_plan"][0]["action"] if "shown_plan" in trial else trial["best_first"]
                windows.append(dict(buy_by=end, probability=trial["probability"], first=action))
            result["windows"] = windows
    if extra_free := {str(r): step["free"] for r, step in p.turns.items() if step.get("free")}:
        result["free_grants"] = extra_free
    if allow_freeze and main["feasible"]:
        control = _solve(p, price, weights, limits, False, shown, buy_by, spend_confidence=spend_confidence)
        result["without_freeze"] = {k: v for k, v in control.items() if k not in {"miss_route", "after_miss", "purchase_example"} or
                                    control["probability"] != main["probability"]}
    result["scope"] = ("按题设各新排独立。" if row_chance is not None else
                       "按社区引擎普通商店，各格按剩余份数有放回，未报占用按满池。")
    result["scope"] += ("终极模拟，只追一张，手牌有空。买价固定，库存和每轮收入按输入不再变动。"
                        "当前排按已见或没货，不再抽。只计能按时买下且不耽误必需操作的行。"
                        "miss_route为全程未中路线。命中即停，先买得起就买，需要时按命中路线逐轮锁住，仍完成必付与升级。"
                        "只锁目标，不锁空排。升本不换排。新开店不扣免费次数。第15轮需已进入隐藏。"
                        "first只固定第一步，后续仍可改。小数显示接近1不代表保底。")
    if buy_by is not None:
        result["scope"] += ("buy_by轮休整内必须付款，锁住不算买下，后续开销仍算到deadline。"
                            "windows按每个买人期限分别优化，放宽只作对照。purchase_example取路线中最后一次有效机会命中的例子，"
                            "keep为买下并完成当轮升级后至少要留的钱。after_miss为没买到后的履约安排。")
    return result
