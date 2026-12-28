"""Combine a currently visible promotion pick with the visible regular shop."""
from collections import Counter
from itertools import combinations, permutations

from .cancellation import check_cancelled
from .gear_recovery import _GIFTS
from .pool_state import promotion_copies, shop_price, snapshot
from .sale_plan import HAND

NAME = "plan_reward_buys"
_CASH = {"type": "integer", "minimum": 0, "maximum": 200}
_SPACE = {"type": "integer", "minimum": 0, "maximum": HAND}
_NAMES = {"type": "array", "items": {"type": "string"}}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "眼前晋升三选一与普通商店一起拿牌。在手牌空位和留钱限制下，算怎样拿齐全部目标或合出指定精锐。"
                   "比较每个开局操作、免费领谁、是否需要先买第三张腾格。只用眼前两排，不需禁用，不猜后续奖励。",
    "parameters": {"type": "object", "additionalProperties": False,
                   "required": ["reward", "shop", "free_slots"], "properties": {
        "reward": dict(_NAMES, minItems=3, maxItems=3, uniqueItems=True,
                       description="当前已翻开的普通晋升三选一，三个名字按顺序。"),
        "shop": dict(_NAMES, minItems=1, maxItems=5,
                     description="同一排商店已亮的未买人选，按给出顺序。同名两格要写两次。"),
        "prices": {"type":"array", "minItems":1, "maxItems":5, "items":_CASH,
                   "description":"可选，和 shop 各格一一对应的实际买价。省略用普通价格。"},
        "held": dict(_NAMES, maxItems=18, description="相关同名初始总数，含场上和手牌。真理对子写两次真理，不含精锐。"),
        "targets": dict(_NAMES, maxItems=6, description="还要再拿的每一张，各写一次。要两张锏就重复写锏。"),
        "promote": dict(_NAMES, maxItems=6, uniqueItems=True, description="必须新合出精锐的干员。与 targets 至少报一项。"),
        "free_slots": dict(_SPACE, description="当前干员手牌空几格，满手填0。"),
        "keep_slots": dict(_SPACE, description="操作完还要留几个干员手牌空格，默认0。"),
        "budget": dict(_CASH, description="现有余额，含要留的钱。不给只算最少要几块。"),
        "reserve": dict(_CASH, description="最后至少保留几块。"),
        "level": {"type":"integer","minimum":1,"maximum":6,"description":"给出当前本数时检查阶数上限及店格。"},
    }},
}


def _read(a):
    props = TOOL["parameters"]["properties"]
    if a.keys()-props.keys() or not {"reward","shop","free_slots"} <= a.keys():
        raise ValueError("请给当前晋升三选一、已亮商店和干员手牌空格。")
    data = snapshot("1.0.1")
    cfg = data["ultimate_shop"]
    tiers = {u["name"]:u["tier"] for u in data["operators"] if not u["special"]}
    for key in ("reward","shop","held","targets","promote"):
        seq = a.get(key,[])
        spec = props[key]
        if (not isinstance(seq,list) or not spec.get("minItems",0) <= len(seq) <= spec["maxItems"]
                or not all(isinstance(n,str) and n in tiers for n in seq)
                or spec.get("uniqueItems") and len(set(seq)) != len(seq)):
            raise ValueError("请按实际张数列常驻干员。奖励为三个不同人，商店至多五格，可重复。")
    for key in ("budget","reserve","level","free_slots","keep_slots"):
        if key in a and (type(a[key]) is not int or not props[key]["minimum"] <= a[key] <= props[key]["maximum"]):
            raise ValueError("请核对本数、余额和保留数。干员手牌共十格。")
    if a.get("reserve",0) > a.get("budget",200):
        raise ValueError("要留的钱不能超过已有余额。")
    reward, shop = a["reward"], a["shop"]
    if "level" in a:
        level = a["level"]
        tier = min(cfg["promotion"]["maxTier"], level+cfg["promotion"]["tierOffset"])
        if (len(shop)>cfg["slots"][str(level)] or any(tiers[n]>level for n in shop)
                or any(tiers[n]>tier for n in reward)):
            raise ValueError("请核对本数、这排可买的格数和已翻开的普通晋升奖励。")
    prices = a.get("prices",[shop_price(cfg,n,tiers[n]) for n in shop])
    if (not isinstance(prices,list) or len(prices)!=len(shop)
            or not all(type(p) is int and 0 <= p <= 200 for p in prices)):
        raise ValueError("请按商店给出顺序逐一报实际买价，或全部省略用普通价。")
    held = Counter(a.get("held",[]))
    if (any(count >= promotion_copies(n) for n,count in held.items())
            or sum(held.values())-min(len(held),8) > HAND-a["free_slots"]):
        raise ValueError("请只列未合成的初始干员。每人最多一张在场，星极两张就会合成。")
    need = Counter(a.get("targets",[]))
    for n in a.get("promote",[]):
        need[n] = max(need[n],promotion_copies(n)-held[n])
    if not need:
        raise ValueError("请给要再拿的干员或要合出的精锐。")
    return reward, shop, prices, held, need


def _row(source, i, n, cost):
    return (source,i+1,n,cost)


def _orders(reward, shop, prices, held, need, keep):
    # Visible shop slots are independent resources, even for identical names.
    # Each offer may be taken once. Additional offers are still hidden.
    cards = [_row("买入",i,n,prices[i]) for i,n in enumerate(shop)]
    rewards = [_row("领取",i,n,0) for i,n in enumerate(reward)]
    for size in range(len(cards)+1):
        for paid in combinations(cards,size):
            check_cancelled()
            for pick in [None,*rewards]:
                actions = (*paid,pick) if pick else paid
                if need - Counter(x[2] for x in actions):
                    continue
                cost = sum(x[3] for x in paid)
                for order in permutations(actions):
                    delta = required = 0
                    normal = held.copy()
                    steps = []
                    for action,slot,n,price in order:
                        # Both actions check for a vacant hand slot BEFORE merging.
                        required = max(required,1-delta)
                        normal[n] += 1
                        merged = normal[n] == promotion_copies(n)
                        if merged:
                            normal[n] = 0
                            delta += promotion_copies(n)-2
                        else:
                            delta -= 1
                        steps.append((action,slot,n,price,merged,delta))
                    required = max(required,keep-delta)
                    yield cost,required,delta,steps

def _score(order):
    cost,required,delta,steps = order
    return (cost,len(steps),-delta,required,tuple(-step[5] for step in steps),
            tuple(step[0]!="领取" for step in steps))


def _detail(order, free, budget):
    cost,required,delta,steps = order
    start = max(free,required)
    reward = None
    gains,elite,actions = [],[],[]
    for action,slot,n,price,merged,change in steps:
        if action == "领取":
            reward = n
        gains.append(n)
        if merged:
            elite.append(n)
        actions.append(dict(action=action,slot=slot,name=n,price=price,merge=merged,free=start+change))
    return dict(cost=cost,required=required,free=start+delta,reward=reward,steps=actions,elite=elite,
                gifts=sorted(set(gains)&_GIFTS),balance=budget-cost if budget is not None and budget>=cost else None,
                pending=len(elite)+int(reward is None))

def plan_reward_buys(**arguments):
    reward,shop,prices,held,need = _read(arguments)
    free = arguments["free_slots"]
    keep = arguments.get("keep_slots",0)
    budget,reserve = arguments.get("budget"),arguments.get("reserve",0)
    ceiling = HAND - sum(held.values()) + min(len(held),8)

    def allowed(cost):
        return budget is None or cost+reserve <= budget

    routes = []
    for order in _orders(reward,shop,prices,held,need,keep):
        if order[1] <= ceiling:
            routes.append(order)
    routes.sort(key=_score)
    feasible = [p for p in routes if p[1]<=free and allowed(p[0])]
    best = _detail(feasible[0],free,budget) if feasible else None
    choices = []
    for action,names in (("领取",reward),("买入",shop)):
        for i,n in enumerate(names,1):
            with_start = [p for p in routes if p[3][0][:2]==(action,i)]
            current = next((p for p in with_start if p[1]<=free),None)
            cost = current[0] if current else None
            ok = cost is not None and allowed(cost)
            minimum = min((p[1] for p in with_start),default=None)
            if not free:
                why = "手牌满，连合成牌也拿不了。"
            elif not with_start:
                why = "从这格开始无法完成全部目标。"
            elif not current:
                why = f"这样开局至少要空{minimum}格。"
            elif not ok:
                why = f"还差{cost+reserve-budget}块。"
            else:
                why = ""
            choices.append(dict(action=action,slot=i,name=n,possible=ok,cost=cost,reason=why,
                                min_slots=minimum,reward=next((s[2] for s in current[3] if s[0]=="领取"),None)
                                if current else None))
    # A free choice can be viable after a purchase even if claiming it now blocks the hand.
    picks = []
    for n in reward:
        candidate = next((p for p in routes if p[1]<=free and
                          any(s[0]=="领取" and s[2]==n for s in p[3])),None)
        picks.append(dict(name=n,possible=bool(candidate and allowed(candidate[0])),
                          cost=candidate[0] if candidate else None,
                          first=candidate[3][0][0]+candidate[3][0][2] if candidate else None))
    # Cost at each larger starting capacity. Keep only actual improvements.
    alternatives = []
    limit = None
    for count in range(free,ceiling+1):
        order = next((p for p in routes if p[1]<=count),None)
        if order is None or limit is not None and order[0]>=limit:
            continue
        limit = order[0]
        if count>free or not allowed(limit):
            alternatives.append(dict(extra_slots=count-free,extra_money=max(0,limit+reserve-budget) if budget is not None else 0,
                                     plan=_detail(order,count,budget)))

    shortages = need-Counter(shop)
    reasons = []
    if not best:
        if shortages:
            missing = shortages-Counter(reward)
            if missing:
                reasons.append("两排加在一起还缺"+"、".join(missing.elements())+"。")
            if sum((shortages & Counter(reward)).values())>1:
                reasons.append("晋升三选一只能拿一个，商店补不齐其余目标。")
        if not free:
            reasons.append("手牌全满，买和领都要先腾一格。")
        if alternatives:
            first = alternatives[0]
            if first["extra_slots"] and free:
                reasons.append(f"至少要多空{first['extra_slots']}格干员手牌。")
            if first["extra_money"]:
                reasons.append(f"这条路线还差{first['extra_money']}块。")
        if not reasons:
            reasons.append("无法同时满足拿牌和最后的空格要求。")
    return dict(best=best,alternatives=alternatives,first=choices,picks=picks,reasons=reasons,
                reward=reward,shop=shop,prices=prices,held=dict(held),need=dict(need),free_slots=free,
                keep_slots=keep,budget=budget,reserve=reserve,orders=len(feasible),
                scope="本次休整，普通商店与眼前免费晋升三选一，各自按给出的顺序编号。每格只能买一次，"
                      "奖励可点稍后，一排只领一张。每一步要先有一格干员手牌，即使会立刻合成。"
                      "每人至多一张初始在场，其余在手，无暂存、同名召唤物已在手牌且不额外占格。"
                      "目标是额外获得的张数，拿到立即合成也算。先省钱，再少操作、多留空位。"
                      "新晋升奖励排在后面，不猜内容。pending 只计这排未领和新升精产生的待领奖励，"
                      "本轮休整结束会过期。gifts 提示另有装备发放，装备和退回物品需自行留格。"
                      "不刷新、不升本、不卖牌、不换上场，不含其他占格、额外收支和折扣变化。"
                      "alternatives 先满足多腾格和补钱的条件才可执行。")

