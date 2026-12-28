"""Recognize an unsold spare separately from funds already in the wallet."""
import re

from .round_funding import option_steps
from .round_gift import _names, _same
from .round_merge import _GOAL, _STOCK
from .sale_plan import sale_price


_N = r"(\d{1,3}|[零一二两三四五六七八九十])"
_CARD = re.compile(r"(?:我有|有|手上有|手里有|手牌有|能卖|可卖|改成|换成|闲牌是|手里剩|手牌里放着)(?:一张|1张)?(?:可卖的?|能卖的?|闲置的?|多余的?)?"
                   r"(精锐|初始)([^，,。；;？?、]{1,12}?)(?=能卖|卖价|卖掉能拿|[，,。；;？?]|$)")
_PRICE = re.compile(r"(?:面板卖价|卖价|售价|能卖|卖掉能拿)(?:是|改成|改为|为|有)?"+_N+r"块")
_PAIR_CARD = re.compile(r"(?:^|[、，,。；;和]|有|手里剩|手上剩|闲牌是|加上|以及)(?:一张|1张)?"
                        r"(?:多余的?|可卖的?|闲置的?)?(精锐|初始)([^，,。；;？?、]{1,12}?)[，,]?"
                        r"(?:面板卖价|能卖|卖价|售价|卖掉能拿)(?:是|有|为)?"+_N+r"块")
_ONLY_ONE = re.compile(r"(?:最多只?|至多|只(?:许|准|能|可以|可)?)卖(?:掉)?(?:其中)?[一1](?:张|个|人)|"
                       r"(?:至少|必须|要|得)(?:得|要)?(?:保留|留|留着)[一1](?:张|个|人)|"
                       r"(?:不能|别|不许|不要)(?:把)?(?:[两2]张)?(?:都|全)卖")
_BOTH = re.compile(r"[两2]张(?:都)?(?:可以|能|可)卖|(?:最多|可以|能|允许)卖[两2]张")
_NAMED_QUOTE = re.compile(r"([^，,。；;？?、]{1,12}?)(?:的)?(?:面板卖价|能卖|卖价|售价)(?:改成|改为|是|有|为)?"+_N+"块")
_NAMED_FORM = re.compile(r"([^，,。；;？?、]{1,12}?)(?:改成|换成)(精锐|初始)[，,]?(?:能卖|卖价)"+_N+"块")
_SHOP = re.compile(r"(?:当前排|原排|这排|店里|商店)(?:现在)?(?:只有|有|是|只剩)([^，,。；;？?]+)")
_EMPTY = re.compile(r"(?:当前排|原排|这排|店里|商店)(?:没有|没|无)目标")
_HOLES = re.compile(r"(?:(?:商店|这排|店里|原排|当前排))?(?:还有|还剩|剩下|空了|有)?"+_N+r"(?:个)?空格|(?:这排|店里|商店|原排)空了"+_N+"格")
_LEVEL = re.compile(r"([1-6一二三四五六])本")
_CHANGE = re.compile(r"(?:我)?(?:现在)?(?:手里|手上|余额)(?:有|只有|改为|改成|是)?"+_N+"块")
_STOP = re.compile(r"已经卖|已卖|卖掉了|卖(?:掉|出)?[^，,。；;？?]{1,10}了(?:[。？，,！!]?|$)|卖了|刚卖|另外卖|换局|新局|刚买|买了|刷了|已锁|手牌满|"
                   r"满手|不(?:正常)?回池|不占池|升本|额外招募|刚领|已经过轮|不确定|已经出手|卖完|卖光|又卖|在场|场上|别人有|队友有|其他人有|对面有|队友手里|别人手里|对面手里")


def _protect(text,cards):
    """Return a single named card to keep, or reject ambiguous limits."""
    protected = set()
    for clause in re.split("[，,。？！!?；;]",text):
        part = re.sub(r"^(?:我|全程|这次|改成|今天|现在|那)+","",clause)
        if not part:
            continue
        part = _ONLY_ONE.sub("",part)
        for name in cards:
            n = re.escape(name)
            if re.fullmatch(rf"(?:必须|一定|想|要|得)?(?:保留|留着|留住|保住|不卖|不能卖|别卖|别动){n}|"
                            rf"{n}(?:必须|一定|要|得)?(?:保留|留着|留住|保住|不卖|不能卖|别卖|别动|不能动)",part):
                protected.add(name)
                break
            if re.fullmatch(rf"只(?:准|能|许|可以|可)?卖(?:掉)?{n}",part):
                protected.update(set(cards)-{name})
                break
        else:
            if re.search(r"不卖|别卖|不能卖|不许卖|别动|不能动|只(?:准|能|许|可以|可)?卖|保留|留住|保住|必须留",part):
                return False
    return False if len(protected)>1 else next(iter(protected),None)


def _goal(text):
    values = _GOAL.findall(text)
    pair = re.findall(r"下(?:一)?轮(?:末|前|结束前)?(?:得|必须|要)?(?:买齐|凑齐)([^，,。；;？?]+)",text)
    if values and pair and pair[0].startswith(values[0]):
        pair = []
    if len(values)+len(pair)!=1:
        return
    both = bool(pair or re.search("都要|都拿到|各一张",_GOAL.search(text)[0]))
    raw = (values or pair)[0]
    names = re.split("或者?|、|和|与|加|[+＋]",raw)
    if len(names)!=len(set(names)) or not set(names)<=_names() or len(names)>10:
        return
    if both:
        if len(names)==2 and "或" not in raw:
            return [sorted(names)]
    elif not re.search("[与和加+＋]",raw):
        return sorted([n] for n in names)


def follow(question,previous,parse,number):
    turns = [*previous[-6:],question]
    if not any("卖" in t for t in turns):
        return
    for at in range(len(turns)-1,-1,-1):
        if re.search(r"第?([1-9]|1[0-5]|十[一二三四五]?|[一二三四五六七八九])轮",turns[at]) and "块" in turns[at]:
            break
    else:
        return
    lines = [re.sub(r"\s+","",line) for line in turns[at:]]
    if any(_STOP.search(line) for line in lines):
        return
    text = lines[0]
    size = 1
    if not _CARD.search(text) and not _PAIR_CARD.search(text) and len(lines)>1:
        text += "。"+lines[1]
        size = 2
    cards,quotes,levels,shown = _CARD.findall(text),_PRICE.findall(text),_LEVEL.findall(text),_SHOP.findall(text)
    quoted = _PAIR_CARD.findall(text)
    pair = len(quoted)==2
    if pair:
        if (len(quotes)!=2 or len(re.findall("精锐|初始",text))!=2 or quoted[0][1]==quoted[1][1]
                or re.search(r"不卖其中|必须卖|全卖掉|全都要卖|至少卖",text)):
            return
        only,all_allowed = bool(_ONLY_ONE.search(text)),bool(_BOTH.search(text))
        comparing = re.search(r"差多少|对照|比较|相比|有多大|哪种",text)
        maximum = 1 if only and not (all_allowed and comparing) else 2
        pair_cards = {who:(kind,number(quote)) for kind,who,quote in quoted}
        protected = _protect(text,pair_cards)
        if protected is False:
            return
    elif (len(cards)!=1 or len(quotes)>1 or len(re.findall("精锐|初始",text))!=1
          or re.search(r"卖[两2]张|[两2]张都能卖",text)):
        return
    blank = bool(_EMPTY.search(text))
    routes = _goal(text)
    if (not routes or len(levels)!=1 or len(shown)+blank!=1
            or not re.search(r"手牌(?:还)?有空|手牌没满",text)
            or not re.search(r"不计(?:其他|额外|获得时)效果|没(?:有)?(?:其他|额外)效果|不算(?:其他|额外)效果",text)
            or not re.search(r"可卖|能卖|什么时候卖|现在(?:就)?卖|卖不卖|要不要卖",text)):
        return
    if re.search(r"手牌(?:还)?有"+_N+r"个?空格",text):
        return
    holes = _HOLES.findall(text)
    if len(holes)>1 or (holes and "没有空格" in text):
        return
    empty = number(holes[0][0] or holes[0][1]) if holes else 0
    # Normalize only the already-identified goal so the general timeline
    # parser also handles “都要” and “有一个就行”.
    context = parse(text+("。都买下" if len(routes[0])==2 else "。任选其一"),())
    if ("budget" not in context or not context.get("跨轮组合") or context["round_no"]>=15 or
            {"原条件","另给待分","次轮对照","补钱时点","本轮实况","补位范围","升本要求"} & context.keys()):
        return
    start = context["round_no"]
    if not pair:
        kind,name = cards[0]
    offers = [] if blank else shown[0].split("、")
    occupied = {}
    for count,who in _STOCK.findall(text):
        if who in occupied or who not in _names():
            return
        occupied[who] = number(count)
    if not pair:
        price = number(quotes[0]) if quotes else None
    modes = [value for value,pattern in (("普通","普通(?:经济)?(?:清零|不结转)"),("只结转","只结转(?:本金)?"),
                                         ("利滚利",r"(?<!不)(?<!没)利滚利")) if re.search(pattern,text)]
    if len(modes)>1:
        return
    if modes:
        context["economy"] = modes[0]
    if re.search("没免费|没免刷|没有免费刷新",text):
        context["initial_free"] = 0
    if m:=re.search(r"(?:这轮|本轮|现在)(?:还|已)?(?:有|剩)"+_N+r"次(?:免费刷(?:新)?|免刷)",text):
        context["initial_free"] = number(m[1])
    for line in lines[size:]:
        part = re.sub(r"^(?:那|如果|要是)?","",line).rstrip("呢？?。！")
        if m:=_CHANGE.fullmatch(part):
            context["budget"] = number(m[1])
        elif pair and _ONLY_ONE.fullmatch(re.sub(r"^(?:全程|这?[两2]张|改成|现在)+","",part)):
            maximum = 1
        elif pair and _BOTH.fullmatch(part.removeprefix("改成")):
            maximum,protected = 2,None
        elif pair and (keep:=_protect(part,pair_cards)):
            if protected and protected!=keep and not part.startswith("改成"):
                return
            protected = keep
        elif pair and (m:=_NAMED_QUOTE.fullmatch(part)):
            if m[1] not in pair_cards:
                return
            pair_cards[m[1]] = pair_cards[m[1]][0],number(m[2])
        elif pair and (m:=_NAMED_FORM.fullmatch(part)):
            if m[1] not in pair_cards:
                return
            pair_cards[m[1]] = m[2],number(m[3])
        elif not pair and (m:=_PRICE.fullmatch(part)):
            price = number(m[1])
        elif not pair and (m:=re.fullmatch(r"(?:改成|换成)(精锐|初始)([^，,]+)[，,](?:能卖|卖价)"+_N+r"块",part)):
            kind,name,price = m[1],m[2],number(m[3])
        elif m:=_STOCK.fullmatch(part):
            if m[2] not in _names():
                return
            occupied[m[2]] = number(m[1])
        elif m:=re.fullmatch(r"下(?:一)?轮(?:总收入|收入|只给|只发)(?:改成|改为|是)?"+_N+"块",part):
            context.setdefault("题设未来到账",{})[start+1] = number(m[1])
        elif m:=re.fullmatch(r"(?:两轮各|每轮)(?:最多|至多)?手刷"+_N+"次",part):
            context["手刷上限"] = {start:number(m[1]),start+1:number(m[1])}
            for k in ("每轮上限","禁手刷"):
                context.pop(k,None)
        elif m:=re.fullmatch(r"(?:这轮|本轮|现在)(?:还|已)?(?:有|剩)"+_N+r"次(?:免费刷(?:新)?|免刷)",part):
            context["initial_free"] = number(m[1])
        elif part in ("可锁店","可以锁店","改成可锁店","不锁店","改成不锁店","禁锁","禁止锁店"):
            context["allow_freeze"] = "可" in part
        elif m:=_HOLES.fullmatch(part):
            empty = number(m[1] or m[2])
        elif part in ("这排没有空格","没有空格","商店满排"):
            empty = 0
        elif _EMPTY.fullmatch(part):
            offers = []
        elif m:=_SHOP.fullmatch(part):
            offers = m[1].split("、")
        else:
            return
    if empty+len(offers)>(0,3,4,4,5,5,5)[number(levels[0])]:
        return
    if not set(offers)<=_names():
        return
    for key in ("双人目标","双人商店","备选组合","备选明牌","备选条件","题设总占用","在场占用"):
        context.pop(key,None)
    spares = []
    for name,(kind,price) in (pair_cards if pair else {name:(kind,price)}).items():
        if (name not in _names() or name in ("伊桑","吉星","宴","海沫") or any(name in group for group in routes)
                or price is not None and price>200):
            return
        elite = kind=="精锐"
        spares.append(dict(name=name,elite=elite,sell_price=sale_price(name,elite,price)))
        occupied[name] = occupied.get(name,0)+(3 if elite else 1)
    if pair and protected:
        context["闲牌"] = next(c for c in spares if c["name"]!=protected)
        context["保护闲牌"] = protected
    elif pair:
        context.update(两张闲牌=spares,max_sales=maximum)
    else:
        context["闲牌"] = spares[0]
    return dict(context,卖牌目标=routes,purchase_limit=len(routes[0]),
                卖前条件=dict(level=number(levels[0]),deadline=start+1,taken=occupied,offers=offers,empty_slots=empty,on_gain=False))


def defaults(context,args):
    spare,spares = context.get("闲牌"),context.get("两张闲牌")
    if not (spare or spares):
        return {}
    conditions = context["卖前条件"]
    if (not _same(args.get("routes"),context["卖牌目标"]) or args.get("budget")!=context["budget"]
            or args.get("deadline")!=conditions["deadline"] or args.get("level",conditions["level"])!=conditions["level"]
            or args.get("ban_code",context.get("ban_code"))!=context.get("ban_code")
            or any(k in args for k in ("promotion","merge_now","played","missed_rows","route_scores","occupancy_limit",
                                        "spend_confidence","compare_next","banned_covenants"))
            or args.get("compare_pair") or args.get("funding_times")):
        return {}
    wanted = dict(conditions)
    if spares and "spare" not in args:
        wanted.update(spares=spares,max_sales=context["max_sales"])
    elif spare and "spares" not in args:
        wanted["spare"] = spare
    for key in ("initial_free","allow_freeze","economy"):
        if key in context:
            wanted[key] = context[key]
    out = {k:v for k,v in wanted.items() if k not in args}
    if isinstance(args.get("taken"),dict) and set(args["taken"])<=_names():
        out["taken"] = {**conditions["taken"],**args["taken"]}
    if steps:=option_steps(context,args.get("steps",[]),conditions["deadline"]):
        out["steps"] = steps
    return out


def matches(context,plan):
    if requests:=context.get("两张闲牌"):
        if not plan.get("sale_options") or plan.get("max_sales")!=context["max_sales"]:
            return False
        actual = plan.get("spares",[])
    elif single:=context.get("闲牌"):
        if not plan.get("sale_strategy"):
            return False
        requests,actual = [single],[plan.get("spare",{})]
    else:
        return True
    if not _same(plan.get("requested_routes",plan.get("routes")),context["卖牌目标"]) or len(actual)!=len(requests):
        return False
    for card in requests:
        match = next((r for r in actual if r.get("name")==card["name"]),{})
        if match.get("elite")!=card["elite"] or match.get("prices")!=[card["sell_price"]]*2:
            return False
    for k,v in context["卖前条件"].items():
        if k=="offers":
            if sorted(plan.get(k,[]))!=sorted(v):
                return False
        elif k=="taken":
            if any(plan.get(k,{}).get(n,0)!=v.get(n,0) for n in set(plan.get(k,{}))|set(v)):
                return False
        elif plan.get(k)!=v:
            return False
    return True
