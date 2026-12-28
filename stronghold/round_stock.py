"""Preserve shared-stock facts, the requested purchase and the already visible row."""
import re
from functools import lru_cache

from .ban_codes import CORE, VERSION
from .pool_state import snapshot
from .probability import display_probability


_NAME = r"([\u3400-\u9fff·]{1,12}?)"
_EMPTY = (
    re.compile(r"队友(?:已经|已)?把(?:所有|全部)" + _NAME + r"(?:都|全)?(?:买走|拿走|拿光|买光)了?"),
    re.compile(r"队友(?:已经|已)?把" + _NAME + r"(?:全都?|都)?(?:拿光|买光|拿完|买完)了?"),
    re.compile(r"队友(?:已经|已)?把" + _NAME + r"(?:全都?|都|全部)(?:买走|拿走)了?"),
    re.compile(_NAME + r"(?:已经|已)?(?:全都?|都|全部)被队友(?:拿走|买走|买光|拿光|拿完|买完)了?"),
    re.compile(_NAME + r"(?:已经|已)?被队友(?:全都?|都|全部)?(?:拿光|买光|拿完|买完)了?"),
    re.compile(_NAME + r"(?:已经|已)?被队友(?:全都?|都|全部)(?:拿走|买走)了?"),
    re.compile(_NAME + r"(?:的)?库存(?:已|已经)?(?:空了?|清空|耗尽|为零|为0)"),
)
_LEFT = re.compile(_NAME + r"(?:的)?(?:库存|在池里|在池中)(?:现在)?(?:还|只)?剩下?(\d{1,2}|十[一二三四五六七八九]?|[零一两二三四五六七八九])[张份]")
_PAIR = re.compile(r"(?:买齐|凑齐|买下|要买下?)" + _NAME + r"(?:和|与|加|、|[+＋])" + _NAME
                   + r"(?:各[一1]张|各[一1]份)?(?=[，,。！？?；;]|$)")
SHOP_ROW = re.compile(r"当前排|本排|这一?排|眼前|店里|商店里?|明牌|原排|换排")
_SINGLE = re.compile(r"(?:当前排|这一?排|眼前|店里|商店里?|本排)(?:现在)?只有" + _NAME + r"(?:有用|一张)?(?=[，,。！；;]|$)")
_BOUGHT_ALL = re.compile(r"(?:再加上|另外|还有)?队友(?:也|还)?(?:已经|已)?(?:拿走|买走)(?:全部|所有)(\d{1,2})[份张]" + _NAME + r"(?=[，,。；;！]|$)")
_UNCERTAIN = re.compile(r"如果|假如|要是|可能|也许|不确定|还是|难道|是否|假设|听说|好像|貌似")
_RESET = re.compile(r"卖了|卖掉|卖出|卖回|放回|退回|还回|重新入池|回池|满池|没拿光|没拿完|没买光|没有拿光")
_REPLACE_GOAL = re.compile(r"改追|改成只|改为只|改成买|改为买|买到任意|只买|只要买|只需要买|换目标|不再需要|不需要再买")


@lru_cache(maxsize=1)
def _caps():
    data = snapshot(VERSION)
    copies = data["ultimate_shop"]["pool_copies"]
    return {row["name"]:copies[str(row["tier"])] for row in data["operators"]
            if not row["special"] and "shop_copies" not in row}


def observed(clause,round_no):
    """One confirmed useful card in the player's current shop."""
    if (_UNCERTAIN.search(clause) or re.search(r"上轮|之前|队友|别人|对手|下轮|上一?排|曾经|新开|[?？]",clause)):
        return None
    if m := _SINGLE.search(clause):
        prefix = clause[:m.start()]
        if (not prefix or re.fullmatch(r"现在|改为|改成|本轮|当前|我的?|这轮",prefix)
                or re.search(r"(?<!\d)第?" + str(round_no) + r"轮$",prefix)):
            return m[1] if m[1] in _caps() else None
    return None


_CORE_NAMES = {alias:name for name in CORE for alias in (name,name[0])}
_GROUP = r"([三六36])(" + "|".join(sorted(_CORE_NAMES,key=len,reverse=True)) + r")"
_GOAL_END = r"(?=[，,。？?！；;有能怎的]|$)"
_BOARD = re.compile(_GROUP + r"(?:和|加|[、+＋])?" + _GROUP + _GOAL_END)
_NAMED = "(" + "|".join(map(re.escape,CORE)) + r")([三六36])人"
_HEADCOUNT = re.compile(_NAMED + r"(?:和|与|[、+＋])" + _NAMED + _GOAL_END)
_NO_TARGET = re.compile(r"(?:眼前|本排|当前排|这排|店里|商店里?)(?:没货|没(?:有)?目标|都没用|没有有用的牌)")
_PAY_EACH = re.compile(r"(?:接下来|之后|后面|未来|后)([两二三四2-4])轮(?:都|各|每轮)(?:只)?(?:给|发)"
                       r"(\d{1,3}|十[一二三四五六七八九]?|[零一二两三四五六七八九])[块金元]")


def _regular_shop(context,questions,goal,number):
    """Accept only a definite amount per turn, with no change to the time span."""
    clauses = [c for q in questions for c in re.split(r"[，,。；;！]",re.sub(r"\s+","",q))]
    if any(re.fullmatch(r"(?:没有|没|无)免费手?刷(?:和其他开销)?",c) for c in clauses):
        if not any(re.search(r"赠刷|免刷|(?<!没)有免费|[一二三四1-9]次免费|免费.*改",c) for c in clauses):
            goal["no_free"] = True
    if any(re.fullmatch(r"(?:没有|没|无)(?:免费手?刷和)?其他开销",c) for c in clauses):
        if not any(re.search(r"另花|另付|还要花|额外支出|先付|先交|留款|要留|还需付",c) for c in clauses):
            goal["no_cost"] = True
    fixed = None
    for raw in questions:
        text = re.sub(r"\s+","",raw)
        mentions = [c for c in re.split(r"[，,。；;！]",text)
                    if re.search(r"(?:接下来|之后|后面|未来|后)[两二三四2-4]轮.{0,12}(?:给|发|收入|合计|总共|到账)|收入改|改用基础",c)]
        if mentions:
            fixed = _PAY_EACH.fullmatch(mentions[0]) if len(mentions)==1 else None
    if not fixed or context.get("额外收入") or context.get("另给待分") or context.get("逐轮收支"):
        return
    start = context["round_no"]
    count,cash = map(number,fixed.groups())
    if start+count != goal["deadline"] or cash>100:
        return
    amounts = context.setdefault("题设未来到账",{})
    for r in range(start+1,start+count+1):
        amounts.setdefault(r,cash)
    goal["regular_income"] = True


def _incomes(goal,context,args):
    if not goal.get("regular_income") or args.get("bounties") or args.get("settlements"):
        return {}
    steps = args.get("steps",[])
    if not isinstance(steps,list):
        return {}
    plan = {}
    for s in steps:
        if (not isinstance(s,dict) or type(r := s.get("round_no")) is not int or r in plan
                or "extra" in s or not context["round_no"]<=r<=goal["deadline"]):
            return {}
        plan[r] = s.copy()
    for r,amount in context["题设未来到账"].items():
        if context["round_no"]<r<=goal["deadline"]:
            plan.setdefault(r,{"round_no":r}).setdefault("income",amount)
    return {"steps":[plan[r] for r in sorted(plan)]} if list(plan.values())!=steps else {}


def read_board(context,questions,number):
    """For a named, unrestricted board, compare against all legal minimal pairs."""
    if not (context.get("在场占用") and context.get("ban_code")):
        return
    text = re.sub(r"\s+", "", "。".join(questions))
    stock = context.get("题设总占用",{})
    if stock:
        # Remove only the exact, independently verified full-pool statements.
        def verified(m):
            count,name = m.groups()
            return "" if stock.get(name) == int(count) == _caps().get(name) else m[0]
        text = _BOUGHT_ALL.sub(verified,text)
        def clear_empty(clause):
            for pattern in _EMPTY:
                if (m := pattern.fullmatch(clause)) and stock.get(m[1]) == _caps().get(m[1]) and m[1] in stock:
                    return ""
            return clause
        text = "".join(clear_empty(c) for c in re.split(r"([，,。；;！])",text))
    if (not re.search(r"空[两二2]格|再[补上][两二2]人",text)
            or not re.search(r"外满池|其[他余]满池|没有(?:别的|其他)占用|其[他余]只扣我(?:场上|在场)各[一1][份张]",text)
            or re.search(r"自选|外援|转职|候选|只(?:考虑|算|选|要|看|能买|许)|限定|除外|不计|别算|不算|不考虑|"
                         r"换成|换人|换下|重开|新一局|换局|卖掉|精锐|新占|队友|拿走|买走|换排|不留|不保留|剩[下余]?\d+[张份]",text)):
        return
    goals = _BOARD.findall(text)
    goals.extend((a,x,b,y) for x,a,y,b in _HEADCOUNT.findall(text))
    levels = re.findall(r"第?"+str(context["round_no"])+r"轮[，,]?([1-6一二三四五六])本",text)
    deadlines = re.findall(r"第?(\d{1,2})轮末",text)
    shops = [c for c in re.split(r"[，,。；;！]",text) if SHOP_ROW.search(c)]
    if any(len(v)!=1 for v in (goals,levels,deadlines,shops)):
        return
    if _NO_TARGET.fullmatch(shops[0]):
        visible = []
    elif card := observed(shops[0],context["round_no"]):
        visible = [card]
    else:
        return
    a,x,b,y = goals[0]
    targets = {_CORE_NAMES[x]:number(a),_CORE_NAMES[y]:number(b)}
    if len(targets) != 2 or not context["round_no"] < int(deadlines[0]) <= 15:
        return
    from .match_pool import match_pool
    from .shop_finish import prepare_routes
    try:
        pool = match_pool(None,context["ban_code"],None,number(levels[0]),None)
        _,routes,info = prepare_routes(pool,owned=list(context["在场占用"]),targets=targets,
                                        slots=2,offers=visible,taken=stock)
    except ValueError:
        return
    names = set().union(*routes)
    if routes and set(visible)<=names and len(names) <= 10 and all(len(row)==2 for row in routes):
        context["补位范围"] = dict(routes=info["routes"],taken=info["taken"],targets=targets,
                                   offers=info["offers"],level=pool.level,deadline=int(deadlines[0]))
        if not visible:
            _regular_shop(context,questions,context["补位范围"],number)


def defaults(context,args):
    """Carry the original shop only for the same complete roster or route set."""
    goal = context.get("补位范围")
    if (not goal or args.get("level") != goal["level"]
            or args.get("deadline") != goal["deadline"] or args.get("ban_code",context["ban_code"]) != context["ban_code"]
            or any(args.get(k) for k in ("picks","banned_covenants","elite","candidates"))):
        return {}
    try:
        if "routes" in args:
            if sorted(sorted(r) for r in args["routes"]) != goal.get("requested",goal["routes"]):
                return {}
        elif (not isinstance(args.get("owned"),list) or sorted(args["owned"]) != sorted(context["在场占用"])
              or args.get("targets") != goal["targets"] or args.get("slots",goal.get("slots",2)) != goal.get("slots",2)):
            return {}
    except TypeError:
        return {}
    if context.get("接续开店"):
        result = _incomes(goal,context,args)
        if (context.get("占用门槛") and "occupancy_limit" not in args
                and args.get("budget")==context["budget"] and args.get("offers",goal["offers"])==goal["offers"]
                and not any(args.get(k) for k in ("played","funding_times","compare_next","compare_pair","spend_confidence"))):
            result["occupancy_limit"] = context["占用门槛"]
        if "owned" in args and "slots" not in args:
            result["slots"] = 1
        if "offers" not in args:
            result["offers"] = goal["offers"]
        return result
    if goal["offers"] and args.get("offers",goal["offers"]) == goal["offers"]:
        result = {} if "offers" in args else {"offers":goal["offers"]}
        if (args.get("budget")==context.get("budget") and not args.get("bounties")
                and not args.get("settlements") and not args.get("funding_times")
                and isinstance(args.get("taken",{}),dict)
                and all(goal["taken"].get(k,0)==n for k,n in args.get("taken",{}).items())):
            from .round_funding import option_steps
            if steps := option_steps(context,args.get("steps",[]),goal["deadline"]):
                result["steps"] = steps
            if events := context.get("本轮实况"):
                if "played" not in args:
                    result["played"] = events
                if (context.get("末轮空排") and "missed_rows" not in args and args.get("played",events)==events
                        and not args.get("compare_pair")):
                    result["missed_rows"] = context["末轮空排"]
        return result
    if not goal["offers"] and not args.get("offers"):
        result = _incomes(goal,context,args)
        events = context.get("本轮实况")
        if (events and args.get("budget")==context.get("budget")
                and not any(args.get(k) for k in ("bounties","settlements","funding_times","purchase_prices"))
                and isinstance(args.get("taken",{}),dict)
                and all(goal["taken"].get(k,0)==n for k,n in args.get("taken",{}).items())):
            from .round_pairs import _same_events
            given = args.get("played",events)
            if _same_events(events,given):
                result["played"] = [{**event,**raw} for event,raw in zip(events,given)]
                if "initial_free" in context and "initial_free" not in args:
                    result["initial_free"] = context["initial_free"]
        return result
    return {}


def added(before,after):
    """A pure increase in known occupancy with an unchanged board and shop."""
    old,new = (c.get("补位范围",{}) for c in (before,after))
    if not old or not new or before.get("另给待分"):
        return {}
    if any(old[k] != new[k] for k in ("offers","targets","level","deadline")):
        return {}
    previous,current = old["taken"],new["taken"]
    if not previous.items() < current.items():
        return {}
    extra = {name:n for name,n in current.items() if name not in previous}
    return extra if extra.items() <= _caps().items() else {}


def together_question(text):
    """Refer to the first fresh row without rewriting the original visible shop."""
    text = re.sub(r"\s+", "", text)
    if re.search(r"换局|新一局|重开|队友|上局|刷(?:新)?之?前", text):
        return ""
    for phrase in reversed(re.split(r"[。！？!?；;]", text)):
        if not re.search(r"同一?排|一起(?:出|来|刷)|同时(?:出|来|刷)|两种目标|两张目标", phrase):
            continue
        if re.search(r"[三四五六七八九十3-9](?:种|张|个(?:人|目标)|人|位)|只有一|只出一|"
                     r"(?:没[有能]?|不[是能]?)(?:在)?(?:同一?排|一起|同时)", phrase):
            return ""
        if re.search(r"(?:首次?|第[一1]次?)(?:手动?)?刷", phrase):
            return "手刷"
        if re.search(r"首排新牌|第[一1]排新牌|首次来牌", phrase):
            return "新排"
    return ""


def together_rows(plan):
    """Exactly two distinct target names in the first newly drawn row."""
    reveal = plan.get("next_row") or {}
    entries = reveal.get("two_targets")
    if not entries or not plan.get("probability"):
        return None
    fixed = reveal["required"]
    costs = plan["details"]
    legend = {}
    rows = []

    def group(names):
        if fixed in names:
            return fixed
        label = str(costs[names[0]]["price"]) + "块"
        legend[label] = "、".join(names)
        return label

    def chance(v):
        return "100%" if v == 1 else "0%" if v == 0 else display_probability(v)

    for item in entries:
        a,b = map(group,item["groups"])
        seen = "＋".join(part if part==fixed else part.removesuffix("块") for part in (a,b))
        action = item["action"]
        if action in ("买前者","买后者"):
            name = a if action=="买前者" else b
            action = "买"+name if name==fixed else ("买左边" if name==a else "买右边")
        if item["then"]:
            action += "再"+item["then"]
        odds = [chance(v) if v is not None else "买不了" for v in item["buy"]]
        rows.append([seen,*odds,item["instead"]+" "+chance(item["wait"]),action])
    method = "手刷" if reveal["manual"] else "开店"
    note = (f"第{reveal['round_no']}轮{method}后有{reveal['money']}块。{fixed}要{costs[fixed]['price']}块。左右按表内顺序，数字是搭档买价。"
            + "。".join(label+"搭档有"+names for label,names in legend.items())
            + "。两名搭档不能凑成一组。只看恰有两种不同目标同排，按先买谁或先不买分别算后续买齐率。"
              "买不了指付不起或须留款。机会相同时只列一种走法。")
    if any(item["next_paid"] for item in entries):
        if all(item["next_paid"] for item in entries if item["then"]=="锁店"):
            note += "先买一人再锁店的走法，下轮能付清另一人。"
        else:
            for row,item in zip(rows,entries):
                if item["next_paid"]:
                    row[-1] += "，下轮买齐"
    return rows,note


def lineup_rows(plan):
    """Show first-row conditional decisions separately from the pre-roll chance."""
    reveal = plan.get("next_row") or {}
    options = reveal.get("buy_or_wait")
    if not options or reveal.get("required") not in options or not plan.get("probability"):
        return None
    fixed = reveal["required"]
    partners = sorted(set(options)-{fixed})
    rows = []
    groups = {}
    for name in (fixed,*partners):
        option = options[name]
        price = plan["details"][name]["price"]
        key = (name==fixed,price,option["left"],option["buy"],option["instead"],option["wait"])
        groups.setdefault(key,[]).append(name)
    for (_,price,left,buy,move,wait),names in groups.items():
        if buy is None:
            choice = move if wait else "无解"
            cost = "买不起" if reveal["money"]<price else "须留款"
            chance = "—"
        else:
            cost = f"余{left}块"
            chance = display_probability(buy)
            choice = ("无解" if buy==wait==0 else "都行" if buy==wait else
                      "买下" if buy>wait else move)
        rows.append(["、".join(names),cost,chance,move+" "+display_probability(wait),choice])
    when = "手刷" if reveal["manual"] else "开店"
    note = (f"{fixed}必买，再从{'、'.join(partners)}中买一人。第{reveal['round_no']}轮首次{when}后有{reveal['money']}块。"
            "只来一种目标时，分别算立刻买和先不买的后续买齐率。先不买列出最佳走法。多种目标同排时另算。")
    if plan.get("economy")=="普通":
        wallets = [s["opening"]-s["due"]+s["late"]-s["spend"]-s["reserve"]
                   for s in plan.get("dry_route",()) if s["round_no"]>reveal["round_no"]]
        bought = [options[n] for n in partners if options[n]["buy"] is not None]
        price = plan["details"][fixed]["price"]
        if (bought and wallets and len(wallets)==plan["deadline"]-reveal["round_no"]
                and all(x["buy"]==0 and x["left"]<price for x in bought) and max(wallets)<price):
            note += (f"{fixed}要{price}块。先买搭档后本轮余钱不够，后面每轮最多{max(wallets)}块，"
                     "余钱又会清零。")
    return rows,note


def board_difference(context,plan):
    if not (goal := context.get("补位范围")):
        return ""
    if context.get("接续开店"):
        if (plan.get("round_no")!=context["round_no"] or plan.get("budget")!=context["budget"]
                or plan.get("played") or plan.get("empty_slots") or plan.get("slots",1)!=1
                or plan.get("purchase_limit")!=1 or plan.get("purchase_prices")):
            return f"已到第{context['round_no']}轮开店后，手上{context['budget']}块，只剩一格，上轮操作不能再扣一次。"
        if plan.get("routes")!=goal["routes"]:
            return "按购后阵容保留全部能补最后一格的搭档。"
    if plan.get("level") != goal["level"] or plan.get("deadline") != goal["deadline"]:
        return f"题设从{goal['level']}本算到第{goal['deadline']}轮末。"
    used = {name:n for name,n in plan.get("taken",{}).items() if n}
    if used != goal["taken"] or plan.get("picks"):
        if context.get("题设总占用"):
            return "请核对在场名单和队友占用，每人的库存只扣一次，不额外自选。"
        return "请核对在场占用，题设没有其他占用或自选。"
    if plan.get("routes") != goal["routes"] or (plan.get("targets") and plan["targets"] != goal["targets"]):
        return f"空两格时有{len(goal['routes'])}组合法补位。用原阵容和人数目标重新找全搭档，买得起哪些再按钱算。"
    candidates = set().union(*goal["routes"])
    if set(plan.get("offers",())) & candidates != set(goal["offers"]) & candidates:
        if not goal["offers"]:
            return "题设眼前没有目标，本次提前放入了可买的搭档。"
        return "题设原排只有"+"、".join(goal["offers"])+"有用，请核对明牌。"
    if goal.get("no_free") and (plan.get("initial_free") or any(plan.get("free_grants",{}).values())):
        return "题设没有免费手刷。"
    if goal.get("no_cost") and any(s.get(k) for s in plan.get("dry_route",()) for k in ("due","spend","reserve")):
        return "题设没有其他开销，请核对另付费用或留款。"
    if goal.get("regular_income"):
        for r,amount in context["题设未来到账"].items():
            if plan.get("credits",{}).get(str(r)) != amount:
                return f"题设第{r}轮新发{amount}块，请核对每轮到账。"
    return ""


def stock_update(line):
    """A standalone count correction can sit between two actual shop actions."""
    text = re.sub(r"\s+","",line)
    text = re.sub(r"^(?:更正|说错了|我看错了)[，,。]","",text)
    match = re.fullmatch(r"([^，,。；;！!？?]+)(?:[，,。；;！!]"
                         r"(?:(?:其他|其余|别的)(?:条件)?(?:都)?(?:不变|照旧)[，,。]?)?"
                         r"(?:那?(?:还能(?:达成|买齐|买到|凑齐)吗|怎么办|还有机会吗|接下来呢|概率多少|差多少个百分点|少了多少个百分点))?[。！!?？]?)?",text)
    return bool(match and not _UNCERTAIN.search(match[1])
                and any(p.fullmatch(match[1]) for p in (*_EMPTY,_LEFT,_BOUGHT_ALL)))


def read(context, questions, number):
    """Bind only definite total stock, never estimates or the absence of a card in one row."""
    if not any(re.search(r"库存|拿光|拿走|拿完|买光|买完|买走|在池[里中]", q) for q in questions):
        return
    caps = _caps()
    taken = {}
    pair = shown = None
    for raw in questions:
        text = re.sub(r"\s+", "", raw)
        if re.search(r"新一局|重开|换局|换了局",text):
            taken.clear()
            pair = shown = None
        if _REPLACE_GOAL.search(text):
            pair = None
        choices = _PAIR.findall(text)
        if choices:
            pair = None
            if (len(choices) == 1 and len(set(choices[0])) == 2 and set(choices[0]) <= caps.keys()
                    and not re.search(r"任选|任意|或者|也算赢|二选一", text)):
                pair = sorted(choices[0])
        for part in re.split(r"[，,。；;！]",text):
            if SHOP_ROW.search(part):
                shown = observed(part,context["round_no"])
        for match in re.finditer(r"([^，,。！？?；;]+)([，,。！？?；;]|$)",text):
            clause, end = match.groups()
            if end in ("？","?") or _UNCERTAIN.search(clause):
                continue
            if _RESET.search(clause):
                mentioned = {name for name in taken if name in clause}
                if not mentioned and re.fullmatch(r"(?:后来|之后|又|再)?(?:卖掉|卖了|卖出|卖回|退回|放回)了?",clause):
                    taken.clear()
                for name in mentioned or (set(taken) if clause in ("满池","恢复满池","现在满池") else ()):
                    taken.pop(name)
            if m := _BOUGHT_ALL.fullmatch(clause):
                count,name = int(m[1]),m[2]
                if caps.get(name) == count:
                    taken[name] = count
                else:
                    taken.pop(name,None)
            elif m := _LEFT.fullmatch(clause):
                name, count = m[1],number(m[2])
                if name in caps:
                    if count <= caps[name]:
                        taken[name] = caps[name] - count
                    else:
                        taken.pop(name,None)
            else:
                for pattern in _EMPTY:
                    if (m := pattern.fullmatch(clause)) and m[1] in caps:
                        taken[m[1]] = caps[m[1]]
                        break
    if not taken:
        return
    context["题设总占用"] = taken
    if pair and not any(re.search(r"替补|替换|代替|可换|可以?换成|二选一",q) for q in questions):
        context["原定组合"] = pair
        if shown in pair:
            context["原排目标"] = [shown]


def difference(context, plan):
    if not context.get("题设总占用"):
        return ""
    differences = []
    for name, count in context["题设总占用"].items():
        if plan.get("unavailable",{}).get(name) == "本局出池":
            continue
        actual = plan.get("taken",{}).get(name,0)
        if count != actual:
            differences.append(f"{name}已占{actual}份，题设为{count}份")
    if differences:
        suffix = f"。另有{len(differences)-4}人的占用不同" if len(differences)>4 else ""
        return "本次按" + "。".join(differences[:4]) + suffix + "。"
    if pair := context.get("原定组合"):
        required = plan.get("requested_routes",plan.get("routes"))
        if required != [pair]:
            return f"题设要买齐{'和'.join(pair)}，这次试算的目标不同。"
        if "原排目标" in context:
            visible = set(plan.get("offers",())) & set(pair)
            if visible != set(context["原排目标"]):
                return "题设原排只见" + "、".join(context["原排目标"]) + "，本次明牌不同。"
    return ""


def guide(context):
    if not (taken := context.get("题设总占用")):
        return ""
    tip = f"普通池已占总数{taken}，按taken合计一次。库存空了不影响此前已亮出的明牌。"
    if old := context.get("原条件",{}).get("补位范围"):
        baseline = {k:old["taken"].get(k,0) for k in taken}
        tip += (f"对比队友增加占用前后，用同一阵容和明牌各算一次。原条件taken={baseline}，更改后taken={taken}。"
                "其余在场占用由owned计入，按两次买齐率的原值求百分点差。")
    if pair := context.get("原定组合"):
        tip += f"仍要买齐{'和'.join(pair)}，routes保持同一组，不得删去缺货的人。"
    if seen := context.get("原排目标"):
        tip += f"原排的目标只有{'、'.join(seen)}。"
    return tip


def _names(route):
    return "和".join(route)


def _blocked_name(plan, name):
    reason = plan["unavailable"][name]
    count = plan.get("taken",{}).get(name,0)
    suffix = f"（已占{count}份）" if reason == "库存已空" and count else ""
    return name + reason + suffix


def lineup_reason(plan):
    summary = plan["blocked_lineup"]
    minimum, count = summary["minimum"], summary["count"]
    if minimum is None:
        return f"按现有候选和{plan['slots']}个空位，凑不齐所需人数。"
    if not count:
        return f"至少要补{minimum}人，全程限买{plan['purchase_limit']}人。"
    coverage = summary["coverage"]
    common = [name for name, n in coverage.items() if n == count]
    if common:
        lead = f"{count}种补法都需要" if count > 1 else "唯一的补法需要"
        return "按当前候选和限购，" + lead + _names(common) + "。" + "，".join(
            _blocked_name(plan,name) for name in common) + "。"
    ranked = sorted(coverage,key=lambda name:(-coverage[name],name))
    prefix = f"按当前候选和限购，{count}种补法都受阻。"
    reasons = "，".join(_blocked_name(plan,name) for name in ranked[:3])
    return prefix + reasons + ("等。" if len(ranked)>3 else "。")


def no_routes(plan):
    """Explain failed routes without converting the remaining members to winning singles."""
    if plan.get("routes") or not plan.get("feasible") or plan.get("probability") != 0:
        return []
    rows = []
    blocked = plan.get("unavailable",{})
    for route in plan.get("requested_routes",())[:8]:
        reasons = []
        for name in route:
            if name in blocked:
                reasons.append(_blocked_name(plan,name))
        if len(route) > plan["purchase_limit"]:
            reasons.append(f"全程限买{plan['purchase_limit']}人")
        rows.append([_names(route),"，".join(reasons) or plan["reason"],"0%"])
    if not rows and plan.get("targets"):
        goal = "、".join(f"{name}{n}人" for name,n in plan["targets"].items())
        rows.append([goal,plan["reason"].rstrip("。"),"0%"])
    return rows


def partial_claim(plan, answer):
    """A blocked pair stays a pair unless the writer explicitly changes goals."""
    if not no_routes(plan):
        return False
    routes = plan.get("requested_routes",())
    if len(routes) != 1 or len(routes[0]) != 2:
        return False
    names = "|".join(map(re.escape,routes[0]))
    success = (rf"只剩(?:下)?(?:{names})一组|(?:买|拿)(?:下|到)?(?:{names})(?:这?一张)?(?:就|也)"
               r"(?:已|算|能|是)*(?:成组|成功|达标|买齐)")
    for sentence in re.split(r"[。！？?\n]",answer):
        if re.search(r"如果|假设|假如|要是|若|改成|改为|换成|只看|另算|单独|不能|不算|并非|不要|别把|不等于",sentence):
            continue
        if re.search(success,sentence):
            return True
    return False


def opening_partners(plan):
    """Separate valid last-slot partners from what is visible and affordable now."""
    if not plan.get("_arrival"):
        return
    groups = {}
    seen = set(plan["offers"])
    wallet = plan["budget"]
    for group in plan["routes"]:
        name, = group
        item = plan["details"][name]
        groups.setdefault(item["price"],[]).append(name)
    rows = []
    for price,names in sorted(groups.items()):
        count = sum(plan["details"][n]["copies"] for n in names)
        visible = "、".join(n for n in names if n in seen)
        status = ("可直接买" if wallet>=price else f"差{price-wallet}块") if visible else "未出现"
        rows.append(["、".join(names),f"{price}块",f"{count}份",visible or "—",status])
    if plan["probability"]==0:
        note = "按现有的钱和各轮收入，最便宜的搭档也买不起。"
    elif plan["best_first"].startswith("买"):
        note = "这排能买得起的搭档任选一人即可补齐。"
    else:
        note = f"建议先{plan['best_first']}。"
        if (plan["best_first"]=="手刷" and plan["allow_freeze"]
                and wallet-plan["refresh_price"]<min(groups)):
            limit = plan["credits"][str(plan["round_no"]+1)]
            note += f"刷完钱不够买人。见到不超过{limit}块的搭档，锁住等下轮再买。"
        else:
            note += "手刷后要按剩下的钱看买得起谁。"
    note += "开店不占本轮手刷次数。"
    return rows,note


def note(plan):
    """State which displayed card can still be bought and which route actually remains."""
    notes = []
    if fresh := plan.get("_arrival"):
        seen = "开店见到" + "、".join(plan["offers"]) if plan["offers"] else "开店没见到搭档"
        notes.append(f"上轮已买{fresh['bought']}，余下{fresh['left']}块过轮清零。现在池中{fresh['total']}份。"
                     f"{seen}，从这排往后算。")
    for name in sorted(set(plan.get("offers",()))):
        if plan.get("details",{}).get(name,{}).get("reason") == "库存已空":
            notes.append(f"{name}池中剩0份。本排明牌仍可按标价买，刷掉后无法再从普通池抽到。")
    if (plan.get("requested_routes") or plan.get("targets")) and plan.get("routes") and plan.get("unavailable"):
        blocked = "、".join(n+v for n,v in list(plan["unavailable"].items())[:4])
        remain = "或".join(_names(g) for g in plan["routes"][:4])
        prefix = "可买齐的组合包括" if len(plan["routes"]) > 4 else "剩下的目标是"
        if plan.get("targets"):
            prefix = "符合人数和牌池条件的补法包括" if len(plan["routes"]) > 4 else "符合人数和牌池条件的补法是"
        notes.append(f"{blocked}。{prefix}{remain}。")
    return "".join(notes)
