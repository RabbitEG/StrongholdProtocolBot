"""Choose between early completion and maximum success by a later deadline."""
from functools import cache
from math import fsum, isclose, nextafter
from typing import NamedTuple

from .cancellation import check_cancelled


CHECKPOINT = {"type":"integer","minimum":1,"maximum":14,
              "description":"比较优先提前买齐、优先最终买齐时填较早的轮次。须从本轮到 deadline 前一轮。"
                            "两种走法各自算到同一 deadline，同概率时尽量少花刷新费。给 routes 或阵容目标。"}
SCOPE = ("两种走法各算到同一截止轮。先提高所选时点的买齐率，再提高另一时点的买齐率。"
         "两项都相同时，先少用付费刷新，再少用全部手刷。平均次数含没买齐的局面。"
         "按社区模型逐格有放回，买后扣池，免费先用，锁整排只补空格。")


class _Flow(NamedTuple):
    hits: tuple
    miss: float
    paid: float
    free: float


def _chance(hit, miss):
    if not miss:
        return 1.
    return min(hit,nextafter(1.,0.))


def _rates(flow, split):
    early = fsum(flow.hits[:split])
    later = fsum(flow.hits[split:])
    return (early,later+flow.miss),(early+later,flow.miss)


def _better(candidate,current,split,priority):
    if current is None:
        return True
    a,b = candidate[1],current[1]
    left,right = _rates(a,split),_rates(b,split)
    for i in (priority,1-priority):
        hit,fail = left[i]
        other,remaining = right[i]
        # Compare the smaller tail, including near-certain completions.
        x,y = (-fail,-remaining) if min(hit,other)>.5 else (hit,other)
        if not isclose(x,y,rel_tol=2e-14):
            return x>y
    for x,y in ((a.paid,b.paid),(a.free,b.free)):
        if not isclose(x,y,rel_tol=2e-14):
            return x<y
    def rank(move):
        return (move.action=="买齐",move.action in ("收手","过轮"),move.action=="锁店",
                move.action=="买",move.action=="手刷")
    return rank(candidate[0])>rank(current[0])


def _summary(flow,start,split):
    (now,remaining),(overall,miss) = _rates(flow,split)
    later = fsum(flow.hits[split:])
    return dict(by_checkpoint=_chance(now,remaining),later=_chance(later,now+miss),
                rescue_if_missed=_chance(later/remaining,miss) if remaining else None,
                probability=_chance(overall,miss),miss=_chance(miss,overall),paid=flow.paid,free=flow.free,
                by_round={str(r):v for r,v in enumerate(flow.hits,start)})


def _result(checkpoint,early,late):
    comparison = dict(checkpoint=checkpoint,early=early,deadline=late,
                      early_gain=max(0.,early["by_checkpoint"]-late["by_checkpoint"]),
                      final_cost=max(0.,late["probability"]-early["probability"]))
    return dict(feasible=True,probability=late["probability"],best_first=late["action"],timing=comparison)


def settled(start,end,checkpoint,won):
    hits = (float(won),)+(0.,)*(end-start)
    row = dict(_summary(_Flow(hits,float(not won),0.,0.),start,checkpoint-start+1),
               action="已成组" if won else "无可行组合",opening=[])
    return _result(checkpoint,row,row.copy())


def optimize(start,end,checkpoint,visible,holes,actions,reveal,label):
    """Propagate both policies through each observation, including failures."""
    split = checkpoint-start.turn+1
    turns = end-start.turn+1
    lost = _Flow((0.,)*turns,1.,0.,0.)
    completed = {r:_Flow(tuple(float(i==r) for i in range(start.turn,end+1)),0.,0.,0.)
                 for r in range(start.turn,end+1)}
    visited = 0

    @cache
    def draw(state,keep,fresh):
        weighted = [(weight,best(nxt,row,empty)) for weight,nxt,row,empty in reveal(state,keep,fresh) if weight]
        mass = fsum(w for w,_ in weighted)
        def average(i):
            values = [(w,pair[i][1]) for w,pair in weighted]
            hits = tuple(fsum(w*f.hits[j] for w,f in values)/mass for j in range(turns))
            return _Flow(hits,fsum(w*f.miss for w,f in values)/mass,
                         fsum(w*f.paid for w,f in values)/mass,fsum(w*f.free for w,f in values)/mass)
        return average(0),average(1)

    @cache
    def best(state,row,empty):
        nonlocal visited
        visited += 1
        if visited%256==0:
            check_cancelled()
        if visited>150000:
            raise ValueError("时点比较的可选分支太多。请缩短期限、减少候选或限制每轮手刷次数。")
        choices = [None,None]
        for move in actions(state,row,empty,compare=True,defer=True):
            if move.action=="买齐":
                win = move,completed[state.turn]
                return win,win
            if move.action=="收手":
                flows = lost,lost
            elif move.action in ("手刷","过轮","锁店"):
                flows = draw(move.after,move.visible,move.fresh)
                if move.action=="手刷":
                    flows = tuple(f._replace(paid=f.paid+int(not state.free),free=f.free+int(bool(state.free)))
                                  for f in flows)
            else:
                flows = tuple(x[1] for x in best(move.after,move.visible,move.empty))
            for i,flow in enumerate(flows):
                candidate = move,flow
                if _better(candidate,choices[i],split,i):
                    choices[i] = candidate
        return tuple(choices)

    def opening(move,priority,state):
        steps = []
        while True:
            action = "买"+"和".join(label(move.buy)) if move.buy else move.action
            steps.append(action)
            if move.action not in ("买","升本"):
                return steps,move,state
            state = move.after
            move,_ = best(state,move.visible,move.empty)[priority]

    def describe(priority,pick):
        move,flow = pick
        out = _summary(flow,start.turn,split)
        steps,last,before = opening(move,priority,start)
        out.update(action=steps[0],opening=steps)
        if last.action in ("过轮","锁店","手刷"):
            out["next_shop"] = dict(round_no=last.after.turn,money=last.after.money,level=last.after.level,
                                    fresh=last.fresh,kept=label(last.visible),free=last.after.free)
            if last.action=="手刷":
                out["next_shop"]["free_used"] = bool(before.free)
            # Only describe an empty observation when it can occur. A forced
            # slot may still generate several states with the same target mask.
            blank = set()
            for w,nxt,row,empty in reveal(last.after,last.visible,last.fresh):
                if w and label(row)==label(last.visible):
                    follow,_ = best(nxt,row,empty)[priority]
                    branch = opening(follow,priority,nxt)[0]
                    if branch[-1]=="手刷":
                        branch[-1] = "免费刷" if nxt.free else "付费刷"
                    blank.add(tuple(branch))
            if len(blank)==1:
                out["next_shop"]["if_no_new"] = list(blank.pop())
        return out

    try:
        first,second = best(start,visible,holes)
        return _result(checkpoint,describe(0,first),describe(1,second))
    finally:
        best.cache_clear()
        draw.cache_clear()


def _pct(p):
    if not p:
        return "0%"
    if p==1:
        return "100%"
    if p<.000001:
        return "<0.0001%"
    if p>.999999:
        return ">99.9999%"
    return f"{100*p:.4f}".rstrip("0").rstrip(".")+"%"


def _points(p):
    if not p:
        return "0"
    return "不到0.0001" if p<.000001 else f"{p*100:.4f}".rstrip("0").rstrip(".")


def _opening(line):
    steps = list(line["opening"])
    if not steps:
        return line["action"]
    shop = line.get("next_shop",{})
    if steps[-1]=="手刷":
        steps[-1] = "免费刷" if shop["free_used"] else "付费刷"
    return " → ".join(steps)


def _blank(line):
    shop = line.get("next_shop",{})
    if not shop:
        return ""
    where = f"第{shop['round_no']}轮"
    if not shop["fresh"]:
        return f"{where}保留原排，不补新格"
    follow = shop.get("if_no_new")
    if not follow:
        return f"{where}看新排再定"
    return f"{where}没出新目标就"+" → ".join(follow)


def _trade(t):
    extra,cost = t["early_gain"],t["final_cost"]
    if not extra and not cost:
        return "两种优先顺序的成组率相同。"
    return f"抢早成组多{_points(extra)}个百分点，最终少{_points(cost)}个百分点。"


def _rescue(line):
    return "无需补救" if line["rescue_if_missed"] is None else _pct(line["rescue_if_missed"])


def _pair(result):
    t = result["timing"]
    return [(f"第{t['checkpoint']}轮",t["early"]),(f"第{result['deadline']}轮",t["deadline"])]


def _control(result):
    other = result.get("without_freeze",{}).get("timing")
    if not other:
        return "全程不锁店。" if result.get("allow_freeze") is False else ""
    return ("禁锁时，两种走法的最终成组率依次为"+
            "、".join(_pct(other[k]["probability"]) for k in ("early","deadline"))+"。")


def note(result):
    t = result["timing"]
    parts = [f"都算到第{result['deadline']}轮末。"+_trade(t)]
    for label,line in _pair(result):
        blank = _blank(line)
        rescue = ("早期必成，无需补救。" if line["rescue_if_missed"] is None else
                  f"只看早期没成的局，补救成功率为{_rescue(line)}。")
        parts.append(f"优先{label}末，{_opening(line)}。"+(blank+"。" if blank else "")+
                     f"第{t['checkpoint']}轮末已成组{_pct(line['by_checkpoint'])}，之后补成占全部对局{_pct(line['later'])}，"
                     f"最终成组{_pct(line['probability'])}，没成{_pct(line['miss'])}。"
                     f"{rescue}平均付费刷{line['paid']:.3f}次。")
    return "".join(parts)+_control(result)


def tables(result):
    t = result["timing"]
    first,last = t["checkpoint"],result["deadline"]
    pair = _pair(result)
    rows = [[label,_opening(line),_pct(line["by_checkpoint"]),_pct(line["later"]),_pct(line["probability"])]
            for label,line in pair]
    yield (f"优先第{first}轮还是第{last}轮成组",["优先","开头怎么做",f"到第{first}轮末","之后补成","最终成组"],
           rows,_trade(t)+f"早成与后补都按全部对局算，相加为第{last}轮末的成组率。"+_control(result))
    rows = [[label,_rescue(line),f"{line['paid']:.3f}",f"{line['free']:.3f}",_pct(line["miss"])] for label,line in pair]
    branches = "".join(f"优先{label}，{b}。" for label,line in pair if (b:=_blank(line)))
    yield ("早期没成还能补救吗",["优先","补救成功率","平均付费刷","平均免刷","最终没成"],rows,
           f"补救率只看第{first}轮末没成的局。平均次数和最终没成按全部对局算。"+branches)
    if last-result["round_no"]>1:
        rows = [[f"第{r}轮",*[_pct(line["by_round"][str(r)]) for _,line in pair]]
                for r in range(result["round_no"],last+1)]
        yield ("每轮新成组的机会",["首次成组",*(f"优先{label}" for label,_ in pair)],rows,
               "每格占全部对局的比例，已经成组的局不会重复计入后面的轮次。")
