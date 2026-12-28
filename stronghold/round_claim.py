"""Carry an observed purchase into an already visible promotion choice."""
from dataclasses import replace
import re

from .match_pool import match_pool
from .pool_state import promotion_copies, shop_price
from .round_gift import _trio
from .shop_finish import prepare_routes


_NUM = r"(\d{1,3}|[零一二两三四五六七八九十])"
_LEVEL = r"([1-6一二三四五六])"
_SEP = r"[，,。；;、]*"
_RAISED = re.compile(r"(?:我)?(?:已(?:经)?|刚刚|刚)?先?升(?:级)?(?:到|了|到了)?"+_LEVEL+r"本?"
                     +_SEP+r"(?:然后|之后|后|再|接着|又|才)?"+_SEP)
_STAYED = re.compile(r"(?:我)?(?:已经|已|刚刚|刚)?(?:还没升本|没升本|没升|原地|在?"+_LEVEL+r"本(?:原地)?)"+_SEP)
_TRIO = re.compile(r"(?:晋升|升精|碰精)?(?:奖励)?(?:三选一|3选1)(?:是|给了|有|开了|为|亮出|[：:])([^。；;？?]+)")
_PICK = re.compile(r"(?:我)?(?:已经|已|刚刚|刚)(?:经)?(?:领|拿|选)(?:了|的是)?([^，,。；;？！?]+)")
_ASK = re.compile(r"(?:那|我)?(?:接下来|下一步|然后|现在|这轮)?(?:该|应该|要)?"
                  r"(?:怎么(?:选|办|走|做|补|买|接)|先?(?:领|拿|选)(?:谁|哪个|哪位)|锁吗|锁店吗|还缺谁|还能补齐吗|能买齐吗|买还是锁|要不要锁店)?呢?")


def standalone(lines,parse,number):
    """The player may give the initial row and a completed purchase at once."""
    from .round_merge import _MERGE, _original

    for i,line in enumerate(lines):
        for m in re.finditer(r"(?:^|[。；;，,！])(?=(?:我)?(?:已经|刚刚|刚|已|还没升本|没升本|原地)(?:先)?(?:升|买|拿|[，,]))",line):
            before = "。".join([*lines[:i],line[:m.end()]])
            if _MERGE.search(before) or re.search("假如|如果|要是|另开|换局|新局|假设|可能|打算|还没买|还没拿",before):
                return
            after = [line[m.end():],*lines[i+1:]]
            held = re.findall(r"(?:手里|手上|我有|我已有|手牌里)(?:有|已经有|已有)?([12一二两])张([^，,。；？?、]+)",before)
            if len(held)!=1:
                return
            count,name = held[0]
            prepared = _original(before,parse,number,purchase=(str(number(count)+1),name))
            if prepared:
                return resume(prepared,before,after,number)


def _observation(lines,recipe,held,level,number):
    """Do not spend a hypothetical wallet or cross an intervening shop refresh."""
    text = lines[0]
    used = 1
    if not _TRIO.search(text) and len(lines)>1 and _TRIO.match(lines[1]):
        text += "。"+lines[1]
        used += 1
    if not (m:=_TRIO.search(text)):
        return
    before = text[:m.start()].rstrip("，,。；;")
    # The order must be stated if either promotion tier is possible.
    raised = _RAISED.match(before)
    stayed = _STAYED.match(before)
    if raised and number(raised[1])!=level+1 or stayed and stayed[1] and number(stayed[1])!=level:
        return
    action = before[(raised or stayed).end():] if raised or stayed else before
    buy = re.fullmatch(r"(?:我)?(?:已经|已|刚刚|刚)?(?:直接)?(?:购买|买|拿)(?:下|了|下了)?(?:第([二三23])张)?"
                       +re.escape(recipe)+r"(?:碰精|晋升|升精)?(?:"+_SEP+r"(?:没有|没|未)(?:手刷|刷新|刷)(?:过)?)?",action)
    if not buy or (buy[1] and number(buy[1])!=held+1) or not re.search("已|刚|买了|买下了|拿了",before):
        return
    # A comma may separate the last name from a direct confirmation.
    triple = re.split("[，,、/]",m[1],maxsplit=3)
    options = _trio("、".join(triple[:3]))
    if not options:
        return
    tail = "。".join(triple[3:]+[text[m.end():]]).strip("。，,；;？！?！")
    return bool(raised),bool(stayed),options,[tail,*lines[used:]]


def _updates(parts,context,gift,number):
    chosen = False
    for line in parts:
        declined = False
        for part in re.split(r"[，,。；;？！?！]+",line):
            if not part or _ASK.fullmatch(part):
                continue
            if part in ("还没领","没领","尚未领","没选","还没选","未领取") and not chosen:
                declined = True
                continue
            if m:=_PICK.fullmatch(part):
                if declined or m[1] not in gift["options"] or gift.get("chosen",m[1])!=m[1]:
                    return False
                gift["chosen"] = m[1]
                chosen = True
            elif m:=re.fullmatch(r"(?:那)?下(?:一)?轮(?:总收入|收入|只给|只发)(?:改成|改为|是)?"+_NUM+"块呢?",part):
                context.setdefault("题设未来到账",{})[context["round_no"]+1] = number(m[1])
            elif part in ("可锁","不锁","可锁店","不锁店","可以锁店","改成可锁店","改成不锁店","禁锁","禁止锁店"):
                context["allow_freeze"] = "可" in part
            elif m:=re.fullmatch(r"(?:现在|手里|手上|余额)(?:还|只)?剩(?:下)?"+_NUM+"块",part):
                if number(m[1])!=context["budget"]:
                    return False
            else:
                return False
    return True


def _holes(origin,number):
    # Space in the hand is independent of the shop's vacancies.
    origin = re.sub(r"手牌(?:还)?有(?:[1-9一二两三四五六七八九]个?)?空(?:格|位)?","",origin)
    counts = re.findall(_NUM+r"个?空(?:格|位)",origin)
    counts += re.findall(r"空(?:了|着)?"+_NUM+r"格",origin)
    if len(counts)>1 or counts and re.search(r"没(?:有)?空格|没有空位",origin):
        return None
    if counts:
        return number(counts[0])
    if re.search(r"(?<!没)(?<!没有)空(?:格|位)|卖了|已售",origin):
        return None
    return 0


def resume(context,original,lines,number):
    from .round_merge import _inventory

    old = context["碰精条件"]
    spec = context["碰精决策"]
    recipe,held,lv = spec["buy"],spec["held"],old["level"]
    observed = _observation(lines,recipe,held,lv,number)
    if not observed:
        return
    raised,stayed,options,rest = observed
    if (raised and not spec.get("compare_upgrade") or not (raised or stayed) and spec.get("compare_upgrade")
            or context.get("升本上限",lv+1)<lv+int(raised)
            or (raised and any(field not in ("opening_level","end_level") or value>lv+1
                               for step in context.get("升本要求",{}).values() for field,value in step.items()))
            or context.get("逐轮收支",{}).get(context["round_no"],{}).keys()-{"reserve"}
            or re.search(r"打折|折扣|改价|另付|返还|减价|涨价|便宜了|额外花|对折|特价|另花|折价|买价|售价|免费买",original)):
        return
    if "initial_free" not in context:
        statements = re.split("[，,。；;]",original)
        free = [v for part in statements if not re.search("下(?:一)?(?:轮|回合)",part)
                for v in re.findall(r"(?:已有|还有|有|有了|剩)"+_NUM+r"次(?:免刷|免费刷(?:新)?)",part)]
        if len(free)>1:
            return
        if free:
            context["initial_free"] = number(free[0])
    quote = context.get("升本面板价") if raised else 0
    holes = _holes(original,number)
    if holes is None or quote is None or raised and lv>=6:
        return
    try:
        pool = match_pool(None,context.get("ban_code"),None,lv,None)
        window,_,info = prepare_routes(pool,routes=context["碰精目标"],offers=old["offers"],taken=old["taken"])
    except ValueError:
        return
    cfg = pool.data["ultimate_shop"]
    row = next((r for r in pool.rows if r["name"]==recipe),None)
    if (not row or promotion_copies(recipe,row.get("traits") or ())!=held+1
            or len(info["offers"])+holes>window.slots or (raised and quote>cfg["upgrade_prices"][lv-1])):
        return
    price = spec.get("price",shop_price(cfg,recipe,row["tier"]))
    left = context["budget"]-price-quote
    if left<0:
        return
    level = lv+int(raised)
    extra = cfg["slots"][str(level)]-window.slots
    offers = info["offers"].copy()
    offers.remove(recipe)
    taken,draws,count = _inventory(replace(pool,level=level),info["taken"],recipe,held)
    # All provided names are observations. Never redraw them or multiply
    # their conditional continuation by the chance they would appear.
    highest = replace(pool,level=min(6,level+cfg["promotion"]["tierOffset"]))
    allowed = {r["name"] for r in pool.rows if not highest.blocked(r)}
    if not set(options)<=allowed:
        return
    if re.search("其(?:他|余)(?:人|干员)?(?:都|全)?满池|全员满池",original):
        remain = count
        for _,deck in draws:
            need = min(remain,len(deck))
            if len(set(options).intersection(deck))!=need:
                return
            remain -= need
        if remain:
            return
    new = {k:v for k,v in context.items() if k not in ("碰精条件","碰精目标","碰精决策")}
    if raised:
        for key in ("升本要求","升本面板价","升本上限"):
            new.pop(key,None)
    params = dict(old,level=level,offers=offers,empty_slots=holes+extra+1,taken=taken)
    if not raised and spec.get("compare_upgrade") and not new.get("升本要求"):
        params.update(max_level=level+1,upgrade_price=context["升本面板价"])
    # A paid-target limit excludes the free selection. The gift solver
    # counts it, including when a non-target is the only available pick.
    gift = dict(options=options,hand_space=True)
    receipt = dict(buy=recipe,before=context["budget"],price=price,upgrade=quote,
                   level_before=lv,level=level,left=left,old_empty=holes,extra=extra,
                   empty_slots=params["empty_slots"],offers=offers,occupied=taken[recipe])
    new.update(budget=left,当前本数=level,晋升选择=gift,晋升组合=context["碰精目标"],领奖条件=params,
               碰精实购=receipt,purchase_limit=context["purchase_limit"]+1,ban_code=pool.code)
    if _updates(rest,new,gift,number):
        return new


def describe(receipt):
    r = receipt
    upgrade = f"升到{r['level']}本花{r['upgrade']}块，" if r["level"]!=r["level_before"] else f"仍是{r['level']}本，"
    shop = "原排还留着"+"、".join(r["offers"])+"。" if r["offers"] else ""
    return (f"起手{r['before']}块，{upgrade}买{r['buy']}花{r['price']}块，还剩{r['left']}块。"
            f"{r['buy']}总占{r['occupied']}份，商店空{r['empty_slots']}格。"+shop)
