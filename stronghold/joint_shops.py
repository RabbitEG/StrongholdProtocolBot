"""Two successive ordinary shopping turns against the same remaining stock."""
from dataclasses import dataclass, replace
from math import fsum, isclose

from .joint_display import OFFERS, display_routes, stock_from_remaining
from . import joint_relay
from .joint_sales import SPARE, sale_routes
from .match_pool import MATCH_FIELDS, NAMES, match_pool
from .shop_budget import TOOL as BUDGET_TOOL, Window, _hit, shop_window, validate_funds


NAME = "plan_joint_shops"
_FUND_FIELDS = BUDGET_TOOL["parameters"]["properties"]
_PLAYER = {
    "type": "object", "additionalProperties": False, "required": ["level", "budget", "alternatives"],
    "properties": {
        **{k: _FUND_FIELDS[k] for k in ("level", "budget", "free_refreshes")},
        "spare": SPARE, "offers": OFFERS,
        "one_away": dict(NAMES, minItems=1, maxItems=4,
                         description="本人在追精锐、再来一张就能合的目标，通常已拿两张，星极一张。自动计入占用。"
                                     "启用时双方各至多四个目标，预算含卖价加免费次数最多120。"),
        "alternatives": dict(NAMES, minItems=1, maxItems=16, description="任意买一张就停。同排能买多张时，先按列出的顺序选。"),
    },
}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "已知整局，比较两人共池时谁先刷、同排先拿谁更容易都买到。两人分别有固定本数、预算和替补名单。"
                   "默认前一人买完下一人才开始刷。填当前排 offers 可保留原排，比较先买、等队友刷和拿替补。"
                   "另可各给一张待售手牌 spare 比较卖牌时机。两人合计能刷几次给 shared_refreshes。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["a", "b"],
        "properties": {
            **joint_relay.FIELDS,
            "a": dict(_PLAYER, description="甲，通常是提问者。"),
            "b": dict(_PLAYER, description="乙，通常是队友。"),
            "remaining": dict(_FUND_FIELDS["taken"], description="已知池里还剩几份直接填，按人给可刷新份数。同名不再填 taken。卖牌时库存为零请给实际占用。"),
            "taken": dict(_FUND_FIELDS["taken"], description="出发前全队已占用的常驻份数，含对子和待售手牌。没列的按只占已声明的份数。两人本次要买的不提前扣。"),
            **{k: MATCH_FIELDS[k] for k in ("ban_code", "banned_covenants")},
        },
    },
}


@dataclass(frozen=True)
class Buyer:
    level: int
    budget: int
    window: Window
    targets: dict

    def chance(self):
        return self.window.chance(self.budget)

    def after_purchase(self, name, tier):
        """The first player bought a single common copy, not the whole row."""
        if tier > self.level:
            return self.chance()
        weights = self.window.by_price.copy()
        if name in self.targets:
            price = self.targets[name]["price"]
            weights[price] -= 1
            if not weights[price]:
                del weights[price]
        return replace(self.window, total=self.window.total-1, by_price=weights).chance(self.budget)

    def purchases(self, priority):
        result = dict.fromkeys(priority, 0.0)
        survival = 1.0
        w = self.window
        for start, end, price, weight in w.phases(self.budget):
            # Within a phase, on the first successful row the distribution
            # among names is the same as on one row conditioned on a hit.
            row_hit = _hit([(1, weight)], w.total, w.slots)
            phase_hit = _hit([(end-start+1, weight)], w.total, w.slots)
            scale = survival * phase_hit / row_hit
            previous = 0.0
            cumulative = 0
            for name in priority:
                card = self.targets[name]
                if card["price"] <= price and card["copies"]:
                    cumulative += card["copies"]
                    current = _hit([(1, cumulative)], w.total, w.slots)
                    result[name] += scale * (current-previous)
                    previous = current
            survival *= 1-phase_hit
        return result

    def summary(self):
        return dict(level=self.level, budget=self.budget, free_refreshes=self.window.free, slots=self.window.slots,
                    eligible_copies=self.window.total, alternatives=self.targets, alone=self.chance())


def _order(first, second):
    # Conditional on any affordable row, taking the displayed name with
    # the largest P(second succeeds | name bought) maximizes joint success.
    # No later decision by the first buyer remains, so this ranking is static.
    can_spend = first.budget - (0 if first.window.free else first.window.fee)
    after = {name: second.after_purchase(name, card["tier"])
             for name, card in first.targets.items() if card["copies"] and card["price"] <= can_spend}
    priority = list(after)
    best = sorted(priority, key=after.get, reverse=True)
    original = first.purchases(priority)
    optimized = first.purchases(best)
    first_hit = first.chance()
    second_only = (1-first_hit) * second.chance()
    both = fsum(optimized[n] * after[n] for n in best)
    baseline = fsum(original[n] * after[n] for n in priority)
    both = min(first_hit, max(0., both))
    return dict(first_buys=first_hit, second_buys=both+second_only,
                both_buy=both, first_only=first_hit-both, second_only=second_only,
                neither=(1-first_hit)*(1-second.chance()), given_priority=priority,
                both_given_priority=min(first_hit, baseline), same_row_priority=best,
                both_gain_pp=max(0., (both-baseline)*100),
                by_purchase={n: dict(second_if_taken=after[n], first_given_priority=original[n],
                                     first_with_best_ties=optimized[n]) for n in priority})


def _buyer(pool, values, taken):
    if not isinstance(values, dict) or not {"level", "budget", "alternatives"} <= values.keys() <= _PLAYER["properties"].keys():
        raise ValueError("请分别给两人填本数、总预算和备选干员。只支持常驻共享池。")
    level, budget = values["level"], values["budget"]
    free = values.get("free_refreshes", 0)
    if type(level) is not int or not 1 <= level <= 6 or budget is None:
        raise ValueError("每人都需要 1 至 6 的本数和非负整数预算。")
    validate_funds(budget, free)
    window, details, occupied = shop_window(replace(pool, level=level), values["alternatives"], taken, free)
    if len(details) > 16:
        raise ValueError("每人最多比较十六位替补。")
    return Buyer(level, budget, window, details), occupied


def plan_joint_shops(store=None, *, a, b, ban_code=None, banned_covenants=None, taken=None, remaining=None,
                     shared_refreshes=None, missed=None):
    pool = match_pool(store, ban_code, banned_covenants, 6, None)
    if remaining is not None:
        selling = any(isinstance(p,dict) and "spare" in p for p in (a,b))
        taken, stock = stock_from_remaining(pool,taken,remaining,selling)
    result = _compare(pool, a, b, taken, shared_refreshes, missed)
    if remaining is not None:
        result["reported_remaining"] = stock
        if 0 in stock.values():
            result["scope"] += "已报剩余零份的干员按至少占满计，不能据此确定超出的份数。"
    return result


def _compare(pool, a, b, taken, shared_refreshes, missed):
    left, occupied = _buyer(pool, a, taken)
    right, _ = _buyer(pool, b, taken)
    if shared_refreshes is not None:
        if any(k in p for k in ("offers", "spare", "one_away") for p in (a, b)):
            raise ValueError("共用次数只算从下一排起各买一张，不合算当前亮牌、卖牌或合成。")
        return joint_relay.compare(pool, left, right, occupied, shared_refreshes, missed)
    if missed is not None:
        raise ValueError("扣除双方已刷空的排数时，请给两人最初合计的刷新上限。")
    if "offers" in a or "offers" in b:
        return display_routes(pool, {"a":a,"b":b}, occupied, _buyer)
    if any(k in player for k in ("spare", "one_away") for player in (a,b)):
        return sale_routes(pool, {"a": a, "b": b}, occupied, _buyer)
    orders = {"a": _order(left, right), "b": _order(right, left)}
    pa, pb = (o["both_buy"] for o in orders.values())
    best = "tie" if isclose(pa, pb, abs_tol=1e-14, rel_tol=1e-12) else "a" if pa > pb else "b"
    return dict(version=pool.data["version"], mode=pool.mode, ban_code=pool.code, taken=occupied,
                a=left.summary(), b=right.summary(), first=orders, prefer_first=best,
                gap_pp=abs(pa-pb)*100 if best != "tie" else 0.,
                scope="社区引擎估算。甲乙各从下一整排开始，先用各自免费刷新，看到买得起的备选就买一张并停。"
                      "先手结束再轮到后手，只扣实际购买的一份。比较双方都买到，允许同排优先拿对队友更有利的牌。"
                      "不含自选、当前已展示牌、交替刷新、卖出、折扣和额外收入。未列占用按满库存。")
