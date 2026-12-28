"""Buying one of several substitutes in a known Ultimate Simulation shop."""
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from math import expm1, fsum, isclose, log1p

from .match_pool import MATCH_FIELDS, NAMES, match_pool
from .pool_state import shop_price

NAME = "plan_shop_budget"
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "已知本局禁用，固定本数刷新普通商店，备选任意买到一张就停。算手上的钱有多大把握、"
                   "达到指定概率最少准备多少钱。按剩余份数合并目标，同排可重复，先扣刷新费再留买价。"
                   "若最想买其中几人，给 preferred，算前几排只追首选再收替补还能达标。"
                   "不用于多张集齐、升级、晋升奖励或特殊刷新。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["alternatives", "level"],
        "properties": {
            **MATCH_FIELDS,
            "level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "刷新时的固定商店本数。"},
            "alternatives": dict(NAMES, minItems=1, description="任一张即可。可直接填 plan_lineup 的 last_card_choices。"),
            "preferred": dict(NAMES, minItems=1, description="首选名单。alternatives 列全体，含首选及替补。须给可花预算。"),
            "offers": dict(NAMES, description="仅配合 preferred。当前排已亮出的相关选项，去重。省略按当前排没有目标算。"),
            "budget": {"type": "integer", "minimum": 0, "maximum": 1000000,
                       "description": "从下一排起，买牌和刷新合计可花的钱。省略时只反求预算。"},
            "free_refreshes": {"type": "integer", "minimum": 0, "maximum": 10000,
                               "description": "手中还可免费刷几整排，默认零。不包含已看到的当前排。"},
            "confidence": {"type": "number", "exclusiveMinimum": 0, "maximum": 1,
                           "description": "至少买到任意一名的目标概率，默认 0.8。"},
            "taken": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0},
                      "description": "各干员已占用的普通份数总和，含自己和队友，精锐一般占三份。自选只计自己。"
                                     "可含非目标，未列按满库存。仅展示没买的不扣。"},
        },
    },
}


def _hit(groups, total, slots):
    """Each (rows, weight) refers to the event of missing all eligible copies."""
    if not total or not groups or not any(weight for _, weight in groups):
        return 0.0
    if any(weight == total and rows for rows, weight in groups):
        return 1.0
    return -expm1(sum(rows * slots * log1p(-weight / total) for rows, weight in groups))


def _reaches(groups, total, slots, goal):
    if not total or not groups:
        return False
    if goal == 1:
        return any(weight == total and rows for rows, weight in groups)
    probability = _hit(groups, total, slots)
    if probability == 1 or not isclose(probability, goal, rel_tol=1e-14):
        return probability >= goal
    # Resolve ties against the exact decimal goal, including an exact guarantee.
    miss = Fraction(1)
    for rows, weight in groups:
        miss *= Fraction(total - weight, total) ** (rows * slots)
    return 1 - miss >= Fraction(str(goal))


@dataclass(frozen=True)
class Window:
    total: int
    by_price: Counter
    slots: int
    fee: int
    free: int

    def phases(self, funds):
        # After each price becomes unaffordable only cheaper targets still count.
        start = 0
        for price in sorted(self.by_price, reverse=True):
            if funds < price:
                continue
            end = self.free + (funds - price) // self.fee
            if end > start:
                weight = sum(count for p, count in self.by_price.items() if p <= price)
                yield start + 1, end, price, weight
                start = end

    def chance(self, funds):
        groups = [(end-start+1, weight) for start, end, _, weight in self.phases(funds)]
        return _hit(groups, self.total, self.slots)

    def reaches(self, funds, goal):
        groups = [(end-start+1, weight) for start, end, _, weight in self.phases(funds)]
        return _reaches(groups, self.total, self.slots, goal)

    def threshold(self, goal):
        if not self.by_price or (goal == 1 and self.by_price.total() != self.total):
            return None
        low, high = 0, max(self.by_price)
        while not self.reaches(high, goal):
            high *= 2
        while low + 1 < high:
            mid = (low + high) // 2
            if self.reaches(mid, goal):
                high = mid
            else:
                low = mid
        return dict(budget=high, probability=self.chance(high), previous_probability=self.chance(high-1),
                    paid_refreshes=(high-min(self.by_price)) // self.fee)

    def spend(self, funds, goal):
        rows = self.free + funds // self.fee
        seen = _hit([(rows, self.by_price.total())], self.total, self.slots) if rows else 0.0
        phases = []
        for start, end, price, weight in self.phases(funds):
            phases.append(dict(first=start, last=end, highest_price=price, copies=weight,
                               per_row=_hit([(1, weight)], self.total, self.slots)))
        return dict(budget=funds, buy_probability=self.chance(funds), meets_goal=self.reaches(funds, goal),
                    useful_rows=phases[-1]["last"] if phases else 0, phases=phases,
                    rows_if_spend_all=rows, see_if_spend_all=seen)


def _priority(window, funds, details, preferred, offers, goal):
    """Find the latest feasible stopping row without scanning every roll."""
    if not preferred or not set(preferred) < details.keys():
        raise ValueError("请把首选和替补都列进 alternatives，preferred 只列其中的首选。")
    if len(offers) > window.slots or any(n not in details or not details[n]["copies"] for n in offers):
        raise ValueError("本排只列选项里实际亮出、仍有库存且本数允许的人选，每人只列一次。")
    phases = []
    for start, end, price, weight in window.phases(funds):
        main = sum(details[n]["copies"] for n in preferred if details[n]["price"] <= price)
        phases.append((start, end, main, weight))
    last = max((end for _, end, _, _ in phases), default=0)
    last_main = max((end for _, end, main, _ in phases if main), default=0)
    total, slots = window.total, window.slots

    def outcome(k):
        groups = []
        primary, other = [], []
        possible = {"miss"}
        survival = 1.0
        for first, end, main, any_target in phases:
            # Consecutive rows with identical eligibility form a geometric series.
            before = max(0, min(end, k) - first + 1)
            for length, weight in ((before, main), (end - first + 1 - before, any_target)):
                if not length or not weight:
                    continue
                groups.append((length, weight))
                # Float underflow is not a guarantee, even after a million rolls.
                if "miss" in possible:
                    if main:
                        possible.add("preferred")
                    if weight > main:
                        possible.add("backup")
                    if weight == total:
                        possible.remove("miss")
                # The event "only backup" excludes rows containing both categories.
                no_primary, no_target = (total - main) ** slots, (total - weight) ** slots
                any_count = total ** slots - no_target
                mass = survival * _hit([(length, weight)], total, slots)
                primary.append(mass * ((total ** slots - no_primary) / any_count))
                other.append(mass * ((no_primary - no_target) / any_count))
                survival *= ((total - weight) / total) ** (slots * length)
        return dict(only_first=k, accept_from=k+1 if k < last else None,
                    preferred=min(1.0, fsum(primary)), backup=min(1.0, fsum(other)), miss=survival,
                    bought=_hit(groups, total, slots), certain="miss" not in possible, possible=sorted(possible),
                    meets_goal=_reaches(groups, total, slots, goal))

    immediate = outcome(0)
    exclusive = outcome(last)
    limit = selected = extra = None
    if immediate["meets_goal"]:
        # Passing a backup never increases the probability of getting either kind.
        lo, hi = 0, last + 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if outcome(mid)["meets_goal"]:
                lo = mid
            else:
                hi = mid
        limit = outcome(lo)
        if lo < last:
            extra = outcome(lo+1)
        # Accepting backups on the last chance for a favourite costs no primary hits.
        selected = outcome(min(lo, max(0, last_main - 1)))

    live = [n for n in offers if details[n]["price"] <= funds]
    main_now = [n for n in live if n in preferred]
    backup_now = [n for n in live if n not in preferred]
    if main_now:
        action = "买首选"
    elif backup_now and (not selected or not last_main):
        action = "买替补"
    elif selected:
        action = "继续刷"
    else:
        action = "达不到目标"
    return dict(preferred=list(preferred), backups=[n for n in details if n not in preferred],
                offers=list(offers), preferred_now=main_now, backup_now=backup_now, action=action,
                last_preferred=last_main, last_useful=last, immediate=immediate, exclusive=exclusive,
                limit=limit, one_more=extra, recommended=selected,
                scope="排数从下一次刷新起。当前已亮出的牌单列，买下就结束。以下概率均按放弃本排再刷。"
                      "前 only_first 排只收首选，之后首选优先、没有买得起的首选才拿替补。"
                      "limit 是仍达标时最多只追几排，recommended 在最后一次能买首选时也收替补，不降低首选机会。"
                      "只比较先追后收的一次切换。多人同排只买一人，不卖、不锁店、不升本。")


def validate_funds(budget, free_refreshes):
    if budget is not None and (type(budget) is not int or not 0 <= budget <= 1000000):
        raise ValueError("刷新和买牌的总预算请填 0 至 1000000 的整数。")
    if type(free_refreshes) is not int or not 0 <= free_refreshes <= 10000:
        raise ValueError("免费刷新请填 0 至 10000 的整数。")


def shop_window(pool, alternatives, taken, free_refreshes, *, allow_empty=False):
    config = pool.data["ultimate_shop"]
    targets = pool.names(alternatives)
    if not targets and not allow_empty:
        raise ValueError("请至少给一位要买的干员。")
    taken = {} if taken is None else taken
    if not isinstance(taken, dict) or any(type(v) is not int or v < 0 for v in taken.values()):
        raise ValueError("已占用请按干员名填写非负整数份数。")
    occupied = dict(zip(pool.names(list(taken)), taken.values(), strict=True))
    details = {}
    total = 0
    by_price = Counter()
    for row in pool.rows:
        if "shop_copies" in row:
            raise ValueError("快照含干员专属库存，需先核实抽取权重。")
        name, tier = row["name"], str(row["tier"])
        cost, cap = shop_price(config, name, tier), config["pool_copies"][tier]
        count = occupied.get(name, 0)
        reason = pool.blocked(row)
        if reason == "本局出池" and count:
            raise ValueError(f"{name}本局出池，不能从普通库存扣除。若为额外赠送且未占池，请略去。")
        left = 0 if reason else max(0, cap - count)
        total += left
        if name in targets:
            if left:
                by_price[cost] += left
            details[name] = dict(tier=row["tier"], price=cost, copies=left, taken=count,
                                 reason=reason or ("" if left else "库存已空"))
    window = Window(total, by_price, config["slots"][str(pool.level)], config["refresh_price"], free_refreshes)
    if not window.fee:
        raise ValueError("暂不支持不限次数的免费刷新。")
    return window, {name: details[name] for name in targets}, occupied


def plan_shop_budget(store=None, *, alternatives, level, ban_code=None, banned_covenants=None, picks=None,
                     budget=None, free_refreshes=0, confidence=.8, taken=None, preferred=None, offers=None):
    validate_funds(budget, free_refreshes)
    if preferred is not None and budget is None:
        raise ValueError("先追首选再收替补，请给本轮能花的刷新和买牌总预算。")
    if offers is not None and preferred is None:
        raise ValueError("要比较本排拿替补和继续追首选，请同时列出 preferred 首选。")
    if type(confidence) not in (int, float) or not 0 < confidence <= 1:
        raise ValueError("目标概率应大于 0 且不超过 1，八成填 0.8。")
    pool = match_pool(store, ban_code, banned_covenants, level, picks)
    window, details, occupied = shop_window(pool, alternatives, taken, free_refreshes)
    total, by_price = window.total, window.by_price
    result = dict(version=pool.data["version"], mode=pool.mode, ban_code=pool.code, level=level,
                  picks=pool.picks, taken=occupied, alternatives=details, eligible_copies=total,
                  target_copies=by_price.total(), slots=window.slots, refresh_price=window.fee,
                  free_refreshes=free_refreshes, confidence=confidence, threshold=window.threshold(confidence),
                  next_row_seen=_hit([(1, by_price.total())], total, window.slots),
                  cheapest_price=min(by_price, default=None),
                  scope="社区引擎估算。从下一排起，先用免费刷新。普通整排逐格按剩余份数有放回抽取，"
                        "能买到任一目标即停。未列占用视为满库存，自选只算本人。固定本数和库存，不计折扣、"
                        "特殊刷新、升本或额外收入。只看不买的概率按把钱全用来刷新另算。")
    if budget is not None:
        result["current"] = window.spend(budget, confidence)
    if preferred is not None:
        result["priority"] = _priority(window, budget, details, pool.names(preferred),
                                       pool.names(offers) if offers is not None else (), confidence)
        result["scope"] += "current 和 threshold 是从第一排就收替补的对照。先追首选再放宽看 priority。"
    if not by_price:
        result["reason"] = "没有可刷到的目标，请核对本数、禁用和已占库存。"
    elif result["threshold"] is None:
        result["reason"] = "普通商店仍有非目标，有限次刷新无法保证买到。"
    return result
