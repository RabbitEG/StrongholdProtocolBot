"""Choose the next grant after this turn's actions, before the next shop is drawn."""
from collections import defaultdict
from functools import cache
from math import fsum, isclose
from typing import NamedTuple

from .cancellation import check_cancelled
from .round_timing import _chance, _pct, _points


CHOICE = {"type":"object","additionalProperties":False,"required":["cash","free"],
          "description":"明确下轮额外现金或免刷二选一，比较现在选和本轮买完、锁店后，下轮开店前再选。"
                        "两个数均填增量，不能并领。要求必须现在决定时填 timing=now。原收入、免刷照填。",
          "properties":{"cash":{"type":"integer","minimum":1,"maximum":200},
                        "free":{"type":"integer","minimum":1,"maximum":200},
                        "timing":{"enum":["now","after"]}}}
SCOPE = ("按题设二选一。现金在下轮先付前到账，免刷不能抵购价，仍占手刷次数。"
         "可等本轮买完、锁店决定后再选，但不能先看下轮新格。每种预选各自优化本轮走法。"
         "先比截止成组率，相同时再比本轮成组率、少付费、少手刷。逐格有放回，购入扣池。")


def prepare(plan,config,limits,caps,choice):
    from .round_funding import next_trials

    if (not isinstance(choice,dict) or set(choice)-{"cash","free","timing"}
            or not {"cash","free"}<=choice.keys() or choice.get("timing","after") not in ("now","after")):
        raise ValueError("下轮二选一请分别给额外现金 cash 和免刷次数 free，时点只接受 now 或 after。")
    money,vouchers = next_trials(plan,config,limits,caps,{k:choice[k] for k in ("cash","free")})
    bound = {r:max(money[2][r],vouchers[2][r]) for r in limits}
    terms = dict(choice)
    if terms.get("timing")=="after":
        terms.pop("timing")
    return terms,money[1],vouchers[1],bound


class Flow(NamedTuple):
    hit: float
    miss: float
    early: float
    paid: float
    free: float


def _compare(x,y,only_probability=False):
    first = (-x.miss,-y.miss) if min(x.hit,y.hit)>.5 else (x.hit,y.hit)
    pairs = (first,) if only_probability else (first,(x.early,y.early),(y.paid,x.paid),(y.free,x.free))
    for a,b in pairs:
        if not isclose(a,b,rel_tol=2e-14):
            return 1 if a>b else -1
    return 0


def _pick(x,y):
    if y is None:
        return "cash"
    return {1:"cash",-1:"free",0:"tie"}[_compare(x,y,True)]


def _line(flow,steps):
    return dict(feasible=True,opening=steps,action=steps[0],probability=_chance(flow.hit,flow.miss),
                early=_chance(flow.early,flow.miss+max(0.,flow.hit-flow.early)),paid=flow.paid,free=flow.free)


def optimize(start,visible,holes,actions,reveal,label,eligible,alternative,choice,settled):
    """Cash is the weakest solvency constraint. Recheck before every noncash move.

    Once the next shop has opened the grants are fully represented by the
    wallet and voucher balance. The remaining continuation is shared.
    """
    visited = 0
    lost = Flow(0.,1.,0.,0.,0.)
    won = Flow(1.,0.,1.,0.,0.)
    order = ("升本","手刷","买","锁店","过轮","收手","买齐")

    @cache
    def draw(state,keep,fresh,mode):
        values = [(w,best(nxt,row,empty,mode)[1])
                  for w,nxt,row,empty in reveal(state,keep,fresh) if w]
        total = fsum(w for w,_ in values)
        return Flow(*(fsum(w*f[i] for w,f in values)/total for i in range(len(lost))))

    def crossing(state,move,mode):
        # Compare expectations here, outside draw(). Never pick a grant
        # separately for each future realization of the fresh slots.
        money = draw(move.after,move.visible,move.fresh,None) if mode in ("cash","after") else None
        if mode=="cash":
            return money,None
        alt = alternative(state,move,mode!="base")
        other = draw(alt,move.visible,move.fresh,None) if alt else None
        return money,other

    @cache
    def best(state,row,empty,mode):
        nonlocal visited
        visited += 1
        if visited%256==0:
            check_cancelled()
        if visited>150000:
            raise ValueError("奖励二选一的分支太多。请缩短期限、限制手刷次数或减少候选。")
        current = state.turn==start.turn
        strict = mode in ("base","free")
        pick = None
        for move in actions(state,row,empty,compare=True,defer=True):
            if current and move.action in ("过轮","锁店"):
                money,other = crossing(state,move,mode)
                if strict and other is None:
                    continue
                value = other if strict or other and _compare(other,money)>0 else money
            elif strict and not eligible(move.after):
                continue
            elif move.action=="买齐":
                return move,won if current else won._replace(early=0.)
            elif move.action=="收手":
                value = lost
            elif move.action in ("过轮","锁店","手刷"):
                value = draw(move.after,move.visible,move.fresh,mode)
                if move.action=="手刷":
                    value = value._replace(paid=value.paid+int(not state.free),free=value.free+int(bool(state.free)))
            else:
                value = best(move.after,move.visible,move.empty,mode)[1]
            diff = _compare(value,pick[1]) if pick else 1
            if diff>0 or (diff==0 and order.index(move.action)>order.index(pick[0].action)):
                pick = move,value
        return pick

    def opening(mode):
        if settled is not None:
            return (won if settled else lost),["已成组" if settled else "无可行组合"]
        state,row,empty = start,visible,holes
        first,flow = best(state,row,empty,mode)
        steps = []
        while True:
            action = first.action
            if first.buy:
                action = "买"+"和".join(label(first.buy))
            elif action=="手刷":
                action = "免费刷" if state.free else "付费刷"
            steps.append(action)
            if first.action not in ("买","升本"):
                return flow,steps
            state = first.after
            first = best(state,first.visible,first.empty,mode)[0]

    def branches():
        # Each same-turn transition consumes one roll, gains a level or
        # buys a card. Merge identical states before expanding the next step.
        current = {(start,visible,holes):1.}
        exits = defaultdict(float)
        finished = forced = 0.
        while current:
            check_cancelled()
            following = defaultdict(float)
            for (state,row,empty),weight in current.items():
                move = best(state,row,empty,"after")[0]
                if move.action=="买齐":
                    finished += weight
                    if not eligible(move.after):
                        forced += weight
                elif move.action in ("过轮","锁店"):
                    exits[state,move] += weight
                elif move.action=="手刷":
                    for mass,nxt,seen,remaining in reveal(move.after,move.visible,move.fresh):
                        if mass:
                            following[nxt,seen,remaining] += weight*mass
                else:
                    following[move.after,move.visible,move.empty] += weight
            current = following
        grouped = defaultdict(float)
        for (state,move),weight in exits.items():
            money,other = crossing(state,move,"after")
            key = (state.held,move.visible,move.fresh,move.after.money,move.after.free,move.after.level,
                   move.after.quote,move.after.pending,money,other)
            grouped[key] += weight
        out = []
        for (held,keep,fresh,wallet,free,level,quote,pending,money,other),weight in grouped.items():
            preferred = _pick(money,other)
            out.append(dict(held=label(held),kept=label(keep),fresh=fresh,money=wallet-choice["cash"] if other else None,free=free,
                            level=level,quote=quote,pending=pending,weight=weight,choice=preferred,
                            cash=_chance(money.hit,money.miss),voucher=_chance(other.hit,other.miss) if other else None))
        out.sort(key=lambda x:(x["choice"]=="tie",-x["weight"],x["held"],x["kept"]))
        masses = {k:fsum(x["weight"] for x in out if x["choice"]==k) for k in ("cash","free","tie")}
        return dict(branches=out[:32],count=len(out),shares=masses,completed=finished,requires_cash=forced)

    try:
        report = {}
        flows = {}
        for mode in ("base","cash","free","after"):
            if mode in ("base","free") and not eligible(start):
                report[mode] = dict(feasible=False,probability=None,opening=[],action="无法履约")
                continue
            flow,steps = opening(mode)
            flows[mode] = flow
            report[mode] = _line(flow,steps)
        money,other = flows["cash"],flows.get("free")
        fixed = "free" if other and _compare(other,money)>0 else "cash"
        selected = fixed if choice.get("timing")=="now" else "after"
        gain = max(0.,report["after"]["probability"]-report[fixed]["probability"])
        report.update(fixed=fixed,preferred=_pick(money,other),selected=selected,
                      gain_points=100*gain if _compare(flows["after"],flows[fixed],True)>0 else 0.)
        if settled is None:
            report.update(branches())
        line = report[selected]
        return dict(feasible=True,probability=line["probability"],best_first=line["action"],next_choice=report)
    finally:
        draw.cache_clear()
        best.cache_clear()



def _terms(result):
    option = result["choose_next"]
    return f'多{option["cash"]}块',f'多{option["free"]}次免刷'


def _rate(value):
    return "无法履约" if value is None else _pct(value)


def _summary(result):
    c = result["next_choice"]
    cash,free = _terms(result)
    now = c["selected"]!="after"
    title = {"cash":"领钱更好","free":"领免刷更好","tie":"两项成组率相同"}[c["preferred"]]
    text = f"算到第{result['deadline']}轮末。"
    if not c["free"]["feasible"]:
        text += "必须领钱才能满足付款、留款和本数要求。"
    else:
        text += ("必须现在选，" if now else "若现在选，")+title+"。"
        if not now:
            if c["gain_points"]:
                text += f'本轮买完、决定锁不锁再选，能多{_points(c["gain_points"]/100)}个百分点。'
            else:
                text += "延后选择不会提高成组率。"
    if other:=result.get("without_freeze"):
        text += f'禁锁时最高{_pct(other["probability"])}。'
    if current:=result.get("resume"):
        status = "已买"+"、".join(current["held"]) if current["held"] else "还没买"
        text += f'{status}，现有{current["money"]}块、{current["free"]}次免刷。'
    return text


def _situation(row):
    who = "、".join(row["held"])
    kept = "、".join(row["kept"])
    text = "已买"+who if who else "还没买"
    text += "，锁"+kept if kept else "，不锁"
    if kept and row["fresh"]:
        text += f'补{row["fresh"]}格'
    return text


def _resources(row):
    if row["voucher"] is None:
        return "须领钱"
    return f'{row["money"]}块'+(f'、{row["free"]}免刷' if row["free"] else "")


def _advice(row):
    return {"cash":"钱","free":"免刷","tie":"均可"}[row["choice"]]


def note(result):
    c = result["next_choice"]
    cash,free = _terms(result)
    line = c[c["selected"]]
    text = _summary(result)+f'{" → ".join(line["opening"])}，成组率{_pct(line["probability"])}。'
    text += f'没有这份奖励时{_rate(c["base"]["probability"])}，预选{cash}为{_rate(c["cash"]["probability"])}，预选{free}为{_rate(c["free"]["probability"])}。'
    if c["selected"]=="after":
        for row in c.get("branches",())[:4]:
            advice = "两项均可" if row["choice"]=="tie" else "领"+_advice(row)
            text += f'{_situation(row)}（{_resources(row)}）时，{advice}。'
        text += "只按本轮实际结果选，在下轮开店前决定。"
    return text+"两项不能合领，免刷还要占手刷次数。"


def tables(result):
    c = result["next_choice"]
    cash,free = _terms(result)
    modes = [("base","无奖励"),("cash","预选"+cash),("free","预选"+free)]
    if c["selected"]=="after":
        modes.append(("after","过轮前再选"))
    rows = []
    for key,name in modes:
        line = c[key]
        rows.append([name," → ".join(line["opening"]) or "无法履约",_rate(line["probability"]),
                     format(line["paid"],".3f") if line["feasible"] else "—"])
    yield ("下轮领钱还是领免刷",["选法","这排先怎么做","成组率","平均付费刷"],rows,
           _summary(result)+"只领一项，免刷仍占手刷次数。")
    if c["selected"]!="after" or not c.get("branches"):
        return
    detail = []
    levels = {x["level"] for x in c["branches"]}
    for row in c["branches"]:
        label = _situation(row)
        if len(levels)>1:
            label += f'，{row["level"]}本'
        if row["pending"]:
            label += "，待特殊刷新"
        detail.append([label,_resources(row),_advice(row),_rate(row["cash"]),_rate(row["voucher"])])
    for offset in range(0,len(detail),6):
        note = ("下轮开店前决定，不能先看新格。原有资源已扣固定支出，不含二选一奖励，免刷为零时省略。"
                "两项概率均按走到这一步后算。")
        if c["count"]>6:
            note += f'共{c["count"]}种，列第{offset+1}至{min(offset+6,len(detail))}种。'
        yield ("本轮买完后怎么选",["本轮收尾","原有","选择","领钱后","免刷后"],
               detail[offset:offset+6],note)
