"""Preserve a before-purchase shop when a player asks about freeing a slot."""
import re

from .round_funding import option_steps
from .round_gift import _names, _same
from .sale_plan import sale_price
from .round_sale_context import _CHANGE, _LEVEL, _N, _STOCK, _goal


_ROW = re.compile(r"(?:满排|商店|店里|这排|当前排)(?:还|现在)?(?:亮了|有|是|剩)([^，,。；;？?]+)")
_FREE = re.compile(r"手牌(?:还|只有|只|还剩下|改成)?(?:剩|空|有)?"+_N+r"(?:个?空位|个?空格|格)")
_OTHER = re.compile(r"(?:没(?:有)?持有|我没有|手上没有|手里没有|手里没)([^，,。；;？?]+)")
_QUOTE = re.compile(r"(?:能花|花|买价(?:是|为)?)"+_N+r"块(?:买)?[、，,]?(?:马上|立刻|立即)?(?:能卖|卖回|卖价(?:为|是)?)"+_N+"块")
_RESERVE = re.compile(r"(?:这轮|本轮)(?:结束|轮末)?(?:要|得|至少)?留(?:下)?"+_N+"块")
_REJECT = re.compile(r"新局|另开|刚买|已买|买了|买完了|已经买|已卖|卖了|刚卖|刚刷|刷了|已锁|升本|不回池|不占池|"
                     r"另卖|另外卖|能合成|碰精|已持有|保留到|留到下轮卖|再卖|分次|不确定|两张杂牌|两张都|必须买走")
_NO_EFFECTS = re.compile(r"不(?:计|算|考虑)(?:合成和|合成与|合成、)(?:额外|其他|获得时)效果|不合成[，,、]?不(?:计|算)(?:其他|额外)效果")


_PAIR = re.compile(r"(?:^|[，,。;；])(?:我|手里|手上)?([^，,。;；？?、]{1,10}?)(?:和|与|、|[+＋])"
                   r"([^，,。;；？?、]{1,10}?)(?:我)?都(?:没(?:有)?持有|没有|没拿)(?=[，,。;；？?]|$)")
_NAMED = re.compile(r"(?:^|[，,。;；、])([^，,。;；？?、]{1,10}?)(?:买价?|买入)(?:为|是)?"+_N+
                    r"块?[、，,]?(?:卖回|卖价?|出售)(?:为|是)?"+_N+r"块?(?=[，,。；;、？?]|$)")
_SHORT = re.compile(r"(?:^|[，,。;；、])([^，,。;；？?、]{1,10}?)"+_N+r"块?买[、，,]?"+_N+r"块?卖(?=[，,。；;、？?]|$)")
_ONE = re.compile(r"(?:本轮|这轮|这次|改成)?(?:两张(?:里面|里|中)?)?(?:最多只?|至多|只能|只许|只准)(?:动|买走|买|腾出?|处理)(?:其中)?[一1](?:张|格|个空位)")
_BOTH = re.compile(r"(?:改成)?[两2]张(?:都)?(?:可以|能|可)(?:动|买走|处理)")


def _pair_request(text,pair,space,number):
    if len(set(pair))!=2 or re.search("必须动|必须都|必须腾|先后固定|不许动|别动|不要动|不能动|不能卖|不许卖|必须留",text):
        return
    quotes = _NAMED.findall(text)+_SHORT.findall(text)
    cards = {name:dict(name=name) for name in pair}
    if quotes:
        if len(quotes)!=2 or {who for who,_,_ in quotes}!=set(pair):
            return
        for name,buy,sell in quotes:
            cards[name].update(buy_price=number(buy),sell_price=number(sell))
    if re.search(r"买价|卖价|买"+_N+"|卖回?"+_N+"|块买|块卖|"+_N+r"买"+_N+"卖",_SHORT.sub("",_NAMED.sub("",text))):
        return
    if not quotes and set(pair)&{"宴","海沫"}:
        return
    limits = re.sub(r"(?:相比|对照|和|比)(?:只能|最多|至多)(?:动|买走|腾)[一1](?:张|格)","",text)
    if _ONE.search(limits) and _BOTH.search(text):
        return
    return dict(cards=list(cards.values()),hand_space=space,max_clear=1 if _ONE.search(limits) else 2)


def follow(question,previous,parse,number):
    turns = [*previous[-6:],question]
    if not any("卖" in q for q in turns) or not any("买走" in q or "腾" in q or "补一格" in q for q in turns):
        return
    for i in range(len(turns)-1,-1,-1):
        if re.search(r"(?:第)?(?:[1-9]|1[0-5]|十[一二三四五]?|[一二三四五六七八九])轮",turns[i]) and "块" in turns[i]:
            break
    else:
        return
    lines = [re.sub(r"\s+","",s) for s in turns[i:]]
    text = lines[0]
    tail = lines[1:]
    if not _OTHER.search(text) and not _PAIR.search(text) and tail:
        text += "。"+tail[0]
        tail = tail[1:]
    pairs = _PAIR.findall(text)
    who = _OTHER.findall(text)
    if not pairs and len(who)==1 and len(two:=re.split(r"和|与|、|[+＋]",who[0]))==2:
        pairs,who = [two],[]
    guarded = _BOTH.sub("",text).replace("两张杂牌","两张") if pairs else text
    if (_REJECT.search(guarded) or not _NO_EFFECTS.search(text) or not re.search(r"留手|留在手里|留着",text)
            or not re.search(r"卖回|马上卖|立即卖|立刻卖",text)):
        return
    goals = _goal(text)
    levels,rows = _LEVEL.findall(text),_ROW.findall(text)
    if not goals or len(levels)!=1 or len(rows)!=1 or len(who)+len(pairs)!=1:
        return
    names = _names()
    chosen = pairs[0] if pairs else who
    offers = re.split(r"和|与|、|[+＋]",rows[0])
    if (not set(offers)<=names or not set(chosen)<=set(offers) or any(set(chosen)&set(g) for g in goals)
            or set(chosen)&{"伊桑","吉星"} or not re.search(r"满排|没有空格|没空格|空了"+_N+"格",text)):
        return
    spaces = _FREE.findall(text)
    enough = bool(re.search("手牌空位够|手牌位置够|手牌空位足够",text))
    if len(spaces)+enough!=1 or re.search(r"手牌已?满|手牌没空|满手",text):
        return
    space = number(spaces[0]) if spaces else len(goals[0])+len(chosen)
    holes = re.findall(r"(?:商店|这排|店里|当前排)空了"+_N+"格",text)
    if len(holes)>1 or ("满排" in text and holes) or (not holes and not re.search("满排|没有空格|没空格",text)):
        return
    level = number(levels[0])
    empty = number(holes[0]) if holes else 0
    if len(offers)+empty>(0,3,4,4,5,5,5)[level]:
        return
    if pairs:
        card = _pair_request(text,chosen,space,number)
        if not card:
            return
    else:
        name = chosen[0]
        quotes = _QUOTE.findall(text)
        if len(quotes)>1 or (not quotes and (name in ("宴","海沫") or re.search("买价|卖价|块买|卖回"+_N,text))):
            return
        card = dict(name=name,hand_space=space)
        if quotes:
            card.update(buy_price=number(quotes[0][0]),sell_price=number(quotes[0][1]))
    taken = {}
    for amount,person in _STOCK.findall(text):
        if person not in names or person in taken:
            return
        taken[person] = number(amount)
    c = parse(text+("。都买下" if len(goals[0])==2 else "。任选其一"),())
    if ("budget" not in c or not c.get("跨轮组合") or c["round_no"]>=15 or
            {"原条件","另给待分","次轮对照","补钱时点","本轮实况","补位范围","升本要求","指定买价"} & c.keys()):
        return
    start = c["round_no"]
    modes = [value for value,pattern in (("普通","普通(?:经济)?(?:清零|不结转)"),("只结转","只结转(?:本金)?"),
                                         ("利滚利",r"(?<!不)(?<!没)利滚利")) if re.search(pattern,text)]
    if len(modes)>1:
        return
    if modes:
        c["economy"] = modes[0]
    if re.search("没免费|没免刷|没有免费刷新",text):
        c["initial_free"] = 0
    if m:=re.search(r"(?:这轮|本轮|现在)(?:还|已)?(?:有|剩)"+_N+r"次(?:免费刷(?:新)?|免刷)",text):
        c["initial_free"] = number(m[1])
    if m:=_RESERVE.search(text):
        c.setdefault("逐轮收支",{}).setdefault(start,{})["reserve"] = number(m[1])
    for line in tail:
        part = re.sub(r"^(?:那|如果|要是)?","",line).rstrip("呢？?。！")
        if m:=_CHANGE.fullmatch(part):
            c["budget"] = number(m[1])
        elif m:=_FREE.fullmatch(part):
            card["hand_space"] = number(m[1])
        elif m:=_RESERVE.fullmatch(part):
            c.setdefault("逐轮收支",{}).setdefault(start,{})["reserve"] = number(m[1])
        elif pairs and _ONE.fullmatch(part):
            card["max_clear"] = 1
        elif pairs and _BOTH.fullmatch(part):
            card["max_clear"] = 2
        elif pairs and (m:=re.fullmatch(r"([^，,。；;？?、]{1,10}?)的?(买价|卖价|卖回)(?:改成|改为|是)?"+_N+"块",part)):
            current = next((c for c in card["cards"] if c["name"]==m[1]),None)
            if not current:
                return
            current["buy_price" if m[2]=="买价" else "sell_price"] = number(m[3])
        elif not pairs and (m:=re.fullmatch(r"(?:"+re.escape(name)+r"的?)?(买价|卖价|卖回)(?:改成|改为|是)?"+_N+"块",part)):
            card["buy_price" if m[1]=="买价" else "sell_price"] = number(m[2])
        elif m:=_STOCK.fullmatch(part):
            if m[2] not in names:
                return
            taken[m[2]] = number(m[1])
        elif m:=re.fullmatch(r"下(?:一)?轮(?:总收入|收入|只给|只发)(?:改成|改为|是)?"+_N+"块",part):
            c.setdefault("题设未来到账",{})[start+1] = number(m[1])
        elif m:=re.fullmatch(r"(?:两轮各|每轮)(?:最多|至多)?手刷"+_N+"次",part):
            c["手刷上限"] = {start:number(m[1]),start+1:number(m[1])}
            for k in ("每轮上限","禁手刷"):
                c.pop(k,None)
        elif m:=re.fullmatch(r"(?:这轮|本轮|现在)(?:还|已)?(?:有|剩)"+_N+r"次(?:免费刷(?:新)?|免刷)",part):
            c["initial_free"] = number(m[1])
        elif part in ("可锁店","可以锁店","改成可锁店","不锁店","改成不锁店","禁锁","禁止锁店","以后不能锁","这局不能锁","不能锁店"):
            c["allow_freeze"] = "可" in part
        else:
            return
    if card["hand_space"]>10 or any(item.get(k,0)>200 for item in card.get("cards",[card]) for k in ("buy_price","sell_price")):
        return
    for key in ("双人目标","双人商店","备选组合","备选明牌","备选条件","题设总占用","在场占用"):
        c.pop(key,None)
    c["两张腾格" if pairs else "腾格"] = card
    return dict(c,腾格目标=goals,purchase_limit=len(goals[0]),
                原排条件=dict(deadline=start+1,level=level,offers=offers,taken=taken,on_gain=False,empty_slots=empty))


def defaults(c,args):
    if not (c.get("腾格") or c.get("两张腾格")):
        return {}
    if ("clear_offers" in args and "腾格" in c) or ("clear_offer" in args and "两张腾格" in c):
        return {}
    shop = c["原排条件"]
    if (not _same(args.get("routes"),c["腾格目标"]) or args.get("budget")!=c["budget"]
            or args.get("deadline")!=shop["deadline"] or args.get("level",shop["level"])!=shop["level"]
            or args.get("ban_code",c.get("ban_code"))!=c.get("ban_code")
            or any(k in args for k in ("spare","spares","promotion","merge_now","played","missed_rows","route_scores",
                                       "occupancy_limit","spend_confidence","compare_next","banned_covenants"))
            or args.get("compare_pair") or args.get("funding_times")):
        return {}
    wanted = dict(shop,clear_offers=c["两张腾格"]) if "两张腾格" in c else dict(shop,clear_offer=c["腾格"])
    for k in ("initial_free","allow_freeze","economy"):
        if k in c:
            wanted[k] = c[k]
    out = {k:v for k,v in wanted.items() if k not in args}
    if isinstance(args.get("taken"),dict) and set(args["taken"])<=_names():
        out["taken"] = {**shop["taken"],**args["taken"]}
    steps = option_steps(c,args.get("steps",[]),shop["deadline"])
    if steps is not None:
        indexed = {s["round_no"]:s for s in steps}
        for r,fields in c.get("逐轮收支",{}).items():
            for k,v in fields.items():
                indexed.setdefault(r,{"round_no":r}).setdefault(k,v)
        if indexed:
            out["steps"] = [indexed[r] for r in sorted(indexed)]
    return out


def _quoted(request,actual,normal):
    return (all(actual.get(k)==v for k,v in request.items())
            and ("buy_price" in request or actual.get("buy_price")==normal)
            and ("sell_price" in request or actual.get("sell_price")==sale_price(request["name"],False,None)))


def matches(c,plan):
    if request:=c.get("两张腾格"):
        actual = plan.get("clear_offers",{})
        prices = plan.get("clear_choices",{}).get("base_prices",[])
        if (any(actual.get(k)!=request[k] for k in ("hand_space","max_clear"))
                or len(prices)!=2 or len(actual.get("cards",[]))!=2):
            return False
        for card in request["cards"]:
            if not any(_quoted(card,other,normal) for other,normal in zip(actual["cards"],prices)):
                return False
    elif request:=c.get("腾格"):
        if (not plan.get("clear_decision") or not _quoted(request,plan.get("clear_offer",{}),
                                                          plan["clear_decision"].get("base_price"))):
            return False
    else:
        return True
    if not _same(plan.get("routes"),c["腾格目标"]):
        return False
    for k,v in c["原排条件"].items():
        if k=="offers":
            if sorted(plan.get(k,[]))!=sorted(v):
                return False
        elif k=="taken":
            seen = plan.get(k,{})
            if any(seen.get(n,0)!=v.get(n,0) for n in set(seen)|set(v)):
                return False
        elif plan.get(k)!=v:
            return False
    return True
