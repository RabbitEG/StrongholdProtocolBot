"""Compare leaving, keeping or immediately returning a displayed non-target."""
from math import isclose

from .cancellation import check_cancelled
from .level_route import _integer
from .match_pool import match_pool
from .sale_plan import sale_price
from .shop_budget import shop_window


_CASH = {"type":"integer","minimum":0,"maximum":200}
OFFER = {
    "type":"object","additionalProperties":False,"required":["name","hand_space"],
    "description":"锁店前要不要先买走一张非目标常驻干员。未持有该人，固定本数，不合成，不计其他效果。"
                  "列原排 offers、原预算和 routes。比较不动、买走留手、买后马上卖回。purchase_limit 只数目标。",
    "properties":{
        "name":{"type":"string","description":"当前排可买的一人，没持有，也不在任何目标里。"},
        "hand_space":{"type":"integer","minimum":0,"maximum":10,
                      "description":"现在可供本次交易和后续目标共用的手牌空位。全程不另腾位。"},
        "buy_price":dict(_CASH,description="这张杂牌的实际购买价。省略用普通价。"),
        "sell_price":dict(_CASH,description="立刻卖回的实际到账额。宴、海沫必须给出。"),
    },
}
_LABEL = {"direct":"不动","keep":"买走留手","resell":"买后卖回"}
_SCOPE = ("按社区模型估算，普通店逐格有放回。只在现在动这张一次，留手就不再卖。"
          "不合成、不另腾手牌位、不计额外效果。买走的店格只有锁店过轮才单独补，手刷会换整排。")


def _best(options, field):
    available = [k for k in _LABEL if options[k]["feasible"]]
    if available:
        top = max(options[k][field] for k in available)
        return next(k for k in available if isclose(options[k][field],top,rel_tol=2e-14))


def prepare(store,code,banned,picks,p,group,space,solve):
    if not p.has_level or p.level!=p.target or p.start==p.end or group.get("on_gain",False) is not False:
        raise ValueError("腾店格按固定本数跨轮比较，不计合成和其他效果，请填 on_gain=false。")
    if any(p.turns.get(p.start,{}).get(k) for k in ("due","late","spend")):
        raise ValueError("本轮先付、后领和其他必付请先结清，用现钱比较。轮末留款仍填 reserve。")
    _integer(space,0,10,"手牌空位")
    pool = match_pool(store,code,banned,p.level,picks)
    raw_limit = _integer(group.get("purchase_limit",2),1,4,"最多买入目标张数")
    original = dict(group,on_gain=False,purchase_limit=max(1,min(raw_limit,space)))
    base = solve(original)
    requested = sorted(set(tuple(sorted(pool.names(r))) for r in group["routes"]))
    return pool,raw_limit,original,base,requested


def quote(pool,base,requested,card):
    name, = pool.names([card["name"]])
    if name in ("伊桑","吉星"):
        raise ValueError("该干员另有卖出效果，请先核对实际到账与后续变化。")
    if name not in base["offers"]:
        raise ValueError("要腾格的干员必须还在当前排 offers 中。")
    if any(name in r for r in requested):
        raise ValueError("目标之一不能当作杂牌。请直接用原排计算。")
    _,detail,_ = shop_window(pool,[name],base["taken"],0,allow_empty=True)
    normal = detail[name]["price"]
    buy = _integer(card.get("buy_price",normal),0,200,"这张的买价")
    price = _integer(card["sell_price"],0,200,"卖回到账") if "sell_price" in card else None
    sell = sale_price(name,False,price)
    return dict(name=name,buy_price=buy,sell_price=sell),normal


def outcome(p,result,freeze,left,room,limit,occupied):
    if not result["feasible"]:
        reason = "不够付后续开销或留款"
        if required:=p.turns.get(p.start,{}).get("reserve"):
            if left<required:
                reason = f"只剩{left}块，需留{required}块"
        return dict(feasible=False,reason=reason,shortfall=result.get("shortfall"))
    prob = result["probability"]
    first = result.get("best_first","无可行组合") if prob else "无法按时买到"
    option = dict(feasible=True,probability=prob,best_first=first,left=left,hand_space=room,
                  purchase_limit=limit,offers=result["offers"],empty_slots=result["empty_slots"],
                  occupied=occupied,total=result["rows"][p.level]["total"])
    if prob:
        move = next((r for r in result["first"] if r["action"]==first),{})
        if move.get("opening"):
            option["opening"] = move["opening"]
    if freeze:
        control = result.get("without_freeze",{})
        option.update(no_lock=control.get("probability",0.),no_lock_first=control.get("best_first","无可行组合"))
        lock = next((r for r in result.get("first",[]) if r["action"]=="锁店"),None)
        if lock:
            option["lock_now"] = lock["probability"]
    return option


def conditions(base,p,requested,raw_limit):
    fields = ("version","mode","ban_code","picks","economy","budget","level","round_no","deadline","target",
              "max_level","empty_slots","offers","taken","allow_freeze","initial_free","refresh_price","credits",
              "base_credits","extra_credits","free_grants","caps","on_gain","purchase_prices","unavailable",
              "deferred","bounties")
    out = {k:base[k] for k in fields if k in base}
    payments = {str(r):{k:v for k,v in s.items() if k in ("reserve","due","late","spend")}
                for r,s in p.turns.items() if any(k in s for k in ("reserve","due","late","spend"))}
    out.update(routes=[list(r) for r in requested],purchase_limit=raw_limit,payments=payments)
    return out


def compare(store,code,banned,picks,p,group,card,freeze,solve):
    if (not isinstance(card,dict) or not {"name","hand_space"}<=card.keys()
            or card.keys()-OFFER["properties"].keys()):
        raise ValueError("腾店格请给原排中没持有的非目标姓名和手牌空位，可另填实际买价、卖价。")
    space = card["hand_space"]
    pool,raw_limit,original,base,requested = prepare(store,code,banned,picks,p,group,space,solve)
    spec,normal = quote(pool,base,requested,card)
    name,buy,sell = spec["name"],spec["buy_price"],spec["sell_price"]
    spec["hand_space"] = space
    count = base["taken"].get(name,0)
    minimum = min(map(len,requested))
    def attempt(key):
        moved,held = key!="direct",key=="keep"
        left = p.budget - buy*moved + sell*(key=="resell")
        room = space-held
        limit = min(room,raw_limit)
        if moved and space==0:
            return dict(feasible=False,reason="没空位买入")
        if moved and p.budget<buy:
            return dict(feasible=False,reason=f"买入还差{buy-p.budget}块")
        if limit<minimum:
            reason = f"目标需{minimum}格，只空{room}格" if room<minimum else "目标购买上限不足"
            return dict(feasible=False,reason=reason)
        result = base
        if moved:
            check_cancelled()
            offers = list(base["offers"])
            offers.remove(name)
            after = dict(original,offers=offers,empty_slots=base["empty_slots"]+1,purchase_limit=limit)
            occupied = dict(base["taken"])
            if held:
                occupied[name] = count+1
            result = solve(after,occupied,left)
        return outcome(p,result,freeze,left,room,limit,count+held)

    options = {key:attempt(key) for key in _LABEL}
    best = _best(options,"probability")
    decision = dict(options,best=best,base_price=normal)
    if best and options["direct"]["feasible"]:
        decision["advantage"] = options[best]["probability"]-options["direct"]["probability"]
    if freeze:
        decision["no_lock_best"] = _best(options,"no_lock")
    out = conditions(base,p,requested,raw_limit)
    out.update(clear_offer=spec,clear_decision=decision,scope=_SCOPE,feasible=bool(best),
               first=[dict(action=_LABEL[k],probability=t["probability"]) for k,t in options.items() if t["feasible"]])
    if best:
        out.update(best_first=_LABEL[best],probability=options[best]["probability"])
    else:
        out["reason"] = "三种走法都受限，请核对手牌空位、现金和留款。"
    return out


def _pct(value):
    if value is None:
        return "—"
    if 0<value<0.000001:
        return "<0.0001%"
    if 0.999999<value<1:
        return ">99.9999%"
    return f"{value*100:.4f}".rstrip("0").rstrip(".")+"%"


def _summary(d):
    best = d["best"]
    if not best:
        return "三种走法都受限。"
    winner = d[best]
    if not winner["probability"]:
        return "三种走法都无法按时达标。"
    advice = {"direct":"不动这张","keep":"买下留手","resell":"买下立刻卖回"}[best]
    text = f"{advice}，接着{winner['best_first']}。"
    gap = d.get("advantage",0.)
    if gap>0:
        text += f"比不动提高{gap*100:.4g}个百分点。"
    a,b = d["keep"],d["resell"]
    if a["feasible"] and b["feasible"] and best!="direct":
        diff = a["probability"]-b["probability"]
        if isclose(a["probability"],b["probability"],rel_tol=2e-14):
            text += "留手和卖回机会相同。"
        else:
            text += ("留手" if diff>0 else "卖回")+f"多{abs(diff)*100:.4g}个百分点。"
    return text


def _conditions(plan):
    t = plan["round_no"]
    label = "或".join("和".join(g) for g in plan["routes"])
    if len(label)>18:
        label = "任一组目标"
    text = f"第{t}轮有{plan['budget']}块，第{plan['deadline']}轮结束前买到{label}。"
    if t+1==plan["deadline"]:
        text += f"下轮到账{plan['credits'][str(t+1)]}块。"
    if keep:=plan.get("payments",{}).get(str(t),{}).get("reserve"):
        text += f"本轮末至少留{keep}块。"
    if not plan["allow_freeze"]:
        text += "全程不锁店。"
    return text


def note(plan):
    d,c = plan["clear_decision"],plan["clear_offer"]
    text = _conditions(plan)+_summary(d)
    text += f"{c['name']}先付{c['buy_price']}块才能买，卖回收{c['sell_price']}块。"
    for k,label in _LABEL.items():
        r = d[k]
        if not r["feasible"]:
            text += f"{label}受限，{r['reason']}。"
            continue
        text += f"{label}后剩{r['left']}块，店里空{r['empty_slots']}格，池内{r['total']}份。"
        text += f"接着{r['best_first']}，达成率{_pct(r['probability'])}。"
        if "no_lock" in r:
            text += f"禁锁时{_pct(r['no_lock'])}。"
    return text+_SCOPE


def tables(plan):
    d,c = plan["clear_decision"],plan["clear_offer"]
    main,ledger = [],[]
    for k,label in _LABEL.items():
        r = d[k]
        row = [label,r.get("best_first") or r["reason"],_pct(r.get("probability"))]
        if plan["allow_freeze"]:
            row.append(_pct(r.get("no_lock")))
        main.append(row)
        if r["feasible"]:
            ledger.append([label,str(r["left"]),str(r["hand_space"]),str(r["empty_slots"]),str(r["total"])])
    headers = ["这张牌","接下来","可锁","禁锁"] if plan["allow_freeze"] else ["这张牌","接下来","达成率"]
    yield f"{c['name']}要不要买走",headers,main,_conditions(plan)+_summary(d)
    if ledger:
        text = f"先付{c['buy_price']}块，马上卖回收{c['sell_price']}块。按手牌空{c['hand_space']}格算，留手占一格，卖回还池。"
        text += "这里还没买目标。锁店过轮才补空格，手刷换整排。" if plan["allow_freeze"] else "这里还没买目标。手刷换整排。"
        yield "买目标前还剩多少",["这张牌","余钱","手牌空位","店里空格","池内份数"],ledger,text
