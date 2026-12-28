"""Carry an explicitly requested comparison across revisions to one board."""
import re

from . import round_choice_context

from .round_clear_context import _FREE, _RESERVE
from .round_funding import option_steps
from .round_gift import _names, _same
from .round_spend import _rate
from .round_sale_context import _CHANGE, _LEVEL, _N, _STOCK


_WHEN = r"(本轮|这轮|当前轮|下轮|下一轮|第(?:[1-9]|1[0-5]|十[一二三四五]?|[一二三四五六七八九])轮)(?:末|结束前)?"
_COMPARE = re.compile(r"(?:先保|优先保?|先冲|先抢|抢)"+_WHEN+r"(?:买齐|成组|凑齐)?(?:和|与|还是|对比|相比|、|或|跟|比|，)"
                      r"(?:先保|优先保?|先冲|保)?"+_WHEN)
_PAID = re.compile(r"(?:(?:到|最迟到)"+_WHEN+r"(?:这?[两2]轮(?:合计|一共|总共|加起来))?|"
                   r"(这?[两2]轮)(?:合计|一共|总共|加起来))"
                   r"(?:最多|至多|只肯|只能|只|共)?(?:(?:付费|自费|花钱)刷(?:新)?"+_N+r"次|花"+_N+r"块钱?(?:刷店|刷新|手刷))")
_RATE = r"(?:[0-9]{1,3}(?:\.[0-9]{1,8})?[%％]|(?:10|[1-9一二两三四五六七八九十])成[1-9一二三四五六七八九]?)"
_ASK_COUNT = (r"(?:这?[两2]轮)?(?:合计|总共|一共|加起来)?(?:至少|最少)(?:得|要|需|需要)?(?:再|能|允许|留出)?"
              r"(?:付费|自费|花钱)刷(?:新)?(?:几|多少)次")
_TARGET = (r"(?:想|要|只要|希望)?(?:成组率|买齐率|凑齐率)?(?:至少|达到|保住|能到)?(?:有)?("+_RATE+r")"
           r"(?:的)?(?:机会|把握|概率)?(?:成组|买齐|凑齐)?[，,、]?"+_ASK_COUNT)
_REVERSE = re.compile(r"(?:最迟)?到"+_WHEN+_TARGET)
_PIVOT = re.compile(_TARGET)
_CHANGE_RATE = re.compile(r"(?:把)?(?:成组率|买齐率|凑齐率|门槛|目标)?(?:改成|改为|换成|只要|想要|想有)?"
                          r"(?:至少|达到|有)?("+_RATE+r")(?:的)?(?:机会|把握|概率)?")
_GROUPS = re.compile(r"(?:^|[。；;，,！!])(?:要买齐|想要|目标是|只要|买齐)?([^。；;，,？?]{2,70})"
                     r"[，,](?:任意|任|任选)(?:一|1)(?:整组|组|整对|对)(?:就行|都行|即可|都可以|就算成)")
_OFFER = re.compile(r"(?:满排|商店|这排|原排|当前排)(?:现在)?(?:只有|只亮了?|只见|有)([^，,。；;？?]{1,40}?)"
                    r"(?:是目标|是想要的|算目标)(?=[，,。；;？?]|$)")
_NONE = re.compile(r"(?:满排|商店|原排|当前排|这排)(?:没有|没|无)目标")
_HOLES = re.compile(r"(?:商店|这排|原排|当前排)(?:还)?(?:空了|空|剩)"+_N+"(?:个?空格|格)")
_FREE_ROLLS = re.compile(r"(?:这轮|本轮|现在)(?:还|已)?(?:有|剩)"+_N+r"次(?:免费刷(?:新)?|免刷)")
_LIMIT = re.compile(r"(这轮|本轮|下轮|下一轮|每轮|两轮各)(?:最多|至多)?手刷"+_N+"次")
_STOP = re.compile(r"新局|重开|换局|已买|刚买|买完|已锁|刚刷|刷了|卖掉|先卖|买走了|碰精|已领|换目标|不确定|"
                   r"不能混|混搭|额外奖励|手牌满|另花|有可能|随机发|拿不准|必须刷|每组.+分|改追")

_ACTUAL = re.compile(r"(?:我|刚刚|刚|又|已经|刚才)?(免费|付费|自费)刷(?:新)?(?:了)?(?:[一1]次)?(?:后)?[，,]?"
                     r"(?:(?:这排|新排|满排)?(?:没有目标|没出目标|没目标|空排)|"
                     r"(?:这排|新排|满排)?(?:只有|只出了?|只刷到|只见)([^，,。；;？?]{1,50}?)(?:是目标)?)")
_BOUGHT = re.compile(r"(?:已经|刚刚|我刚|刚才|刚|已)(?:买下|买了|拿了)([^，,。；;？?]{1,12})")
_UNCLEAR = re.compile(r"免刷也(?:占|算)|含免刷|免刷一起算|每轮(?:最多|至多)?付费|(?:必须|至少)付费刷|(?:已经|已|刚)付费刷|"
                      r"(?:不算|不含|不包括)本轮|享受折扣|刷新费改|每次刷新要|每次刷店要|每次手刷要|不限制付费")


def _point(word,start,number):
    if word.startswith("第"):
        return number(word[1:-1])
    return start+int(word.startswith("下"))


def _groups(value):
    result = []
    for route in re.split("、|或是?|/",value):
        pair = re.split("和|与|加|配|[+＋]",route)
        if not 1<=len(pair)<=2 or len(set(pair))!=len(pair) or not set(pair)<=_names():
            return
        result.append(sorted(pair))
    if 1<=len(result)<=6 and len({tuple(x) for x in result})==len(result):
        return sorted(result)


def follow(question,previous,parse,number):
    turns = [*previous[-6:],question]
    if not any(_COMPARE.search(q) or _PAID.search(q) or _REVERSE.search(q) or round_choice_context.candidate(q) for q in turns):
        return
    for i in range(len(turns)-1,-1,-1):
        if "块" in turns[i] and _LEVEL.search(turns[i]) and "轮" in turns[i]:
            break
    else:
        return
    text,*tail = [re.sub(r"\s+","",q) for q in turns[i:]]
    if not (_COMPARE.search(text) or _PAID.search(text) or _REVERSE.search(text) or round_choice_context.candidate(text)) and tail:
        text += "。"+tail.pop(0)
    reward = None
    if round_choice_context.candidate(text):
        parsed = round_choice_context.read(text,number)
        if parsed:
            reward,text = parsed
    times,levels,groups = _COMPARE.findall(text),_LEVEL.findall(text),_GROUPS.findall(text)
    limits = _PAID.findall(text)
    reverse = _REVERSE.findall(text)
    if (len(times)+len(limits)+len(reverse)+int(bool(reward))!=1 or len(levels)!=1 or len(groups)!=1 or _STOP.search(text) or _FREE.search(text)
            or not re.search(r"不(?:计|算|考虑)(?:其他|额外|获得时)效果|无(?:额外|其他)效果",text)
            or not re.search(r"不升本|固定本数|不升店",text)):
        return
    routes = _groups(groups[0])
    offers,blank,holes = _OFFER.findall(text),_NONE.findall(text),_HOLES.findall(text)
    if (not routes or len(offers)+len(blank)!=1 or len(holes)>1
            or not (holes or re.search("满排|没有空格|没空格",text)) or holes and "满排" in text):
        return
    seen = [] if blank else re.split("、|和|与|[+＋]",offers[0])
    empty = number(holes[0]) if holes else 0
    level = number(levels[0])
    modes = [value for value,pattern in (("普通","普通(?:经济)?(?:清零|不结转)"),("只结转","只结转(?:本金)?"),
                                         ("利滚利",r"(?<!不)(?<!没)利滚利")) if re.search(pattern,text)]
    if len(modes)>1:
        return
    c = parse(text,())
    if ("budget" not in c or not c.get("跨轮组合") or
            {"原条件","另给待分","次轮对照","补钱时点","本轮实况","补位范围","升本要求","指定买价"} & c.keys()):
        return
    start = c["round_no"]
    events = []
    confidence = None
    if reward:
        ends = re.findall(r"(?:最迟)?到"+_WHEN,text)
        if len(ends)!=1 or not start<(end:=_point(ends[0],start,number))<=15:
            return
    elif reverse:
        when,rate = reverse[0]
        end = _point(when,start,number)
        confidence = _rate(rate.replace("两","二"))
        if (not start<end<=15 or not 0<confidence<=1 or len(re.findall(_RATE,text))!=1
                or _UNCLEAR.search(_REVERSE.sub("",text))
                or re.search(r"两轮|这2轮",text) and end!=start+1):
            return
    elif limits:
        when,_,count,cash = limits[0]
        if _UNCLEAR.search(text) or len(re.findall(r"(?:付费|自费|花钱)刷(?:新)?"+_N+r"次",text))>1:
            return
        paid = number(count or cash)
        end = _point(when,start,number) if when else start+1
        if not start<end<=15 or paid>200:
            return
    else:
        checkpoint,end = (_point(v,start,number) for v in times[0])
        if not start<=checkpoint<end<=15:
            return
    if modes:
        c["economy"] = modes[0]
    if re.search("没免费|没免刷|没有免费刷新",text):
        c["initial_free"] = 0
    if m:=_FREE_ROLLS.search(text):
        c["initial_free"] = number(m[1])
    if m:=_RESERVE.search(text):
        c.setdefault("逐轮收支",{}).setdefault(start,{})["reserve"] = number(m[1])
    taken = {}
    for count,who in _STOCK.findall(text):
        if who in taken or who not in _names():
            return
        taken[who] = number(count)
    if bool(taken)==("满池" in text) or (len(_FREE_ROLLS.findall(text))>1
            or _FREE_ROLLS.search(text) and re.search("没免费|没免刷|没有免费刷新",text)):
        return
    for line in tail:
        part = re.sub(r"^(?:那|如果|要是)?","",line).rstrip("呢？?。！")
        if limits or reverse or reward:
            if reward and (change:=round_choice_context.revised(part,reward,number)):
                reward = change
                continue
            if not reward and ((m:=_PIVOT.fullmatch(part)) or (confidence is not None and (m:=_CHANGE_RATE.fullmatch(part)))):
                confidence = _rate(m[1].replace("两","二"))
                if not 0<confidence<=1:
                    return
                continue
            if m:=_ACTUAL.fullmatch(part):
                names = re.split("、|和|与|[+＋]",m[2]) if m[2] else []
                if not set(names)<=set().union(*routes) or len(set(names))!=len(names):
                    return
                events.append(dict(roll=names,used_free=m[1]=="免费"))
                continue
            if m:=_BOUGHT.fullmatch(part):
                if m[1] not in set().union(*routes):
                    return
                events.append(dict(buy=m[1]))
                continue
            if events:
                return
            if not reward and (m:=_PAID.fullmatch(part)):
                if (_point(m[1],start,number) if m[1] else start+1)!=end:
                    return
                confidence = None
                paid = number(m[3] or m[4])
                if paid>200:
                    return
                continue
        if m:=re.fullmatch(r"(?:手头|现钱)(?:改成|改为|有|是)?"+_N+"块",part) or _CHANGE.fullmatch(part):
            c["budget"] = number(m[1])
        elif m:=_RESERVE.fullmatch(part):
            c.setdefault("逐轮收支",{}).setdefault(start,{})["reserve"] = number(m[1])
        elif m:=_STOCK.fullmatch(part):
            if m[2] not in _names():
                return
            taken[m[2]] = number(m[1])
        elif m:=re.fullmatch(r"下(?:一)?轮(?:总收入|收入|只给|只发|给|发)(?:改成|改为|是)?"+_N+"块",part):
            c.setdefault("题设未来到账",{})[start+1] = number(m[1])
        elif m:=_LIMIT.fullmatch(part):
            turn = m[1]
            value = number(m[2])
            if turn in ("每轮","两轮各"):
                c["手刷上限"] = {r:value for r in range(start,end+1)}
                c.pop("每轮上限",None)
            else:
                c.setdefault("手刷上限",{})[start+int(turn.startswith("下"))] = value
            c.pop("禁手刷",None)
        elif m:=_FREE_ROLLS.fullmatch(part):
            c["initial_free"] = number(m[1])
        elif m:=_HOLES.fullmatch(part):
            empty = number(m[1])
        elif m:=_OFFER.fullmatch(part):
            seen = re.split("、|和|与|[+＋]",m[1])
            if "满排" in part:
                empty = 0
        elif _NONE.fullmatch(part):
            seen = []
            if "满排" in part:
                empty = 0
        elif part in ("可锁店","可以锁店","改成可锁店","不锁店","改成不锁店","禁锁","禁止锁店","不能锁店"):
            c["allow_freeze"] = "可" in part
        elif re.fullmatch(r"(?:允许|可以|能)多买[一1][张人名](?:转路|改走另一套)?了?",part):
            if c.get("purchase_limit",2)!=2:
                return
            c["purchase_limit"] = 3
        elif m:=re.fullmatch(r"(?:改成|全程)?最多买"+_N+r"[人张名]",part):
            c["purchase_limit"] = number(m[1])
        else:
            return
    if (not 1<=level<=6 or not set(seen)<=set().union(*routes) or len(seen)+empty>(0,3,4,4,5,5,5)[level]
            or not 1<=c.get("purchase_limit",2)<=4):
        return
    for key in ("双人目标","双人商店","备选组合","备选明牌","备选条件","题设总占用","在场占用","原排空格"):
        c.pop(key,None)
    source = dict(level=level,deadline=end,taken=taken,offers=seen,on_gain=False,empty_slots=empty)
    if limits or reverse or reward:
        if reward:
            c["次轮二选一"] = reward
        elif confidence is not None:
            c["付费概率门槛"] = confidence
        else:
            c["付费总上限"] = paid
        if events:
            source["played"] = events
    else:
        c["成组时点"] = checkpoint
    return dict(c,时点目标=routes,时点原排=source)


def defaults(c,args):
    if "时点原排" not in c:
        return {}
    source = c["时点原排"]
    modes = {"paid_limit":"付费总上限","compare_timing":"成组时点","paid_confidence":"付费概率门槛",
             "choose_next":"次轮二选一"}
    if (any(k in args and field not in c for k,field in modes.items())
            or "played" in args and "played" not in source):
        return {}
    if (not _same(args.get("routes"),c["时点目标"]) or args.get("budget")!=c["budget"]
            or args.get("deadline")!=source["deadline"] or args.get("level",source["level"])!=source["level"]
            or args.get("ban_code",c.get("ban_code"))!=c.get("ban_code")
            or any(k in args for k in ("spare","spares","promotion","merge_now","missed_rows","route_scores",
                                       "occupancy_limit","spend_confidence","compare_next","banned_covenants",
                                       "clear_offer","clear_offers","max_level","upgrade_price","target"))
            or args.get("compare_pair") or args.get("funding_times")):
        return {}
    wanted = {**source,**{k:c[field] for k,field in modes.items() if field in c}}
    for k in ("initial_free","allow_freeze","economy"):
        if k in c:
            wanted[k] = c[k]
    out = {k:v for k,v in wanted.items() if k not in args}
    if isinstance(args.get("taken"),dict) and set(args["taken"])<=_names():
        out["taken"] = {**source["taken"],**args["taken"]}
    steps = option_steps(c,args.get("steps",[]),source["deadline"])
    if steps is not None:
        indexed = {s["round_no"]:s for s in steps}
        for r,fields in c.get("逐轮收支",{}).items():
            for k,v in fields.items():
                indexed.setdefault(r,{"round_no":r}).setdefault(k,v)
        if indexed:
            out["steps"] = [indexed[r] for r in sorted(indexed)]
    return out


def matches(c,plan):
    if "时点原排" not in c:
        return True
    if (plan.get("purchase_prices") or plan.get("compare_timing")!=c.get("成组时点")
            or plan.get("choose_next")!=c.get("次轮二选一")
            or plan.get("paid_confidence")!=c.get("付费概率门槛")
            or plan.get("paid_limit")!=c.get("付费总上限") or plan.get("level")!=plan.get("max_level")
            or plan.get("played")!=c["时点原排"].get("played")
            or not _same(plan.get("requested_routes",plan.get("routes")),c["时点目标"])):
        return False
    for k,v in c["时点原排"].items():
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
