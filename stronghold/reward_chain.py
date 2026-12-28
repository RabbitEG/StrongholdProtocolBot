"""Optimize normal promotion rewards, with at most one optional level-up."""
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache

from .match_pool import MATCH_FIELDS, NAMES, match_pool
from .pool_state import promotion_copies, shop_price
from .shop_budget import TOOL as BUDGET_TOOL, shop_window, validate_funds

NAME = "plan_reward_chain"
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "已知本局，买齐升精前或已看到晋升三选一，比较先升本、直接合、看到能连合再升，"
                   "给每张奖励算这条连锁拿到任一目标的概率。只算当前准备期普通晋升，无额外奖励或自选。",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["level", "targets"],
        "properties": {
            **{k: MATCH_FIELDS[k] for k in ("level", "ban_code", "banned_covenants")},
            "targets": dict(NAMES, minItems=1, description="本次晋升奖励连锁中拿到任一张即达标。"),
            "buy": {"type": "string", "description": "眼前普通店可买、买入即升精的干员。自动计入对子，与 offer 二选一。"},
            "offer": dict(NAMES, minItems=3, maxItems=3, description="眼前已翻开的普通晋升三选一，尚未选择。"),
            "pairs": dict(NAMES, maxItems=6, description="我再拿一张就会升精的所有干员，各写一次。"
                          "含 buy 最多六人。通常各有两张初始，星极只需一张。自动扣占用。"),
            "taken": dict(BUDGET_TOOL["parameters"]["properties"]["taken"],
                          description="已占用总份数，含我自己的对子，未列的对子自动扣。与 others 二选一。"),
            "others": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0},
                       "description": "除上述对子外额外占用的份数，如队友另拿两张。与 taken 二选一。"},
            "budget": {"type": "integer", "minimum": 0, "maximum": 1000000, "description": "本次可用余额，含留给买牌的钱。"},
            "upgrade_price": {"type": "integer", "minimum": 0, "maximum": 13,
                              "description": "面板当前升一本的实际价格。填了才比较升本，缺余额列条件，不猜折扣。"},
            "compare_upgrade": {"type": "boolean", "description": "玩家想比较升本但没有面板价时填 true。"
                                "按能支付升本费给条件结果，有余额时反算最多能付几块。"},
            "hand_full": {"type": "boolean", "description": "当前手牌是否已满。满手须先腾位置，无法直接领取。"},
        },
    },
}

_ZERO, _ONE = Fraction(0), Fraction(1)


def _miss(rows, wanted, count):
    """Miss a set of names in one offer. A draw excludes that entire name."""
    probability = _ONE
    for stock in rows:
        if not count:
            break
        draws = min(count, len(stock))
        count -= draws
        want = sum(n for k, n in stock.items() if k in wanted)
        if not want:
            continue
        groups = Counter(n for k, n in stock.items() if k not in wanted)
        if len(stock) - draws < sum(k in wanted for k in stock):
            return _ZERO

        @lru_cache(None)
        def avoid(pool, slots):
            misses = sum(n * amount for n, amount in pool)
            total = misses + want
            if slots == 1:
                return Fraction(misses, total)
            out = _ZERO
            for i, (n, amount) in enumerate(pool):
                if amount:
                    rest = pool[:i] + ((n, amount - 1),) + pool[i+1:]
                    out += Fraction(n * amount, total) * avoid(rest, slots - 1)
            return out

        probability *= avoid(tuple(groups.items()), draws)
    return probability


@dataclass(frozen=True)
class Path:
    hit: Fraction = _ZERO
    upgrade: Fraction = _ZERO
    first: Fraction = _ZERO
    priority: tuple = ()

    def rank(self):
        return self.hit, -self.upgrade, self.first


def _solver(stock, tiers, needs, targets, rules):
    """A remaining pair can be used once. Any other non-target ends the chain."""
    def tier(level):
        return min(level + rules["tierOffset"], rules["maxTier"])

    @lru_cache(None)
    def roll(left, level, flexible):
        by_tier = [{} for _ in range(tier(level))]
        for name, n in stock.items():
            if name in needs and name not in left:
                n -= 3 - needs[name]  # two-copy recipe also consumes three pool shares
            if n > 0 and tiers[name] <= len(by_tier):
                by_tier[tiers[name]-1][name] = n
        rows, possible = [], set()
        for row in reversed(by_tier):
            if row:
                rows.append(row)
                possible.update(row)
                if len(possible) >= rules["count"]:
                    break
        # A player sees the entire row before choosing. P(best is k) is the
        # difference between missing all better options and missing k as well.
        preferred = targets & possible
        miss = _miss(rows, preferred, rules["count"])
        hit = first = 1 - miss
        upgrade = _ZERO
        order = []
        candidates = []
        if miss:
            for name in sorted((left & possible) - targets):
                path, now = after(left - {name}, level, flexible)
                candidates.append((name, path, now))
        for name, path, now in sorted(candidates, key=lambda item: item[1].rank(), reverse=True):
            if not miss or not path.hit:
                break
            preferred = preferred | {name}
            rest = _miss(rows, preferred, rules["count"])
            if miss > rest:
                hit += (miss - rest) * path.hit
                upgrade += (miss - rest) * path.upgrade
                order.append((name, now, float(path.hit), float(path.upgrade), float(miss-rest)))
            miss = rest
        return Path(hit, upgrade, first, tuple(order))

    def after(left, level, flexible):
        direct = roll(left, level, flexible)
        if flexible:
            higher = roll(left, level+1, False)
            if higher.hit > direct.hit:
                return Path(higher.hit, _ONE, higher.first, higher.priority), True
        return direct, False

    return roll, tier


def plan_reward_chain(store=None, *, level, targets, buy=None, offer=None, pairs=None, taken=None, others=None,
                      budget=None, upgrade_price=None, compare_upgrade=False, hand_full=False,
                      ban_code=None, banned_covenants=None):
    if type(level) is not int or not 1 <= level <= 6:
        raise ValueError("请给当前本数，范围为 1 至 6。")
    if (buy is None) == (offer is None):
        raise ValueError("请给店里买了就能升精的一张，或当前晋升三选一，两者选一个起点。")
    if hand_full is not False:
        raise ValueError("手牌满时即使能合成也不能直接买或领，先腾一个常规手牌位。")
    if type(compare_upgrade) is not bool:
        raise ValueError("是否考虑升本请填布尔值。")
    validate_funds(budget, 0)
    pool = match_pool(store, ban_code, banned_covenants, 6, None)
    config = pool.data["ultimate_shop"]
    if upgrade_price is not None and (level == 6 or type(upgrade_price) is not int
                                      or not 0 <= upgrade_price <= config["upgrade_prices"][level-1]):
        raise ValueError("六本不能再升，其余请给面板当前升一级的实际价格。")
    if taken is not None and others is not None:
        raise ValueError("总占用和对子之外的额外占用只能选一种口径。")
    targets = frozenset(pool.names(targets))
    if not targets:
        raise ValueError("请至少给一位想从奖励中拿到的干员。")
    ready = set(pool.names([] if pairs is None else pairs))
    if buy is not None:
        buy, = pool.names([buy])
        if buy in targets:
            raise ValueError("买入已经能拿到目标，请另给希望通过晋升奖励拿到的干员。")
        ready.add(buy)
    else:
        offer = pool.names(offer)
        if len(offer) != config["promotion"]["count"]:
            raise ValueError("请给已展示的三个不同的晋升选项。")
    if len(ready) > 6:
        raise ValueError("一次最多计算六个再拿一张就能升精的人选，含眼前要买的。")
    rows = {r["name"]: r for r in pool.rows}
    tiers = {k: r["tier"] for k, r in rows.items()}
    for name in sorted(ready.union(offer or ())):
        if pool.blocked(rows[name]):
            raise ValueError(f"{name}本局出池，请核对禁用或额外来源。")
    if buy and tiers[buy] > level:
        raise ValueError("要买的干员高于当前本数，不能视为普通商店已展示。")
    needs = {k: promotion_copies(k, rows[k]["traits"]) - 1 for k in sorted(ready)}
    _, _, occupied = shop_window(pool, sorted(targets), others if others is not None else taken, 0)
    for name, amount in needs.items():
        if others is not None:
            occupied[name] = occupied.get(name, 0) + amount
        if occupied.setdefault(name, amount) < amount:
            raise ValueError(f"{name}的总占用至少包含你准备升精的{amount}张初始。")
    stock = {k: max(0, config["pool_copies"][str(tiers[k])] - occupied.get(k, 0))
             for k, r in rows.items() if not pool.blocked(r)}
    roll, tier = _solver(stock, tiers, needs, targets, config["promotion"])
    if offer and any(tiers[k] > tier(level) for k in offer):
        raise ValueError("选项超过当前普通晋升可出的最高阶，请核对本数或奖励来源。")
    cost = shop_price(config, buy, tiers[buy]) if buy else 0
    if budget is not None and budget < cost:
        raise ValueError(f"买{buy}至少要{cost}块，当前余额不够触发升精。")
    conditional = compare_upgrade and upgrade_price is None and level < 6
    can_upgrade = conditional or (upgrade_price is not None and (budget is None or budget >= cost + upgrade_price))
    plans = []

    def add(action, choice, path, *, pay=False, merge=True):
        price = None if pay and conditional else cost + (upgrade_price if pay else 0)
        chance = _ONE if pay else path.upgrade
        ceiling = None if chance and conditional else cost + (upgrade_price if chance else 0)
        detail = dict(action=action, choice=choice, merge=merge, upgrade_now=pay, pay_now=price, max_cost=ceiling,
                      upgrade_probability=float(chance), reward_tier=tier(level + pay) if merge else None,
                      first_reward=float(path.first), probability=float(path.hit),
                      priority=[dict(name=k, upgrade_first=up, probability=p, upgrade_probability=u,
                                     pick_probability=mass) for k,up,p,u,mass in path.priority])
        plans.append(((path.hit, choice in targets, -chance, path.first), detail))

    if buy:
        left = frozenset(ready - {buy})
        direct = roll(left, level, False)
        add("直接买，不升本", buy, direct)
        if can_upgrade:
            add("先升本再买", buy, roll(left, level+1, False), pay=True)
            delayed = roll(left, level, True)
            if delayed.upgrade:
                add("先买，看奖励再升", buy, delayed)
    else:
        for name in offer:
            if name in targets or name not in ready:
                add("直接拿", name, Path(_ONE if name in targets else _ZERO), merge=name in ready)
                continue
            left = frozenset(ready - {name})
            add("直接拿，不升本", name, roll(left, level, False))
            if can_upgrade:
                add("先升本再拿", name, roll(left, level+1, False), pay=True)
                delayed = roll(left, level, True)
                if delayed.upgrade:
                    add("先拿，下次再看", name, delayed)
    plans.sort(reverse=True, key=lambda item: item[0])
    best = plans[0][1]
    result = dict(version=pool.data["version"], mode=pool.mode, ban_code=pool.code, level=level, buy=buy,
                  offer=list(offer or ()), budget=budget, upgrade_price=upgrade_price, buy_price=cost,
                  available_for_upgrade=can_upgrade, pairs=needs, taken=occupied,
                  targets={k: dict(tier=tiers[k], copies=stock.get(k, 0), reason=pool.blocked(rows[k]) or
                                   ("" if stock.get(k) else "新抽库存已空")) for k in sorted(targets)},
                  best=best, options=[row for _, row in plans], possible=bool(plans[0][0][0]),
                  tied=[row["choice"] for score,row in plans if score == plans[0][0]],
                  scope="社区引擎推算。普通晋升，拿到任一目标即停，同概率优先眼前目标、少升本、再看首排。"
                        "同排按余量抽不同人，不足降阶补，已展示仍可领。每次须有手牌空位，"
                        "未列按满库存。不含自选、额外奖励、其他人中途买卖和额外收支。")
    if conditional:
        result["available_for_upgrade"] = None
        if budget is not None:
            result["max_affordable_upgrade"] = budget - cost
            result["limit"] = f"未给面板价。升本费不超过{budget-cost}块才够，超过时看不升本方案。"
        else:
            result["limit"] = f"未给余额和面板价。升本路线须在留出{cost}块后还能支付升本费。"
    elif upgrade_price is None and level < 6:
        result["limit"] = "未给升本现价，只算维持当前本数。"
    elif upgrade_price is not None and not can_upgrade:
        result["limit"] = f"升本并完成这次操作要{cost+upgrade_price}块，现有{budget}块不够。"
    elif budget is None and (cost or upgrade_price):
        result["limit"] = "未给余额，各条路线以能付清所列费用为前提。"
    if best["priority"] and not best["upgrade_now"] and best["upgrade_probability"]:
        # Only list reachable steps at which the player might still pay. The
        # remaining set identifies a state even if several merge orders reach it.
        seen = set()
        steps = []
        def follow(left, used):
            if left in seen:
                return
            seen.add(left)
            path = roll(left, level, True)
            if path.upgrade:
                steps.append(dict(already_merged=sorted(used), choices=[
                    dict(name=k, upgrade_first=now) for k,now,*_ in path.priority]))
                for k,now,_,later,_ in path.priority:
                    if later and not now:
                        follow(left - {k}, used | {k})
        follow(frozenset(ready - {best["choice"]}), {best["choice"]})
        result["upgrade_steps"] = steps
    return result
