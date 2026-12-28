"""Clear up to two specified shop slots before the first target purchase."""
from itertools import permutations, product
from math import isclose, isfinite

from . import round_clear
from .cancellation import check_cancelled
from .level_route import _integer


_QUOTE = {k:v for k,v in round_clear.OFFER["properties"].items() if k!="hand_space"}
OFFERS = {
    "type":"object","additionalProperties":False,"required":["cards","hand_space"],
    "description":"原排有两张未持有的非目标常驻干员，算腾几格、先买谁、留手还是立刻卖回。"
                  "按原 offers、预算、routes、taken，固定本数，不合成或触发其他效果。目标购买上限不含杂牌。",
    "properties":{
        "cards":{"type":"array","minItems":2,"maxItems":2,"items":{
            "type":"object","required":["name"],"additionalProperties":False,"properties":_QUOTE}},
        "hand_space":round_clear.OFFER["properties"]["hand_space"],
        "max_clear":{"type":"integer","minimum":1,"maximum":2,"description":"最多动几张，默认两张。"},
    },
}
_SCOPE = ("按社区模型估算，普通店逐格有放回。只在现在动指定两张，每张只买一次，留手后不卖。"
          "不合成、不另腾手牌、不计额外效果。锁店过轮才补空格，手刷换整排。")


def _checkout(cards,order,cash,space):
    """Return the actual ledger, never spending the next refund in advance."""
    steps = []
    for idx,keep in order:
        card = cards[idx]
        name,cost = card["name"],card["buy_price"]
        if not space:
            return steps,f"没有空位买{name}"
        if cash<cost:
            return steps,f"买{name}还差{cost-cash}块"
        refund = 0 if keep else card["sell_price"]
        after = cash-cost+refund
        space -= keep
        steps.append(dict(name=name,keep=keep,before=cash,paid=cost,refund=refund,left=after,hand_space=space))
        cash = after
    return steps,""


def _required(cards,order,floor):
    """Minimum opening wallet for this order, before any target purchases."""
    funds = floor
    for idx,keep in reversed(order):
        card = cards[idx]
        refund = 0 if keep else card["sell_price"]
        funds = card["buy_price"] + max(0,funds-refund)
    return funds


def _label(steps):
    return "再".join(s["name"]+("留手" if s["keep"] else "卖回") for s in steps) or "不动"


def _pick(rows,field="probability"):
    choices = [row for row in rows if row["feasible"]]
    if not choices:
        return dict(feasible=False)
    best = max(t[field] for t in choices)
    # Rows are generated in order of increasing transaction count.
    return next(r for r in choices if isclose(r[field],best,rel_tol=2e-14))


def compare(store,code,banned,picks,p,group,request,freeze,solve):
    if (not isinstance(request,dict) or request.keys()-OFFERS["properties"].keys()
            or not isinstance(raw:=request.get("cards"),list) or len(raw)!=2
            or any(not isinstance(c,dict) or "name" not in c or c.keys()-_QUOTE.keys() for c in raw)):
        raise ValueError("请按原排给出两张杂牌的姓名，可另填各自买价和立即卖回金额。")
    maximum = _integer(request.get("max_clear",2),1,2,"最多动几张")
    space = request.get("hand_space")
    pool,raw_limit,original,base,requested = round_clear.prepare(store,code,banned,picks,p,group,space,solve)
    cards,prices = zip(*(round_clear.quote(pool,base,requested,c) for c in raw))
    names = [c["name"] for c in cards]
    if len(set(names))==1 and base["offers"].count(names[0])<2:
        raise ValueError("两张同名杂牌应在当前排各占一格，请核对 offers。")
    if len(set(names))==1 and cards[0]!=cards[1]:
        raise ValueError("两张同名杂牌的报价不一致，请先核对各自价格。")
    minimum = min(map(len,requested))
    cache = {}
    def trial(order):
        steps,reason = _checkout(cards,order,p.budget,space)
        if reason:
            return dict(feasible=False,reason=reason)
        room = steps[-1]["hand_space"] if steps else space
        left = steps[-1]["left"] if steps else p.budget
        limit = min(room,raw_limit)
        if limit<minimum:
            reason = f"目标需{minimum}格，只空{room}格" if room<minimum else "目标购买上限不足"
            return dict(feasible=False,reason=reason)
        # Only share a result after both orderings have independently passed checkout.
        key = tuple(sorted(order))
        if key not in cache:
            check_cancelled()
            offers = list(base["offers"])
            taken = dict(base["taken"])
            for step in steps:
                name = step["name"]
                offers.remove(name)
                if step["keep"]:
                    taken[name] = taken.get(name,0)+1
            after = dict(original,offers=offers,empty_slots=base["empty_slots"]+len(steps),purchase_limit=limit)
            result = solve(after,taken,left) if steps else base
            occupied = {n:taken.get(n,0) for n in names}
            cache[key] = round_clear.outcome(p,result,freeze,left,room,limit,occupied)
        outcome = cache[key]
        if not outcome["feasible"]:
            return outcome
        option = dict(outcome,steps=steps,count=len(order),action=_label(steps))
        if len(order)==2:
            _,why = _checkout(cards,order[::-1],p.budget,space)
            option.update(reversible=not why,reverse_reason=why)
        return option

    exact = []
    for count in range(maximum+1):
        orders = [tuple(zip(seq,holds)) for seq in permutations(range(2),count)
                  for holds in product((False,True),repeat=count)]
        rows = [trial(order) for order in orders]
        pick = dict(_pick(rows),count=count)
        if not pick["feasible"]:
            if raw_limit<minimum:
                pick["reason"] = "目标购买上限不足"
            elif space<minimum:
                pick["reason"] = f"目标需{minimum}格，只空{space}格"
            else:
                floor = p.start_need()
                need = min(_required(cards,o,floor) for o in orders if sum(keep for _,keep in o)<=space-minimum)
                if isfinite(need) and need>p.budget:
                    pick.update(reason=f"至少还差{need-p.budget}块",minimum_budget=need,shortfall=need-p.budget)
                else:
                    pick["reason"] = "后续开销或留款不足"
        elif freeze:
            other = _pick(rows,"no_lock")
            pick["without_freeze"] = dict(action=other["action"],probability=other["no_lock"],
                                           best_first=other["no_lock_first"] if other["no_lock"] else "无法按时买到",
                                           steps=other["steps"])
        exact.append(pick)
    direct = exact[0]
    one = _pick(exact[:2])
    best = _pick(exact)
    def summary(row):
        return {k:v for k,v in row.items() if k in ("feasible","count","action","best_first","probability","left")}
    decision = dict(exact=exact,direct=summary(direct),one=summary(one),base_prices=list(prices),best=best.get("count"))
    if maximum==2:
        decision["two"] = summary(best)
        if one["feasible"]:
            decision["advantage"] = max(0.,best["probability"]-one["probability"])
    if freeze and best["feasible"]:
        alt = max((r["without_freeze"] for r in exact if r["feasible"]),key=lambda r:r["probability"])
        decision["without_freeze"] = alt
    result = round_clear.conditions(base,p,requested,raw_limit)
    request = dict(cards=list(cards),hand_space=space,max_clear=maximum)
    result.update(clear_offers=request,clear_choices=decision,scope=_SCOPE,feasible=best["feasible"],
                  first=[dict(action=row["action"],probability=row["probability"]) for row in exact if row["feasible"]])
    if best["feasible"]:
        result.update(best_first=best["action"],probability=best["probability"])
    else:
        result["reason"] = "所有走法受限，请核对手牌空位、现金和留款。"
    return result

def _action(row):
    return " → ".join(s["name"]+("留手" if s["keep"] else "卖回") for s in row["steps"]) or "不动"


def _advice(d):
    if d["best"] is None:
        return "没有可行走法，请先核对现金、留款和手牌空位。"
    win = d["exact"][d["best"]]
    if not win["probability"]:
        return "现有条件下无法按时买到目标。"
    text = f"{_action(win)}，接着{win['best_first']}。"
    if win.get("reverse_reason"):
        text += "同样处理若倒过来，"+win["reverse_reason"]+"。"
    if "advantage" in d:
        gap = d["advantage"]
        text += f"比最多动一张提高{gap*100:.4g}个百分点。" if gap else "允许动两张也没有额外收益。"
    else:
        text += "按最多动一张算。"
    return text


def note(plan):
    d = plan["clear_choices"]
    text = round_clear._conditions(plan)+_advice(d)
    text += "每次先付全价，卖回后才能用这笔钱。"
    for row in d["exact"]:
        text += f"腾{row['count']}格，"
        if not row["feasible"]:
            text += row["reason"]+"。"
            continue
        text += (f"{_action(row)}，剩{row['left']}块，手牌空{row['hand_space']}格，"
                 f"店里空{row['empty_slots']}格，池内{row['total']}份，"
                 f"接着{row['best_first']}，达成率{round_clear._pct(row['probability'])}。")
    if alt:=d.get("without_freeze"):
        text += (f"禁锁时{_action(alt)}，接着{alt['best_first']}，达成率{round_clear._pct(alt['probability'])}。"
                 if alt["probability"] else "禁锁时无法按时买到目标。")
    return text+_SCOPE


def tables(plan):
    d = plan["clear_choices"]
    rows = []
    for row in d["exact"]:
        if row["feasible"]:
            body = [_action(row),row["best_first"],round_clear._pct(row["probability"])]
        else:
            body = [row["reason"],"—","—"]
        rows.append([str(row["count"]),*body])
    title = "同排两张，腾几格" if plan["allow_freeze"] else "禁锁时要腾几格"
    yield title,["腾格","现在做什么","接下来","达成率"],rows,round_clear._conditions(plan)+_advice(d)
    if d["best"] is None:
        return
    win = d["exact"][d["best"]]
    text = ""
    if alt:=d.get("without_freeze"):
        if alt["probability"]:
            text += f"禁锁时{_action(alt)}，接着{alt['best_first']}，达成率{round_clear._pct(alt['probability'])}。"
        else:
            text += "禁锁时无法按时买到目标。"
    if win["steps"]:
        ledger = [[s["name"],str(s["before"]),str(s["paid"]),str(s["refund"]) if not s["keep"] else "留手",
                   str(s["left"])] for s in win["steps"]]
        text += (f"还没买目标，手牌空{win['hand_space']}格，店里空{win['empty_slots']}格，池内{win['total']}份。"
                 "先付全价，再收卖款。")
        yield "按这个顺序买",["干员","买前","付出","卖回","余钱"],ledger,text
    else:
        ledger = [[c["name"],str(c["buy_price"]),str(c["sell_price"])] for c in plan["clear_offers"]["cards"]]
        text += "表中是单张报价。买前要有空位，先付得起全价才能卖回。"
        yield "两张各要先付多少",["干员","买价","卖回到账"],ledger,text
