"""Keep two alternative purchase goals separate, from question to first reveal."""
import re
from functools import lru_cache

from . import round_duo
from .ban_codes import VERSION
from .pool_state import snapshot
from .probability import display_probability
from .round_stock import SHOP_ROW, no_routes, observed, stock_update


@lru_cache(maxsize=1)
def _patterns():
    names = {op["name"] for op in snapshot(VERSION)["operators"] if not op["special"]}
    name = "(" + "|".join(map(re.escape,sorted(names,key=lambda x:(-len(x),x)))) + ")"
    pair = name + r"(?:[加与和+＋、]" + name + r"(?:成对)?|" + name + "成对)"
    route = re.compile(r"(?:^|[，,。；;]|凑齐|集齐|买齐|改成|改为|换成|要买|目标是)"
                       + pair + "或(?:者)?" + pair + r"(?=都算|都行|任选|[，,。；;！]|$)")
    goal = re.compile(r"(?:^|[，,。；;]|轮末|轮结束前)(?:我要|要|想|必须|目标是)?(?:买齐|凑齐|集齐)"
                      + name + r"[加与和+＋、]" + name + r"(?=[，,。；;！]|$)")
    replace = re.compile(name + r"可以?(?:用|换成)" + name + r"(?:替补|代替|替换)?$")
    sub = re.compile(name + r"可以?(?:替补|代替|替换)" + name + "$")
    one = re.compile(r"(?:^|[，,。；;]|轮末)" + name + r"(?:必买|必须有|一定要有)[，,]"
                     + name + r"[和与、]" + name + r"(?:二选一|任选一人)(?=[，,。；;！]|$)")
    revise = re.compile(r"(?:把)?替补(?:改为|改成|换成)" + name + r"(?:[，,](?:其他|其余|别的)(?:不变|照旧))?[。！]?")
    return route,goal,replace,sub,one,revise


_ALTERNATE = re.compile("替补|代替|替换|可以?换成|二选一|任选一人")


def _shared(text):
    """Bind a named replacement to one side of a single stated pair."""
    _,goal,replace,sub,one,_ = _patterns()
    if re.search(r"如果|要是|假如|也许|可能|是否|还是|不必|不用|不需要|不要|比较|对比|或",text):
        return None
    if len(_ALTERNATE.findall(text)) != 1:
        return None
    choices = one.findall(text)
    pairs = goal.findall(text)
    if len(choices)==1 and not pairs:
        fixed,other,backup = choices[0]
    elif len(pairs)==1 and not choices:
        pair = pairs[0]
        for part in re.split(r"[，,。；;！]",text):
            if m := replace.fullmatch(part):
                other,backup = m.groups()
                break
            if m := sub.fullmatch(part):
                backup,other = m.groups()
                break
        else:
            return None
        if other not in pair:
            return None
        fixed = pair[1-pair.index(other)]
    else:
        return None
    if len({fixed,other,backup}) != 3:
        return None
    for part in re.split(r"[，,。；;！]",text):
        if re.search(r"不(?:可|能)换|必须有|必买",part):
            if not re.match(r"(?:第?\d{1,2}轮末)?" + re.escape(fixed) + r"(?:不(?:可|能)换|必须有|必买)",part):
                return None
    return fixed,other,backup


# Only replay an observed sequence. Never infer a buy from a recommendation
# or a miss from an omitted row. Past rolls are relative to the original cap.
_DONE = re.compile(r"^(?:那我|我|刚才|刚刚?|已经|已|先|然后|接着|这轮|这次|又|再|实际)*")
_UP = re.compile(r"^(?:升(?:级)?(?:了|到|至|到了)?([二三四五六2-6])本|升(?:了本|本)|升了[一1]级)了?(?=[，,。；;！!]|$)")
_ROLL = re.compile(r"^(?:(?:用掉?了?|用完了?)(?:[一1]次)?免费手?刷(?:新)?|(?:免费|花钱|付费)?手?刷(?:新)?了?[一1](?:次|排|下)|首刷|第([一二三四五12345])(?:刷|次手刷|次刷新))[，,。]?")
_MISS = re.compile(r"^(?:这次|这一?排|新排)?(?:没(?:有)?(?:出|来|见到|刷到)(?:任何)?(?:目标|有用的)|(?:什么|啥|一个|一张)都没(?:出|来)|空了)$")
_PRESENT = re.compile(r"^(?:这次|这一?排|新排|店里)?(?:只|就|仅)?(?:刷到|刷出|出|来|见到|看到|有)了?")
_CONTINUE = re.compile(r"^(?:那|还|能|我|现在|接下来|接着|这下|之后|下一步|应该|该|怎么|先|买|锁|刷|再|要|选|拿|哪|还能|继续|胜算|概率|算|机会|剩|行|可以|直接)")
_CHANGED = re.compile(r"如果|假如|要是|假设|万一|可能|也许|队友|别人|上轮|下轮|下回合|上一局|新一局|重开|换局|说错|改成|更正|假定|没买|没刷|没手刷|打算|准备|还没|只要|卖|撤销|回到|少算|多算|买过|开店|手上|[块元金]|免刷|赠刷|限买|上限|最多|禁锁|不许锁|必须|保留|留钱")


_BALANCE = re.compile(r"(?<=[，,。；;！])(?:手上|手里|钱|余额|现在)?(?:只|还)?剩下?(\d{1,3}|十[一二三四五六七八九]?|[零一二两三四五六七八九])块钱?(?:[，,。；;！]|$)")
_LIMIT_UPDATE = re.compile(r"(?:允许|可以|能)多买[一1][张人名](?:转路|改走另一套)?了?[，,]?(?:重新比较|其他不变|仍然要原来两对中的一整对)?[。？]?")


_BOARD_CHOICE = re.compile(r"(?:那|现在|接下来|这排|下一步)?(?:先买谁|先拿谁|买谁|怎么走|怎么办|还能再?手?刷几次)[?？]")


def _events(text, targets, number, *, board=False):
    text = re.sub(r"\s+","",text)
    amounts = _BALANCE.findall(text)
    if len(amounts)>1:
        return
    if amounts:
        after_balance = text[_BALANCE.search(text).end():]
        text = _BALANCE.sub("，",text).rstrip("，")
    if _UP.match(text[_DONE.match(text).end():]):
        text = re.sub(r"(?<=[，,。])(?:还)?没(?:有)?手?刷(?=[，,。]|$)", "",text,count=1)
    if _CHANGED.search(text):
        return
    events = []
    while text:
        lead = _DONE.match(text)[0]
        part = text[len(lead):]
        if up := _UP.match(part):
            if not re.search("了|已|刚|实际",lead+up[0]) and not (events and "然后" in lead):
                return
            events.append((None,{"to":number(up[1]) if up[1] else None}))
            text = part[up.end():]
        elif buy := re.match(r"^(?:买下了?|拿下了?|买了|拿了|买)([^，,。；;！!?？]+)(?=[，,。；;！!]|$)",part):
            if buy[1] not in targets or not ("了" in buy[0] or "已" in lead):
                return
            events.append((None,{"buy":buy[1]}))
            text = part[buy.end():]
        elif roll := _ROLL.match(part):
            tail = part[roll.end():]
            tail = tail.lstrip("，,。")
            body = re.split(r"[，,。；;！!？?]",tail,1)[0]
            end = len(body)
            if board and (roll[1] or "首刷" in roll[0]) and re.match(r"^(?:只|仅|就)(?:来|出|见|有)",body):
                # A numbered reveal can be stated without 了, e.g. 首刷只见初雪.
                body = re.sub(r"^([只仅就])见(?!到)",r"\1见到",body)
            elif not body or not re.search(r"了|已|刚|实际",lead+roll[0]+body):
                return
            if re.match(r"[?？]",tail[end:]):
                return
            if _MISS.fullmatch(body):
                seen = []
            elif shown := _PRESENT.match(body):
                seen = re.split(r"[和与、+＋]",body[shown.end():].removesuffix("有用"))
                if not set(seen)<=targets or len(set(seen))!=len(seen):
                    return
            else:
                return
            index = roll[1] or ("1" if "首刷" in roll[0] else None)
            if index and not index.isdigit():
                index = str("一二三四五".index(index)+1)
            event = {"roll":sorted(seen)}
            if re.search("免费|付费|花钱",roll[0]):
                event["used_free"] = "免费" in roll[0]
            events.append((int(index) if index else "again" if "又" in lead else None,event))
            text = tail[end:]
        elif (events and _CONTINUE.match(text) and text.endswith(("?","？","呢","吗"))
              and not re.search("买了|拿了|已|出了|来了|刷了|又|改走|多买|升了|升到|升本|免费|付费|花钱|扣钱|借钱|交钱|用掉|[，,。；;！!]",text)):
            break
        else:
            return
        text = text.lstrip("，,。；;！!")
    if amounts:
        if not events or (len(events)>1 and re.search("买了|买下|拿了|拿下|刷了|升了|升到|已|刚|首刷|次|免费",after_balance)):
            return
        events[-1][1]["left"] = number(amounts[0])
    return events


_SHOP_CHOICE = re.compile(r"(?=.*(?:[?？吗呢]|几成|多少|还是|锁不锁))(?:那|现在|接下来)?(?:如果|要是)?(?:不锁店?(?:直接过轮)?|直接过轮|过轮|锁店?还是不锁店?|锁不锁店?|要锁店?吗|还要锁店?吗)"
                          r"(?:的话)?(?:还)?(?:能有|有|能剩|能到|能买齐|能中|还有)?(?:几成|多少机会|多少概率|多少|几率)?(?:呢|吗)?[？?]?")


_MISS_NEXT = re.compile(
    r"(?:那|现在)?(?:如果|假如|要是|万一)?下(?:一)?轮(?:自然)?(?:开店|第一排|首排|开店第一排)"
    r"(?:还|也|又)?(?:没(?:有)?(?:来|出|见到|看到|刷到)|没货)(?P<who>[^，,。？?]{0,12}?)"
    r"(?:[，,。]?(?:接下来)?(?:我)?(?:还|又)?(?:能(?:再)?(?:付费)?手?刷几次|有几成(?:机会)?|剩几成|怎么办|怎么刷|怎么走|呢)){1,2}[?？]?")


def _purchase_update(line):
    """The purchase still has to pass _events and the actual cash/offer checks."""
    if len(line)>180 or not re.search("买了|拿了|买下|拿下|已买",line):
        return
    for boundary in re.finditer("[，,。；;！!]",line):
        left,right = line[:boundary.start()],line[boundary.end():]
        if re.search("买了|拿了|买下|拿下|已买",left):
            if m := _MISS_NEXT.fullmatch(right):
                return left,None,m
            if stock_update(right):
                return left,right,None
        if stock_update(left) and re.search("买了|拿了|买下|拿下|已买",right):
            return right,left,None


# A blank row means none of the partners were present. Missing a named
# operator alone cannot be used to discard the rest of the row.
_BLANK = (r"(?:一(?:个|位|张)(?:搭档|目标|有用的)?(?:也|都)?没(?:有)?(?:出|来|见到|中)|"
          r"没(?:有)?(?:出|来|见到|刷到|看到)(?:任何)?(?:搭档|目标|能补的人|有用的)|"
          r"(?:全|又|也|都)?(?:空了|没中)|(?:搭档|目标)(?:都|一个都)没(?:有)?(?:出|来))")
_AGAIN_BLANK = (r"(?:我)?(?:又|再|接着|然后)?(?:手?刷了|已手?刷)([1-9]\d?|[一两二三四五六七八九十])次"
                r"[，,]?(?:还|也|又)?(?:"+_BLANK+r"|没(?:出|来))")
_REMAIN = (r"(?:[，,。]?(?:那|现在|接下来|如果)?(?:我)?(?:花[一1]块)?(?:再手?刷|手刷后|再刷一次)?"
           r"(?:还|又)?(?:能(?:再)?(?:手?刷几次|刷几排|买谁|买哪几位|补谁|选谁|买到谁)|"
           r"有几成(?:机会)?|剩几成|几成|概率多少|机会多大|怎么办|怎么刷|怎么走|呢|值得刷吗|要不要刷)){0,2}")
_OPEN_BLANK = re.compile(r"(?:那|现在)?(?:如果|假如|要是|万一)?(?:下(?:一)?轮)?(?:自然)?"
                         r"(?:开店(?:第一排)?|第一排|首排)(?:还|也|又)?"+_BLANK+
                         r"(?:[，,。]?"+_AGAIN_BLANK+r")?"+_REMAIN+r"[。？?！!]?")
_MORE_BLANK = re.compile(_AGAIN_BLANK+_REMAIN+r"[。？?！!]?")


_PASSED = re.compile(
    r"(?:(?P<buy>[^，,。]{0,20}(?:买下了?|拿下了?|买了|拿了)[^，,。]{1,10})[，,。])?"
    r"(?:我)?(?:刚|已|已经)?没(?:有)?锁店?[，,。]?(?:直接)?过了?轮[，,。]?"
    r"(?:第(?P<round>\d{1,2}|十[一二三四五]?|[一二三四五六七八九])轮|下一?轮)(?:自然)?开店(?:第一排)?[，,。]?"
    r"(?:(?P<blank>"+_BLANK+r")|(?:只|就|仅)(?:见到?|出|来|有|刷到)了?(?P<names>[^，,。？?！!]{1,48}))"
    r"(?:[，,。](?:接下来|现在|那|下一步)?(?:我)?(?:怎么办|怎么走|怎么买|要不要刷|买谁|选谁|有几成机会|还能再?手?刷几次))?[。？?！!]?")


def next_opening(question, previous, parse, number):
    """Advance a reported direct pass, with no inferred purchases or unseen first row."""
    if not previous or "开店" not in question or "过" not in question or len(question)>128:
        return
    text = re.sub(r"\s+","",question)
    m = _PASSED.fullmatch(text)
    if not m or (text.endswith(("?","？")) and not re.search("怎么|几成|几次|要不要|买谁|选谁",text)):
        return
    history = [*previous]
    if m["buy"]:
        history.append(m["buy"])
    old = follow_played(history[-1],history[:-1],parse,number)
    if not old or not (board := old.get("补位范围")):
        return
    start = old["round_no"]
    turn = start+1
    deadline = board["deadline"]
    cap = old.get("每轮上限")
    # A known fixed income in ordinary economy is the entire new wallet.
    # Defer any change to rewards, carried cash or other commitments.
    if ((m["round"] and number(m["round"])!=turn) or turn>=deadline
            or old.get("economy")!="普通" or not board.get("regular_income") or not board.get("no_cost")
            or (not board.get("no_free") and not old.get("initial_free"))
            or type(cap) is not int or "allow_freeze" not in old or old.get("purchase_limit",2)!=2
            or {"原条件","逐轮收支","升本要求","手刷上限","指定买价","题设新领免费次数","未来必做候选",
                "额外收入","另给待分","题设总占用","次轮对照"} & old.keys()):
        return
    events = old["本轮实况"]
    bought = [e["buy"] for e in events if "buy" in e]
    rolls = sum("roll" in e for e in events)
    if len(bought)!=1 or rolls>cap:
        return
    name, = bought
    # Limit this replay to the actions already taken. No potential actions
    # after them can affect the reported pass or the hand it carried forward.
    from .round_hunt import plan_round_hunt
    from .match_pool import match_pool
    from .shop_finish import prepare_routes
    code,level = old["ban_code"],board["level"]
    owned = [*old["在场占用"],name]
    shown = [] if m["blank"] else sorted(re.split("[和与、+＋]",m["names"]))
    try:
        past = plan_round_hunt(ban_code=code,level=level,round_no=start,deadline=start,
                               budget=old["budget"],initial_free=old.get("initial_free",0),
                               owned=owned[:-1],targets=board["targets"],slots=2,played=events,caps=rolls)
        state = past.get("resume",{})
        if state.get("held")!=bought or state.get("pending") or state.get("free"):
            return
        pool = match_pool(None,code,None,level,None)
        window,groups,info = prepare_routes(pool,owned=owned,targets=board["targets"],slots=1,offers=shown)
    except ValueError:
        return
    if (not groups or any(len(g)!=1 for g in groups) or state["remaining"]!=info["routes"]
            or window.total!=state["total"] or len(set(shown))!=len(shown)
            or not set(shown)<={g[0] for g in groups}):
        return
    income = old["题设未来到账"]
    goal = dict(board,offers=shown,routes=info["routes"],taken=info["taken"],slots=1,no_free=True)
    return dict(round_no=turn,次轮=turn+1,budget=income[turn],economy="普通",
                ban_code=code,在场占用=dict.fromkeys(owned,1),补位范围=goal,purchase_limit=1,
                题设未来到账={r:v for r,v in income.items() if r>turn},每轮上限=cap,有手刷限制线索=True,
                allow_freeze=old["allow_freeze"],跨轮组合=True,核对买到机会=True,
                接续开店=dict(bought=name,left=state["money"],total=window.total))


def board_follow(question,previous,options,parse,number):
    """Remove only the confirmed empty rows before matching the original saved board."""
    if not previous:
        return
    text = re.sub(r"\s+","",question)
    history = list(previous[-5:])
    if text.strip("，,。！？?!"):
        history.append(text)
    elif not options:
        return
    extra = 0
    missed = 0
    while history:
        line = re.sub(r"\s+","",history[-1])
        if m := _MORE_BLANK.fullmatch(line):
            extra += number(m[1])
            history.pop()
            continue
        purchase = ""
        m = _OPEN_BLANK.fullmatch(line)
        if not m and (bound := re.match(r"^([^。！?？]*?(?:买|拿)[^，,。！?？]+)[，,。](.+)$",line)):
            purchase,tail = bound.groups()
            m = _OPEN_BLANK.fullmatch(tail)
        if m:
            missed = 1+extra+(number(m[1]) if m[1] else 0)
            history.pop()
            if purchase:
                history.append(purchase)
        break
    if not history or not (missed or options) or extra and not missed:
        return
    origin = parse(history[-1],history[:-1])
    goal = origin.get("补位范围")
    if not goal:
        # Preserve the ordinary pair's before/after table for a single
        # hypothetical miss. A later observation or a new offer needs replay.
        if not options and _MISS_NEXT.fullmatch(text):
            return
        origin = follow_played(history[-1],history[:-1],parse,number)
        if not origin or not origin.get("跨轮组合") or origin.get("原条件") or origin.get("下轮落空"):
            return
        shop = origin.get("双人商店",{})
        pairs = origin.get("双人目标",[])
        events = origin.get("本轮实况",[])
        if (len(pairs)!=1 or len(pairs[0])!=2 or len(events)!=1 or "buy" not in events[0]
                or shop.get("眼前")!=[events[0]["buy"]] or not shop.get("不升")
                or shop.get("截止",origin.get("次轮"))!=origin["round_no"]+1):
            return
    elif not origin.get("本轮实况") or goal["deadline"]!=origin["round_no"]+1:
        return
    if origin.get("升本要求") or origin.get("另给待分"):
        return
    if missed:
        origin["末轮空排"] = missed
    if options:
        origin["次轮对照"] = options
    return origin


def board_purchase(context, questions, number):
    """One actual purchase from the original board, with only cash or stock updates around it."""
    board = context.get("补位范围")
    if not board or len(board["offers"])!=1 or "budget" not in context:
        return
    anchor, = board["offers"]
    if not all(anchor in route for route in board["routes"]):
        return
    bought = None
    for line in reversed(questions):
        if SHOP_ROW.search(line):
            if bought:
                context["本轮实况"] = [bought]
            return
        text = re.sub(r"\s+","",line)
        if stock_update(text) or (parts := re.findall(r"[^，,。；;！!]+",text)) and all(stock_update(part) for part in parts):
            continue
        if (combined := _purchase_update(text)) and combined[1]:
            text = combined[0]
        if (re.match(r"^(?:那|更正[，,]?)?下(?:一)?轮(?:实际(?:上)?|改为|改成|在基础收入之外|总共|一共|额外|另|其实|是)*(?:发|给|有|领|到账)",text)
                and not re.search("换|买了|买下|拿了|刷了|假如|如果|要是|卖|队友|改追|还没|重开",text)):
            continue
        text = re.sub(r"(?<=[，,。])(?:最后一格|剩下(?:的)?一格|最后一个位置)(?=能|还能|可以|该|选|怎么)","",text)
        events = _events(text,{anchor},number)
        if bought or not events or len(events)!=1 or events[0][1].get("buy")!=anchor:
            return
        bought = events[0][1]


def follow_played(question, previous, parse, number):
    """Find the uninterrupted run of observations immediately after a known shop."""
    miss = _MISS_NEXT.fullmatch(re.sub(r"\s+","",question))
    board_choice = _BOARD_CHOICE.fullmatch(question.strip())
    choice = board_choice or miss or _SHOP_CHOICE.fullmatch(question.strip())
    if not previous or not (choice or re.search("买|拿|刷|升",question) or round_duo.goal_switch(question) or stock_update(question)):
        return
    history = [*previous[-5:]]
    if not choice:
        history.append(question)
    reports = []
    changes = []
    goals = []
    stock = False
    while history:
        line = history[-1]
        if goal := round_duo.goal_switch(line):
            goals.append(goal)
            history.pop()
        elif combined := round_duo.switch_with_action(line):
            goals.append(combined[0])
            reports.append(combined[1])
            history.pop()
        elif update := _purchase_update(re.sub(r"\s+","",line)):
            actual,revision,conditional = update
            reports.append(actual)
            if revision:
                stock = True
                changes.append(revision)
            if line==question and conditional:
                miss = conditional
            history.pop()
        elif stock_update(line):
            stock = True
            changes.append(history.pop())
        elif _LIMIT_UPDATE.fullmatch(line):
            changes.append(history.pop())
        elif _BOARD_CHOICE.fullmatch(line.strip()):
            board_choice = True
            history.pop()
        elif _SHOP_CHOICE.fullmatch(line.strip()) or _MISS_NEXT.fullmatch(line.strip()):
            history.pop()
        elif re.search("买|拿|刷|升",line) and not re.search("第.{1,3}轮|轮末|上限|多买|最多|改为|换局|重开|手上改成|手里改成|分别先买谁",line):
            reports.append(history.pop())
        else:
            break
    if not history or not (reports or goals) or history[-1]==question:
        return
    history.extend(reversed(changes))
    origin = parse(history[-1],history[:-1])
    if board_choice and not origin.get("补位范围"):
        return
    if stock and not (origin.get("题设总占用") and origin.get("双人目标")):
        return
    if goals:
        if (changes or not origin.get("双人目标") or not origin.get("跨轮组合")
                or not re.search(r"轮|回合|块|本|手刷|商店|眼前|留款|这排",history[-1])):
            return
        names = sorted(set().union(*origin["双人目标"]))
        for goal in reversed(goals):
            routes = [names] if goal=="买齐" else [[n] for n in names]
            if routes != origin["双人目标"]:
                origin["原条件"] = {"双人目标":origin["双人目标"]}
                origin["双人目标"] = routes
        if not reports:
            return origin
    pairs = origin.get("备选组合")
    if not pairs and "眼前" in origin.get("双人商店",{}):
        pairs = origin.get("双人目标")
    # A board can have many legal pairs. Only replay from a known empty
    # opening row, before either of the two vacancies has been filled.
    board = origin.get("补位范围")
    if board:
        if (pairs or board["offers"] or changes or goals or miss or origin.get("升本要求")
                or origin.get("本轮实况") or not origin.get("跨轮组合")
                or not SHOP_ROW.search(history[-1]) or any(_MISS_NEXT.fullmatch(line.strip()) for line in previous[-5:])):
            return
        pairs = board["routes"]
    if not pairs or "budget" not in origin:
        return
    level = origin.get("当前本数",origin.get("双人商店",{}).get("本数"))
    targets = set().union(*pairs)
    played = []
    count = 0
    for raw in reversed(reports):
        prefix,sep,tail = re.sub(r"\s+","",raw).replace("，",",").replace("。",",").rpartition(",")
        if sep and _SHOP_CHOICE.fullmatch(tail):
            raw = prefix
        if (count and re.search("没(?:有)?手?刷",raw)) or not (events := _events(raw,targets,number,board=bool(board))):
            return
        for ordinal,event in events:
            if "to" in event:
                if not level or not origin.get("升本要求"):
                    return
                level = event["to"] = event["to"] or level+1
            if "roll" in event:
                count += 1
                if (ordinal=="again" and count==1) or (isinstance(ordinal,int) and ordinal!=count):
                    return
            played.append(event)
    if miss:
        bought = [event["buy"] for event in played if "buy" in event]
        if (not origin.get("双人目标") or len(pairs)!=1 or len(targets)!=2 or len(bought)!=1
                or miss["who"] not in ("","目标","搭档",*(targets-set(bought)))):
            return
        origin["下轮落空"] = True
    if board and (not played or "roll" not in played[0]):
        return
    if choice and not board and not any("buy" in event for event in played):
        return
    if (origin.get("双人目标") and any("buy" in event for event in played)
            and re.search(r"(?:^|[，,。])(?:那|现在|接下来)?(?:如果|要是)?(?:不锁|直接过轮|过轮)",question.strip())):
        origin["直接过轮" if "过轮" in question else "只问不锁"] = True
    return dict(origin,本轮实况=played)


def read(origin, questions, number):
    if not any("或" in q or _ALTERNATE.search(q) for q in questions):
        return
    routes = seen = holes = primary = None
    facts = {}
    pattern, *_, revise = _patterns()
    for raw in questions:
        text = re.sub(r"\s+","",raw)
        if re.search(r"新一局|重开|重新开一局|换局|换了局",text):
            routes = seen = holes = primary = None
            facts.clear()
        found = pattern.findall(text)
        if re.search(r"任意[两2]|随便[两2]|(?<!不)可以?混搭|取消配对|四选二|也可以?换|只求|只追|"
                     r"(?:三|3)个?都(?:买|要)|改成只要|另一组还要",text):
            routes = primary = None
        elif _ALTERNATE.search(text):
            shared = _shared(text)
            if primary and (m := revise.fullmatch(text)) and m[1] not in primary:
                shared = (*primary,m[1])
            routes = primary = None
            if shared:
                fixed,other,backup = shared
                routes = sorted([sorted([fixed,n]) for n in (other,backup)])
                if not re.search("二选一|任选一人",text):
                    primary = fixed,other
        elif found:
            routes = primary = None
            if len(found)==1 and text.count("或")==1:
                a,b,c,d = [name for name in found[0] if name]
                if len({a,b,c,d})>=3 and a!=b and c!=d:
                    routes = sorted([sorted([a,b]),sorted([c,d])])
        elif (re.search(r"改追|改成只|改为只|只需买|只买|改目标|换目标|目标改|不追|改买|改[成为]买齐|取消替补|不再需要|只要原来",text)
              or "或" in text and re.search(r"成对|[加＋+]|改成|换成",text)):
            routes = primary = None
        if seen and seen[0] in text and re.search(r"没(?:有)?来|没(?:有)?出|没见到",text):
            seen = None
        for clause in re.split(r"[，,。；;！]",text):
            # A hypothetical replacement should not force either the old
            # value or an unconfirmed new one onto both sides of a comparison.
            if re.search("占用|占池|拿光|拿走|买光|买走|在池|库存|卖掉|卖回|非满池",clause):
                facts.pop("满池",None)
            if re.search("免费|免刷|赠刷",clause):
                facts.pop("无免费刷",None)
            if re.search("利滚利|只结转|改成结转",clause):
                facts.pop("普通清零",None)
            if re.search(r"如果|也许|要是|是否|可能|假如|[?？]",clause):
                if SHOP_ROW.search(clause):
                    seen = holes = None
                elif re.search("空格|满格",clause):
                    holes = None
                continue
            slots = re.search(r"(?:本排|这一?排|当前排|商店|店里|实际上)(?:还|只|现在)?有([1-4一二两三四])个?空格$",clause)
            if slots:
                holes = number(slots[1])
            elif SHOP_ROW.search(clause):
                card = observed(clause,origin["round_no"])
                seen = [card] if card else None
                holes = None
            if re.search(r"(?<!不)(?:满格|没(?:有)?空格)$",clause):
                holes = 0
            if (re.fullmatch(r"(?:按|假设|现在|恢复)?满池(?:可锁|无占用|无额外效果)?",clause)
                    or re.match(r"满池[一二三四五六1-6]本",clause)):
                facts["满池"] = True
            if re.fullmatch(r"(?:两轮(?:都)?|全程)?(?:无|没|没有)免费(?:次数|手?刷)?",clause):
                facts["无免费刷"] = True
            if re.fullmatch(r"(?:普通(?:经济)?(?:清零|不结转)|不结转|余钱清零)",clause):
                facts["普通清零"] = True
            if due := re.search(r"(?:最晚|最迟)?第?([1-9]|1[0-5])轮(?:结束前|末前?)要?(?:凑齐|买齐|集齐)",clause):
                facts["买齐截止"] = int(due[1])
            elif re.search(r"最[迟晚]下轮(?:结束前|末)?买齐",clause):
                facts["买齐截止"] = origin["round_no"]+1
            elif re.search("延期|延长|改到第|提前到|改截止|改为第",clause):
                facts.pop("买齐截止",None)
    if routes:
        origin["备选组合"] = routes
        if seen and any(seen[0] in r for r in routes):
            origin["备选明牌"] = seen
        if holes is not None:
            origin["原排空格"] = holes
        if origin.get("题设总占用") or origin.get("在场占用"):
            facts.pop("满池",None)
        if facts:
            origin["备选条件"] = facts


def _same_events(expected, given):
    """Order matters across actions, not among the names on one fresh row."""
    if not isinstance(given,list) or len(expected)!=len(given):
        return False
    for event,raw in zip(expected,given):
        if not isinstance(raw,dict) or set(raw)-{"left"} != set(event)-{"left"}:
            return False
        if "to" in event and event["to"]!=raw["to"]:
            return False
        if "used_free" in event and event["used_free"] is not raw["used_free"]:
            return False
        if "buy" in event and event["buy"]!=raw["buy"]:
            return False
        if "roll" in event:
            row = raw["roll"]
            if not isinstance(row,list) or not all(isinstance(n,str) for n in row) or sorted(row)!=event["roll"]:
                return False
        if "left" in event and "left" in raw and event["left"]!=raw["left"]:
            return False
    return True


def defaults(context,args):
    pairs = context.get("备选组合")
    shop = context.get("双人商店",{})
    events = context.get("本轮实况")
    old_goal = context.get("原条件",{}).get("双人目标")
    if not pairs and "眼前" in shop and (events or context.get("升本要求") or old_goal or shop.get("不升")):
        pairs = context.get("双人目标")
    if not pairs or not isinstance(args.get("routes"),list):
        return {}
    try:
        routes = sorted(sorted(r) for r in args["routes"])
        if routes != pairs and routes != old_goal:
            return {}
    except TypeError:
        return {}
    defaults = {dest:context[src] for src,dest in (("备选明牌","offers"),("原排空格","empty_slots"))
                if src in context and dest not in args and context[src]}
    scoring = (context.get("组合分值") and routes==pairs and args.get("budget")==context.get("budget")
               and context.get("备选条件",{}).get("买齐截止",args["deadline"])==args["deadline"]
               and not any(args.get(k) for k in ("spend_confidence","occupancy_limit","compare_next","funding_times")))
    if scoring and "route_scores" not in args:
        defaults["route_scores"] = context["组合分值"]
    if ("眼前" in shop or events or scoring) and args.get("budget")==context.get("budget"):
        from .round_funding import option_steps
        if "initial_free" in context and "initial_free" not in args:
            defaults["initial_free"] = context["initial_free"]
        if (shop.get("关闭获得时") and "on_gain" not in args
                and args.get("upgrade_price")==context.get("升本面板价",args.get("upgrade_price"))):
            defaults["on_gain"] = False
        if shop.get("空格") and "empty_slots" not in args:
            defaults["empty_slots"] = shop["空格"]
        original = context.get("备选明牌",shop.get("眼前"))
        if (events and _same_events(events,args.get("played",events))
                and args.get("level")==shop.get("本数",args.get("level"))
                and ("offers" not in args or original is None or args["offers"]==original
                     or isinstance(args["offers"],list) and all(isinstance(n,str) for n in args["offers"])
                     and sorted(args["offers"])==sorted(original))
                and ("当前本数" not in context or args.get("level")==context["当前本数"])):
            defaults["played"] = [{**event,**raw} for event,raw in zip(events,args.get("played",events))]
            if (context.get("末轮空排") and "missed_rows" not in args and not args.get("compare_pair")
                    and routes==pairs and args.get("deadline")==context.get("次轮")):
                defaults["missed_rows"] = context["末轮空排"]
        steps = args.get("steps",[])
        if context.get("双人目标"):
            steps = round_duo.funding_steps(context,steps,args["deadline"],include_candidates=False)
            if (old_goal and routes==pairs and "compare_pair" not in args and not args.get("funding_times")
                    and "compare_next" not in args and not context.get("次轮对照") and not context.get("另给待分")
                    and args.get("level")==shop.get("本数",args.get("level"))
                    and args["deadline"]==shop.get("截止",args["deadline"])
                    and (not events or "played" in defaults)):
                defaults["compare_pair"] = True
        else:
            steps = option_steps(context,steps,args["deadline"])
        if steps:
            defaults["steps"] = steps
    return defaults


def _shared_label(routes):
    if len(routes)==2 and all(len(g)==2 for g in routes):
        common = set(routes[0]) & set(routes[1])
        others = sorted(set(routes[0]) ^ set(routes[1]))
        if len(common)==1 and len(others)==2:
            return f"{next(iter(common))}必买，{others[0]}和{others[1]}任选一人。"
    return ""


def describe(routes):
    return "或".join("和".join(pair) for pair in routes)


def difference(context,plan):
    pairs = context.get("备选组合")
    if not pairs and not context.get("本轮实况"):
        return ""
    actual = plan.get("requested_routes",plan.get("routes",()))
    if pairs and actual != pairs:
        goal = _shared_label(pairs) or f"买齐{describe(pairs)}。"
        if actual and len(actual)<=3 and all(actual):
            trial = _shared_label(actual) or f"买齐{describe(actual)}计算。"
            return f"题设是{goal}本次按{trial}"
        return f"题设是{goal}本次采用了不同组合。"
    if events := context.get("本轮实况"):
        history = plan.get("resume",{}).get("history",())
        if (not _same_events(events,plan.get("played")) or len(events)!=len(history)
                or any("left" in event and event["left"]!=h["money"] for event,h in zip(events,history))):
            return "本轮升本、买人、手刷、余钱或来牌与实况不一致。"
    if not pairs:
        return ""
    if seen := context.get("备选明牌"):
        relevant = set(plan.get("offers",())) & set().union(*pairs)
        if relevant != set(seen):
            return f"题设原排只见{'、'.join(seen)}，本次明牌不同。"
    if "原排空格" in context and plan.get("empty_slots") != context["原排空格"]:
        return f"题设原排有{context['原排空格']}个空格，本次按{plan.get('empty_slots')}格算。"
    facts = context.get("备选条件",{})
    if facts.get("满池") and any(plan.get("taken",{}).values()):
        return "题设满池，本次另外扣了占用。"
    if facts.get("普通清零") and plan.get("economy") != "普通":
        return "题设为普通经济，余钱清零。"
    if facts.get("无免费刷") and (plan.get("initial_free") or any(plan.get("free_grants",{}).values())):
        return "题设没有免费手刷，本次计入了免费次数。"
    if (deadline := facts.get("买齐截止")) and plan.get("deadline") != deadline:
        return f"题设要在第{deadline}轮结束前买齐。"
    return ""


def guide(context):
    tip = ""
    if pairs := context.get("备选组合"):
        rule = _shared_label(pairs) or "买齐任一整组才行，不能混搭。"
        tip = f"两组放在同一次核算，routes={pairs}。" + rule
    if seen := context.get("备选明牌"):
        tip += f"原排目标为{seen}。"
    if "原排空格" in context:
        tip += f"原排空格{context['原排空格']}个。"
    if context.get("下轮落空"):
        tip += "假设下轮自然开店没来搭档。实际手刷仍只填本轮已经做过的操作。读partner_search的after_miss核对开店落空之后的机会。"
    if context.get("直接过轮"):
        tip += "玩家追问这次不锁直接过轮。按实际已买的人优先读partner_search中direct，锁住或继续操作另说。"
    if context.get("只问不锁"):
        tip += "不锁仍能在本轮买人或手刷。先看禁锁最优走法，允许锁店时读without_freeze。另列不锁直接过轮的买齐率。"
    if events := context.get("本轮实况"):
        tip += (f"本轮已发生这些操作，传played={events}。按实际操作续算，不沿用原推荐。"
                f"budget仍为操作前{context['budget']}块，offers填原排，level、upgrade_price、initial_free、caps和库存都填操作前原值。升本保留当前排，只增加空位。"
                "left仅核对该步后余钱，不作起手余额。读取resume的余钱、名额和本轮剩余手刷次数，不再扣费。按当前已见的牌比较下一步。")
    return tip


def two_pairs(plan):
    paths = plan.get("routes",())
    return len(paths)==2 and all(len(g)==2 for g in paths) and len(set().union(*paths))==4


def gap(plan):
    scores = {item["action"]:item["probability"] for item in plan.get("first",())}
    buys = [name for name in scores if name.startswith("买")]
    if len(buys)!=1 or "手刷" not in scores:
        return ""
    buy, = buys
    delta = 100*(scores[buy]-scores["手刷"])
    if not delta:
        return f"先{buy}和先手刷的买齐率相同。"
    size = "不足0.01" if abs(delta)<.01 else f"{abs(delta):.2f}"
    a,b = (buy,"手刷") if delta>0 else ("手刷",buy)
    return f"先{a}比先{b}高{size}个百分点。"


def summary(plan):
    if shared := _shared_label(plan.get("routes",())):
        return "" if shared in plan.get("_pair_difference","") else shared
    if not two_pairs(plan):
        return ""
    note = "两组任选其一，" + "或".join("＋".join(route) for route in plan["routes"]) + "。"
    if plan["deadline"] > plan["round_no"]:
        note += "可以跨轮分别付款。"
    market = plan["rows"].get(plan["level"],plan["rows"].get(str(plan["level"])))
    if market and plan["level"] == plan["max_level"]:
        note += "买前池中" + "、".join(f"{n}{v}份" for n,v in market["copies"].items()) + "。"
    if change := gap(plan):
        note += f"限买{plan['purchase_limit']}张，" + change
    if (extra := plan.get("if_third_allowed")) and (change := gap(extra)):
        note += "放宽到3张，" + change
    return note


def instruction(option):
    if "steps" not in option:
        return "还要看同排其他盟约牌"
    parts = []
    for step in option["steps"]:
        if "buy" in step:
            parts.append("买" + "和".join(step["buy"]))
        elif "to" in step:
            parts.append(f"升{step['to']}本")
        elif "rolls" in step:
            parts.append("再刷" if step["paid"] else "免费刷")
        elif step["action"]=="锁店":
            parts.append(f"锁店补{step['refill']}格")
        else:
            parts.append(step["action"])
    if names := option.get("next_buy"):
        parts.append("下轮买" + "和".join(names))
    return " → ".join(parts) or "收手"


def either_goal(plan):
    routes = plan.get("requested_routes",plan.get("routes",()))
    return len(routes)==2 and all(len(r)==1 for r in routes)


def _board_need(groups):
    """Name a shared anchor once, or preserve the exact pairings."""
    if len(groups)>1 and all(len(g)==2 for g in groups):
        common = set.intersection(*(set(g) for g in groups))
        if len(common)==1:
            partners = sorted(set().union(*groups)-common)
            return f"还需{next(iter(common))}，再从{'、'.join(partners)}中任选一人。"
    return f"还需{describe(groups)}。"


def played_tables(plan):
    """Price only the remaining decisions, never multiply by the chance of the observed row."""
    for option in (plan,plan.get("if_third_allowed",{})):
        state = option.get("resume")
        if not state:
            continue
        held = "已买" + "、".join(state["held"]) if state["held"] else "还没买人"
        seen = "目标牌有" + "、".join(state["seen"]) if state["seen"] else "没有未售的目标牌"
        left = state["rolls_left"]
        cap = "没限次数" if left is None else f"还允许刷{left}次"
        if left==0 and (plan.get("other_goal") or either_goal(plan)):
            cap = "不能再刷"
        limit = option["purchase_limit"]
        either = either_goal(plan)
        complete = "已达成" if either else "已买齐"
        title = f"{complete} · 限买{limit}张" if option.get("already_met") else f"这排怎么走 · 限买{limit}张"
        if either:
            title = "买到任一人 · " + (complete if option.get("already_met") else "这排怎么走")
        if plan.get("_focus_no_lock") and option is plan:
            # Refreshing now is a different decision when the next row
            # cannot be locked. Do not just remove the lock row.
            option = plan.get("without_freeze",plan)
            title = f"不锁店的走法 · 限买{limit}张"
        elif plan.get("_focus_pass") and plan["allow_freeze"]:
            title = "可锁店时的其他走法"
        note = (f"第{plan['round_no']}轮还剩{state['money']}块，{held}，还能买{state['slots_left']}人。"
                f"本轮已刷{state['rolls_used']}次，{cap}，手上有{state['free']}次免费刷。"
                f"这排{seen}，已售或空格{state['empty']}个。")
        live_board = (plan.get("owned") or plan.get("_board_roll")) and any("roll" in h for h in state["history"])
        if live_board:
            needed = set().union(*state["remaining"])
            available = [n for n in state["seen"] if n in needed]
            others = [n for n in state["seen"] if n not in needed]
            note = f"第{plan['round_no']}轮还剩{state['money']}块，{held}，还能买{state['slots_left']}人。"
            if not option.get("already_met"):
                note += f"本轮已刷{state['rolls_used']}次，" + ("不能再刷。" if left==0 else cap+"。")
                if state["free"]:
                    note += f"还有{state['free']}次免费刷。"
                if available:
                    note += "这排有" + "、".join(available) + "。"
                if others:
                    note += "这排的" + "、".join(others) + "补不齐剩下的名额。"
                elif not available:
                    note += "这排没出需要的牌。"
        if plan["level"] < plan.get("max_level",plan["level"]):
            from .round_levels import describe
            history = state["history"]
            path = []
            for event in history:
                if "to" in event:
                    path.append(f"升{event['to']}本花{event['cost']}块")
                elif "roll" in event:
                    path.append(f"{event['level']}本" + (f"刷店花{event['cost']}块" if event["cost"] else "免费刷"))
                else:
                    path.append(f"买{event['buy']}花{event['cost']}块")
            note = (" → ".join(path) + "。" if len(path)<=6 else "")
            note += f"第{plan['round_no']}轮还剩{state['money']}块，{held}。现在{state['level']}本，共{state['slots']}格，已售或空格{state['empty']}个，这排{seen}。"
            note += f"本轮已刷{state['rolls_used']}次，" + ("不能再刷。" if left==0 else cap+"。")
            if state["free"]:
                note += f"还有{state['free']}次免费刷。"
            if (income := plan["credits"].get(str(plan["round_no"]+1))) is not None:
                note += ("余钱不结转，" if plan["economy"]=="普通" else "") + f"下轮新领{income}块。"
            if goals := plan.get("level_requirements"):
                note += describe(goals) + "。"
            if state.get("required_level"):
                note += f"本轮结束前还得升到{state['required_level']}本，下一次升本要{state['upgrade_price']}块。"
            if any("to" in event for event in history):
                note += "升本没有换排。"
        if plan.get("partner_search"):
            note = (f"第{plan['round_no']}轮还剩{state['money']}块，{held}。这排{seen}，已售或空格{state['empty']}个。"
                    f"本轮还能手刷{state['can_roll_now']}次。")
        if either or plan.get("other_goal"):
            ledger = {s["round_no"]:s for s in plan.get("dry_route",[])}
            for r in range(plan["round_no"],plan["deadline"]+1):
                if reserve := ledger.get(r,plan.get("payments",{}).get(str(r),{})).get("reserve"):
                    note += f"第{r}轮要留{reserve}块。"
        if failures := no_routes(plan):
            reason = failures[0][1]
            note = (f"第{plan['round_no']}轮{held}，还剩{state['money']}块，已售或空格{state['empty']}个。"
                    f"这排没有{'、'.join(plan['unavailable'])}，普通店再刷也不会出。")
            yield "已买的牌保留 · 这组无法买齐",[[held,reason,f"{state['money']}块","0%"]],note
            continue
        if source := state.get("pending"):
            name = plan["gain_effects"][source]["covenant"]
            note += f"{source}的{name}保底还没用，下一次开店或手刷生效。"
        need = "或".join("和".join(g) for g in state["remaining"])
        if option.get("already_met"):
            next_step = f"还需升{state['required_level']}本" if state.get("required_level") else "无需再买"
            yield title,[[complete,next_step,f"{state['money']}块","100%"]],note
            continue
        if not plan.get("partner_search") and (left is None or state["can_roll_now"] < left):
            note += f"先不买人，按手头资金和必付开销还能刷{state['can_roll_now']}次。"
        if need:
            from .round_funding import last_slot
            if option is plan and (slot := last_slot(plan)):
                note = (f"第{plan['round_no']}轮已花{state['history'][0]['cost']}块买{slot['anchor']}，还剩{state['money']}块。"
                        "余钱不结转，两轮都不能手刷。")
            elif live_board:
                note += _board_need(state["remaining"])
            else:
                note += f"还需{need}。"
        else:
            note += "剩余名额不够凑齐任何一组。"
        if plan.get("_focus_pass"):
            note += "另列这排可以选择的走法。"
        elif option["probability"]:
            tied = [v["action"] for v in option["first"] if abs(v["probability"]-option["probability"])<1e-12] if live_board else []
            if len(tied)>1:
                note += "、".join(tied) + "的买齐率并列最高。"
            elif (either and len(state["seen"])==2 and option["best_first"].startswith("买")
                    and len({plan["details"][n]["price"] for n in state["seen"]})==1):
                note += "两人同价，买谁都能达成。"
            else:
                note += f"建议先{option['best_first']}。"
        else:
            if gap := state.get("last_shortfall"):
                note += f"即使下轮不用刷就看到目标，可花{gap['funds']}块，买齐要{gap['cost']}块，还差{gap['gap']}块。"
            note += "按原条件已无法达成。" if either else "按原条件已无法买齐。"
        note += f"当前池中{state['total']}份。按已见牌计算到第{plan['deadline']}轮末，不再扣之前的花费。"
        if live_board:
            note += "表中余钱已扣掉后续操作在本轮的花费。"
        if not plan["allow_freeze"]:
            note += "这局不能锁店。"
        rows = []
        for item in option["first"]:
            opening = item.get("opening",{})
            steps = opening.get("actions",[])
            if item["action"]=="手刷":
                via = "看新排再定"
            elif item["action"]=="过轮":
                via = "下轮自然开店"
            elif item["action"]=="锁店":
                via = instruction(dict(steps=steps,next_buy=opening.get("next_buy",[]))).removeprefix("锁店")
            elif steps and steps[0].get("complete"):
                via = complete + (" → " + instruction(dict(steps=steps[1:])) if len(steps)>1 else "")
            else:
                via = instruction(dict(steps=steps[1:],next_buy=opening.get("next_buy",[])))
            if live_board and item["action"]=="锁店" and via.startswith("补0格"):
                via = "整排保留" + via.removeprefix("补0格")
            wallet = f"{opening['left']}块" if "left" in opening else "—"
            rows.append([item["action"],via,wallet,display_probability(item["probability"])])
        yield title,rows,note


def played_note(plan):
    lines = []
    rate = "成功率" if either_goal(plan) else "买齐率"
    for title,rows,note in played_tables(plan):
        lines.append(title+"。"+note+"。".join(f"{act}，{step}，本轮余{wallet}，{rate}{odds}" for act,step,wallet,odds in rows))
    return "\n".join(lines)


def joint_rows(plan):
    reveal = plan.get("next_row") or {}
    rows = []
    for option in reveal.get("choices",()):
        if len(option["seen"])!=2:
            continue
        chance = display_probability(option["probability"]) if "probability" in option else "看同排"
        rows.append(["、".join(option["seen"]),instruction(option),chance])
    if not rows:
        return None
    title = f"限买{plan['purchase_limit']}张 · 两种目标同时出现"
    step = "手刷" if reveal["manual"] else "开店"
    note = f"先{plan['best_first']}，第{reveal['round_no']}轮{step}后手上{reveal['money']}块。"
    if reveal["held"] and plan["best_first"] != "买" + "和".join(reveal["held"]):
        note += "已买" + "、".join(reveal["held"]) + "。"
    if reveal["locked"]:
        note += "原排保留" + "、".join(reveal["locked"]) + "。"
    note += "新牌中恰好出现这两种有效目标时，按表中走法算此后的买齐率。"
    if any("锁店" in row[1] for row in rows):
        note += "锁店保留未售牌，下轮只补空格。"
    return title,rows,note


def review(plan,answer):
    if not two_pairs(plan):
        return ""
    for sentence in re.split(r"[。！？?\n]",re.sub(r"[\s*]+","",answer)):
        if re.search("不要|不能说|并非|不必|不用|未必|无需|不需要|不是|假如|如果|若要求|要是",sentence):
            continue
        if re.search(r"(?:必须|只能|务必|就得|个人得)(?:在)?(?:当轮|同一?轮)(?:内)?(?:一起|都|全部)?(?:付清|买齐|买完|一次性买)",sentence):
            if any(v.get("next_buy") for v in (plan.get("next_row") or {}).get("choices",())):
                return "核对付款时点。两人可以跨轮分别买，已买的牌保留。普通经济清零的是余钱。"
        if (plan.get("allow_freeze") and plan.get("level")==plan.get("max_level")
                and re.search(r"(?<![不没禁未])锁(?:店|住|定|整排|牌)",sentence)):
            slots = plan.get("rows",{}).get(plan["level"],plan.get("rows",{}).get(str(plan["level"]),{})).get("slots")
            if slots and slots in (4,5):
                full = "[5五]" if slots==5 else "[4四]"
                if re.search(r"锁(?:店|住|定|整排|牌)(?:(?!不锁|没锁|手刷|再刷|不补|不会|没有|并不).){0,35}(?:下轮|下一轮|自然开店|开门)"
                             r"(?:[会有再给发新补抽看见出整排到（(、，,]|开店){0,6}"+full+r"(?:个)?[格张]新牌",sentence):
                    return "锁住的未售牌会留下。下轮自然开店只补已售和空格，手刷才重抽整排。"
    return ""
