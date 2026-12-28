"""Compare making one promotion now with following the ordinary shop plan."""
from collections import defaultdict
from dataclasses import replace
from fractions import Fraction
from math import fsum, isclose, nextafter
import re

from .cancellation import check_cancelled
from .level_route import _integer
from .match_pool import match_pool
from .pool_state import promotion_copies, shop_price
from .probability import display_probability
from .reward_chain import _miss
from .round_funding import option_steps
from .round_gift import _names, _same
from .shop_budget import shop_window
from .shop_finish import _routes


MERGE = {
    "type":"object","additionalProperties":False,"required":["buy","held","hand_space"],
    "description":"奖励还没翻。比较在原排买一张立即碰精再找人，和放过这次碰精直接找。"
                  "仅一次普通晋升，立即免费领一人，允许落空后继续买，不计其他效果。"
                  "给领取前的 routes、offers、taken 和预算。purchase_limit 只限另买目标的人数。",
    "properties":{
        "buy":{"type":"string","description":"原排里买下就能晋升的人名，必须也在 offers 里。"},
        "held":{"type":"integer","minimum":1,"maximum":2,"description":"自己已有几张同名初始，计入总占用。"},
        "compare_upgrade":{"type":"boolean","description":"也算先升一级再买这张碰精。当前一至五本，给升本面板价 upgrade_price，原排保留，预算不预扣。"},
        "hand_space":{"type":"boolean","description":"买前手牌有空，合成后也有位置领奖和补人。"},
        "price":{"type":"integer","minimum":0,"maximum":60,"description":"仅题面明确改了碰精用的那张买价时填。"},
    },
}


def _inventory(pool, occupied, recipe, held):
    # The elite represents three pool copies, even for a two-copy recipe.
    # This includes the purchase, so do not subtract a fourth copy.
    taken = dict(occupied)
    taken[recipe] += 3-held
    config = pool.data["ultimate_shop"]
    rule = config["promotion"]
    tier = min(rule["maxTier"],pool.level+rule["tierOffset"])
    by_tier = defaultdict(dict)
    highest = replace(pool,level=tier)
    for row in pool.rows:
        if not highest.blocked(row):
            name,level = row["name"],row["tier"]
            count = config["pool_copies"][str(level)]-taken.get(name,0)
            if count>0:
                by_tier[level][name] = count
    rows = []
    for lv in range(tier,0,-1):
        if by_tier[lv]:
            rows.append((lv,by_tier[lv]))
            if sum(len(row) for _,row in rows)>=rule["count"]:
                break
    return taken,rows,rule["count"]


def _distribution(rows, names):
    # With all extra effects off, non-goal names in the same tier affect
    # exactly the same present and future shop denominators. Solve them once.
    for tier,row in rows:
        others = []
        for n in sorted(row):
            if n in names:
                yield n,[n],True
            else:
                others.append(n)
        if others:
            yield f"其他{tier}阶",others,False


def _weighted(cases):
    if not cases:
        return 0.
    if all(value==1 for mass,value in cases if mass):
        return 1.
    return min(nextafter(1.,0.),fsum(float(mass)*value for mass,value in cases))


def _select(rows, count, branches, relevant, *, no_lock=False):
    # Rank each possible pick by its optimal continuation, then integrate
    # P(this is the best visible pick). The draws exclude the entire name.
    # A miss means NO requested name appeared, not "we chose a filler".
    pools = [row for _,row in rows]
    def chance(item):
        return item[3]["without_freeze" if no_lock else "probability"]
    ordered = sorted(branches,key=lambda b:(-chance(b),not b[2],b[0]))
    unseen,unseen_miss = Fraction(1),_miss(pools,relevant,count) if rows else Fraction(1)
    no_target = unseen_miss
    better = set()
    outcomes,missed,choices = [],[],[]
    for label,group,is_target,trial in ordered:
        if not unseen:
            break
        better.update(group)
        left = _miss(pools,better,count) if rows else Fraction(0)
        mass = unseen-left
        unseen = left
        if not mass:
            continue
        value = chance((label,group,is_target,trial))
        outcomes.append((mass,value))
        if not is_target and unseen_miss:
            rest = _miss(pools,better|relevant,count) if rows else Fraction(0)
            missed.append(((unseen_miss-rest)/no_target,value))
            unseen_miss = rest
        if not no_lock:
            remaining = {tuple(n for n in g if n!=label) for g in trial["routes"]}
            singles = {g[0] for g in remaining if len(g)==1}
            needs = [[]] if () in remaining else [
                list(g) for g in sorted(remaining,key=lambda g:(len(g),g)) if len(g)==1 or not singles.intersection(g)]
            choices.append(dict(choice=label,requested=is_target,selected=float(mass),remaining=needs,
                                probability=value,next=trial["best_first"] if value else "无法按时补齐",
                                stock=trial["stock_after"],opening=trial.get("opening",{})))
    if unseen or unseen_miss:
        raise ValueError("晋升分支未覆盖全部候选，请核对卡池。")
    return dict(probability=_weighted(outcomes),offer_hit=float(1-no_target),
                after_miss=_weighted(missed) if no_target else None,choices=choices)


def _winner(direct,merge):
    if merge is None:
        return "直接找" if direct else "无法按时补齐"
    if not direct and not merge:
        return "无法按时补齐"
    if isclose(direct,merge,rel_tol=2e-14):
        return "两种走法并列"
    return "先碰精" if merge>direct else "直接找"


def _labels(d):
    level = d["level"]
    return (("direct","直接找"),("merge",f"{level}本先碰"),("upgraded",f"升{level+1}再碰"))


def _best_three(d, odds):
    best = max(odds[key] or 0. for key,_ in _labels(d))
    if not best:
        return "无法按时补齐"
    return "或".join(label for key,label in _labels(d) if isclose(odds[key] or 0.,best,rel_tol=2e-14))


def compare(store,code,banned,level,picks,taken,freeze,group,merge,solve):
    if not level or not isinstance(merge,dict) or merge.keys()-MERGE["properties"].keys():
        raise ValueError("请给当前本数、准备碰精的干员、已有同名张数和手牌空位。")
    if merge.get("hand_space") is not True:
        raise ValueError("碰精前手牌必须有空位，合成后也要能领奖和补人。请先确认或腾出位置。")
    if group.get("on_gain",False) is not False:
        raise ValueError("单次碰精对照暂不计其他获得时效果。请确认只算普通晋升并设 on_gain=false。")
    pool = match_pool(store,code,banned,level,picks)
    recipe, = pool.names([merge.get("buy")])
    row = next(r for r in pool.rows if r["name"]==recipe)
    held = promotion_copies(recipe,row.get("traits") or ())-1
    if type(merge.get("held")) is not int or held!=merge["held"]:
        raise ValueError(f"{recipe}需要先持有{held}张初始，再买一张才能晋升。")
    raw,_ = _routes(pool,*(group.get(k) for k in ("routes","owned","targets","slots","candidates")))
    names = set().union(*raw)
    if recipe in names:
        raise ValueError("请把用来碰精的干员和要补的目标分开。这里只比较晋升后另找其他人。")
    if len(names)>10:
        raise ValueError("晋升后比较的目标最多十人，请缩小候选。")
    _,_,occupied = shop_window(pool,[],taken,0,allow_empty=True)
    if occupied.setdefault(recipe,held)<held:
        raise ValueError("碰精干员的总占用必须包含自己持有的初始张数。")
    default = shop_price(pool.data["ultimate_shop"],recipe,str(row["tier"]))
    price = _integer(merge.get("price",default),0,60,"碰精买价")
    options = dict(group,on_gain=False)
    compare_upgrade = merge.get("compare_upgrade",False)
    base = solve(dict(options,merge_cost=0,merge_start="check" if compare_upgrade else None),occupied)
    if recipe not in base["offers"]:
        raise ValueError(f"原排没列{recipe}，不能按现在能买下碰精计算。请核对 offers。")
    if not base["feasible"]:
        raise ValueError(base["reason"])
    offers = base["offers"].copy()
    offers.remove(recipe)
    def evaluate(pool_at_purchase, wallet, raised=False):
        after,rows,count = _inventory(pool_at_purchase,occupied,recipe,held)
        tiers = [dict(tier=t,names=len(r),copies=sum(r.values())) for t,r in rows]
        if wallet["available"] is None:
            return dict(probability=None,feasible=False,reason="本轮升本受限"),tiers,None
        left = wallet["available"]-price
        if left<0:
            return dict(probability=None,feasible=False,shortfall=-left),tiers,None
        branches = []
        kinds = list(_distribution(rows,names)) or [("无可领奖励",[],False)]
        for label,group_names,is_target in kinds:
            check_cancelled()
            branch = dict(options,offers=offers,empty_slots=base["empty_slots"]+1,merge_cost=price)
            if raised:
                branch["merge_start"] = "raised"
            if group_names:
                branch["grant"] = group_names[0]
            trial = solve(branch,after)
            if not trial["feasible"]:
                raise ValueError(trial["reason"])
            branches.append((label,group_names,is_target,trial))
        result = dict(_select(rows,count,branches,names),feasible=True,shortfall=0,
                      left=wallet["cash_before"]-price,offers=offers,
                      empty_slots=base["empty_slots"]+1+wallet.get("extra_slots",0))
        no_lock = _select(rows,count,branches,names,no_lock=True)["probability"] if freeze else None
        return result,tiers,no_lock

    direct = dict(probability=base["probability"],next=base["best_first"] if base["probability"] else "无法按时补齐",
                  opening=base.get("opening",{}),stock=base["stock_after"])
    merged,tiers,merge_odds = evaluate(pool,base)
    best = _winner(direct["probability"],merged["probability"])
    decision = dict(buy=recipe,held=held,price=price,base_price=default,best=best,direct=direct,merge=merged,
                    advantage=merged["probability"]-direct["probability"] if merged["feasible"] else None,
                    tiers=tiers,
                    scope="只比较现在买一张碰精和放过本次碰精。晋升按库存不重名抽，有奖励就立即免费领一人。"
                          f"另买目标最多{base['purchase_limit']}人，碰精和赠送另计。手牌有空，不连合、不卖人、不计其他效果。"
                          "普通店逐格有放回，按社区模型估算。")
    if freeze:
        decision["no_lock"] = dict(direct=base["without_freeze"],merge=merge_odds,
                                    best=_winner(base["without_freeze"],merge_odds))
    result = {k:v for k,v in base.items() if k not in {
        "first","best_first","stock_after","pending","free_after","opening","without_freeze","available",
        "cash_before","upgrade_first","probability","requested_routes","details","unavailable","rows","disabled_gain"}}
    first = [dict(action="直接找",probability=direct["probability"])]
    if merged["feasible"]:
        first.append(dict(action="先碰精",probability=merged["probability"]))
    if compare_upgrade:
        raised,high_tiers,high_odds = evaluate(replace(pool,level=level+1),base["upgrade_first"],True)
        decision.update(upgraded=raised,upgraded_tiers=high_tiers,
                        upgrade_price=base["upgrade_first"]["price"],level=level,
                        scope="只算本次晋升。升一级后原排不变，新增格子暂时空着。晋升按库存不重名抽，有奖励立即免费领一人。"
                              f"另买目标最多{base['purchase_limit']}人，手牌有空，不连合、不卖人、不计其他效果。普通店按社区模型估算。")
        decision.pop("advantage")
        if freeze:
            decision["no_lock"].update(upgraded=high_odds)
            decision["no_lock"]["best"] = _best_three(decision,decision["no_lock"])
        first = [dict(action=label,probability=decision[key]["probability"]) for key,label in _labels(decision)
                 if decision[key]["probability"] is not None]
        decision["best"] = best = _best_three(decision,{key:decision[key]["probability"] for key,_ in _labels(decision)})
    result.update(routes=[list(g) for g in sorted(raw)],merge_decision=decision,first=first,best_first=best,
                  probability=max(q["probability"] for q in first))
    return result


def _chance(p):
    return "—" if p is None else display_probability(p)


def _lead(decision):
    best = decision["best"]
    m = decision["merge"]
    if not m["feasible"]:
        return f"留够必付费用后，买{decision['buy']}碰精还差{m['shortfall']}块。"
    if best in ("两种走法并列","无法按时补齐"):
        return best+"。"
    gap = abs(decision["advantage"])*100
    size = f"{gap:.2f}" if gap>=.005 else "不足0.01"
    return f"{best}更好，领先{size}个百分点。"


def _action(branch):
    if branch["next"]=="锁店" and (buy:=branch.get("opening",{}).get("next_buy")):
        return "锁店，下轮买"+"和".join(buy)
    return branch["next"]


def _need(row):
    if not row["remaining"]:
        return "无可行组"
    if row["remaining"]==[[]]:
        return "已齐"
    goals = ["＋".join(g) for g in row["remaining"]]
    label = "或".join(goals)
    return label if len(label)<=9 else f"{goals[0]}等{len(goals)}组"


def note(plan):
    d = plan["merge_decision"]
    if "upgraded" in d:
        from . import merge_levels
        return merge_levels.note(plan,_labels(d))
    direct,m = d["direct"],d["merge"]
    text = _lead(d)+f"直接找为{_chance(direct['probability'])}，下一步{_action(direct)}。"
    if m["feasible"]:
        text += (f"先花{d['price']}块买{d['buy']}碰精，剩{m['left']}块。"
                 f"奖励里见到目标的机会为{_chance(m['offer_hit'])}，")
        if m["after_miss"] is not None:
            text += f"没见到目标时，领完继续补的机会为{_chance(m['after_miss'])}，"
        text += f"先碰精整条路线为{_chance(m['probability'])}。"
        if d["tiers"]:
            text += "按优先顺序选人。"+"。".join(
                f"领{b['choice']}，{'还缺' if b['remaining'] and b['remaining']!=[[]] else ''}{_need(b)}，{_action(b)}，{_chance(b['probability'])}" for b in m["choices"])+"。"
        else:
            text += "库存全空，没有可领的奖励。"
    if no := d.get("no_lock"):
        text += f"若禁锁，直接找{_chance(no['direct'])}，先碰精{_chance(no['merge'])}。"
    return text+d["scope"]


def tables(plan):
    d = plan["merge_decision"]
    if "upgraded" in d:
        from . import merge_levels
        yield from merge_levels.tables(plan,_labels(d))
        return
    m,direct = d["merge"],d["direct"]
    rows = [["直接找",_action(direct),_chance(direct["probability"])],
            ["先碰精",f"花{d['price']}块买{d['buy']}" if m["feasible"] else f"还差{m['shortfall']}块",
             _chance(m["probability"])]]
    headers = ["走法","现在做什么","达成率"]
    if no := d.get("no_lock"):
        headers[-1] = "可锁"
        headers.append("禁锁")
        for row,key in zip(rows,("direct","merge")):
            row.append(_chance(no[key]))
    text = f"第{plan['round_no']}轮有{plan['budget']}块，算到第{plan['deadline']}轮末。"
    if plan["deadline"]==plan["round_no"]+1:
        text += f"下轮到账{plan['credits'][str(plan['deadline'])]}块。"
    if not no:
        text += "全程不锁店。"
    if m["feasible"]:
        text += f"先碰精剩{m['left']}块，奖励里有目标的机会是{_chance(m['offer_hit'])}。"
        if m["after_miss"] is not None:
            text += f"没见到目标时，继续找的达成率是{_chance(m['after_miss'])}。"
    else:
        text += "已为其他必要支出留钱。"
    yield "买"+d["buy"]+"碰精吗 · "+d["best"],headers,rows,_lead(d)+text
    if m["feasible"] and d["tiers"]:
        for at in range(0,len(m["choices"]),6):
            selected = m["choices"][at:at+6]
            totals = {b["stock"][plan["level"]] for b in selected}
            stock = f"领后本级池剩{next(iter(totals))}份。" if len(totals)==1 else ""
            desc = ("全排看完后按表中顺序选。选到率含优先次序，达成率按领到这位后算。"+stock+d["scope"])
            yield ("奖励亮出后怎么选" if not at else "接上表继续选"),["先领","选到率","还缺","下一步","达成率"],[
                [b["choice"],_chance(b["selected"]),_need(b),_action(b),_chance(b["probability"])]
                for b in selected],desc


# Only inherit a promotion before the purchase. Once bought or revealed, the
# unobserved distribution no longer describes the player's current question.
_MERGE = re.compile(r"(?:买|拿)(?:下)?第([二三23])张([^，,。？?、]{1,12}?)(?:来|去|就能|直接)?(?:碰精|升精|晋升|合成精锐)")
_STOCK = re.compile(r"(?:其他人|别人|队友)(?:已经|已|合计|总共|一共)?(?:占了?|拿走了?|拿了)([0-9]{1,3}|[一二两三四五六七八九十])(?:份|张)([^，,。；？?呢]+)")
_GOAL = re.compile(r"(?:最迟|最晚|到)?下(?:一)?轮(?:末|结束前)?(?:能|想|要|前)?(?:拿到|买到|买齐|凑齐)?"
                   r"([^，,。；？?]{1,32}?)(?:拿到一个就行|有一个就行|任选一人|任意一个(?:就行)?|都要|都拿到|各一张)(?=[。；，,？?]|$)")
_NUMBER = r"(\d{1,3}|[一二两三四五六七八九十])"


_RAISE = re.compile(r"(?:先升|升到?)(?:级到?)?([一二三四五六1-6])?本?(?:了|后)?(?:再|先)?(?:买来|买了再|买再)?碰")
_QUOTE = re.compile(r"(?:面板)?(?:升(?:级)?到?([一二三四五六1-6])本?|升本|面板)价?(?:现在|当前|是|为|需|要|花)*"
                    + _NUMBER + r"[块元金](?=[，,。；！？?]|$)")


def _order(text,levels,number,*,observed=False):
    """Accept only a single quoted step from the explicitly stated shop."""
    current = re.findall(r"(?:现在|当前|本轮|这轮|第?\d{1,2}轮|^|[，,。])([1-6一二三四五六])本(?!先碰)",text)
    prices = _QUOTE.findall(text)
    intents = [""] if observed else _RAISE.findall(text)
    if (len(current)!=1 or len(prices)!=1 or len(intents)!=1 or
            re.search(r"也许|可能|报价不确定|大概|不清楚|不确定|不许升|不能升|(?:已经|刚|已)升",text)):
        return
    level = number(current[0])
    target,price = prices[0]
    if (level>=6 or any(v and number(v)!=level+1 for v in (target,intents[0]))
            or any(number(v) not in (level,level+1) for v in levels)
            or any(number(v)!=level for v in re.findall(r"([1-6一二三四五六])本先碰",text))):
        return
    return level,number(price)


def _original(text,parse,number,*,purchase=None):
    buy = [purchase] if purchase else _MERGE.findall(text)
    goals = _GOAL.findall(text)
    explicit = re.findall(r"(?:最迟|最晚|到)?下(?:一)?轮(?:末|结束前)?(?:想|必须|得|要)?"
                          r"(买齐|凑齐|买到|拿到)([^，,。；？?]{1,32})(?=[。；，,？?]|$)",text)
    if len(buy)!=1 or len(goals)>1 or len(explicit)>1 or not (goals or explicit):
        return
    stated = not goals
    if stated:
        goals = [explicit[0][1]]
    ordinal,buyer = buy[0]
    held = number(ordinal)-1
    names = re.split(r"或者?|、|[和与加＋+]",goals[0])
    if (buyer not in _names() or buyer in names or not set(names).issubset(_names())
            or len(names)!=len(set(names)) or len(names)>10):
        return
    both = (explicit[0][0] in ("买齐","凑齐") if stated else
            bool(re.search(r"都要|都拿到|各一张",_GOAL.search(text)[0])))
    if both and (len(names)!=2 or "或" in goals[0]):
        return
    if not both and (re.search("[和与加＋+]",goals[0]) or (stated and "、" in goals[0])):
        return
    if not purchase and not re.search(r"(?:直接(?:找|刷|追)|省(?:下)?钱|不碰精|跳过碰精)",text):
        return
    present = re.findall(r"(?:手里|手上|我有|我已有|手牌里)(?:有|已经有|已有)?([12一二两])张([^，,。；？?、]+)",text)
    levels = re.findall(r"([1-6一二三四五六])本",text)
    shown = re.findall(r"(?:当前排|这排|原排|商店|店里|眼前)(?:现在)?(?:只有|有|只剩|是)([^，,。；？?]+)",text)
    order = None
    if _RAISE.search(text) or (purchase and _QUOTE.search(text)):
        if not levels:
            return
        order = _order(text,levels,number,observed=bool(purchase))
        if not order:
            return
    if ((not order and len(levels)!=1) or len(present)!=1 or present[0][1]!=buyer or number(present[0][0])!=held
            or len(shown)!=1 or not re.search(r"手牌(?:还)?有(?:[1-9一二两三四五六七八九]个?)?空|手牌没满",text)
            or not re.search(r"没(?:有)?(?:其他|额外)效果|不算(?:其他|额外|获得时)效果|不计(?:其他|额外|获得时)效果",text)
            or re.search(r"手牌(?:已|已经)?满|手牌没空|另开|换局|新局|不扣池|不占(?:池|库存)|连合|额外三选一|"
                         r"(?:已经|刚刚|刚|已)(?:经)?(?:碰|领|选|买)|(?:晋升|奖励|三选一|3选1)(?:已|已经|刚刚|刚)?"
                         r"(?:翻|亮|开了|给了|是|有)|(?:翻|亮)出来了",text)):
        return
    offers = shown[0].split("、")
    if buyer not in offers or not set(offers).issubset(_names()):
        return
    normalized = re.sub("拿到一个就行|有一个就行","任意一个就行",text)
    if stated:
        verb,goal = explicit[0]
        if not both:
            normalized = normalized.replace(verb+goal,goal+"任意一个就行",1)
    elif both:
        normalized = normalized.replace(_GOAL.search(text)[0],"下轮买齐"+"和".join(names))
    origin = parse(normalized,())
    if ("budget" not in origin or not origin.get("跨轮组合") or origin["round_no"]>=15
            or {"原条件","另给待分","次轮对照","补钱时点","本轮实况","补位范围"} & origin.keys()):
        return
    taken = {buyer:held}
    seen = set()
    for count,name in _STOCK.findall(text):
        if name not in _names() or name in seen:
            return
        taken[name] = number(count)+(held if name==buyer else 0)
        seen.add(name)
    for k in ("双人目标","双人商店","备选组合","备选明牌","备选条件","题设总占用","在场占用"):
        origin.pop(k,None)
    if re.search("普通(?:经济)?(?:清零|不结转)",text):
        origin["economy"] = "普通"
    if re.search("没免费|没免刷|没有免费刷新",text):
        origin["initial_free"] = 0
    routes = [sorted(names)] if both else sorted([n] for n in names)
    decision = dict(buy=buyer,held=held,hand_space=True)
    level = number(levels[0])
    if order:
        level,quote = order
        if any(t.get("opening_level",level+1)!=level+1 for t in origin.get("升本要求",{}).values()):
            return
        origin.update(当前本数=level,升本面板价=quote)
        decision["compare_upgrade"] = True
    return dict(origin,purchase_limit=2 if both else 1,碰精目标=routes,
                碰精决策=decision,
                碰精条件=dict(level=level,deadline=origin["round_no"]+1,
                              offers=offers,taken=taken,on_gain=False))


def follow(question,previous,parse,number):
    turns = [*previous[-6:],question]
    revealed = any("三选一" in q or "3选1" in q for q in turns)
    if not revealed and not any(_MERGE.search(q) for q in turns):
        return
    for i in range(len(turns)-1,-1,-1):
        if re.search(r"(?<![下上每])第?(?:[1-9]|1[0-5]|十[一二三四五]?|[一二三四五六七八九])轮",turns[i]) and "块" in turns[i]:
            break
    else:
        return
    lines = [re.sub(r"\s+","",part) for part in turns[i:]]
    if revealed and any("买" in q or "拿" in q for q in lines):
        from .round_claim import standalone
        if direct := standalone(lines,parse,number):
            return direct
    length = 1 if _MERGE.search(lines[0]) else 2
    if len(lines)<length:
        return
    context = _original("。".join(lines[:length]),parse,number)
    if not context:
        return
    start = context["round_no"]
    for at,line in enumerate(lines[length:],length):
        part = re.sub(r"^(?:如果|那|要是)?","",line).rstrip("呢？?。！")
        if m := _STOCK.fullmatch(part):
            if m[2] not in _names():
                return
            spec = context["碰精决策"]
            context["碰精条件"]["taken"][m[2]] = number(m[1])+(spec["held"] if spec["buy"]==m[2] else 0)
        elif m := re.fullmatch(r"(?:我)?(?:现在)?(?:我)?(?:手里|手上|余额)(?:改成|改为|有|只有|其实是|是)?" + _NUMBER + "块",part):
            context["budget"] = number(m[1])
        elif m := re.fullmatch(r"下(?:一)?轮(?:总收入|收入|只给|只发)(?:改成|改为|是)?" + _NUMBER + "块",part):
            context.setdefault("题设未来到账",{})[start+1] = number(m[1])
        elif m := re.fullmatch(r"(?:两轮各|每轮)(?:最多|至多)?手刷" + _NUMBER + "次",part):
            context["手刷上限"] = {start:number(m[1]),start+1:number(m[1])}
            context.pop("每轮上限",None)
            context.pop("禁手刷",None)
        elif m := re.fullmatch(r"(?:升本|面板|升本面板)价(?:改成|改为|是|其实是)" + _NUMBER + "块",part):
            if not context["碰精决策"].get("compare_upgrade"):
                return
            context["升本面板价"] = number(m[1])
        elif m := re.fullmatch(r"(?:这轮|本轮|现在)(?:已有|有|还剩)" + _NUMBER + "次(?:免费刷(?:新)?|免刷)",part):
            context["initial_free"] = number(m[1])
        elif part in ("可锁店","可以锁店","改成可锁店","不锁店","改成不锁店","禁锁","禁止锁店"):
            context["allow_freeze"] = "可" in part
        else:
            from .round_claim import resume
            return resume(context,"。".join(lines[:length]),lines[at:],number)
    return context


def defaults(context,args):
    if not (decision:=context.get("碰精决策")):
        return {}
    conditions = context["碰精条件"]
    if (not _same(args.get("routes"),context["碰精目标"]) or args.get("budget")!=context["budget"]
            or args.get("deadline")!=conditions["deadline"] or args.get("level",conditions["level"])!=conditions["level"]
            or args.get("ban_code",context.get("ban_code"))!=context.get("ban_code")
            or any(k in args for k in ("promotion","played","missed_rows","route_scores","occupancy_limit",
                                        "spend_confidence","compare_next","banned_covenants"))
            or args.get("compare_pair") or args.get("funding_times")):
        return {}
    wanted = dict(conditions,merge_now=decision)
    if decision.get("compare_upgrade"):
        wanted["upgrade_price"] = context["升本面板价"]
    for key in ("initial_free","allow_freeze","economy"):
        if key in context:
            wanted[key] = context[key]
    out = {k:v for k,v in wanted.items() if k not in args}
    # Keep an explicit scenario intact, including an actual zero stock count.
    if isinstance(args.get("taken"),dict) and set(args["taken"])<=_names():
        out["taken"] = {**conditions["taken"],**args["taken"]}
    if steps := option_steps(context,args.get("steps",[]),conditions["deadline"]):
        out["steps"] = steps
    return out


def matches(context,plan):
    if not (request:=context.get("碰精决策")):
        return True
    decision = plan.get("merge_decision",{})
    if request.get("compare_upgrade",False)!=("upgraded" in decision):
        return False
    if "upgraded" in decision and decision["upgrade_price"]!=context["升本面板价"]:
        return False
    if (decision.get("price")!=request.get("price",decision.get("base_price"))
            or any(decision.get(k)!=request[k] for k in ("buy","held"))
            or not _same(plan.get("routes"),context["碰精目标"])):
        return False
    for k,v in context["碰精条件"].items():
        if k=="offers":
            if sorted(plan.get(k,[]))!=sorted(v):
                return False
        elif k=="taken":
            if any(plan.get(k,{}).get(n,0)!=v.get(n,0) for n in set(plan.get(k,{}))|set(v)):
                return False
        elif plan.get(k)!=v:
            return False
    return True
