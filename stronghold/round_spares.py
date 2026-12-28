"""Adaptive sale of two different hand cards during a single player's hunt."""
from functools import cache
from math import fsum, isclose, nextafter
from typing import NamedTuple

from . import round_sale
from .cancellation import check_cancelled
from .level_route import _integer
from .probability import display_probability


SPARES = {
    "type":"array","minItems":2,"maxItems":2,"items":round_sale.SPARE,
    "description":"同一玩家的两张不同名非目标闲牌，手牌有空。逐张给卖前形态和价格。"
                  "按来牌决定何时卖哪一张。预算不含卖价，taken含本人持牌。不能和spare同用。",
}
MAX_SALES = {"type":"integer","minimum":1,"maximum":2,
             "description":"只用于spares。两张中全程最多卖几张。默认2，也比较最多卖1张。"}
SCOPE = ("普通商店按社区模型逐格有放回。手牌有空，不合成，不计其他效果。"
         "每张最多卖一次，卖价立即到账，回池只影响新格。达成率相同时优先少卖。行动也相同时先卖便宜的。")


def prepare(pool,p,raw,limit,taken,group):
    if not isinstance(raw,list) or len(raw)!=2:
        raise ValueError("请列两张不同名的闲牌，只有一张时请用 spare。")
    maximum = 2 if limit is None else _integer(limit,1,2,"最多卖出张数")
    cards = []
    for item in raw:
        card,taken = round_sale.prepare(pool,p,item,taken,group)
        if cards and card["name"]==cards[0]["name"]:
            raise ValueError("两张闲牌要不同名，不能重复计算一张牌的卖价。")
        cards.append(card)
    return (cards,maximum),taken


def labels(cards):
    return (("never","都不卖"),("first","只许卖"+cards[0]["name"]),("second","只许卖"+cards[1]["name"]),
            ("one","最多卖一张"),("two","两张都可卖"))


class Outcome(NamedTuple):
    probability: float
    distribution: tuple

    @property
    def count(self):
        _,left,right,both = self.distribution
        return fsum((left,right,2*both))


class Pick(NamedTuple):
    move: object
    new: int
    result: Outcome
    proceeds: int


def _better(a,b):
    x,y = a.result,b.result
    if x.probability!=y.probability and (min(x.probability,y.probability)==0 or max(x.probability,y.probability)==1
            or not isclose(x.probability,y.probability,rel_tol=2e-14)):
        return x.probability>y.probability
    if not isclose(x.count,y.count,rel_tol=2e-14):
        return x.count<y.count
    def rank(pick):
        m = pick.move
        return (m.action=="买齐",-pick.new.bit_count(),m.action in ("收手","过轮"),m.action=="锁店",
                m.action=="买",m.action=="手刷",-m.buy.bit_count(),-pick.proceeds,m.after.money)
    return rank(a)>rank(b)


def optimize(pair,start,visible,holes,actions,reveal,label):
    cards,maximum = pair
    # The bitmask of sales already made travels independently of cash resets.
    # Permission 3 allows either card once, 4 also allows a second sale.
    menu = ((0,), (0,1), (0,2), (0,1,2), (0,1,2,3))
    names = [[c["name"] for i,c in enumerate(cards) if mask & (1<<i)] for mask in range(4)]
    added = [sum(c["visible_added"] for i,c in enumerate(cards) if mask & (1<<i)) for mask in range(4)]
    quotes = [(0,a,b,a+b) for a,b in zip(cards[0]["prices"],cards[1]["prices"])]
    visits = 0

    def remaining(permit,new):
        if not new:
            return permit
        return 3 ^ new if permit==4 else 0

    @cache
    def draw(state,keep,fresh,sold,permit):
        outcomes = []
        for weight,nxt,row,empty in reveal(state,keep,fresh,added[sold]):
            if weight:
                outcomes.append((weight,best(nxt,row,empty,sold,permit).result))
        total = fsum(w for w,_ in outcomes)
        def mean(values):
            if all(x==1 for x in values):
                return 1.
            return min(nextafter(1.,0.),fsum(x*w for x,(w,_) in zip(values,outcomes))/total)
        win = mean([v.probability for _,v in outcomes])
        return Outcome(win,tuple(mean([v.distribution[i] for _,v in outcomes]) for i in range(4)))

    def evaluate(m,sold,permit):
        if m.action in ("买齐","收手"):
            return Outcome(float(m.action=="买齐"),tuple(float(sold==i) for i in range(4)))
        if m.action in ("手刷","过轮","锁店"):
            return draw(m.after,m.visible,m.fresh,sold,permit)
        return best(m.after,m.visible,m.empty,sold,permit).result

    @cache
    def best(state,row,empty,sold,permit):
        nonlocal visits
        visits += 1
        if visits%256==0:
            check_cancelled()
        if visits>150000:
            raise ValueError("两张闲牌的分支太多，请减少候选、轮数或每轮手刷次数。")
        choice = None
        for new in menu[permit]:
            funds = state.money+quotes[state.turn-start.turn][new]
            updated = state._replace(money=funds) if new else state
            for move in actions(updated,row,empty,defer=True):
                pick = Pick(move,new,evaluate(move,sold|new,remaining(permit,new)),funds-state.money)
                if choice is None or _better(pick,choice):
                    choice = pick
        return choice

    def describe(pick):
        if not pick.result.probability:
            return "无法按时补齐"
        m = pick.move
        action = ("买"+"和".join(label(m.buy))) if m.buy else m.action
        return ("卖"+"和".join(names[pick.new])+"再" if pick.new else "")+action

    def pack(pick):
        none,left,right,both = pick.result.distribution
        return dict(action=describe(pick),sell_now=names[pick.new],probability=pick.result.probability,
                    expected_sold=pick.result.count,keep_both=none,
                    sell_only={cards[0]["name"]:left,cards[1]["name"]:right},sell_both=both)

    def inspect(permit):
        # Follow misses. Show the alternative next step for each new single
        # name, after paying for this step and returning only cards sold so far.
        state,row,empty,sold = start,visible,holes,0
        path = []
        while True:
            pick = best(state,row,empty,sold,permit)
            m = pick.move
            entry = dict(round_no=state.turn,cash=state.money,free=state.free,cap=state.cap,
                         held=label(state.held),visible=label(row),sold=names[sold],sell_now=names[pick.new],
                         proceeds=quotes[state.turn-start.turn][pick.new],action=describe(pick),
                         probability=pick.result.probability)
            path.append(entry)
            if not pick.result.probability or m.action=="买齐":
                break
            sold |= pick.new
            permit = remaining(permit,pick.new)
            if m.action=="买":
                state,row,empty = m.after,m.visible,m.empty
                continue
            fallback = None
            singles = []
            pairs = []
            for w,nxt,seen,left in reveal(m.after,m.visible,m.fresh,added[sold]):
                if not w:
                    continue
                if seen==m.visible:
                    fallback = nxt,seen,left
                elif (seen & ~m.visible).bit_count()==1:
                    alternative = best(nxt,seen,left,sold,permit)
                    singles.append(dict(name=label(seen & ~m.visible)[0],action=describe(alternative),
                                        probability=alternative.result.probability))
                elif (seen & ~m.visible).bit_count()==2:
                    pairs.append((nxt,seen,left))
            if len(pairs)==1:
                nxt,seen,left = pairs[0]
                alternative = best(nxt,seen,left,sold,permit)
                entry["together"] = dict(names=label(seen & ~m.visible),action=describe(alternative),
                                         probability=alternative.result.probability)
            entry.update(next_round=m.after.turn,after=m.after.money,fresh=m.fresh,
                         singles=sorted(singles,key=lambda item:item["name"]))
            if not fallback:
                break
            state,row,empty = fallback
        return path

    try:
        options = {}
        rows = []
        for permit,(key,title) in enumerate(labels(cards)[:3+maximum]):
            opt = pack(best(start,visible,holes,0,permit))
            options[key] = opt
            rows.append(dict(action=title,probability=opt["probability"]))
        choice = "one" if maximum==1 else "two"
        options["chosen"] = choice
        chosen = options[choice]
        options["path"] = inspect(2+maximum) if chosen["probability"] else []
        if maximum==2:
            options["extra_chance"] = max(0.,chosen["probability"]-options["one"]["probability"])
        return dict(feasible=True,probability=chosen["probability"],best_first=chosen["action"],
                    sale_options=options,first=rows)
    except RecursionError as exc:
        raise ValueError("两张闲牌的可刷次数过多，请缩短期限或明确限刷。") from exc
    finally:
        best.cache_clear()
        draw.cache_clear()


def _lead(plan):
    d = plan["sale_options"]
    if plan["max_sales"]==1:
        return "两张至少留一张，只在这个限制内选。"
    gap = d["extra_chance"]*100
    if not gap:
        return "允许卖第二张也不会提高达成率。"
    size = f"{gap:.2f}" if gap>=.005 else "不足0.01"
    return f"允许卖第二张，达成率提高{size}个百分点。"


def _facts(plan):
    r,end = plan["round_no"],plan["deadline"]
    goals = "或".join("和".join(group) for group in plan.get("requested_routes",plan["routes"]))
    text = f"第{r}轮有{plan['budget']}块，最晚第{end}轮买到{goals}。"
    if end==r+1:
        text += f"下轮到账{plan['credits'][str(end)]}块。"
    if plan["offers"]:
        text += "当前有"+"、".join(plan["offers"])+"。"
    if plan["empty_slots"]:
        text += f"原排空{plan['empty_slots']}格。"
    if not plan["allow_freeze"]:
        text += "全程禁锁。"
    for card in plan["spares"]:
        prices = card["prices"]
        quote = str(prices[0]) if len(set(prices))==1 else "、".join(map(str,prices))
        text += ("精锐" if card["elite"] else "初始")+card["name"]+f"卖{quote}块，卖前总占{card['occupied']}份。"
    if plan.get("unavailable"):
        text += "、".join(n+"（"+why+"）" for n,why in plan["unavailable"].items())+"。"
    return text


def _distribution(pick):
    only = "，".join(f"只卖{n} {display_probability(p)}" for n,p in pick["sell_only"].items())
    return f"两张都留{display_probability(pick['keep_both'])}，{only}，都卖{display_probability(pick['sell_both'])}。"


def note(plan):
    d = plan["sale_options"]
    chosen = d[d["chosen"]]
    text = _facts(plan)+plan["best_first"]+"。"+_lead(plan)
    text += "，".join(title+display_probability(d[k]["probability"]) for k,title in labels(plan["spares"]) if k in d)+"。"
    text += f"平均卖{chosen['expected_sold']:.2f}张。"+_distribution(chosen)
    if no := plan.get("without_freeze"):
        text += f"禁锁时达成率{display_probability(no['probability'])}，{no['best_first']}。"
    for row in d["path"][:7]:
        text += f"第{row['round_no']}轮剩{row['cash']}块，{row['action']}。"
        if row.get("singles"):
            text += "，".join("新格只出"+item["name"]+"就"+item["action"] for item in row["singles"][:3])+"。"
            if pair:=row.get("together"):
                text += "、".join(pair["names"])+"同出就"+pair["action"]+"。"
            if row is not d["path"][-1]:
                text += "未出新目标才继续。"
    return text+SCOPE


def tables(plan):
    d = plan["sale_options"]
    no = plan.get("without_freeze")
    name_a,name_b = [c["name"] for c in plan["spares"]]
    rows,details = [],[]
    for k,title in labels(plan["spares"]):
        if k not in d:
            continue
        pick = d[k]
        step = pick["action"].replace("卖"+name_a+"和"+name_b+"再","卖两张再")
        row = [title,step,display_probability(pick["probability"]),f"{pick['expected_sold']:.2f}"]
        if no:
            row.append(display_probability(no["sale_options"][k]["probability"]))
        rows.append(row)
        details.append([title,*map(display_probability,(pick["keep_both"],pick["sell_only"][name_a],
                                                        pick["sell_only"][name_b],pick["sell_both"]))])
    headers = ["可卖范围","首步","达成率","平均卖出"]+(["禁锁时"] if no else [])
    desc = _lead(plan)+_facts(plan)
    desc += "平均卖出按张数计。"
    if no:
        desc += "末列为禁锁时的达成率，其他列按可锁算。"
    yield "两张闲牌先卖谁 · "+plan["best_first"],headers,rows,desc
    joint = [(i,r) for i,r in enumerate(d["path"],1) if r.get("together")]
    names = {item["name"] for _,row in joint for item in row["singles"]}
    same = sorted(n for n in names if all(
        any(s["name"]==n and s["action"]==r["together"]["action"] for s in r["singles"]) for _,r in joint))
    hint = ""
    if joint:
        hint = ("两人同出时按只出"+same[0]+"一栏走。" if same else "两人同出的行动见完整表。")
    yield from round_sale.steps(d["path"],hint+_distribution(d[d["chosen"]])+SCOPE)
    if not same:
        for start in range(0,len(joint),7):
            together = [[str(i),str(r["next_round"]),"、".join(r["together"]["names"]),r["together"]["action"]]
                        for i,r in joint[start:start+7]]
            yield "两人同出怎么办",["做完第几步","轮次","新格同出","下一步"],together,"步数接“看牌再定”，只看这次新格出现的两位目标。"
    note = "从现在算到买齐或收手，按最终卖掉的牌统计，各行合计约为100%。"
    if no:
        note += "按可锁店计算。"
    note += "卖出后本级池增加的份数为"+"、".join(
        f"{c['name']}{c['visible_added']}份" for c in plan["spares"])+"。原排不重抽。"
    yield "最终卖掉了谁",["可卖范围","都留","只卖"+name_a,"只卖"+name_b,"都卖"],details,note
