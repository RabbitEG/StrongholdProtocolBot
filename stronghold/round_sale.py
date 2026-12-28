"""Choose when to cash in one spare hand card during a multi-round search."""
from functools import cache
from math import fsum, isclose, nextafter
from typing import NamedTuple

from .cancellation import check_cancelled
from .level_route import _integer
from .probability import display_probability
from .sale_plan import sale_price
from .shop_budget import shop_window
from .shop_finish import _routes


_CASH = {"type":"integer","minimum":0,"maximum":200}
SPARE = {
    "type":"object","required":["name"],"additionalProperties":False,
    "description":"一张可以卖的非目标常驻手牌，买人仍有空位。按来牌决定全程最多卖一次。"
                  "初始占1份，正常合成的精锐占3份，taken填卖前总占用。当前排不重抽。"
                  "用routes和固定本数，不计额外效果。budget不含卖价。",
    "properties":{
        "name":{"type":"string","description":"手牌姓名，不是待补目标或在场成员。"},
        "elite":{"type":"boolean","description":"精锐填真，默认初始。"},
        "sell_price":dict(_CASH,description="题设全程卖价，常规售价可省略。"),
        "prices":{"type":"array","minItems":1,"maxItems":15,"items":_CASH,
                  "description":"从本轮到截止轮逐轮给定的实际售价。宴和海沫跨轮必须提供，不能和sell_price同填。"},
    },
}
SCOPE = ("普通店按社区模型逐格有放回。只卖指定手牌一次，手牌有空，不合成，不计其他效果。"
         "沿用原排，卖价立即到账，回池只影响之后的新格。达成率相同时优先降低卖牌机会。")
RULES = (("never","一直不卖"),("upfront","现在就卖"),("needed","缺买价才卖"),("flex","看牌再定"))


def prepare(pool,p,spare,taken,group):
    if (not isinstance(spare,dict) or "name" not in spare or spare.keys()-SPARE["properties"].keys()
            or type(spare.get("elite",False)) is not bool):
        raise ValueError("请给一张可卖手牌的姓名、是否精锐和面板卖价。")
    if p.target!=p.level or group.get("on_gain",False) is not False:
        raise ValueError("闲牌出售对照需要固定本数，按普通店计算，请确认不计额外效果并设 on_gain=false。")
    name, = pool.names([spare["name"]])
    row = next(r for r in pool.rows if r["name"]==name)
    if row["acquisition"]!="常驻" or pool.blocked(row)=="本局出池" or name in ("伊桑","吉星"):
        raise ValueError("只比较正常占池、售出时不触发额外招募的常驻手牌。")
    routes,_ = _routes(pool,*(group.get(k) for k in ("routes","owned","targets","slots","candidates")))
    if any(name in route for route in routes) or name in pool.names(group.get("owned",[])):
        raise ValueError("不能卖掉追的目标或要保留的上阵干员。请另选一张闲牌。")
    turns = p.end-p.start+1
    elite = spare.get("elite",False)
    if "prices" in spare:
        raw = spare["prices"]
        if not isinstance(raw,list) or len(raw)!=turns or "sell_price" in spare:
            raise ValueError("请从本轮起每轮给一个卖价，不要再填固定售价。")
    elif name in ("宴","海沫") and turns>1:
        raise ValueError(f"{name}售价可能随轮次变化。请用 prices 逐轮给出题设卖价。")
    elif "sell_price" in spare:
        raw = [spare["sell_price"]]*turns
    else:
        raw = None
    prices = ([sale_price(name,elite,_integer(n,0,200,"闲牌售价")) for n in raw]
              if raw is not None else [sale_price(name,elite,None)]*turns)
    _,_,occupied = shop_window(pool,[],taken,0,allow_empty=True)
    copies = 3 if elite else 1
    used = occupied.setdefault(name,copies)
    if used<copies:
        raise ValueError(f"卖前总占用必须含这张{name}的{copies}份，不能先扣掉。")
    cap = pool.data["ultimate_shop"]["pool_copies"][str(row["tier"])]
    # If the pool has been overdrawn, returned shares first repay that deficit.
    added = max(0,cap-used+copies)-max(0,cap-used)
    return dict(name=name,elite=elite,copies=copies,prices=prices,occupied=used,
                returned=added,visible_added=added if row["tier"]<=p.level else 0),occupied


class Choice(NamedTuple):
    move: object
    sell: bool
    probability: float
    sale_rate: float


def _better(a,b):
    # Keep rare but possible wins distinct from zero and guarantees from a
    # near miss. At equal probability minimize the chance of losing the spare.
    def tied(x,y):
        return x==y or (0<x<1 and 0<y<1 and isclose(x,y,rel_tol=2e-14))
    if not tied(a.probability,b.probability):
        return a.probability>b.probability
    if not tied(a.sale_rate,b.sale_rate):
        return a.sale_rate<b.sale_rate
    def rank(c):
        m = c.move
        return (m.action=="买齐",not c.sell,m.action in ("收手","过轮"),m.action=="锁店",
                m.action=="买",m.action=="手刷",-m.buy.bit_count(),m.after.money)
    return rank(a)>rank(b)


def optimize(card,start,visible,holes,actions,reveal,label,guard):
    """Reuse ordinary shop transitions. A sale immediately precedes one move."""
    visited = 0
    def price(s):
        return card["prices"][s.turn-start.turn]

    def draws(move,sold):
        return reveal(move.after,move.visible,move.fresh,card["visible_added"] if sold else 0)

    @cache
    def draw(state,keep,fresh,policy):
        weights,success,sold = [],[],[]
        for w,nxt,row,empty in reveal(state,keep,fresh,card["visible_added"] if policy=="sold" else 0):
            c = best(nxt,row,empty,policy)
            weights.append(w)
            success.append(c.probability)
            sold.append(c.sale_rate)
        def mean(values):
            if all(x==1 for x in values):
                return 1.
            return min(nextafter(1.,0.),fsum(x*w for x,w in zip(values,weights))/fsum(weights))
        return mean(success),mean(sold)

    def evaluate(m,policy):
        if m.action in ("买齐","收手"):
            return float(m.action=="买齐"),float(policy=="sold")
        if m.action in ("手刷","过轮","锁店"):
            return draw(m.after,m.visible,m.fresh,policy)
        nxt = best(m.after,m.visible,m.empty,policy)
        return nxt.probability,nxt.sale_rate

    @cache
    def best(state,row,empty,policy):
        nonlocal visited
        visited += 1
        if visited%256==0:
            check_cancelled()
        if visited>150000:
            raise ValueError("出售分支太多，请缩小目标范围、轮数或手刷上限。")
        choice = None
        if policy!="upfront":
            for m in actions(state,row,empty,defer=True):
                candidate = Choice(m,False,*evaluate(m,policy))
                if choice is None or _better(candidate,choice):
                    choice = candidate
        if policy in ("flex","upfront","needed"):
            funded = state._replace(money=state.money+price(state))
            if policy=="needed":
                # Selling is permitted only together with a purchase which
                # could not be paid for while keeping the card.
                floor = guard(state.turn,state.level,state.quote)[0]
                for m in actions(funded,row,empty,defer=True):
                    if m.buy and m.after.money-price(state)<floor:
                        candidate = Choice(m,True,*evaluate(m,"sold"))
                        if _better(candidate,choice):
                            choice = candidate
            else:
                candidate = best(funded,row,empty,"sold")._replace(sell=True)
                if choice is None or _better(candidate,choice):
                    choice = candidate
        return choice

    def describe(c):
        action = ("买"+"和".join(label(c.move.buy))) if c.move.buy else c.move.action
        return ("卖"+card["name"]+"再" if c.sell else "")+action

    def inspect():
        state,row,empty,policy = start,visible,holes,"flex"
        rows = []
        while True:
            c = best(state,row,empty,policy)
            m = c.move
            item = dict(round_no=state.turn,cash=state.money,free=state.free,cap=state.cap,
                        sold=policy=="sold",sell_now=c.sell,price=price(state),action=describe(c),
                        probability=c.probability,visible=label(row),held=label(state.held))
            rows.append(item)
            if c.sell:
                policy = "sold"
            if m.action in ("买齐","收手"):
                break
            if m.action=="买":
                state,row,empty = m.after,m.visible,m.empty
                continue
            # Follow the no-new-target path. Never fabricate a blank row
            # when every possible draw necessarily contains a target.
            fallback = None
            shows = []
            for w,nxt,seen,left in draws(m,policy=="sold"):
                if w<=0:
                    continue
                if seen==m.visible:
                    fallback = nxt,seen,left
                elif (seen & ~m.visible).bit_count()==1:
                    pick = best(nxt,seen,left,policy)
                    shows.append(dict(name=label(seen & ~m.visible)[0],action=describe(pick),
                                      probability=pick.probability))
            item.update(next_round=m.after.turn,after=m.after.money,fresh=m.fresh,
                        singles=sorted(shows,key=lambda b:b["name"]))
            if not fallback:
                break
            state,row,empty = fallback
        return rows

    try:
        result = {}
        for policy,_ in RULES:
            c = best(start,visible,holes,policy)
            result[policy] = dict(probability=c.probability,sale_rate=c.sale_rate,
                                  action=describe(c) if c.probability else "无法按时补齐",sell_now=c.sell)
        result["path"] = inspect() if result["flex"]["probability"] else []
        return result
    except RecursionError as exc:
        raise ValueError("本次可刷次数过多，请缩短期限或给出每轮手刷上限。") from exc
    finally:
        best.cache_clear()
        draw.cache_clear()


def _conditions(plan):
    card = plan["spare"]
    prices = card["prices"]
    quote = str(prices[0]) if len(set(prices))==1 else "、".join(map(str,prices))
    who = ("精锐" if card["elite"] else "初始")+card["name"]
    turn,end = plan["round_no"],plan["deadline"]
    goals = "或".join("和".join(g) for g in plan.get("requested_routes",plan["routes"]))
    text = f"第{turn}轮有{plan['budget']}块，最晚第{end}轮买到{goals}。"
    if end==turn+1:
        text += f"下轮到账{plan['credits'][str(end)]}块。"
    text += (f"{who}卖价{quote}块，卖前总占{card['occupied']}份。"
             f"卖后本级池增加{card['visible_added']}份，眼前这排不变。")
    if plan.get("unavailable"):
        text += "、".join(n+"（"+why+"）" for n,why in plan["unavailable"].items())+"。"
    if plan.get("offers"):
        text += "眼前有"+"、".join(plan["offers"])+"。"
    if plan["empty_slots"]:
        text += f"原排空{plan['empty_slots']}格。"
    if not plan["allow_freeze"]:
        text += "全程禁锁。"
    return text


def note(plan):
    d = plan["sale_strategy"]
    text = _conditions(plan)+plan["best_first"]+"。"
    text += "，".join(title+display_probability(d[key]["probability"]) for key,title in RULES)+"。"
    text += f"看牌再定的卖出率是{display_probability(d['flex']['sale_rate'])}。"
    if no := plan.get("without_freeze"):
        text += f"禁锁时达成率{display_probability(no['probability'])}，{no['best_first']}。"
    if plan["probability"]:
        for row in d["path"][:8]:
            text += f"第{row['round_no']}轮剩{row['cash']}块，{row['action']}。"
            if row.get("singles"):
                text += "新格"+ "，".join("只出"+s["name"]+"就"+s["action"] for s in row["singles"][:3])+"。"
            if "fresh" in row:
                text += "没出新目标则往下走。" if row is not d["path"][-1] else ""
            if row["sell_now"]:
                break
    return text+SCOPE


def tables(plan):
    d = plan["sale_strategy"]
    no = plan.get("without_freeze")
    first = []
    for key,title in RULES:
        pick = d[key]
        row = [title,pick["action"] if pick["probability"] else "达不成",
               display_probability(pick["probability"]),display_probability(pick["sale_rate"])]
        if no:
            row.append(display_probability(no["sale_strategy"][key]["probability"]))
        first.append(row)
    headers = ["卖法","第一步","可锁达成率" if no else "达成率","卖出率"]+(["禁锁达成率"] if no else [])
    desc = _conditions(plan)+"卖出率指到截止前实际卖掉这张牌的概率。"
    if no:
        desc += "首步和卖出率按可锁算。"
    yield plan["spare"]["name"]+"何时卖 · "+plan["best_first"],headers,first,desc
    yield from steps(d["path"],SCOPE)


def steps(path,scope):
    if not path or (len(path)==1 and not path[0].get("singles")):
        return
    targets = sorted({s["name"] for row in path for s in row.get("singles",[])})
    for start in range(0,len(path),7):
        for pos in range(0,max(1,len(targets)),2):
            names = targets[pos:pos+2]
            headers = ["轮次","手头","先做什么"]+["只出"+name for name in names]
            rows = []
            for row in path[start:start+7]:
                actions = {s["name"]:s["action"] for s in row.get("singles",[])}
                cash = str(row["cash"])+"块"
                if row["free"]:
                    cash += f"·{row['free']}免刷"
                rows.append([str(row["round_no"]),cash,row["action"]]+[actions.get(n,"—") for n in names])
            desc = "按表从上往下走。"
            if names:
                desc += "右栏指做完这步以后，新格只出该目标。没出新目标就看下一行。"
            if len(path)>7 or len(targets)>2:
                desc += "其他步骤或来牌见完整表。"
            yield ("看牌再定" if start==pos==0 else f"看牌再定 · 第{start+1}步起"),headers,rows,desc+scope
