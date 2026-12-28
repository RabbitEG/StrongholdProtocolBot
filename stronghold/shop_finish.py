"""Buy either a single or a pair in one preparation, deciding *after* each reveal."""
from collections import Counter, defaultdict
from dataclasses import replace
from functools import cache
from itertools import combinations
from math import fsum

from .cancellation import check_cancelled
from .lineup_search import BOARD, CAP, _counts
from .match_pool import MATCH_FIELDS, NAMES, match_pool
from .shop_budget import Window, quoted_prices, shop_window


NAME = "plan_shop_finish"
_LIMIT = 24
_CASH = {"type": "integer", "minimum": 0, "maximum": 60}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "同一人本轮从普通店买齐一组不同名干员，最多买两人。比较眼前拿谁或刷掉，"
                   "以后每排看完再选，刷新和买牌共用预算。给可接受的组合，或给上阵名单和盟约人数自动找全部补法。"
                   "给 upgrade_price 可按来牌选择升本、刷新和买牌。不算同名升精锐、转职、换下、出售、锁店和特殊刷新。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["level", "budget"],
        "properties": {
            **MATCH_FIELDS,
            "budget": dict(_CASH, description="目前手上总钱数，包括要保留的部分。"),
            "reserve": dict(_CASH, description="至少留几块不动，默认零。"),
            "purchase_prices": {"type": "object", "additionalProperties": _CASH,
                                "description": "题目明确给了目标干员买价时，按姓名填本轮固定单价。所有本数和当前排通用。不要再从预算或保留额扣一次。未给仍按商店原价。"},
            "upgrade_price": {"type": "integer", "minimum": 0, "maximum": 13,
                              "description": "面板当前升一本的报价。给出时才比较先刷或先升、看过每排再决定。零表示升一次免费。"},
            "max_level": {"type": "integer", "minimum": 2, "maximum": 6,
                          "description": "本轮允许升到几本，只升一次填当前本数加一。给报价但不填上限时最多六本。"},
            "free_refreshes": {"type": "integer", "minimum": 0, "maximum": 10},
            "offers": {"type": "array", "items": {"type": "string"}, "maxItems": 5,
                       "description": "当前已亮出的所有相关牌，可重名。已付的刷新费不再扣。省略从下一排开始。"},
            "routes": {"type": "array", "minItems": 1, "maxItems": 60, "items": dict(NAMES, minItems=1, maxItems=2),
                       "description": "任选一组买齐就停。每组列还缺的1或2人。与 owned、targets 二选一。"},
            "owned": dict(NAMES, description="场上全部保留，含出池者。和 targets 一起填，不要截取补位示例。"),
            "elite": dict(NAMES, description="场上已精锐的人默认占三份，已知实际占用以 taken 为准。"),
            "targets": {"type": "object", "additionalProperties": {"type": "integer"}, "maxProperties": 3,
                        "description": "1至3个在场盟约人数下限，按原生盟约和调和计算。"},
            "slots": {"type": "integer", "enum": [1, 2], "description": "阵容还可上几人，默认补至多两人，最多八人。"},
            "candidates": dict(NAMES, description="根据阵容补位时只允许从中选。"),
            "taken": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0},
                      "description": "普通库存已占总份数，含自己和队友，自选只计本人。未列按场上初始各一份、其余未持有者零。"
                                     "精锐一般填三，额外赠送未占池可填零。仅展示不扣。"},
        }},
}


def _routes(pool, routes, owned, targets, slots, candidates):
    if routes is not None:
        if any(x is not None for x in (owned, targets, slots, candidates)):
            raise ValueError("直接给可接受的组合，或给阵容和目标自动找补法，请选一种。")
        if not isinstance(routes, list) or not 1 <= len(routes) <= 60 or any(
                not isinstance(r, list) or not 1 <= len(r) <= 2 for r in routes):
            raise ValueError("请给 1 至 60 组选择，每组还缺一到两名不同干员。")
        return {tuple(sorted(pool.names(r))) for r in routes}, {}
    team = pool.names(owned)
    slots = min(2, CAP-len(team)) if slots is None else slots
    if type(slots) is not int or slots not in (1, 2) or len(team) + slots > CAP:
        raise ValueError("只能补一到两格，和现有上阵合计不能超过八人。")
    if not isinstance(targets, dict) or not 1 <= len(targets) <= 3 or any(
            k not in BOARD or type(v) is not int or not 1 <= v <= CAP for k, v in targets.items()):
        raise ValueError("请给一至三个不同名在场人数下限，暂不计特殊人数规则。")
    bonds = {r["name"]: frozenset(r["covenants"]) for r in pool.rows}
    choices = pool.names(candidates) if candidates is not None else bonds
    choices = sorted(n for n in choices if n not in team and
                     (bonds[n].intersection(targets) or "调和" in bonds[n]))
    result = dict(owned=list(team), targets=targets, counts=_counts(team, targets, bonds), slots=slots)

    def meets(row):
        counts = _counts(team + row, targets, bonds)
        return all(counts[k] >= v for k, v in targets.items())

    if meets(()):
        return {()}, result
    singles = {n for n in choices if meets((n,))}
    possible = {(n,) for n in singles}
    if slots == 2:
        possible.update(r for r in combinations([n for n in choices if n not in singles], 2) if meets(r))
    return possible, result


def _reveals(total, slots, weights, price, singles, pairs):
    """Count ordered, weighted slots exactly, grouping by distinct useful names."""
    if not total:
        return [], 1
    draws = [(1 << i, w) for i, w in enumerate(weights) if w]
    if other := total - sum(weights):
        draws.append((0, other))
    mass = {0: 1}
    for _ in range(slots):
        check_cancelled()
        after = defaultdict(int)
        for seen, count in mass.items():
            for bit, w in draws:
                after[seen | bit] += count * w
        mass = after
    patterns = []
    for mask, weight in mass.items():
        ids = []
        ready = None
        while mask:
            bit = mask & -mask
            i = bit.bit_length() - 1
            if i in singles:
                ready = min(ready, price[i]) if ready is not None else price[i]
            for j in ids:
                if (j, i) in pairs:
                    cost = price[j] + price[i]
                    ready = min(ready, cost) if ready is not None else cost
            ids.append(i)
            mask ^= bit
        patterns.append((tuple(ids), ready, weight))
    return patterns, total ** slots


def _policy(window, details, routes, offers, funds):
    names = sorted(set().union(*routes))
    if len(names) > _LIMIT:
        raise ValueError(f"能补位的名字超过 {_LIMIT} 人，请用候选名单缩小范围。")
    index = {n: i for i, n in enumerate(names)}
    price = [details[n]["price"] for n in names]
    weights = [details[n]["copies"] for n in names]
    singles = {index[r[0]] for r in routes if len(r) == 1}
    pairs = {(index[r[0]], index[r[1]]) for r in routes if len(r) == 2}
    partners = [set(singles) for _ in names]
    for i, j in pairs:
        partners[i].add(j)
        partners[j].add(i)
    finishers = []
    for group in partners:
        by_price = Counter()
        for j in group:
            if weights[j]:
                by_price[price[j]] += weights[j]
        finishers.append(by_price)
    shown = set(offers)
    immediate = [r for r in routes if shown.issuperset(r)]
    cost = {r: sum(details[n]["price"] for n in r) for r in routes}
    cheapest = min(cost.values(), default=None)
    patterns, scale = _reveals(window.total, window.slots, weights, price, singles, pairs)

    @cache
    def buy_one(i, cash, free):
        if price[i] > cash:
            return 0.
        if i in singles:
            return 1.
        # An already displayed last copy may have gone into debt since the reveal.
        total = window.total - int(weights[i] > 0)
        return Window(total, finishers[i], window.slots, window.fee, free).chance(cash-price[i])

    @cache
    def roll(cash, free):
        check_cancelled()
        if not window.total or cheapest is None:
            return 0.
        left = cash if free else cash - window.fee
        if left < cheapest:
            return 0.
        later = max(0, free-1)
        skip = roll(left, later)
        value = [buy_one(i, left, later) for i in range(len(names))]
        # A complete purchase wins immediately. Otherwise skipping or buying one
        # useful name exhausts the non-dominated actions for a two-seat goal.
        def outcomes():
            for ids, ready, weight in patterns:
                if ready is not None and ready <= left:
                    yield weight
                    continue
                best = skip
                for i in ids:
                    if value[i] > best:
                        best = value[i]
                yield weight * best
        return min(1., fsum(outcomes()) / scale)

    def evaluate(cash):
        def action(buy, probability, needs=(), complete=False):
            pay = sum(details[n]["price"] for n in buy)
            return dict(buy=list(buy), pay=pay, left=cash-pay, probability=probability,
                        complete=complete, needs=list(needs))

        skip = roll(cash, window.free)
        options = [action((), skip)]
        for r in immediate:
            if cost[r] <= cash:
                options.append(action(r, 1., complete=True))
        for n in sorted(shown.intersection(names)):
            i = index[n]
            if i not in singles and price[i] <= cash:
                needs = [names[j] for j in sorted(partners[i]) if weights[j] and price[i]+price[j] <= cash]
                options.append(action((n,), buy_one(i, cash, window.free), needs))
        best = min(options, key=lambda x: (-x["probability"], not x["complete"], x["pay"], x["buy"]))
        return dict(spendable=cash, best=best, options=options, skip_probability=skip,
                    gain=best["probability"] - skip)

    result = evaluate(funds)
    result.update(one_more=evaluate(funds+1)["best"], one_less=evaluate(funds-1)["best"] if funds else None)
    if not offers and cheapest is not None and funds >= cheapest + (0 if window.free else window.fee):
        left, free = (funds, window.free-1) if window.free else (funds-window.fee, 0)
        result["next_alone"] = dict(spendable=left, skip_probability=roll(left, free), buy={
            n: buy_one(i, left, free) for i, n in enumerate(names) if weights[i] and price[i] <= left})
    return result


def prepare_routes(pool, *, routes=None, owned=None, targets=None, slots=None, candidates=None,
                   offers=None, elite=None, taken=None, purchase_prices=None, free_refreshes=0, max_level=None,
                   purchase_limit=None):
    """Resolve the same board, current offers and reachable pool for both horizons."""
    level = pool.level
    possible, board = _routes(pool, routes, owned, targets, slots, candidates)
    config = pool.data["ultimate_shop"]
    if offers is None:
        offers = []
    if not isinstance(offers, list) or len(offers) > config["slots"][str(level)]:
        raise ValueError("请列当前排亮出的牌，张数不能超过商店格数。")
    offers = [pool.names([n])[0] for n in offers]
    blocked = {r["name"]: pool.blocked(r) for r in pool.rows}
    for n in offers:
        if blocked[n]:
            raise ValueError(f"{n}{blocked[n]}，请核对普通店本数和本局禁用。")
    elite = pool.names([] if elite is None else elite)
    if not set(elite).issubset(board.get("owned", [])):
        raise ValueError("精锐名单只填现有上阵干员，其他占用请按总份数填 taken。")
    defaults = {n: 3 if n in elite else 1 for n in board.get("owned", []) if blocked[n] != "本局出池"}
    if taken is not None:
        if not isinstance(taken, dict):
            raise ValueError("请按干员名填写普通库存已占的总份数。")
        defaults.update(zip(pool.names(list(taken)), taken.values(), strict=True))
    names = sorted(set().union(*possible))
    window, details, occupied = shop_window(pool, names, defaults, free_refreshes, allow_empty=True)
    if max_level is not None:
        # Test route eligibility at the highest allowed level, while visible
        # offers and the opening inventory above still use the current level.
        _, details, _ = shop_window(replace(pool, level=max_level), names, defaults, free_refreshes,
                                     allow_empty=True)
    quoted = quoted_prices(pool, details, purchase_prices)
    for n, price in quoted.items():
        details[n] = dict(details[n], base_price=details[n]["price"], price=price)
    unavailable = {n: d["reason"] for n, d in details.items() if d["reason"] and n not in offers}
    valid = sorted(r for r in possible if not unavailable.keys() & set(r))
    singles = {r[0] for r in valid if len(r) == 1}
    valid = [r for r in valid if len(r) < 2 or not singles.intersection(r)]
    relevant = sorted(set().union(*valid))
    info = dict(**board, elite=list(elite), offers=offers, taken=occupied, unavailable=unavailable,
                owned_out_of_pool=[n for n in board.get("owned", []) if blocked[n] == "本局出池"],
                details={n: details[n] for n in relevant}, routes=[list(r) for r in valid])
    if board and purchase_limit is not None and not any(len(group) <= purchase_limit for group in valid):
        # Count minimal completions before stock and tier filtering. A missing
        # member of one sample pair need not be essential to the whole board.
        within = [group for group in possible if len(group) <= purchase_limit]
        coverage = Counter(name for group in within for name in group if name in unavailable)
        info["blocked_lineup"] = dict(minimum=min(map(len,possible),default=None),
                                      count=len(within), coverage=dict(sorted(coverage.items())))
    if quoted:
        info["purchase_prices"] = quoted
    return window, valid, info


def plan_shop_finish(store=None, *, level, budget, ban_code=None, banned_covenants=None, picks=None,
                     routes=None, owned=None, targets=None, slots=None, candidates=None, offers=None,
                     taken=None, elite=None, reserve=0, free_refreshes=0, upgrade_price=None, max_level=None,
                     purchase_prices=None):
    if (type(budget) is not int or type(reserve) is not int or not 0 <= reserve <= budget <= 60
            or type(free_refreshes) is not int or not 0 <= free_refreshes <= 10):
        raise ValueError("请给零至六十块的整数预算，保留额不能超过预算，免费刷新零至十次。")
    pool = match_pool(store, ban_code, banned_covenants, level, picks)
    config = pool.data["ultimate_shop"]
    if upgrade_price is not None:
        if (level == 6 or type(upgrade_price) is not int
                or not 0 <= upgrade_price <= config["upgrade_prices"][level-1]):
            raise ValueError("要比较升本，请给一至五本的当前面板升本价，整数且不高于基础价。")
        max_level = 6 if max_level is None else max_level
        if type(max_level) is not int or not level < max_level <= 6:
            raise ValueError("允许升到的本数应高于当前，最高六本。")
    elif max_level is not None:
        raise ValueError("请给当前面板升本价格，或去掉升本上限按固定本数算。")
    window, valid, info = prepare_routes(
        pool, routes=routes, owned=owned, targets=targets, slots=slots, candidates=candidates, offers=offers,
        elite=elite, taken=taken, purchase_prices=purchase_prices, free_refreshes=free_refreshes, max_level=max_level)
    offers, occupied, details = info["offers"], info["taken"], info["details"]
    quoted = info.get("purchase_prices", {})
    result = dict(version=pool.data["version"], mode=pool.mode, ban_code=pool.code, level=level, **info,
                  budget=budget, reserve=reserve, picks=pool.picks, eligible_copies=window.total,
                  shop_slots=window.slots, refresh_price=window.fee, free_refreshes=free_refreshes,
                  scope="按社区引擎估算。只买补位所需的不同名干员，眼前的牌不再收费刷新。其后先用免费刷新，"
                        "每格按剩余份数有放回抽，整排看完再选，买走才扣库存。场上默认初始占一份、精锐占三份，其他未列视作满池。"
                        "手牌有空，固定本数，无外部买卖、转职、额外收益、临时折扣或特殊刷新。")
    if upgrade_price is not None:
        result.update(upgrade_price=upgrade_price, max_level=max_level)
        result["scope"] = ("按社区引擎估算，当轮最多买两张不同名干员。手牌有空，无其他人买卖、特殊刷新、返还或额外触发。"
                           "眼前展示的牌仍可买，买走后扣库存。升本不补牌，下一次升本按基础价。先用免费刷，逐格按剩余份数有放回抽，"
                           "整排看完再选择。场上默认初始占一份、精锐占三份，其他未列视作满池。")
    if quoted:
        result["scope"] += "指定买价取题设值，适用于当前排和本轮各本数。只改支付金额，不改变阶级、库存或每格出现概率。"
    if () in valid:
        result.update(already_met=True, probability=1., reason="当前上阵已经达标，无需再买。")
    elif not valid:
        result["probability"] = 0.
        result["reason"] = "当前本数、库存和候选中没有能买齐的组合，请核对禁用、可用空位和已占份数。"
    elif upgrade_price is not None:
        from .shop_climb import climb
        result.update(climb(pool, valid, occupied, offers, budget-reserve, free_refreshes, upgrade_price, max_level,
                            purchase_prices=quoted))
        if not result["probability"]:
            result["reason"] = "即使允许升本，本轮按可花的钱和剩余库存也买不齐。"
    else:
        result.update(_policy(window, details, valid, offers, budget-reserve))
        result["probability"] = result["best"]["probability"]
        if not result["probability"]:
            result["reason"] = "按眼前的牌、剩余库存和可花的钱，本轮无法买齐。"
    return result
