"""Share one paid-roll allowance across shops without reserving cash up front."""
from functools import cache
from math import fsum, isclose
from typing import NamedTuple

from . import round_paid_goal
from .cancellation import check_cancelled
from .round_timing import _chance, _pct, _points


PAID_LIMIT = {"type":"integer","minimum":0,"maximum":200,
              "description":"全程合计最多付费刷多少次。仅付费扣减，免刷仍占逐轮 caps。"
                            "用 routes 或阵容目标。有 played 时填操作前的总限，已用的由工具扣。"}
SCOPE = ("付费名额是从原排到截止轮的总上限，不预扣现金。每次手刷先用免费次数，"
         "两种手刷都占本轮次数，开店和锁店补格不占。各方案从当前实况起算。"
         "先选成组率高的，相同则依次少付费、少手刷、优先本轮成组。"
         "按社区商店模型逐格有放回，买入扣库存。")
MODES = (("none","不再付费"),("now","只限本轮"),("later","只限以后"),("flex","看来牌决定"))


class Outcome(NamedTuple):
    hit: float
    miss: float
    paid_now: float
    paid_later: float
    free: float
    early: float
    no_payment: float
    peak: int = 0


def _best(choice,old):
    if old is None:
        return True
    step,x = choice
    previous,y = old
    win = (-x.miss,-y.miss) if min(x.hit,y.hit)>.5 else (x.hit,y.hit)
    for left,right in (win,(-x.paid_now-x.paid_later,-y.paid_now-y.paid_later),
                       (-x.free,-y.free),(x.early,y.early)):
        if not isclose(left,right,rel_tol=2e-14):
            return left>right
    order = ("手刷","升本","买","锁店","过轮","收手","买齐")
    return order.index(step.action)>order.index(previous.action)


def _line(flow,steps):
    return dict(action=steps[0],opening=steps,probability=_chance(flow.hit,flow.miss),
                miss=_chance(flow.miss,flow.hit),paid=flow.paid_now+flow.paid_later,
                paid_now=flow.paid_now,paid_later=flow.paid_later,free=flow.free,
                no_payment=min(1.,flow.no_payment))


def optimize(start,visible,holes,actions,reveal,label,limit,used=0,settled=None,confidence=None):
    left = None if limit is None else limit-used
    if left is not None and left<0:
        raise ValueError(f"实况已经付费刷了{used}次，超过全程上限{limit}次。请核对原上限或手刷记录。")
    visited = 0
    lost = Outcome(0.,1.,0.,0.,0.,0.,1.)
    won = Outcome(1.,0.,0.,0.,0.,1.,1.)

    @cache
    def draw(state,keep,fresh,remaining,mode):
        results = [(w,decide(nxt,row,empty,remaining,mode)[1])
                   for w,nxt,row,empty in reveal(state,keep,fresh) if w]
        mass = fsum(w for w,_ in results)
        return Outcome(*(fsum(w*row[i] for w,row in results)/mass for i in range(len(lost)-1)),
                       max(row.peak for _,row in results))

    def advance(state,move,remaining,mode):
        if move.action=="手刷" and not state.free:
            return (None if remaining is None else remaining-1),mode
        if move.after.turn>start.turn:
            return (0,"flex") if mode=="now" else (remaining,"flex")
        return remaining,mode

    @cache
    def decide(state,row,empty,remaining,mode):
        nonlocal visited
        visited += 1
        if visited%256==0:
            check_cancelled()
        if visited>150000:
            raise ValueError("共用付费次数的分支太多。请限制手刷次数、缩短期限或减少候选。")
        best = None
        current = state.turn==start.turn
        for move in actions(state,row,empty,compare=True,defer=True):
            if move.action=="买齐":
                return move,won if current else won._replace(early=0.)
            if move.action=="收手":
                future = lost
            elif move.action in ("手刷","过轮","锁店"):
                paid = move.action=="手刷" and not state.free
                if paid and (remaining==0 or mode=="later"):
                    continue
                rem,when = advance(state,move,remaining,mode)
                future = draw(move.after,move.visible,move.fresh,rem,when)
                if paid:
                    future = future._replace(paid_now=future.paid_now+int(current),
                                             paid_later=future.paid_later+int(not current),no_payment=0.,
                                             peak=future.peak+1)
                elif move.action=="手刷":
                    future = future._replace(free=future.free+1)
            else:
                future = decide(move.after,move.visible,move.empty,remaining,mode)[1]
            choice = (move,future)
            if _best(choice,best):
                best = choice
        return best

    def opening(state,row,empty,remaining,mode):
        move,outcome = decide(state,row,empty,remaining,mode)
        steps = []
        while True:
            name = move.action
            if move.buy:
                name = "买"+"和".join(label(move.buy))
            elif name=="手刷":
                name = "免费刷" if state.free else "付费刷"
            steps.append(name)
            if move.action not in ("买","升本"):
                return _line(outcome,steps),move,state
            state = move.after
            move = decide(state,move.visible,move.empty,remaining,mode)[0]

    def branches(before,move,allowance):
        remaining,mode = advance(before,move,allowance,"flex")
        shop = dict(round_no=move.after.turn,level=move.after.level,money=move.after.money,
                    free=move.after.free,left=remaining,fresh=move.fresh,kept=label(move.visible))
        rows = {}
        for weight,nxt,row,empty in reveal(move.after,move.visible,move.fresh):
            if not weight:
                continue
            # Some hidden covenant counts can yield the same visible target
            # list. Never present their incompatible actions as one instruction.
            names = tuple(label(row))
            record = rows.setdefault(names,dict(seen=list(names),weight=0.,mass=0.,actions=set()))
            line,_,_ = opening(nxt,row,empty,remaining,mode)
            record["weight"] += weight
            record["mass"] += weight*line["probability"]
            record["actions"].add(tuple(line["opening"]))
        out = []
        for seen,item in sorted(rows.items(),key=lambda r:(len(r[0]),r[0])):
            paths = item.pop("actions")
            item["opening"] = list(paths.pop()) if len(paths)==1 else []
            item["probability"] = min(1.,item.pop("mass")/item["weight"])
            out.append(item)
        shop["count"] = len(out)
        shop["branches"] = out[:32]
        return shop

    def probe(allowance):
        if settled is not None:
            line = _line(won if settled else lost,["已成组" if settled else "无可行组合"])
            return dict(line,limit=allowance),0
        line,_,_ = opening(start,visible,holes,allowance,"flex")
        return dict(line,limit=allowance),decide(start,visible,holes,allowance,"flex")[1].peak

    result = dict(limit=limit,used=used,left=left)
    try:
        if confidence is not None:
            chosen = round_paid_goal.minimum(confidence,used,probe)
            target = chosen["paid_requirement"]
            if settled is None and target["reachable"]:
                allowance = target["minimum"]
                _,move,before = opening(start,visible,holes,allowance,"flex")
                if move.action in ("手刷","锁店","过轮"):
                    target["next_shop"] = branches(before,move,allowance)
            return chosen
        for key,_ in MODES:
            if settled is not None:
                result[key] = _line(won if settled else lost,["已成组" if settled else "无可行组合"])
                continue
            remaining = 0 if key=="none" else left
            mode = key if remaining else "flex"
            line,move,before = opening(start,visible,holes,remaining,mode)
            result[key] = line
            if key=="flex" and move.action in ("手刷","锁店","过轮"):
                result["next_shop"] = branches(before,move,left)
        best = result["flex"]
        fixed = max(result[k]["probability"] for k in ("now","later"))
        result.update(gain=max(0.,best["probability"]-result["none"]["probability"]),
                      flexible_gain=max(0.,best["probability"]-fixed))
        return dict(feasible=True,probability=best["probability"],best_first=best["action"],paid_strategy=result)
    finally:
        decide.cache_clear()
        draw.cache_clear()


def _steps(line):
    return " → ".join(line["opening"]) or "还要看同行其他牌"


def _names(row):
    return "、".join(row["seen"]) or "没见目标"


def _limits(result):
    data = result["paid_strategy"]
    message = f"到第{result['deadline']}轮末，合计最多付费刷{data['limit']}次。"
    if resume:=result.get("resume"):
        message += (f"已付费刷{data['used']}次，还能付费刷{data['left']}次。"
                    f"手头{resume['money']}块，余{resume['free']}次免刷。")
    return message+"免刷只占当轮手刷次数，不扣付费名额。"


def _summary(result):
    data = result["paid_strategy"]
    if not data["left"]:
        line = "付费名额已用完。" if data["used"] else "本局不花刷新费。"
    else:
        line = (f"按来牌决定比不再付费多{_points(data['gain'])}个百分点。" if data["gain"]>1e-14 else
                "不再付费也能达到相同成组率。")
        if data["flexible_gain"]>1e-14:
            line += f"比预先限定付费时段多{_points(data['flexible_gain'])}个百分点。"
    control = result.get("without_freeze")
    if control:
        return line+f"禁锁后按来牌决定，成组率为{_pct(control['probability'])}。"
    return line+"已按禁锁算。"


def _when(result,key,title):
    if key=="later" and result["deadline"]==result["round_no"]+1:
        return "只限下轮"
    return title


def _next(shop):
    return (f"第{shop['round_no']}轮，手头{shop['money']}块，剩{shop['free']}次免刷、"
            f"{shop['left']}次付费名额。按这一排可见的全部目标找对应行。")


def note(result):
    data = result["paid_strategy"]
    flex = data["flex"]
    lines = [_limits(result),f"{_steps(flex)}。按来牌决定的成组率为{_pct(flex['probability'])}。"]
    if data["left"]:
        for key,title in MODES[:-1]:
            lines.append(f"{_when(result,key,title)}为{_pct(data[key]['probability'])}。")
    lines.append(_summary(result))
    lines.append(f"从现在起平均付费刷{flex['paid']:.3f}次，不再花刷新费的机会为{_pct(flex['no_payment'])}。")
    if shop:=data.get("next_shop"):
        lines.append(_next(shop))
        for row in shop["branches"][:6]:
            lines.append(f"仅见{_names(row)}时，{_steps(row)}。" if row["seen"] else f"没出目标时，{_steps(row)}。")
    return "".join(lines)


def tables(result):
    data = result["paid_strategy"]
    flex = data["flex"]
    rows = []
    for key,title in MODES if data["left"] else MODES[:1]:
        line = data[key]
        rows.append([_when(result,key,title),_steps(line),_pct(line["probability"]),f"{line['paid']:.3f}"])
    yield ("付费刷新留到哪轮",["付费时段","开头怎么做","成组率","平均付费刷"],rows,
           _limits(result)+_summary(result))
    shop = data.get("next_shop")
    if not shop:
        return
    yield from branch_tables(flex,shop)


def branch_tables(flex,shop):
    rows = [[_names(row),_steps(row),_pct(row["probability"])] for row in shop["branches"]]
    for i in range(0,len(rows),6):
        title = "下一排怎么接" if not i else f"下一排怎么接 · {i//6+1}"
        tail = f"共{shop['count']}种来牌，当前列出第{i+1}至{min(len(rows),i+6)}种。" if shop["count"]>6 else ""
        yield (title,["只看到这些目标","接下来怎么做","此时成组率"],rows[i:i+6],
               _next(shop)+"成组率按看到这一排后算。"+tail)
    yield ("这笔刷新费会花掉吗",["本轮平均付费刷","以后平均付费刷","平均免刷","不再付费的机会"],
           [[f"{flex[k]:.3f}" for k in ("paid_now","paid_later","free")]+[_pct(flex["no_payment"])]],
           "按来牌决定，平均次数包含没成组的局和没用完名额的局。已发生的刷新不再计入。")
