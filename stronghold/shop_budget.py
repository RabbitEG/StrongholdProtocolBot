"""Buying one of several substitutes in a known Ultimate Simulation shop."""
from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from math import expm1, fsum, inf, isclose, log1p

from .match_pool import MATCH_FIELDS, NAMES, match_pool
from .pool_state import shop_price

NAME = "plan_shop_budget"
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "已知本局禁用，固定本数刷新普通商店，备选任意买到一张就停。算手上的钱有多大把握、"
                   "达到指定概率最少准备多少钱。按剩余份数合并目标，同排可重复，先扣刷新费再留买价。"
                   "若最想买其中几人，给 preferred，算前几排只追首选再收替补还能达标。有限次手刷时填 max_refreshes。"
                   "问从下一排起最少还得接受哪几位替补，用 minimum_backups。"
                   "不用于多张集齐、升级、晋升奖励或特殊刷新。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["alternatives", "level"],
        "properties": {
            **MATCH_FIELDS,
            "level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "刷新时的固定商店本数。"},
            "alternatives": dict(NAMES, minItems=1, description="任一张即可。可直接填 plan_lineup 的 last_card_choices。"),
            "preferred": dict(NAMES, minItems=1, description="首选名单。alternatives 列全体，含首选及替补。须给可花预算。"),
            "minimum_backups": {"type": "boolean", "description": "保留全部 preferred，求放过本排后达到目标概率最少还须接受哪些人。须给总预算。"},
            "offers": dict(NAMES, description="仅配合 preferred。当前排已亮出的相关选项，去重。省略按当前排没有目标算。"),
            "budget": {"type": "integer", "minimum": 0, "maximum": 1000000,
                       "description": "从下一排起，刷新和买牌共用的钱。填 reserve 时这里给扣留款前的余额。省略时只反求预算。"},
            "reserve": {"type": "integer", "minimum": 0, "maximum": 1000000,
                        "description": "留给其他用途的钱。若 budget 已经扣除了留款，就省略。买价不算留款。"},
            "free_refreshes": {"type": "integer", "minimum": 0, "maximum": 10000,
                               "description": "手中还可免费刷几整排，默认零。不包含已看到的当前排。"},
            "max_refreshes": {"type": "integer", "minimum": 0, "maximum": 1000000,
                              "description": "从下一排起还能手刷的总次数上限，免费和付费合计。0 表示不能刷，不含当前已亮出的牌。仅限制付费时须先加上免刷次数。"},
            "purchase_prices": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 60},
                                "description": "玩家给出的目标单价，按干员名填写。门槛和当前预算同价，未给用原价。"},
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
    max_refreshes: int | None = None

    def phases(self, funds):
        # After each price becomes unaffordable only cheaper targets still count.
        start = 0
        for price in sorted(self.by_price, reverse=True):
            if funds < price:
                continue
            end = self.free + (funds - price) // self.fee
            if self.max_refreshes is not None:
                end = min(end,self.max_refreshes)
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

    def minimum_rows(self, goal, funds=None):
        """Minimum manual refreshes with the given wallet, or with unlimited cash."""
        if not self.by_price or (goal==1 and self.by_price.total()!=self.total):
            return None
        def enough(n):
            if funds is None:
                return _reaches([(n,self.by_price.total())],self.total,self.slots,goal)
            return replace(self,max_refreshes=n).reaches(funds,goal)
        low,high = 0,1
        if funds is not None:
            high = self.free + funds//self.fee
            if not enough(high):
                return None
        else:
            while not enough(high):
                high *= 2
        while low+1<high:
            mid = (low+high)//2
            if enough(mid):
                high = mid
            else:
                low = mid
        return high

    def refresh_bounds(self, funds, goal):
        """Separate the cap alone from the first affordable threshold on this wallet."""
        cap = self.max_refreshes
        least = self.minimum_rows(goal)
        ceiling = _hit([(cap,self.by_price.total())],self.total,self.slots) if cap else 0.0
        bounds = dict(ceiling=ceiling, minimum_rows=least)
        if least is not None:
            bounds["budget_at_minimum"] = replace(self,max_refreshes=least).threshold(goal)["budget"]
        if funds is not None:
            bounds["rows_on_budget"] = self.minimum_rows(goal,funds)
            bounds["one_more_cash"] = self.chance(funds+1)
            bounds["one_more_free"] = replace(self,free=self.free+1).chance(funds)
            bounds["one_more_roll"] = replace(self,max_refreshes=cap+1).chance(funds)
        return bounds

    def threshold(self, goal):
        if not self.by_price or (goal == 1 and self.by_price.total() != self.total):
            return None
        # A quoted zero price and free refreshes can make a zero budget sufficient.
        low, high = -1, max(1, max(self.by_price))
        if self.max_refreshes is not None:
            high = max(self.by_price)+max(0,self.max_refreshes-self.free)*self.fee
            if not self.reaches(high,goal):
                return None
        else:
            while not self.reaches(high, goal):
                high *= 2
        while low + 1 < high:
            mid = (low + high) // 2
            if self.reaches(mid, goal):
                high = mid
            else:
                low = mid
        paid = (high-min(self.by_price)) // self.fee
        if self.max_refreshes is not None:
            paid = min(paid,max(0,self.max_refreshes-self.free))
        return dict(budget=high, probability=self.chance(high), previous_probability=self.chance(high-1) if high else None,
                    paid_refreshes=paid)

    def spend(self, funds, goal):
        rows = self.free + funds // self.fee
        if self.max_refreshes is not None:
            rows = min(rows,self.max_refreshes)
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


def _shortlist(window, funds, details, preferred, goal):
    """Keep all favourites. Minimize distinct additional names for future rows."""
    main = set(preferred)
    events = []
    for name,item in details.items():
        if item["copies"] and item["price"]<=funds:
            end = window.free+(funds-item["price"])//window.fee
            if window.max_refreshes is not None:
                end = min(end,window.max_refreshes)
            if end:
                events.append((end,item["copies"],name))
    # Starting with the latest affordable rows, a picked name remains payable
    # on every earlier row. Only its weight matters for the remaining prefix.
    events.sort(key=lambda t:(-t[0],-t[1],t[2]))
    n = len(events)
    remaining = [0]*(n+1)
    for i in reversed(range(n)):
        remaining[i] = remaining[i+1]+int(events[i][2] not in main)

    def evaluate(names):
        accept = main.union(names)
        weights = Counter()
        for name in accept:
            item = details[name]
            if item["copies"]:
                weights[item["price"]] += item["copies"]
        trial = replace(window,by_price=weights)
        return dict(backups=sorted(names),probability=trial.chance(funds),
                    meets_goal=trial.reaches(funds,goal),certain=trial.reaches(funds,1))

    only = evaluate(())
    maximum = window.chance(funds)
    result = dict(minimum=None,maximum=maximum,preferred_only=only,one_fewer=None,choices=[],more=False)
    if only["meets_goal"]:
        return dict(result,minimum=0,choices=[only])
    if not window.reaches(funds,goal):
        return result

    @lru_cache(None)
    def best(i,need,weight):
        """Maximize success by minimizing log miss for one fixed size."""
        if i==n:
            return 0.,()
        end,copies,name = events[i]
        rows = end-(events[i+1][0] if i+1<n else 0)
        def branch(use):
            w = weight+copies if use else weight
            extra = use and name not in main
            score,tail = best(i+1,need-int(extra),w)
            if rows:
                score += rows*log1p(-w/window.total) if w<window.total else -inf
            return score,((name,)+tail if extra else tail)
        if name in main or need==remaining[i]:
            return branch(True)
        if not need:
            return branch(False)
        return min(branch(True),branch(False))

    lo,hi = 0,remaining[0]
    while lo+1<hi:
        k = (lo+hi)//2
        if evaluate(best(0,k,0)[1])["meets_goal"]:
            hi = k
        else:
            lo = k
    result.update(minimum=hi,one_fewer=evaluate(best(0,lo,0)[1]))

    def eligible(i,need,weight,picked):
        # A branch is impossible if even its best completion misses the goal.
        top = evaluate(picked+best(i,need,weight)[1])
        if not top["meets_goal"]:
            return
        if not need or need==remaining[i]:
            yield top
            return
        _,copies,name = events[i]
        if name in main:
            yield from eligible(i+1,need,weight+copies,picked)
        else:
            yield from eligible(i+1,need-1,weight+copies,picked+(name,))
            yield from eligible(i+1,need,weight,picked)

    # Keep the best witness even if a large pool gives too many equal-size lists.
    winner = evaluate(best(0,hi,0)[1])
    choices = [winner]
    for row in eligible(0,hi,0,()):
        if row["backups"]==winner["backups"]:
            continue
        if len(choices)>=128:
            result["more"] = True
            break
        choices.append(row)
    result["choices"] = sorted(choices,key=lambda r:(-r["probability"],r["backups"]))
    best.cache_clear()
    return result


def validate_funds(budget, free_refreshes):
    if budget is not None and (type(budget) is not int or not 0 <= budget <= 1000000):
        raise ValueError("刷新和买牌的总预算请填 0 至 1000000 的整数。")
    if type(free_refreshes) is not int or not 0 <= free_refreshes <= 10000:
        raise ValueError("免费刷新请填 0 至 10000 的整数。")


def quoted_prices(pool, targets, prices):
    if prices is None:
        return {}
    if not isinstance(prices, dict) or not all(type(v) is int and 0 <= v <= 60 for v in prices.values()):
        raise ValueError("请按目标干员姓名给出固定买价，每人零至六十块整数。")
    quotes = dict(zip(pool.names(list(prices)), prices.values(), strict=True))
    if not quotes.keys() <= set(targets):
        raise ValueError("只能给补位目标指定买价。")
    return quotes


def shop_window(pool, alternatives, taken, free_refreshes, *, allow_empty=False, purchase_prices=None):
    config = pool.data["ultimate_shop"]
    targets = pool.names(alternatives)
    if not targets and not allow_empty:
        raise ValueError("请至少给一位要买的干员。")
    quoted = quoted_prices(pool, targets, purchase_prices)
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
            base = cost
            cost = quoted.get(name, base)
            if left:
                by_price[cost] += left
            details[name] = dict(tier=row["tier"], price=cost, copies=left, taken=count,
                                 reason=reason or ("" if left else "库存已空"))
            if name in quoted:
                details[name]["base_price"] = base
    window = Window(total, by_price, config["slots"][str(pool.level)], config["refresh_price"], free_refreshes)
    if not window.fee:
        raise ValueError("暂不支持不限次数的免费刷新。")
    return window, {name: details[name] for name in targets}, occupied


def plan_shop_budget(store=None, *, alternatives, level, ban_code=None, banned_covenants=None, picks=None,
                     budget=None, free_refreshes=0, confidence=.8, taken=None, preferred=None, offers=None,
                     purchase_prices=None, reserve=0, max_refreshes=None, minimum_backups=False):
    validate_funds(budget, free_refreshes)
    if max_refreshes is not None and (type(max_refreshes) is not int or not 0<=max_refreshes<=1000000):
        raise ValueError("剩余手刷上限应为 0 至 1000000 的整数，免费和付费合计。")
    if type(reserve) is not int or not 0 <= reserve <= 1000000:
        raise ValueError("留款请填 0 至 1000000 的整数。")
    cash = budget
    if budget is not None:
        if reserve > budget:
            raise ValueError(f"手上只有{budget}块，连留款{reserve}块都不够。")
        budget -= reserve
    if type(minimum_backups) is not bool or minimum_backups and not preferred:
        raise ValueError("minimum_backups 请用布尔值。求最少替补时须给 preferred 首选和完整候选名单。")
    if preferred is not None and budget is None:
        raise ValueError("先追首选再收替补，请给本轮能花的刷新和买牌总预算。")
    if offers is not None and preferred is None:
        raise ValueError("要比较本排拿替补和继续追首选，请同时列出 preferred 首选。")
    if type(confidence) not in (int, float) or not 0 < confidence <= 1:
        raise ValueError("目标概率应大于 0 且不超过 1，八成填 0.8。")
    pool = match_pool(store, ban_code, banned_covenants, level, picks)
    window, details, occupied = shop_window(pool, alternatives, taken, free_refreshes, purchase_prices=purchase_prices)
    if max_refreshes is not None:
        window = replace(window,max_refreshes=max_refreshes)
    total, by_price = window.total, window.by_price
    result = dict(version=pool.data["version"], mode=pool.mode, ban_code=pool.code, level=level,
                  picks=pool.picks, taken=occupied, alternatives=details, eligible_copies=total,
                  target_copies=by_price.total(), slots=window.slots, refresh_price=window.fee,
                  free_refreshes=free_refreshes, confidence=confidence, threshold=window.threshold(confidence),
                  next_row_seen=0.0 if max_refreshes==0 else _hit([(1, by_price.total())], total, window.slots),
                  cheapest_price=min(by_price, default=None),
                  scope="社区引擎估算。从下一排起，先用免费刷新。普通整排逐格按剩余份数有放回抽取，"
                        "能买到任一目标即停。未列占用视为满库存，自选只算本人。固定本数和库存，不计折扣、"
                        "特殊刷新、升本或额外收入。只看不买的概率按把钱全用来刷新另算。")
    if max_refreshes is not None:
        result["max_refreshes"] = max_refreshes
        result["refresh_bounds"] = window.refresh_bounds(budget,confidence)
        result["scope"] += ("max_refreshes从下一排起算，免费和付费都占次数。放弃当前排后，从第一排就接受替补，"
                            "ceiling是有足够钱时限次内的最高买到率。minimum_rows为不缺钱时至少要几次，"
                            "budget_at_minimum是恰好这些次数下的最低可花预算。rows_on_budget为本预算至少需几次，"
                            "空值表示次数不限也不够。one_more_cash、one_more_free、one_more_roll只改一项，"
                            "各加一块、一次免费或一次手刷上限。threshold仍按当前上限算。")
    if reserve:
        result["wallet"] = dict(cash=cash,reserve=reserve,available=budget)
        if result["threshold"]:
            result["threshold"]["cash_required"] = result["threshold"]["budget"] + reserve
        result["scope"] += "当前可花预算与过线预算都已扣除留款，手头需要的总钱数看cash_required。"
    if purchase_prices:
        result["purchase_prices"] = {n: row["price"] for n, row in details.items() if "base_price" in row}
        result["scope"] += "按题设单价核算支付和最低预算，不另扣原价，不改变库存与出现率。"
    if budget is not None:
        result["current"] = window.spend(budget, confidence)
    if preferred is not None:
        result["priority"] = _priority(window, budget, details, pool.names(preferred),
                                       pool.names(offers) if offers is not None else (), confidence)
        result["scope"] += "current 和 threshold 是从第一排就收替补的对照。先追首选再放宽看 priority。"
        if minimum_backups:
            result["shortlist"] = _shortlist(window,budget,details,result["priority"]["preferred"],confidence)
            result["scope"] += ("shortlist 从下一排起接受首选加同一行替补，买到任一位就停。minimum 为空表示全收也不够。"
                                "one_fewer 是少一人时的最高买到率。choices 按概率列最少人数的达标名单，more 为真时仅展示部分。")
    if not by_price:
        result["reason"] = "没有可刷到的目标，请核对本数、禁用和已占库存。"
    elif max_refreshes==0:
        result["reason"] = "这轮不能再手刷。"
    elif result["threshold"] is None:
        if max_refreshes is not None and result["refresh_bounds"]["minimum_rows"] is not None:
            result["reason"] = "剩余手刷次数不够，单加预算也过不了线。"
        else:
            result["reason"] = "普通商店仍有非目标，有限次刷新无法保证买到。"
    return result
