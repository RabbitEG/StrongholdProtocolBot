"""Backwards affordability of shop levels and committed purchases, regulation I."""

from functools import lru_cache

from .pool_state import snapshot


NAME = "plan_level_route"
_ROUND = {"type": "integer", "minimum": 1, "maximum": 15}
_MONEY = {"type": "integer", "minimum": 0, "maximum": 200}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "终极模拟跨轮升本。按目标轮次、每轮必花的钱，反推这轮最多还能花多少、要留几块、能否晚升。"
                   "可比较普通经济和持续利滚利。只算钱，不推断会不会出货。无需Ban。",
    "parameters": {"type": "object", "additionalProperties": False,
                   "required": ["round_no", "level", "budget"], "properties": {
        "round_no": dict(_ROUND, description="当前轮次，已进入休整。"),
        "level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "当前商店本数。"},
        "budget": dict(_MONEY, description="当前可用余额，已含本轮收入。"),
        "upgrade_price": {"type": "integer", "minimum": 0, "maximum": 13,
                          "description": "当前面板升一本价格。缺省给各档价格下的条件，不从轮数猜。"},
        "target": {"type": "integer", "minimum": 1, "maximum": 6, "description": "目标本数，默认六本。"},
        "deadline": dict(_ROUND, description="最迟达到目标的轮次。默认第15轮，问最快时读earliest。"),
        "by_opening": {"type": "boolean", "description": "要求目标轮开店时已达到目标本数，须在上一轮升完。"},
        "economy": {"type": "string", "enum": ["普通", "利滚利"], "description": "默认普通。利滚利需全程生效。"},
        "commitments": {"type": "array", "maxItems": 15, "description": "各轮确定的其他收支，不含升本和常规收入。",
                        "items": {"type": "object", "required": ["round_no"], "additionalProperties": False,
                                  "properties": {"round_no": _ROUND,
                                                 "spend": dict(_MONEY, description="当轮一定要支付，如买人、手刷。"),
                                                 "extra": dict(_MONEY, description="将来该轮开店前确定的额外收入。")}}},
    }},
}


def _integer(n, lo, hi, name):
    if type(n) is not int or not lo <= n <= hi:
        raise ValueError(f"{name}应为{lo}至{hi}之间的整数。")
    return n


def _carry_floor(deficit, carry):
    """Least closing balance that covers a deficit after next round's interest."""
    if deficit <= 0:
        return 0
    if carry:
        return deficit if deficit <= 5 else deficit - 1
    return None


def plan_level_route(*, round_no, level, budget, deadline=15, target=6, upgrade_price=None,
                     economy="普通", commitments=None, by_opening=False):
    _integer(round_no, 1, 15, "当前轮次")
    _integer(deadline, round_no, 15, "目标轮次")
    _integer(level, 1, 6, "当前本数")
    _integer(target, level, 6, "目标本数")
    _integer(budget, 0, 200, "手头余额")
    if type(by_opening) is not bool or economy not in ("普通", "利滚利"):
        raise ValueError("请核对开店时点和经济类型，只支持普通或全程利滚利。")
    carry = economy == "利滚利"
    config = snapshot("1.0.1")["ultimate_shop"]
    base = [0, *config["upgrade_prices"], 0]
    income = config["income"]
    fee = config["refresh_price"]
    if upgrade_price is not None:
        _integer(upgrade_price, 0, base[level], "当前面板升本价格")
    if commitments is None:
        commitments = []
    if not isinstance(commitments, list) or len(commitments) > 15:
        raise ValueError("请按轮次汇总确定的额外收支。")
    spend, extra = {}, {}
    for line in commitments:
        if not isinstance(line, dict) or line.keys() - {"round_no", "spend", "extra"}:
            raise ValueError("每轮只填轮次、其他必付金额和额外收入。")
        r = _integer(line.get("round_no"), round_no, deadline, "计划收支轮次")
        if r in spend:
            raise ValueError("同一轮的收支请合在一起。")
        spend[r] = _integer(line.get("spend", 0), 0, 200, "计划支出")
        extra[r] = _integer(line.get("extra", 0), 0, 200, "额外收入")
        if r == round_no and extra[r]:
            raise ValueError("本轮额外收入应已计入手头余额，不能再加一次。")

    last_up = deadline - int(by_opening and target > level)

    def options(r, lv, price, finish):
        # A natural row is rolled before the player's first action. Even
        # multiple levels paid together do not reroll that row.
        if r > finish and lv < target:
            return
        cost = 0
        for end in range(lv, target + 1):
            if end > lv:
                cost += price if end == lv + 1 else base[end - 1]
            quote = price if end == lv else base[end]
            if r >= finish and end != target:
                continue
            required = 0
            if r < deadline:
                need = minimum(r + 1, end, max(0, quote - 1), finish)
                if need is None:
                    continue
                required = _carry_floor(need - income[r + 1] - extra.get(r + 1, 0), carry)
                if required is None:
                    continue
            yield end, cost, quote, required, cost + spend.get(r, 0) + required

    @lru_cache(None)
    def minimum(r, lv, price, finish):
        return min((opt[-1] for opt in options(r, lv, price, finish)), default=None)

    def fastest(price, available):
        # Spending early can forfeit interest, so buying every affordable
        # level immediately does not always minimize the arrival round.
        for finish in range(round_no, last_up + 1):
            required = minimum(round_no, level, price, finish)
            if required is not None and required <= available:
                return finish, required
        raise RuntimeError("没有找到可行的升本时点。")

    def schedule(price, discretionary, finish):
        rows = []
        lv, money = level, budget
        for r in range(round_no, deadline + 1):
            opening = money
            if r == round_no:
                money -= discretionary
            choices = [opt for opt in options(r, lv, price, finish) if opt[-1] <= money]
            # At the chosen spending limit, take the highest level now that
            # still permits every later purchase. Repeat with the actual cash.
            end, cost, quote, floor, _ = choices[-1]
            money -= cost + spend.get(r, 0)
            interest = int(carry and money >= 5 and r < deadline)
            rows.append(dict(round_no=r, opening=opening, before=lv, after=end, quote=price,
                             upgrade_cost=cost, committed=spend.get(r, 0), extra=extra.get(r, 0),
                             optional=discretionary if r == round_no else 0, closing=money,
                             keep=floor, interest=interest, next_quote=max(quote - 1, 0)))
            lv, price = end, max(quote - 1, 0)
            if r < deadline:
                money = income[r + 1] + extra.get(r + 1, 0) + (money if carry else 0) + interest
        return rows

    def classify(price, detail=False):
        m = minimum(round_no, level, price, last_up)
        valid = m is not None and m <= budget
        record = dict(price=price, feasible=valid, minimum=m,
                      shortfall=None if m is None else max(0, m - budget),
                      spend_now=budget - m if valid else None)
        if not detail:
            if valid:
                earliest, rush_cost = fastest(price, budget)
                record.update(earliest=earliest, rush_spend_now=budget - rush_cost)
            return record
        possible = {o[0]: o for o in options(round_no, level, price, last_up)}
        comparisons = []
        for end in range(level, target + 1):
            option = possible.get(end)
            threshold = option[-1] if option else None
            allowed = threshold is not None and threshold <= budget
            comparisons.append(dict(after=end, feasible=allowed, minimum=threshold,
                                    shortfall=None if threshold is None else max(0, threshold - budget),
                                    spend_now=budget - threshold if allowed else None,
                                    keep=option[-2] if option else None))
        record["choices"] = comparisons
        if not valid:
            if m is None:
                record["reason"] = "后续某轮的必付金额超过那轮可用资金，普通余钱不能带过去。"
            else:
                record["reason"] = f"本轮至少需要{m}块，当前还差{m - budget}块。"
            return record
        reach, _ = fastest(price, m)
        earliest, rush_cost = fastest(price, budget)
        route = schedule(price, budget - m, reach)
        record.update(plan=route, reach=reach, earliest=earliest, rush_spend_now=budget - rush_cost,
                      paid_refreshes=(budget - m) // fee, keep=route[0]["keep"])
        if earliest < reach:
            record["rush"] = schedule(price, budget - rush_cost, earliest)
        return record

    result = dict(version="1.0.1", round_no=round_no, level=level, target=target, budget=budget,
                  deadline=deadline, by_opening=by_opening, economy=economy,
                  scope="终极模拟。按面板价，每过一轮减1，升本后下一档重置原价。"
                        "自然刷新先于升本，原排不重刷。普通余钱清零，持续利滚利全额继承且留满5多1块。"
                        "逐轮先满足已报支出，优先让这轮能多花，再尽早升本。没有额外折扣、免费刷或未报收支。"
                        "可花的钱若全用于手刷才是所列次数，不保证刷到或有空位。")
    if round_no == deadline and by_opening and target > level:
        result.update(feasible=False, reason="本轮已开店。现在升本不能改变眼前这排的刷新本数。",
                      spend_now=None, minimum=None, shortfall=None, choices=[])
    elif upgrade_price is None and target > level:
        result["prices"] = [classify(p) for p in range(base[level] + 1)]
        result["max_price"] = max((r["price"] for r in result["prices"] if r["feasible"]), default=None)
        result["price_note"] = "缺当前面板价，按可能价格分别列条件，不把轮次当成上次升本时间。"
    else:
        result.update(classify(upgrade_price or 0, True))
        if target == level and upgrade_price is None and level < 6:
            result["price"] = None
            for step in result.get("plan", []):
                step["quote"] = step["next_quote"] = None
    return result
