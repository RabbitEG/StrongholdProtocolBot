"""Budgets, named alternatives and linked corrections for an ordinary shop."""
import json
import re
from functools import lru_cache

from .ban_codes import VERSION, current_bans, decode
from .count_words import HAN_COUNT, count_value
from .operator_aliases import normalize
from .pool_state import snapshot
from .probability import display_probability
from .shop_history import LEVEL, current_game

_NUM = rf"(\d{{1,6}}|{HAN_COUNT})"
_MONEY = _NUM + r"[块元金]"
_EDIT = r"(?:现在|只|还|有|共|剩下?|改为|改成|变成|调整为|是|为){0,5}"
_WALLET = re.compile(r"(?:手上|手头|手里|我有|总预算|余额|现金|现在只|现在还)" + _EDIT + _MONEY)
_KEEP = re.compile(r"(?:留(?:下|足|出)?|预留|保留|留款)" + _EDIT + _MONEY)
_FREE = re.compile(r"免费(?:手动?|手)?(?:刷新|刷)" + _EDIT + _NUM + r"(?:次|排)|"
                   + _NUM + r"(?:次|排)(?:免刷|免费(?:(?:手动?)?(?:刷新|刷)|(?=[,。!？?，]|$)))|(?:免费次数|免刷次数|免刷)" + _EDIT + _NUM + r"次")
_PRICE = re.compile(r"(?:报价|买价|单价|售价)" + _EDIT + _MONEY)
_CODE = re.compile(r"(?<![a-z0-9])([a-z]{4})(?![a-z0-9])")
_LEFT = re.compile(r"(?:库存|在池里?|池里|池中|还剩|只剩)(?:改成|改为|还剩|剩下?|还有|只有|为|是|有){0,4}" + _NUM + r"[份张]")
_FEE = re.compile(r"(?:普通手刷|付费手刷|刷新费|手刷费)" + _EDIT + _MONEY)
_GOAL = re.compile(r"(?:至少|达到|要有|目标|想要|希望|保证|那有|想保|要保|保住|保|补齐率要)(?:有|到)?" + _NUM + r"(成|%)")
_RANGE = re.compile(_NUM + r"[块元金次排份张]?(?:[到至或~～-])" + _NUM + r"[块元金次排份张]")
_OTHER = re.compile(r"别沿用|不接上|另有开销|(?:先|还要|必须|再|多|另)(?:花|付|交)|既要|买几张|每人|一起买|"
                    r"在店里|在这排|当前排就?有|本排就有|店里就?有|已经(?:看到|见到|刷到)|刚(?:看到|见到|刷到)|"
                    r"只刷不买|只要看到|不用买|不买了|升精|这排就有|在眼前|只能刷|每排最多|不得刷|不能刷|"
                    r"换局|重开|新问题|另问|另外问|这次不算|不沿用|改算|下轮|回合|第.{1,2}轮|升[级本]|升到|升[一二三四五六1-6]本|"
                    r"转职|晋升|奖励|特殊刷新|自选|保底|买齐|多张|两张都|买两张|买[二两2]份|凑齐|先追|替补|优先|锁店|"
                    r"先卖|卖掉|卖出|卖回|换成|改追|改找|改买|还是|或者|分别|不确定|可能拿走|大约拿走|"
                    r"比较|对比|同阶其他|换人|同排|本排有|眼前有|这排有|已经刷|已刷|没出过|(?<!免)手刷上限")
_UPDATE = re.compile(r"改一下|改成|改为|重算|再算|不变|照旧|留下?|报价|库存|占用|拿走|买走|免费刷|免费手刷|免刷|剩余")
_AMOUNT = r"(?:买走|拿走|占用|拿掉|买了|持有|拿了)了?"
_STOCK = re.compile(_AMOUNT + _NUM + r"[份张]|" + _AMOUNT + r".{1,12}?" + _NUM + r"[份张]")


@lru_cache(maxsize=1)
def _operators():
    names = [o["name"] for o in snapshot(VERSION)["operators"] if not o["special"]]
    return re.compile("|".join(re.escape(normalize(n)) for n in sorted(names,key=len,reverse=True))), {
        normalize(n):n for n in names}


def _names(text):
    pattern, names = _operators()
    return {names[m[0]] for m in pattern.finditer(text)}


_ROLLS = r"(?:手动刷新|手刷|刷新|刷)"
_LIMIT = re.compile(
    r"(?:那|如果|要是|现在|这轮|本轮|接下来|我|总共|一共|合计|最多|只能|还能|只许|只准|还可以|再|改成|改为|只剩|还剩|能){0,7}"
    r"(?:(?:手刷|刷新)?(?:次数)?上限(?:改成|改为|变为|变成|调到|放宽到|提高到|是|为|只有|只剩)?(?:手刷|刷)?|"
    r"(?:手刷|刷新|刷)(?:最多|上限|还剩|只剩|只能|总共|合计)?|(?:手刷|刷新)次数(?:还剩|只剩)|还剩|还有|剩下?)"+_NUM+r"(?:次|排)(?:手刷|刷新)?"
    r"(?:[(]?含(?:免费(?:手刷|刷新)?|免刷)[)]?)?(?:的话)?(?:呢)?")
_STOP = re.compile(r"(?:那|如果|现在|这轮|本轮|已经|接下来)*(?:不能|不许|禁止|没法|不能再|不准再|禁)"+_ROLLS+
                   r"了?|(?:手刷|刷新)(?:次数|机会)?(?:用完了?|没了)")
_MORE = re.compile(r"(?:那|如果|现在|这轮|本轮)*(?:手刷|刷新)?(?:次数)?上限(?:再)?(?:加|放宽|提高|多|增加|\+)"+_NUM+r"次(?:呢)?")
_REMOVE = re.compile(r"(?:那|如果|现在|这轮|本轮)*(?:取消(?:手刷|刷新)(?:次数)?上限|(?:手刷|刷新)不限(?:次数)?|不限(?:手刷|刷新)次数)")
_LIMIT_WORDS = re.compile(r"手刷上限|刷新上限|次数上限|最多|只能|只许|还可以|还能|不能|不得|再刷|只准|只剩|用完|不限|没法|不许|禁止|禁刷|仅剩|还剩|还有|上限|手刷次数|刷新次数")


def _limits(text, state):
    """Only a remaining total limits both kinds of manual refresh. Ignore purchase counts."""
    if re.search(r"(?:已经|已|刚|刚刚|我|上轮|之前|先前)?(?:用掉了?|用了|消耗了?|花掉了?|刷过了?|刷了)"+_NUM+r"(?:次|排)",text):
        return None
    changes = []
    parts = []
    text = re.sub(r"(?<=[块元金])(?=(?:这轮|本轮)?(?:手刷上限|刷新上限|最多(?:还|再|能|手|刷)|只能(?:再|手|刷)))","，",text)
    for part in re.split(r"[,。;!?，；！？]",text):
        if not part:
            continue
        limit = _LIMIT.fullmatch(part)
        if limit and _LIMIT_WORDS.search(part) and re.search("刷|上限",part) and "这局" not in part:
            changes.append(count_value(limit[1]))
        elif _STOP.fullmatch(part):
            changes.append(0)
        elif _REMOVE.fullmatch(part):
            changes.append(None)
        elif (more := _MORE.fullmatch(part)) and "max_refreshes" in state:
            changes.append(state["max_refreshes"]+count_value(more[1]))
        else:
            if (re.search(r"不含免|不算免|免刷不|另算免|免刷另|免费.*(?:不占|另算|不计)|只算付费|付费刷上限|(?:手刷|刷新)次数用光",part)
                    or _LIMIT_WORDS.search(part) and re.search(r"刷|上限",part) and not _FREE.search(part)
                    and not re.search(r"免刷用完|免刷没了|普通手刷[一1]块",part)):
                return None
            parts.append(part)
    if len(changes)>1:
        return None
    if changes:
        if changes[0] is None:
            state.pop("max_refreshes",None)
        elif 0<=changes[0]<=1000000:
            state["max_refreshes"] = changes[0]
        else:
            return None
    return "，".join(parts),bool(changes)


def _listed(text):
    pattern,known = _operators()
    names = []
    while text:
        if names:
            join = re.match("、|和|或|以及|还有",text)
            if not join:
                return []
            text = text[join.end():]
        name = pattern.match(text)
        if not name or known[name[0]] in names:
            return []
        names.append(known[name[0]])
        text = text[name.end():]
    return names


_MIN_WORDS = re.compile(r"(?:最少|至少).{0,12}(?:接受|考虑|收|加|拿|补|放宽|备选|替补)")
_MIN_GOAL = r"(?:想保|要保|保住?|到|达到|有|够|上|至少有)"+_NUM+r"(成|%)"
_MIN_QUERY = re.compile(
    r"(?:那|我|现在|如果|不够|还差|这样|这样的话)*(?:(?:放过|跳过|刷掉)(?:这|本)排(?:以后|后)?|从下一排起)?"
    r"(?:"+_MIN_GOAL+r")?"
    r"(?:最少|至少)(?:我|共|需要|还|得|要|再|多|另外|额外|把|能)*"
    r"(?:接受|接收|考虑|收下?|拿|加上?|补上?|放宽到|(?=(?:几|多少)(?:个|名|位)?(?:替补|备选)))"
    r"(?:谁|哪些|哪几|几|多少)(?:个|位|名|种)?(?:人|干员|备选|替补|搭档|候选)?"
    r"(?:才|才能|能|就能|才有|才算)?(?:"+_MIN_GOAL+r"|够|过线|达标|够用|行)?(?:呢|啊|吗)?")
_PASS = re.compile(r"(?:如果|那|我|先)?(?:放过|放弃|刷掉|跳过|不拿|不买)(?:眼前的?这?|当前|这一?|本)排(?:以后|后|的话)?|"
                   r"从下一排(?:起|开始)|不想见谁都拿|不想全收|不想全都收|首选不变|(?:本|这)排先?跳过")
_MAIN_ONLY = re.compile(r"除了?(.+?)(?:以外|之外|外)?|只追(.+?)够吗")


def _short_question(parts):
    """Only remove a complete size question. Check any repeated favourite against the roster."""
    requests = [m for p in parts if (m:=_MIN_QUERY.fullmatch(p))]
    if not requests:
        return parts,False,None
    if len(requests)!=1:
        return [],True,[]
    goal = requests[0].groups()
    if goal[0] and goal[2]:
        return [],True,[]
    names = None
    cleaned = []
    for part in parts:
        if _PASS.fullmatch(part) or _MIN_QUERY.fullmatch(part):
            continue
        if m := _MAIN_ONLY.fullmatch(part):
            if names is not None or not (names:=_listed(m[1] or m[2])):
                return [],True,[]
            continue
        if re.search(r"升几本|升到|要是|假如|如果|可能|另花|不考虑|排除|不想要|不带|除了|不接受|不算|别算",part):
            return [],True,[]
        cleaned.append(re.sub(r"^最低要求(?="+_NUM+r"(?:成|%))","想保",part))
    if goal[0] or goal[2]:
        cleaned.append("想保"+(goal[0] or goal[2])+(goal[1] or goal[3]))
    return cleaned,True,names


def _preference(turns):
    """Bind an explicit favourite list, backups and a known row without inventing names."""
    preferred,backups,offers = [],[],None
    cleaned = []
    shortest = False
    for i,text in enumerate(turns):
        rest = []
        observed = False
        parts,asked,repeated = _short_question(re.split(r"[,。;!?，；！？]",text))
        resume = i and shortest and any(_ASK.fullmatch(p) for p in parts) and not asked
        if asked:
            shortest = True
        elif resume:
            shortest = False
        for part in parts:
            if not part:
                continue
            if not i and (m:=re.fullmatch(r"(?:我)?(?:首选|优先想要|最想要)(?:是)?(.+)",part)):
                if preferred or not (preferred:=_listed(m[1])):
                    return {}
            elif not i and (m:=re.fullmatch(r"(?:替补|备选)(?:是|有|为)?(.+)|(.+?)(?:也行|也可以|也能接受|都可以|都可替补|都能接受)",part)):
                if backups or not (backups:=_listed(m[1] or m[2])):
                    return {}
            elif (m:=re.fullmatch(r"(?:现在|改成|那|如果)?(?:这排|本排|眼前|当前排|店里|当前店里)(?:只|已经|现在|刚刚|就)?(?:有|出了|亮了|是|刷到|刷出了|来了|看见了)(.+)",part)):
                if observed or not (offers:=_listed(m[1])):
                    return {}
                observed = True
            elif re.fullmatch(r"(?:这排|本排|眼前|当前排)(?:一个都没出|没有(?:目标)?|都没来|没目标|都没出)",part):
                if observed:
                    return {}
                offers = []
                observed = True
            elif not i and (m:=re.fullmatch(r"(?:我(?:的)?)?(?:已上阵|场上|已买下)(.+?)各(?:占|占用)?([1-3一二两三])份",part)):
                if not (held:=_listed(m[1])):
                    return {}
                rest.extend(n+"占用"+m[2]+"份" for n in held)
            elif re.fullmatch(r"(?:现在)?(?:该|应该|要)?(?:拿下|直接拿|拿|买|直接买|收|收下|收替补)(?:还是|或)(?:继续|再)?(?:手刷|刷|追|追首选)|"
                              r"(?:现在|那)?(?:该不该|要不要|要|能不能|能|该)(?:收|拿|买|放过|跳过)(?:下|眼前|替补|这排|这张|吗|呢)*|"
                              r"(?:从)?第几排开始(?:收|拿|买)替补|(?:最多)?(?:前)?几排只追首选|(?:换成)?(?:多给|加)一块还是多刷一次",part):
                continue
            else:
                rest.append(part)
        if repeated is not None and (not repeated or set(repeated)!=set(preferred)):
            return {}
        if i and (observed or asked or resume):
            rest.append("重算")
        cleaned.append("，".join(rest))
    if offers is None and shortest and any(re.search(r"从下一排|(?:跳过|刷掉|放过)(?:这|本)排",t) for t in turns):
        offers = []
    if (not preferred or not backups or offers is None or set(preferred)&set(backups)
            or not set(offers)<=set(preferred+backups)):
        return {}
    result = _conditions(cleaned,multiple=True)
    if result and "confidence" in result:
        if shortest:
            result["minimum_backups"] = True
        return dict(result,alternatives=preferred+backups,preferred=preferred,offers=offers,show_goal=True)
    return {}


def _conditions(turns, *, multiple=False, initial=None):
    state = dict(initial or {})
    occupied = dict(state.get("taken",{}))
    match = current_bans()
    if match:
        state["ban_code"] = match.code
    for i,text in enumerate(turns):
        limited = _limits(text,state)
        if limited is None:
            return {}
        text,changed_limit = limited
        if (_OTHER.search(text) or _RANGE.search(text)
                or any(count_value(m[1])!=1 for m in _FEE.finditer(text))):
            return {}
        # "留四块买她" describes the purchase itself, not a separate cash floor.
        if any(re.match(r"(?:准备用|用|来|好|给|当|作为|用来|用于|专门)?(?:买|购入|拿下|付买价|收她|收他)",
                        text[m.end():]) for m in _KEEP.finditer(text)):
            return {}
        targets = {count_value(m[1])/(10 if m[2]=="成" else 100) for m in _GOAL.finditer(text)}
        if targets:
            if len(targets)!=1 or not 0<min(targets)<=1:
                return {}
            state["confidence"] = targets.pop()
        for code in _CODE.findall(text):
            try:
                selected = decode(code).code
            except ValueError:
                continue
            if state.setdefault("ban_code",selected) != selected:
                return {}
        levels = LEVEL.findall(text)
        if len(levels) > 1:
            return {}
        if levels:
            state["level"] = count_value(levels[0])
        # Keep purchases in their own clauses. Taking a different named card
        # changes the denominator without making that card the new target.
        remaining = []
        for part in re.split(r"[,。;!?，；！？]",text):
            if re.search(r"恢复满池|库存重置|改成满池|没人拿走|没人买走",part):
                occupied.clear()
                continue
            if left := _LEFT.search(part):
                names = _names(part) or ({state["operator"]} if "operator" in state else set())
                if len(names)!=1 or re.search(r"大约|可能|至少|最多",part):
                    return {}
                name, = names
                data = snapshot(VERSION)
                row = next(o for o in data["operators"] if o["name"]==name and not o["special"])
                count = data["ultimate_shop"]["pool_copies"][str(row["tier"])] - count_value(left[1])
                if count<0 or "shop_copies" in row:
                    return {}
                occupied[name] = count
                continue
            if not re.search(_AMOUNT,part):
                remaining.append(part)
                continue
            names = _names(part)
            counts = list(_STOCK.finditer(part))
            if (len(names)!=1 or len(counts)!=1 or re.search(r"没|未|别买|假设|要是|可能|多少|超过|至少|最多|想买|能买|还要",part)):
                return {}
            name, = names
            count = count_value(counts[0][1] or counts[0][2])
            if re.search(r"(?:再|又|额外|另外)(?:拿|买|占)",part):
                count += occupied.get(name,0)
            occupied[name] = count
        rest = "，".join(remaining)
        names = _names(rest)
        fields = [("budget",(_WALLET,)),("reserve",(_KEEP,)),("free_refreshes",(_FREE,))]
        if multiple:
            if names or _PRICE.search(rest) or re.search(r"按原价|换人|刚刷|已经刷|卖掉|锁住|一张要",rest):
                return {}
        else:
            if len(names)>1 or (names and state.setdefault("operator",next(iter(names))) not in names):
                return {}
            if not state.get("operator"):
                return {}
            name = re.escape(normalize(state["operator"]))
            quote = re.compile(name + r"(?:这张|的)?(?:按|要|卖|一张|算|现在)" + _MONEY)
            fields.append(("price",(_PRICE,quote)))
        for field,patterns in fields:
            amounts = {count_value(next(x for x in m.groups() if x is not None))
                       for p in patterns for m in p.finditer(rest)}
            if len(amounts)>1:
                return {}
            if amounts:
                state[field] = amounts.pop()
        if re.search(r"不用留|不留了|不留钱|不再留|取消留款",rest):
            state["reserve"] = 0
        if re.search(r"没(?:有|了)?免费(?:手)?刷|不再免费|取消免刷|免刷用完|免刷没了|没有免刷",rest):
            state["free_refreshes"] = 0
        if re.search(r"按原价|按常规价|不改价|恢复原价|(?:^|[,，])原价(?:$|[,.，。])",rest):
            state.pop("price",None)
        if i and not (changed_limit or _UPDATE.search(text) or _WALLET.search(text) or _FREE.search(text) or _GOAL.search(text)):
            return {}
    if not {"budget","level","ban_code"} <= state.keys():
        return {}
    if not ({"reserve","price","free_refreshes","confidence","max_refreshes"} & state.keys()):
        return {}
    state["taken"] = occupied
    state.setdefault("reserve",0)
    state.setdefault("free_refreshes",0)
    state["show_goal"] = any(re.search(r"几成|[一二三四五六七八九十\d]成|[0-9]%|达标|至少要|门槛|多少钱|反推|最少|最低",t) for t in turns)
    return state


_ROW = re.compile(r"(?:(?:下(?:一)?轮|第"+_NUM+r"轮)?(?:自然)?(?:开店(?:第一排)?|首排|第一排)|"
                  r"(?:我)?(?:又|再|接着|刚)?(?:手?刷了|已手?刷)"+_NUM+r"次)(.+)")
_PARTNER = re.compile(r"(?:其[他余]|别的)(?:搭档|能(?:补齐?|凑齐?)(?:的|这一格的)?)"
                      r"(?:我)?(?:都|也)(?:收|拿|行|可以|能接受|接受)")
_PICK = re.compile(r"(?:我)?(?:首选|优先想要|最想要|优先)(?:改成|改为|是)?(.+)")
_ASK = re.compile(r"(?:现在|这排)?(?:该|应该|要)?(?:直接)?(?:拿下?|收下?|买下?)(?:还是|或)(?:继续|再)?(?:手刷|刷|追|追首选)|"
                  r"(?:现在|那)?(?:该不该|要不要|能不能|该)(?:收|拿|买|放过|跳过)(?:下|眼前|替补|这排|这张|吗|呢)*|"
                  r"(?:从)?第几排开始(?:收|拿|买)替补|(?:最多)?(?:前)?几排只追首选")


def _observe(state, row, first):
    """Opening is free. A reported later draw uses the voucher and limit exactly once."""
    date,rolls,text = row.groups()
    receipt = state["receipt"]
    if date and count_value(date)!=receipt["turn"]:
        return False
    if rolls:
        count = count_value(rolls)
        if (first and not receipt["missed"] or not 0<count<=state["max_refreshes"]):
            return False
        free = min(count,state["free_refreshes"])
        state["free_refreshes"] -= free
        state["max_refreshes"] -= count
        state["budget"] -= (count-free)*receipt["fee"]
        if state["budget"]<state["reserve"]:
            return False
        receipt["free"] += free
        receipt["paid"] += count-free
    elif not first or receipt["missed"]:
        return False
    if re.fullmatch(r"(?:也|又)?(?:没来搭档|没出|没有目标|没出目标|一个都没出|都没来)",text):
        state["offers"] = []
        return True
    seen = re.fullmatch(r"(?:只|就)?(?:有|见到|出了|来了|亮了|看见了|是)(.+)",text)
    names = _listed(seen[1]) if seen else []
    if not names or len(names)>receipt["slots"] or not set(names)<=set(state["alternatives"]):
        return False
    state["offers"] = names
    return True


def _partner(question,previous,board_history):
    """A whole legal pool requires explicit acceptance of all the other partners."""
    history = [*previous[-7:],question]
    if not any(_PARTNER.search(q) or _MIN_WORDS.search(q) for q in history):
        return {}
    from .round_context import partner_shop
    from .round_stock import _caps
    from .match_pool import match_pool
    from .shop_budget import shop_window

    later = []
    for i,raw in enumerate(history):
        reset,text = current_game(re.sub(r"\s+","",normalize(raw)))
        if reset:
            return {}
        parts = [p for p in re.split(r"[,。;!?；]",text) if p]
        if not later:
            pos = next((j for j,p in enumerate(parts) if _ROW.fullmatch(p)),None)
            split = (i+1<len(history) and (_PARTNER.search(history[i+1]) or _MIN_WORDS.search(history[i+1]))
                     and not re.search(r"开店|首排|第一排|刷了|已手?刷",history[i+1]))
            if pos is None or not (split or any(_PARTNER.fullmatch(p) or _MIN_QUERY.fullmatch(p) for p in parts)):
                continue
            # Alias expansion can turn an economy rule into an equipment name.
            # Replay the original player turns, then read expanded card names.
            source = previous if board_history is None else board_history
            before = list(source[-7:][:i])
            if pos and re.match(r"^(?:我|已|已经|刚刚|刚)*(?:买|拿)",parts[0]):
                before.append(parts.pop(0))
            state = partner_shop(before)
            if not state:
                return {}
        later.append(parts)
    if not later:
        return {}
    match = current_bans()
    if match and match.code!=state["ban_code"]:
        return {}
    floor = state["taken"]
    try:
        pool = match_pool(None,state["ban_code"],None,state["level"],None)
    except ValueError:
        return {}
    others = False
    for i,parts in enumerate(later):
        parts,asked,repeated = _short_question(parts)
        resume = i and state.get("minimum_backups") and any(_ASK.fullmatch(p) for p in parts) and not asked
        if asked:
            state["minimum_backups"] = True
        elif resume:
            state.pop("minimum_backups",None)
        rest = []
        seen = pick = False
        for part in parts:
            if row := _ROW.fullmatch(part):
                if seen or not _observe(state,row,not i):
                    return {}
                seen = True
            elif m := _PICK.fullmatch(part):
                names = _listed(m[1])
                if pick or not names or not set(names)<set(state["alternatives"]):
                    return {}
                state["preferred"] = names
                pick = True
            elif _PARTNER.fullmatch(part):
                others = True
            elif _ASK.fullmatch(part):
                continue
            elif state.get("minimum_backups") and _GOAL.fullmatch(part.removeprefix("那").removesuffix("呢")):
                rest.append(part.removeprefix("那").removesuffix("呢"))
            elif (_GOAL.fullmatch(part) or _LIMIT.fullmatch(part) or _STOP.fullmatch(part)
                  or _MORE.fullmatch(part) or _WALLET.fullmatch(part)
                  or re.fullmatch(r"(?:现在|还有|有|改成|现在有|现在还有)?(?:"+_FREE.pattern+")",part)
                  or re.fullmatch(r"(?:这轮|本轮|现在)?(?:还|要|得|必须)*"+_KEEP.pattern,part)
                  or re.fullmatch(r"其他不变|其他照旧|不留了|不用留|免刷用完了?|重算",part)
                  or (not re.search(r"我|这局|上一轮|上轮|卖|退|返|可能|大约|假设|不是|没|如果|还是|或者",part)
                      and (_STOCK.search(part) or _LEFT.search(part)))):
                rest.append(part)
            else:
                return {}
        if repeated is not None and (not repeated or set(repeated)!=set(state.get("preferred",()))):
            return {}
        if (not i and not seen) or (i and not (seen or pick or rest or asked or resume)):
            return {}
        if rest:
            if seen and i and any(_FREE.search(s) or _WALLET.search(s) or _LIMIT.fullmatch(s) for s in rest):
                return {}
            state = _conditions(["，".join(rest)],multiple=True,initial=state)
        if (not state or state["reserve"]>state["budget"] or state["free_refreshes"]>10000
                or any(k>_caps().get(n,0) for n,k in state["taken"].items())
                or any(state["taken"].get(n,0)<k for n,k in floor.items())):
            return {}
        try:
            _,stock,_ = shop_window(pool,state["alternatives"],state["taken"],state["free_refreshes"])
        except ValueError:
            return {}
        if any(not stock[n]["copies"] for n in state["offers"]):
            return {}
    if not (others or state.get("minimum_backups")) or not {"confidence","preferred"}<=state.keys():
        return {}
    return dict(state,show_goal=True)


def read(question,previous=(),*,board_history=None):
    """Only accept linked player questions, never quoted model calculations."""
    if previous and (linked := _partner(question,previous,board_history)):
        return linked
    turns = []
    for raw in (*previous[-4:],question):
        reset, text = current_game(re.sub(r"\s+","",normalize(raw)))
        if reset:
            turns.clear()
        if _WALLET.search(text) and LEVEL.search(text) and re.search(r"只找|买到|只追|只买|首选",text):
            turns.clear()
        turns.append(text)
    if (re.search("首选|最想要|优先想要",turns[0])
            and any((_LIMIT_WORDS.search(t) and re.search("刷|上限",t)) or _MIN_WORDS.search(t) for t in turns)
            and _WALLET.search(turns[0]) and LEVEL.search(turns[0])):
        return _preference(turns)
    if (not _WALLET.search(turns[0]) or not LEVEL.search(turns[0])
            or not re.search(r"买到|买下|买得起|能买|购入",turns[0])):
        return {}
    return _conditions(turns)


def follows(question,previous):
    return bool(previous and (_UPDATE.search(question) or _GOAL.search(question) or _WALLET.search(question)
                              or _MIN_WORDS.search(question) or _ASK.fullmatch(normalize(question).strip(",。!?"))
                              or _LIMIT_WORDS.search(question) or re.search("这排|眼前|店里|首选|刷了|已手?刷|开店|首排|第一排",question))
                and not current_game(question)[0]
                and not (LEVEL.search(question) and _WALLET.search(question)) and read(question,previous))


def receipt_note(receipt):
    if not receipt:
        return ""
    text = f"已买{receipt['anchor']}，第{receipt['turn']}轮"
    used = receipt["free"]+receipt["paid"]
    if used:
        return text+f"已手刷{used}次（免费{receipt['free']}次，付费{receipt['paid']}次）。"
    return text+"自然开店。"


def guide(c):
    if not c:
        return ""
    cash,reserve=c["budget"],c["reserve"]
    quote = f"题设买价{c['price']}块，用purchase_prices。" if "price" in c else ""
    scope = (f"门槛按confidence={c['confidence']}，手上至少要有的钱须含留款。" if "confidence" in c else
             "只有问达标门槛才报相应最低预算。" if c["show_goal"]
             else "题目只问眼下的买到率，不用默认八成目标或只刷不买的数字代替。")
    cap = (f"max_refreshes={c['max_refreshes']}为从下一排起还能手刷的总次数，免刷也占次数。"
           "看refresh_bounds区分次数和预算不足。" if "max_refreshes" in c else "")
    if "preferred" in c:
        who = f"alternatives={c['alternatives']}，preferred={c['preferred']}，offers={c['offers']}"
        who += ("。先查本排有哪些买得起的首选或替补。priority 的概率只算放弃本排后的手刷。" if "receipt" in c or c.get("minimum_backups")
                else "，本排可直接买，priority的概率按放过本排再刷算。")
    else:
        who = f"只找{c['operator']}。"
    if c.get("minimum_backups"):
        who += ("用 minimum_backups=true，看 shortlist。放过本排，固定首选，求从下一排起最少还要接受哪几位替补。"
                "同样少且过线的名单都可选，一组中买到任一人就停。")
    return receipt_note(c.get("receipt"))+(f"按{c['ban_code']}的{c['level']}本普通店，{who}用plan_shop_budget，{cap}"
            f"手上{cash}块，留{reserve}块。填budget={cash}、reserve={reserve}，别再先扣一次。"
            f"free_refreshes={c['free_refreshes']}是免刷次数，能看多少排要算过买价。{quote}"
            f"已占总份数taken={c['taken']}，扣目标时同时扣全池。{scope}")


def bind(raw,c,aliases=None):
    """Complete omitted fields for the same target. Keep intentional comparison values."""
    if not c:
        return raw
    try:
        args = json.loads(raw)
        if not isinstance(args,dict) or "picks" in args or ("preferred" not in c and ("preferred" in args or "offers" in args)):
            return raw
        if (("receipt" in c or c.get("minimum_backups")) and "alternatives" not in args and "banned_covenants" not in args
                and all(k not in args or args[k]==c[k] for k in ("preferred","offers"))):
            args["alternatives"] = c["alternatives"]
        names = args.get("alternatives")
        if not isinstance(names,list) or not names or not all(isinstance(n,str) for n in names):
            return raw
        canonical = [aliases.name_for_tool(n,kind="operator") for n in names] if aliases else names
        expected = c["alternatives"] if "preferred" in c else [c["operator"]]
        if (sorted(canonical)!=sorted(expected) or args.get("level",c["level"])!=c["level"]
                or ("ban_code" in args and decode(args["ban_code"]).code!=c["ban_code"])):
            return raw
        if "banned_covenants" not in args:
            args.setdefault("ban_code",c["ban_code"])
        for key in ("level","budget","free_refreshes","taken"):
            if c[key] or key in ("budget","level"):
                args.setdefault(key,c[key])
        if args["budget"]==c["budget"] and c["reserve"]:
            args.setdefault("reserve",c["reserve"])
        if "price" in c:
            args.setdefault("purchase_prices",{c["operator"]:c["price"]})
        for key in ("max_refreshes","preferred","offers","minimum_backups"):
            if key in c:
                args.setdefault(key,c[key])
        if "confidence" in c:
            args.setdefault("confidence",c["confidence"])
        return json.dumps(args,ensure_ascii=False)
    except (AttributeError,TypeError,ValueError):
        return raw


def matches(c,plan):
    if not c or plan.get("error") or plan.get("picks") or plan.get("max_refreshes")!=c.get("max_refreshes"):
        return False
    if bool(c.get("minimum_backups"))!=("shortlist" in plan):
        return False
    if any(plan.get(k)!=c[k] for k in ("ban_code","level","free_refreshes")):
        return False
    if "preferred" in c:
        priority = plan.get("priority",{})
        if (set(plan.get("alternatives",{}))!=set(c["alternatives"])
                or any(set(priority.get(k,()))!=set(c[k]) for k in ("preferred","offers"))):
            return False
    elif plan.get("priority") or set(plan.get("alternatives",{}))!={c["operator"]}:
        return False
    if {n:v for n,v in plan.get("taken",{}).items() if v}!={n:v for n,v in c["taken"].items() if v}:
        return False
    if plan.get("purchase_prices",{})!=({c["operator"]:c["price"]} if "price" in c else {}):
        return False
    if "confidence" in c and plan.get("confidence")!=c["confidence"]:
        return False
    if (wallet:=plan.get("wallet")) and wallet.get("reserve")!=c["reserve"]:
        return False
    return plan.get("current",{}).get("budget")==c["budget"]-c["reserve"]


def _actual(c,results):
    return next((p for n,p in reversed(results) if n=="plan_shop_budget" and matches(c,p)),None)


def inspect(c,results):
    if not c or _actual(c,results):
        return ""
    if c["budget"] < c["reserve"]:
        return "手上的钱少于要求留的钱，请先指出留款缺口，不能直接当作可用零块。"
    return "还没有在同一次试算里核齐余额、留款、买价、刷新条件和库存。" + guide(c)


def report(c,plan):
    if not c:
        return plan
    if not matches(c,plan):
        return dict(plan,_condition_comparison=True)
    wallet = dict(cash=c["budget"],reserve=c["reserve"],available=plan["current"]["budget"])
    if "receipt" in c:
        plan = dict(plan,_shop_receipt=c["receipt"])
    return dict(plan,wallet=wallet,_current_purchase=not c["show_goal"])


def limit_note(plan):
    """Use the purchase target when reporting a bound, including unaffordable rows."""
    if not (bounds := plan.get("refresh_bounds")):
        return ""
    cap = plan["max_refreshes"]
    maximum = display_probability(bounds["ceiling"],miss=plan["target_copies"]<plan["eligible_copies"])
    note = f"还能手刷{cap}次" if cap else "不能再手刷"
    if cap and plan["free_refreshes"]:
        note += f"，其中最多{min(cap,plan['free_refreshes'])}次免费"
    note += "。"
    if not plan["target_copies"] or plan.get("_current_purchase"):
        return note
    least = bounds["minimum_rows"]
    if least is None:
        return note+"即使增加次数也不能保证买到。"
    if cap<least:
        if cap:
            note += f"钱再多，买到率也只有{maximum}。"
        note += f"至少要有{least}次机会，按{least}次算要能花{bounds['budget_at_minimum']}块。"
    else:
        note += f"过线至少要能花{plan['threshold']['budget']}块。"
    if "rows_on_budget" in bounds:
        have = bounds["rows_on_budget"]
        if have is None:
            note += "当前预算即使不限次数也过不了线。"
        elif have>cap:
            note += f"按手上的钱，上限还差{have-cap}次。"
        elif have<cap:
            note += f"按手上的钱，能刷{have}次就有望过线。"
    return note


def breakdown(plan):
    current = plan["current"]
    count = current["useful_rows"]
    free = min(count,plan["free_refreshes"])
    return (f"免费{free}排、付费{count-free}排，共{count}排{count*plan['slots']}格。"
            if count else "没有能在刷新后买下目标的排数。")


def shortlist_note(plan):
    s,p = plan["shortlist"],plan["priority"]
    count = s["minimum"]
    main = "、".join(p["preferred"])
    live = p["preferred_now"] or p["backup_now"]
    note = f"首选{main}。"
    if live:
        note += f"本排拿{live[0]}就能补齐。"
    elif p["offers"]:
        note += "本排的候选买不起。"
    note += "从下一排算，同排优先首选，买到一人就停。"
    if count is None:
        return note+"即使所有替补都收，最高也只有"+display_probability(s["maximum"],miss=True)+"。"
    if count:
        if s["more"]:
            note += "达标名单较多，只列其中一部分。"
        elif len(s["choices"])>1:
            note += f"有{len(s['choices'])}种选法，选一行即可。"
        best = s["one_fewer"]
        odds = display_probability(best["probability"],miss=not best["certain"])
        note += (f"只加{count-1}位，最高{odds}。" if count>1 else f"只追首选有{odds}。")
    return note


def note(c,results):
    if not c or not (p:=_actual(c,results)):
        return ""
    current = p["current"]
    rate = display_probability(current["buy_probability"],miss=p["target_copies"]<p["eligible_copies"])
    if s := p.get("shortlist"):
        note = receipt_note(c.get("receipt"))+shortlist_note(p)
        if s["minimum"] is None:
            return note
        if not s["minimum"]:
            only = s["preferred_only"]
            rate = display_probability(only["probability"],miss=not only["certain"])
            return note+f"只追首选有{rate}，不必再收替补。"
        return note+f"最少再接受{s['minimum']}位。逐组列出 choices 的备选和买入率，列举不全时说明是示例。"
    if priority := p.get("priority"):
        decision = priority["action"]
        next_row = priority["recommended"]
        switch = (f"从第{next_row['accept_from']}排起也收替补。" if next_row and next_row["accept_from"] else "")
        return receipt_note(c.get("receipt"))+(f"当前建议{decision}。放过当前排，下一排就收任一人能有{rate}。"
                +limit_note(p)+switch+"同排优先首选。分别比较拿首选、替补和空手，明确本排能否直接买。")
    return (f"手上{c['budget']}块，留{c['reserve']}块，可花{current['budget']}块。"
            f"{c['operator']}买价{p['alternatives'][c['operator']]['price']}块。{breakdown(p)}"
            f"目标剩{p['target_copies']}份，可抽总计{p['eligible_copies']}份。"
            f"逐格有放回，买到概率{rate}。"+limit_note(report(c,p)))


def review(c,results,answer):
    if not c or not (p:=_actual(c,results)):
        return ""
    if "preferred" in c:
        return ""
    actual = p["current"]["buy_probability"]*100
    claims = re.findall(r"(?:买到|买下|购入)(?:这张|她|他|它|" + re.escape(c["operator"])
                        + r")?(?:的|概率|几率|机会|是|为|约|大概|[:：])*(\d+(?:\.\d+)?)%",
                        re.sub(r"[\s*]+","",answer))
    if len(claims)==1:
        amount=claims[0]
        if abs(float(amount)-actual)>.5*10**(-len(amount.partition(".")[2]))+1e-9:
            return note(c,results)
    return ""
