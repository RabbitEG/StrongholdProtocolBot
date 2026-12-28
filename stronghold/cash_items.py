"""Finite-horizon cash item choices with a fresh decision after each observed payout."""
from fractions import Fraction
from functools import lru_cache
from typing import NamedTuple

from .cancellation import check_cancelled
from .pool_state import snapshot

NAME = "plan_cash_items"
_BANK = "驮兽储蓄罐"
_COIN = "盟约之币"
_EVERY = "精打细算玩偶"
_ONCE = "见钱眼开玩偶"
_BOOK = "定期存折"
_CARDS = (_BANK, _COIN, _EVERY, _ONCE)
_KNOWN = (*_CARDS, *("金"+name for name in _CARDS))
_MONEY = {"type":"integer","minimum":0,"maximum":200}
TOOL = {
    "type":"function", "name":NAME, "strict":False,
    "description":"只比储蓄罐开出金额、分开与合金的分布或凑钱门槛，不给局面时只传 payout_only=true。"
                  "算实际付款则必须给 round_no、budget 和 spend，可兼顾下一轮。"
                  "储蓄罐开出几块后再决定要不要动存折、要不要拿下一只合金。"
                  "只按给定支出算资金，不推断商店出货。需要有能安全使用消耗品的空装备位。",
    "parameters":{"type":"object","additionalProperties":False,
                  "properties":{
        "payout_only":{"type":"boolean","description":"只算开罐总额和各门槛达标率，不传其余参数，不假设轮次或余额。"},
        "round_no":{"type":"integer","minimum":1,"maximum":15},
        "budget":dict(_MONEY, description="当前手头现金，已经包括本轮收入。"),
        "spend":dict(_MONEY, description="本轮还要付的总额，包括面板升本价、买牌等，不含另填的第二只罐。"),
        "next_spend":dict(_MONEY, description="同时要求下一轮能支付的金额。省略则只看本轮。"),
        "next_extra":dict(_MONEY, description="下轮已确定的其他额外收入，不含基础收入和本题未使用道具。"),
        "items":{"type":"array","items":{"type":"string","enum":list(_KNOWN)},"maxItems":5,
                 "description":"当前手里可用的经济道具。填合成后的状态。定期存折另列。"},
        "passbooks":{"type":"array","items":{"type":"integer","minimum":1,"maximum":15},"maxItems":5,
                     "description":"各本定期存折现在显示的可领取金额。"},
        "occupied":{"type":"integer","minimum":0,"maximum":5,
                    "description":"除所列道具和存折外，装备区其他不能移走的占用格数，默认0。"},
        "second_price":dict(_MONEY, description="手中有普通罐，本轮还可确定拿一只普通罐时给实际价格，免费填0，机会未确定则省略。"),
        "economy":{"type":"string","enum":["普通","利滚利"],"description":"默认普通，只有坎诺特利滚利全程生效才选利滚利。"},
    }},
}


class State(NamedTuple):
    turn: int
    cash: int
    bag: tuple
    pending: int
    offer: bool


class Choice(NamedTuple):
    action: str
    both: Fraction
    now: Fraction
    bought: Fraction
    used: Fraction
    outcomes: tuple = ()

    def rank(self):
        return self.both, self.now, -self.bought, -self.used


def _card(item, turn):
    return f"{_BOOK}（{int(item) + turn}块）" if item.isdigit() else item


def _chance(x):
    return {"fraction":str(x),"probability":float(x)}


def _valid(n, lower=0, upper=200):
    return type(n) is int and lower <= n <= upper


def _solve(start, spend, next_spend, next_income, carry, price, occupied, mode):
    """Optimize at information sets. A roll is not known when choosing the item to open."""
    zero, one = Fraction(0), Fraction(1)
    fail = Choice("无法付齐", zero, zero, zero, zero)
    final = Choice("付清本轮", one, one, zero, zero)

    def actions(s):
        turn, cash, bag, pending, offer = s
        goal = next_spend if turn else spend
        forced = offer and mode in ("分开", "合金")
        if cash >= goal and not forced:
            if turn or next_spend is None:
                yield final._replace(action="付清下轮" if turn else final.action)
                return
            left = cash - goal
            deposit = left + int(left >= 5) if carry else 0
            nxt = State(1, next_income + pending + deposit, bag, 0, False)
            child = best(nxt)
            yield Choice("付清本轮，进入下轮", child.both, one, child.bought, child.used, ((0,nxt),))
            if child.both == 1 and child.used == 0 and s != start:
                return
        if offer and cash >= price and mode != "跳过" and len(bag) + occupied < 5:
            merge = _BANK in bag
            if (merge and mode != "分开") or (not merge and mode != "合金"):
                new_bag = list(bag)
                if merge:
                    new_bag.remove(_BANK)
                new_bag.append("金" + _BANK if merge else _BANK)
                nxt = s._replace(bag=tuple(sorted(new_bag)), cash=cash-price, offer=False)
                child = best(nxt)
                label = "拿第二只合金" if merge else "拿第二只普通罐"
                yield Choice(label, child.both, child.now, one, child.used, ((0,nxt),))
        for item in dict.fromkeys(bag):
            if offer and mode == "合金" and item == _BANK:
                continue
            rest = list(bag)
            rest.remove(item)
            gold = item.startswith("金")
            name = item.removeprefix("金")
            wait, amount = 0, 1 + int(gold)
            if name == _BANK:
                gains = range(amount, 6 * amount + 1)
            elif name == _COIN:
                gains = (amount,)
            elif name in (_EVERY, _ONCE):
                if turn or (next_spend is None and not (offer and len(bag) + occupied == 5)):
                    continue
                wait = amount * (2 if name == _ONCE else 1)
                gains = (0,)
            else:
                gains = (int(item) + turn,)
            outcomes = tuple((g, State(turn, cash+g, tuple(rest), pending+wait, offer)) for g in gains)
            children = [best(n) for _,n in outcomes]
            both, now, bought, used = (sum(values, zero) / len(children) for values in
                                        zip(*(c[1:5] for c in children)))
            yield Choice(("下轮用" if turn else "用") + _card(item, turn), both, now, bought, used+1, outcomes)

    @lru_cache(None)
    def best(s):
        check_cancelled()
        return max([fail, *actions(s)], key=Choice.rank)

    def next_steps(choice):
        steps = []
        while True:
            steps.append(choice.action)
            if len(choice.outcomes) != 1:
                return steps, choice
            choice = best(choice.outcomes[0][1])

    def explain(choice):
        steps, stop = next_steps(choice)
        result = dict(first=choice.action, steps=steps, both=_chance(choice.both), now=_chance(choice.now),
                      take_second=_chance(choice.bought), mean_used=float(choice.used))
        if len(stop.outcomes) > 1:
            branches = []
            for gain,n in stop.outcomes:
                decision = best(n)
                follow, _ = next_steps(decision)
                if branches and branches[-1]["steps"] == follow and branches[-1]["both"] == _chance(decision.both):
                    branches[-1]["max"] = gain
                else:
                    branches.append(dict(min=gain,max=gain,steps=follow,both=_chance(decision.both)))
            result.update(opened=stop.action, outcomes=branches)
        return result

    picked = best(start)
    first = [dict(first=c.action,both=_chance(c.both),now=_chance(c.now)) for c in actions(start)] if mode=="择机" else []
    detail = explain(picked)
    best.cache_clear()
    return dict(mode=mode,**detail), first


def _payouts():
    """Compare gross rolls before pricing or choosing an actual purchase."""
    single = range(1, 7)
    split = [a + b for a in single for b in single]
    merged = range(2, 13)

    def stats(outcomes, n):
        return dict(exact=_chance(Fraction(outcomes.count(n), len(outcomes))),
                    at_least=_chance(Fraction(sum(v >= n for v in outcomes), len(outcomes))))

    def advantage(k):
        return Fraction(sum(x >= k for x in split),len(split)) - Fraction(sum(x >= k for x in merged),len(merged))

    return dict(payout_only=True,
                thresholds=[dict(minimum=k, split_minus_merged=float(advantage(k))) for k in merged],
                means=dict(split=sum(split)/len(split), merged=sum(merged)/len(merged)),
                rows=[dict(amount=n, split=stats(split, n), merged=stats(merged, n)) for n in merged],
                scope="只比开出的总金额，不计获取成本或格位。分开需先开第一只再拿第二只，同持两只普通罐会自动合金。"
                      "按社区引擎估算，普通单次在1至6、金罐单次在2至12的整数中等概率抽取，两次普通开罐按独立处理。"
                      "先开再拿不要求两只同时占格，不能用两只并存来估算分开的格位成本。两种开法的最低总额相同，达标概率另看各门槛。"
                      "装备资料只给范围，没有证明官服各金额等概率。权重变化未必改变均值，关于随机机制的追问须区分两次之和与单次抽取。",
                basis="社区引擎 8c3c6696，builtinMeta.js 的 equip_destory_gain_random_coin 取下限加区间内的随机整数，"
                      "rng.js 的 int(n) 将随机数乘以 n 后向下取整。分开看36个有序组合，合金看11种单次结果。")


def plan_cash_items(*, round_no=None, budget=None, spend=None, items=None, passbooks=None, next_spend=None, next_extra=0,
                    second_price=None, economy="普通", occupied=0, payout_only=False):
    if type(payout_only) is not bool:
        raise ValueError("payout_only 请填布尔值。")
    if payout_only:
        if (any(v is not None for v in (round_no,budget,spend,items,passbooks,next_spend,second_price))
                or next_extra != 0 or economy != "普通" or occupied != 0):
            raise ValueError("纯开罐分布只传 payout_only=true。要核实际支付，请另给轮次、余额和支出。")
        return _payouts()
    items = [] if items is None else items
    books = [] if passbooks is None else passbooks
    if not _valid(round_no,1,15) or not _valid(budget) or not _valid(spend) or economy not in ("普通","利滚利"):
        raise ValueError("请核对轮次、当前余额、本轮还要付的总额和经济类型。只比开罐分布请单传 payout_only=true。")
    if (not _valid(next_extra) or next_spend is None and next_extra
            or next_spend is not None and (round_no == 15 or not _valid(next_spend))):
        raise ValueError("同时算下一轮时请给下一轮要付的金额和其他确定收入，第15轮没有下一轮。")
    if (not isinstance(items,list) or not isinstance(books,list) or not _valid(occupied,0,5)
            or len(items)+len(books)+occupied>5
            or not all(i in _KNOWN for i in items) or not all(_valid(v,1,15) for v in books)):
        raise ValueError("装备区其他占用、经济道具和存折合计最多五格。定期存折另填当前显示的可领金额。")
    if any(items.count(i)>1 for i in _CARDS):
        raise ValueError("两件同名基础道具会自动合金。手上有一只普通罐、正要拿第二只时，请另给第二只的价格。")
    if second_price is not None and (not _valid(second_price) or _BANK not in items):
        raise ValueError("比较第二只罐须手里已有一只普通驮兽储蓄罐，并另给本轮确定可拿的第二只价格，免费填0。")
    income = snapshot("1.0.1")["ultimate_shop"]["income"]
    future = income[round_no+1] + next_extra if next_spend is not None else None
    start = State(0,budget,tuple(sorted([*items,*map(str,books)])),0,second_price is not None)
    opts = (start,spend,next_spend,future,economy=="利滚利",second_price,occupied)
    pick, first = _solve(*opts, "择机")
    compare = [_solve(*opts,mode)[0] for mode in ("跳过","分开","合金")] if start.offer else []
    if compare:
        ceiling = {_BANK:6, "金"+_BANK:12, _COIN:1, "金"+_COIN:2}
        possible = budget + sum(books) + sum(ceiling.get(i,0) for i in items)
        for route in compare[1:]:
            upfront = possible - (6 if route["mode"]=="合金" else 0)
            if route["mode"]=="合金" and occupied == 4:
                route["unavailable"] = "装备区已满，即使买入就会合金也得先腾一格。"
            elif upfront < second_price:
                route["unavailable"] = f"拿第二只之前最多有{upfront}块，付不起{second_price}块。"
    return dict(round_no=round_no,budget=budget,spend=spend,items=items,passbooks=books,next_spend=next_spend,
                next_extra=next_extra,next_income=future,occupied=occupied,economy=economy,second_price=second_price,
                best=pick,first_options=first,compare=compare,
                scope="普通经济余钱清零，利滚利须一直生效。默认有干员空装备位可安全使用，取第二只前装备区要有空格，未计卖牌、额外触发或未来不确定掉落。"
                      "储蓄罐按社区引擎在整数区间等概率取值，每次开罐后再决策。分开和合金要求拿第二只，付不起算该路线失败。"
                      "优先付齐所有指定支出，再保本轮、少拿第二只、少消耗道具。各步展示到下一次开罐。"
                      "第15轮按已进入隐藏计算。")
