"""Separate replacement pay from additional cash and price the last natural shop."""
import re

from .probability import display_probability
from .round_rewards import base_income


TOTAL = "题设未来到账"
EXTRA = "额外收入"
UNSURE = "另给待分"
_FIELDS = (TOTAL, EXTRA, UNSURE)
_CASH = r"(\d{1,3}|十[一二三四五六七八九]?|[零一二两三四五六七八九])[块元金]钱?(?!钱|吗|么|还是|或|[？?])"
_PAY = re.compile(
    r"[，,、]?(?:改成|改为|现在|实际(?:上)?|其实|是)?"
    r"(?:(在(?:正常|基础)(?:基础)?收入(?:之?外|之?上|以外)[，,、]?)?(额外|另外|另)?"
    r"(?:再)?(?:加|发|给|领)(?:了|到)?|(?:一共|总共)(?:有|是)?)" + _CASH)
_FOLLOW = re.compile(r"^(?:如果|假如|那|改成|改为)?(?:是)?(?=在(?:正常|基础)|额外|另给|另发|总共|一共)")
_INCLUSIVE = re.compile(r"^[，,、]?(?:已(?:经)?)?(?:含|包含|包括|算上)(?:正常|基础|全部|所有)")


def read(context, text, events, number, total_pattern):
    """Keep a correction on the same basis until the player specifies otherwise."""
    start = context["round_no"]
    known = {r for key in _FIELDS for r in context.get(key,{})}
    if not events and len(known) == 1 and (follow := _FOLLOW.match(text)):
        events = [(follow.end(),next(iter(known)))]
    for pos, r in sorted(events):
        if not start < r <= 15:
            continue
        if re.match(r"另发[零0][块元金](?=[，,、。；;！]|$)",text[pos:]):
            continue
        if m := _PAY.match(text,pos):
            base, modifier, amount = m.groups()
            if _INCLUSIVE.match(text[m.end():]) or "共" in m[0]:
                kind = TOTAL
            elif base or modifier == "额外":
                kind = EXTRA
            elif modifier:
                kind = UNSURE
            elif "加" in m[0]:
                kind = EXTRA
            else:
                kind = next((k for k in _FIELDS if r in context.get(k,{})),TOTAL)
        elif m := total_pattern.match(text,pos):
            if re.match(r"钱(?:吗|么|还是|或|[？?])",text[m.end():]):
                continue
            kind, amount = TOTAL, m[1]
        elif re.match(r"(?:改成|改为)?在(?:正常|基础)(?:基础)?收入(?:之)?外",text[pos:]):
            kind = None
        else:
            continue
        for key in _FIELDS:
            if r in context.get(key,{}):
                context[key].pop(r)
                if not context[key]:
                    del context[key]
        if kind:
            context.setdefault(kind,{})[r] = number(amount)


def guide(context):
    if amounts := context.get(UNSURE):
        if len(amounts) > 1:
            return "多轮‘另给’都未说明是否包含正常收入，先请玩家逐轮确认总额或增发，不合并成一组定论。"
        action = "每种都从已买实况续算。" if context.get("本轮实况") else "每种都比较先买和过轮。"
        return (f"‘另给’{amounts}未说是否包含正常收入。两种理解各用plan_round_hunt核算，"
                f"总额用steps.income，额外用steps.extra且保留基础。{action}"
                "有追问时各自重算原值与新值，列出新增可买搭档，不能跨口径相减。")
    if amounts := context.get(EXTRA):
        return f"基础收入之外额外领{amounts}，填steps.extra，保留原基础，不要重复加钱。"
    return ""


def variants(context):
    def resolve(data, field):
        out = {k:v for k,v in data.items() if k != UNSURE}
        if UNSURE in data:
            out[field] = {**data.get(field,{}), **data[UNSURE]}
        return out
    for field in (TOTAL, EXTRA):
        condition = resolve(context,field)
        if "原条件" in condition:
            condition["原条件"] = resolve(condition["原条件"],field)
        yield condition


def matches(context, plan):
    if context.get(UNSURE):
        return any(matches(c,plan) for c in variants(context))
    credits = plan.get("credits",{})
    if any(amount != credits.get(str(r)) for r,amount in context.get(TOTAL,{}).items()):
        return False
    for r, amount in context.get(EXTRA,{}).items():
        base = context.get("逐轮收支",{}).get(r,{}).get("income",base_income(r))
        if (plan.get("base_credits",credits).get(str(r)) != base
                or plan.get("extra_credits",{}).get(str(r),0) != amount
                or (not plan.get("settlements") and credits.get(str(r)) != base+amount)):
            return False
    return True


def label(plan, r):
    key = str(r)
    total = plan.get("credits",{}).get(key)
    if total is None:
        return ""
    extra = plan.get("extra_credits",{}).get(key,0)
    if extra:
        base = plan["base_credits"][key]
        bonus = total - base - extra
        reward = f"和赏金{bonus}块" if bonus else ""
        return f"第{r}轮基础{base}块，另加{extra}块{reward}，共{total}块"
    return f"第{r}轮总共{total}块"


_PLUS = r"(?:[1-9]\d{0,2}|十[一二三四五六七八九]?|[一二两三四五六七八九])"
_OPTION = re.compile(
    r"(?:多给|多发|多拿|多领|额外给|多|加)(?P<cash>"+_PLUS+r")[块元金]钱?"
    r"|(?:额外|多)?(?:给|送|领|发|拿)?(?P<free>"+_PLUS+r")次(?:免费手?刷|免刷)新?"
    r"|(?:手刷次数?|手刷|刷新次数?)?上限(?:额外)?(?:增加|加|多|放宽|提高|[+＋])(?P<cap>"+_PLUS+r")次")
_NEXT_OFFER = re.compile(r"(?:^|[，,。；;！!？?])(?:那|如果|要是|假如|若|假设|还是这局)*下(?:一|个|一个)?(?:轮|回合)")


def split_options(question, number):
    """Separate a choice of increments from a statement of the actual next grant."""
    text = re.sub(r"\s+", "", question)
    if "上限" not in text and "免" not in text:
        return question, {}
    for start in reversed(list(_NEXT_OFFER.finditer(text))):
        parts = re.split(r"([。；;！!？?])",text[start.end():],maxsplit=1)
        offer = parts[0]
        # Preserve the observed row. It has to pass the same full-row check
        # as a separate message before it can reduce the remaining chances.
        keep = start.start()
        if re.match(r"(?:自然)?(?:开店|首排|第一排)",offer):
            first = _OPTION.search(offer)
            if not first or not offer[:first.start()].endswith(("，",",")):
                continue
            keep = start.end()+first.start()-1
            offer = offer[first.start():]
        if not re.search(r"二选一|三选一|还是|哪个|哪种|选谁|选啥|分别|各自|分开|单独|二者|划算",offer):
            continue
        if re.search(r"不再|没有|取消|不能|只给|总共|总收入|锁店|队友|本来|确定|已经|原来|实际|改成|先付|(?:这|本|下|第.{1,2})轮|另付|花|留款|报价|备选人",offer):
            continue
        opts = {}
        for m in _OPTION.finditer(offer):
            key = m.lastgroup
            if key in opts:
                return question, {}
            opts[key] = number(m[key])
        rest = _OPTION.sub("",offer)
        if (len(opts) < 2 or max(opts.values())>200 or
                re.search(r"块|元|[1-9一二两三四五六七八九十]次|免刷|手刷|[+-]\d",rest)):
            continue
        if re.search(r"一起算|同时加|同时给|两项合用|合在一起|全都给|两项都给",offer) and not re.search(r"不一[起同]|别一起|只选|选一",offer):
            opts["combine"] = True
        prefix = text[:keep]
        suffix = "".join(parts[1:])
        return prefix + (suffix if suffix.strip("。！？!?；;") else ""), opts
    return question, {}


def option_matches(context, plan):
    options = context.get("次轮对照")
    if not options:
        return True
    amounts = {k:v for k,v in options.items() if k != "combine"}
    expected = [{}] + [{k:amounts[k]} for k in ("cash","free","cap") if k in amounts]
    if options.get("combine") and len(amounts)>1:
        expected.append(amounts)
    return [row["change"] for row in plan.get("next_options",())] == expected


def option_steps(context, steps, end):
    """Keep the actual grant as the baseline. Never replace an explicit trial."""
    if not isinstance(steps,list) or context.get(UNSURE):
        return
    by_turn = {}
    for raw in steps:
        if not isinstance(raw,dict) or type(r := raw.get("round_no")) is not int or r in by_turn:
            return
        by_turn[r] = raw.copy()
    for key,field in ((TOTAL,"income"),(EXTRA,"extra"),("题设新领免费次数","free")):
        for turn,amount in context.get(key,{}).items():
            if context["round_no"] < turn <= end:
                entry = by_turn.setdefault(turn,{"round_no":turn})
                if not (field=="income" and "extra" in entry):
                    entry.setdefault(field,amount)
    return list(by_turn.values())


def next_trials(plan, config, limits, caps, options):
    """Price independent changes at the next opening. Never reuse a cached budget floor."""
    from .level_route import _integer
    from .round_budget import Plan

    if plan.start == plan.end:
        raise ValueError("比较下一轮的资源时，截止轮必须晚于本轮。")
    if (not isinstance(options, dict) or options.keys() - {"cash", "cap", "free", "combine"}
            or type(options.get("combine", False)) is not bool):
        raise ValueError("下轮对照只接受额外现金、免费次数、放宽的手刷上限及是否合用。")
    turn = plan.start + 1
    deltas = []
    for field in ("cash", "free", "cap"):
        if field not in options:
            continue
        value = _integer(options[field], 1, 200, "下轮增量")
        if field == "cap":
            if caps is None:
                raise ValueError("未限制手刷次数，不能再放宽。请给出原先的每轮上限，或只比较钱和免费次数。")
            _integer(limits[turn]+value, 1, 200, "放宽后的手刷上限")
        deltas.append({field:value})
    if not deltas:
        raise ValueError("至少给出下轮的一项资源增量。")
    if options.get("combine") and len(deltas) > 1:
        deltas.append({k:v for item in deltas for k,v in item.items()})
    tests = []
    for delta in deltas:
        # Start from the raw dated entries so income, bounties, late payments,
        # minimum levels and all other turns retain their exact semantics.
        steps = {s["round_no"]:s.copy() for s in config.get("steps") or []}
        step = steps.setdefault(turn, {"round_no":turn})
        for key, field in (("cash","extra"),("free","free")):
            if key in delta:
                step[field] = step.get(field,0) + delta[key]
        trial = Plan(**dict(config, steps=list(steps.values())))
        trial.target = plan.target
        bound = limits.copy()
        if caps is None:
            # The implicit bound counts all available resources, not a game rule.
            bound = {r:v+sum(delta.values()) for r,v in limits.items()}
        else:
            bound[turn] += delta.get("cap",0)
        tests.append((delta, trial, bound))
    return tests


def next_result(delta, plan, cap, outcome, baseline):
    turn = plan.start + 1
    chance = outcome.get("probability")
    points = None if chance is None or baseline is None else 100 * (chance - baseline)
    first = outcome.get("best_first")
    if not outcome["feasible"]:
        first = "无法履约"
    elif outcome.get("already_met"):
        first = "无需再买"
    elif not chance:
        first = "无法买齐"
    decision = next((m for m in outcome.get("first",()) if m["action"] == first), {})
    return dict(change=delta, income=plan.credited(turn), grant=plan.turns.get(turn,{}).get("free",0),
                cap=cap, feasible=outcome["feasible"], probability=chance, first=first, points=points,
                draws=decision.get("partner_draws",[]))


def option_table(plan):
    cases = plan.get("next_options")
    if not cases:
        return None
    turn = plan["round_no"] + 1
    base = cases[0]
    def change(delta):
        return "、".join(
            f"多{n}块" if key=="cash" else f"送{n}次免刷" if key=="free" else f"上限加{n}次"
            for key,n in delta.items()) or "原条件"

    def difference(points):
        if points is None:
            return "—"
        if not points:
            return "不变"
        if abs(points)<.01:
            return ("增" if points>0 else "减")+"不足0.01"
        return f"{points:+.2f}"

    rows = []
    for item in cases:
        probability = item["probability"]
        chance = "—" if probability is None else display_probability(probability)
        slots = sum(d["fresh"] for d in item["draws"])
        cells = str(slots) if slots or plan.get("last_shop") and not probability else "—"
        rows.append([change(item["change"]), item["first"], cells, chance,
                     difference(item["points"]) if item["change"] else "—"])
    cap = f"手刷上限{base['cap']}次" if base["cap"] is not None else "未限手刷次数"
    note = (f"第{turn}轮原定新发{base['income']}块、送{base['grant']}次免刷，{cap}。"
            "免刷也占次数。每行从本轮重新选，胜算相同的走法只列一种。百分点按未舍入值计算。")
    if shop := plan.get("last_shop"):
        when = "已买" + shop["anchor"] + "。"
        if shop["missed"]:
            when += ("从开店起已空"+str(shop["missed"])+"排，只算剩下的机会。"
                     f"可花{shop['available']}块。")
            cap = f"还能手刷{shop['cap']}次" if shop["cap"] is not None else "未限手刷次数"
        else:
            when += f"第{turn}轮可花{shop['available']}块。"
        if shop["cap"]==0:
            cap = "手刷次数已用完" if shop["missed"]>1 else "原条件不能手刷"
        if shop["free"]:
            when += f"还剩{shop['free']}次免刷。"
        note = when+cap+"。免刷也占次数。各项单独对比，百分点按未舍入值算。"
    if not base["feasible"]:
        note += "原条件付不清必付开销或达不到规定本数，无法计算差值。"
    if any(row["draws"] for row in cases):
        note += "格数只计买得起搭档的抽取机会，按前面都没中算。"
        anchor = next(iter(base["draws"]),None)
        if anchor and all(d["anchor"]==anchor["anchor"] and d["total"]==anchor["total"] and d["paid"]
                          for item in cases for d in item["draws"]):
            note += (f"购后共{anchor['total']}份。" if plan.get("last_shop")
                     else f"买{anchor['anchor']}后按{anchor['total']}份抽。")
            original = set(anchor["targets"])
            extras = {}
            for item in cases[1:]:
                if item["draws"] and item["first"]==base["first"]:
                    added = sorted(set(item["draws"][0]["targets"])-original)
                    if added:
                        extras.setdefault(tuple(added),[]).append(change(item["change"]))
            first = "下一刷" if plan.get("missed_rows") else "首排"
            for added,choices in extras.items():
                note += "或".join(choices)+f"时，{first}还可买"+"、".join(added)+"。"
    return rows,note


def option_note(plan):
    if table := option_table(plan):
        rows,note = table
        return ("各项相对原条件单独改动，有合用的一行才同时改变。"+note+
                "。".join(f"{label}，{act}，买齐率{chance}" + (f"，变化{points}个百分点" if points not in ("—","不变") else "")
                         for label,act,_,chance,points in rows))
    return ""


def remaining_table(plan):
    """Only show fresh, payable rows after the observed shop. Never credit a miss twice."""
    shop = plan.get("last_shop")
    if not shop or (not shop["missed"] and last_slot(plan)):
        return
    missed,anchor = shop["missed"],shop["anchor"]
    chances = shop["draws"]
    turn = plan["deadline"]
    if not missed:
        title = f"已买{anchor}，第{turn}轮怎么找搭档"
        note = f"第{turn}轮可花{shop['available']}块。"
    else:
        title = "开店没中，接下来怎么刷" if missed==1 else f"连空{missed}排，接下来怎么刷"
        note = f"已买{anchor}。第{turn}轮开店没出搭档，"
        if missed>1:
            used = "、".join(f"{label}{shop[key]}次" for label,key in (("免费刷","free_used"),("付费刷","paid_used")) if shop[key])
            note += f"之后{used}也没中，"
        note += f"现在可花{shop['available']}块。"
    if shop["reserve"]:
        note += f"已留{shop['reserve']}块。"
    title += " · 买齐率"+display_probability(plan["probability"])
    rows = []
    previous = None
    special = False
    for batch in chances:
        n = batch["fresh"]//shop["slots"]
        source = batch["source"]
        source = "开店" if source=="自然开店" else source.removesuffix("刷")+(f"×{n}" if n>1 else "")
        amount = str(batch["funds"])
        if batch["funds"]!=batch["end_funds"]:
            amount += "→"+str(batch["end_funds"])
        names = batch["targets"]
        label = "同上" if names==previous else "、".join(names)
        if len(label)>12:
            note += f"可花{amount}块时能买{len(names)}人中的一位，包括{label}。"
            label = f"共{len(names)}人，见表下"
        fraction = str(batch["copies"])
        if "special_hit" in batch:
            special = True
            fraction = display_probability(batch["special_hit"])
        rows.append([source,amount,label,fraction,display_probability(batch["remaining"])])
        previous = names
    if chances:
        note += f"购后池中共{shop['total']}份，每排{shop['slots']}格，买到一位就够。"
        if len(chances)>1:
            note += "没中才看下一行，买齐率从该行起算。"
        if special:
            note += "开店计一次保底，列整排命中率。之后只列能买的份数。"
        for batch in chances:
            if batch["lost"]:
                note += f"刷完剩{batch['funds']}块，买不起"+"、".join(batch["lost"])+"。"
        if any(d["source"]=="付费刷" for d in chances):
            note += f"付费手刷每次{shop['fee']}块。"
        if missed:
            note += "已看过的牌不再计入。"
    else:
        if shop["minimum"] is None:
            reason = "池里没有搭档"
        elif shop["available"]<shop["minimum"]:
            reason = f"最便宜也要{shop['minimum']}块"
        elif shop["cap"]==0:
            reason = "手刷次数已用完" if missed>1 else "这轮不能手刷"
        else:
            reason = f"刷完买不起，至少要留{shop['minimum']}块"
        rows.append(["收手",str(shop["available"]),"无","—","0%"])
        note += reason+"。"
    columns = ["操作","可花","能买的搭档","份数" if not special else "命中依据","买齐率"]
    return title,columns,rows,note


def remaining_note(plan):
    if table := remaining_table(plan):
        title,_,rows,note = table
        lines = []
        for stage,cash,names,odds,p in rows:
            if odds.isdigit():
                odds = f"{odds}/{plan['last_shop']['total']}份"
            lines.append(f"{stage}，可花{cash}块，搭档{names}，{odds}，从这里算{p}。")
        return title+"。"+note+"".join(lines)
    return ""


def last_slot(plan):
    """A receipt, one slot left and one fresh shop. Reconcile the affordable union with the solver."""
    state = plan.get("resume")
    if (plan.get("missed_rows") or not state or len(state.get("held",()))!=1 or state.get("slots_left")!=1
            or len(state.get("history",()))!=1 or state.get("seen") or state.get("pending")
            or plan.get("allow_freeze") or plan.get("caps") not in (0,[0,0])
            or plan.get("level")!=plan.get("max_level") or len(plan.get("dry_route",()))!=2
            or plan.get("gain_effects") or plan.get("economy")!="普通"
            or [a["action"] for a in plan.get("first",())]!=["过轮"]):
        return
    anchor, = state["held"]
    routes = plan["routes"]
    if (len(routes)<2 or any(anchor not in r or len(r)!=2 for r in routes)
            or state["history"][0].get("buy")!=anchor):
        return
    names = sorted(set().union(*routes)-{anchor})
    level = state["level"]
    market = plan["rows"].get(level,plan["rows"].get(str(level)))
    step = plan["dry_route"][1]
    funds = step["opening"]-step["due"]+step["late"]-step["spend"]-step["reserve"]
    total = state["total"]
    if not market or not total or total!=market["total"]-int(market["copies"][anchor]>0):
        return
    tiers = {}
    for name in names:
        price = plan["details"][name]["price"]
        if market["copies"][name]:
            tiers.setdefault(price,[]).append(name)
    rows, affordable, copies = [], [], 0
    for price, group in sorted(tiers.items()):
        count = sum(market["copies"][name] for name in group)
        if price<=funds:
            affordable.extend(group)
            copies += count
        rows.append([f"{price}块","、".join(group),f"{count}份","能买" if price<=funds else f"差{price-funds}块"])
    slots = market["slots"]
    chance = 1-(1-copies/total)**slots
    if not rows or abs(plan["probability"]-chance)>1e-12:
        return
    who = "能买"+"、".join(affordable) if affordable else "看到搭档也买不起"
    note = (f"已买{anchor}，还差一人。第{step['round_no']}轮可花{funds}块，{who}。"
            f"自然开店{slots}格，可买搭档占{copies}/{total}，买齐率{display_probability(plan['probability'])}。")
    return dict(anchor=anchor,buy=affordable,rows=rows,note=note,copies=copies,total=total,funds=funds)


def partners(plan):
    """Explain only one common purchase and one fresh row. Check both policy odds."""
    routes = plan.get("routes",[])
    first = plan.get("first",[])
    if (len(routes) < 2 or any(len(route) != 2 for route in routes) or len(first) != 2
            or plan.get("allow_freeze") or plan.get("economy") != "普通"
            or plan.get("caps") not in (0,[0,0]) or plan.get("gain_effects")
            or len(plan.get("dry_route",())) != 2 or plan.get("level") != plan.get("max_level")):
        return
    shared = set.intersection(*(set(route) for route in routes))
    if len(shared) != 1:
        return
    anchor, = shared
    others = sorted(set().union(*routes) - shared)
    if set(plan.get("offers",())) & set(others):
        return
    buy = next((a for a in first if a.get("buy") == [anchor]),None)
    wait = next((a for a in first if a.get("action") == "过轮"),None)
    if not buy or not wait:
        return
    lv = plan["level"]
    row = plan["rows"].get(lv,plan["rows"].get(str(lv)))
    after = buy.get("stock_after_buy",{})
    left = after.get(lv,after.get(str(lv)))
    if not row or not left or not row["total"]:
        return
    total, slots, weights = row["total"],row["slots"],row["copies"]
    stock = weights[anchor]
    step = plan["dry_route"][1]
    funds = step["opening"] - step["due"] + step["late"] - step["spend"] - step["reserve"]
    price = {n:plan["details"][n]["price"] for n in [anchor,*others]}
    now = [n for n in others if weights[n] and price[n] <= funds]
    later = [n for n in now if stock and price[n] + price[anchor] <= funds]
    good = sum(weights[n] for n in now)
    joint = sum(weights[n] for n in later)
    one = 1 - (1 - good/left)**slots
    both = 1 - (1 - stock/total)**slots - (1 - joint/total)**slots + (1 - (stock+joint)/total)**slots
    if abs(buy["probability"]-one) > 1e-12 or abs(wait["probability"]-both) > 1e-12:
        return
    note = (f"下轮能花{funds}块。先买{anchor}，下轮{left}份里有{good}份搭档能买。"
            f"先过轮，按{total}份抽，")
    if later:
        note += f"{slots}格里要同时见到{anchor}（{stock}份）和买得起的搭档（{joint}份）。"
    elif not stock:
        note += f"池里已没有{anchor}。"
    else:
        note += f"钱不够同时买{anchor}和搭档。"
    rows = [[a["action"],"、".join(names) or "无",display_probability(a["probability"])]
            for a,names in ((buy,now),(wait,later))]
    if now and later == now:
        rows[1][1] = "同上，须同排再出"+anchor
    return {"anchor":anchor,"buy":now,"pass":later,"rows":rows,"note":note}


def review(context,plans,answer):
    """Check explicit pass claims only in the paragraph for that income basis."""
    split = context.get(UNSURE)
    if not (split or context.get(EXTRA) or context.get(TOTAL)):
        return ""
    if not any(partners(p) for p in plans):
        return ""
    sides = list(variants(context)) if split else [context]
    tags = (r"总共|共给|总额|总收入|一共|只给|含基础|合计",r"额外|另加|再加|增发|基础.{0,8}之外")
    text = re.sub(r"[ \t*]+","",answer)
    if split and not all(re.search(tag,text) for tag in tags):
        return "‘另给’有两种理解。总额和额外发放分别列出买与过轮的概率。"
    for i,side in enumerate(sides):
        choices = [p for p in plans if matches(side,p)]
        if not choices:
            return "两种收入还没核齐，先核对先买与过轮的实际结果。"
        if len(choices) != 1 or not (data := partners(choices[0])):
            continue
        chance = next(a["probability"] for a in choices[0]["first"] if a["action"]=="过轮")
        for part in re.split(r"[。！\n]",text):
            if split and (not re.search(tags[i],part) or re.search(tags[1-i],part)):
                continue
            claimed = re.search(r"(?:过轮|先不买|直接跳过)(?:的?买齐率|概率|成功率|是|为|只有|约|大约|[:：])*"
                                r"(\d+(?:\.\d+)?)%",part)
            if claimed:
                amount = claimed[1]
                if abs(float(amount)-chance*100) > .5*10**(-len(amount.partition(".")[2]))+1e-10:
                    return "过轮后仍要买齐一组。"+data["note"]+"过轮的买齐率为"+display_probability(chance)+"。"
    return ""


def added(pair):
    if pair[0].get("resume") or pair[1].get("resume"):
        old,new = map(last_slot,pair)
        if not old or not new or old["anchor"]!=new["anchor"]:
            return ""
        before,after = set(old["buy"]),set(new["buy"])
        changes = [verb+"可买搭档"+"、".join(sorted(names))
                   for names,verb in ((after-before,"新增"),(before-after,"少了")) if names]
        return "已买"+new["anchor"]+"，"+("，".join(changes) or "可买搭档不变")+"。"
    old,new = map(partners,pair)
    if not old or not new or old["anchor"] != new["anchor"]:
        return ""
    parts = []
    for field,step in (("buy","先买"+old["anchor"]),("pass","先过轮")):
        before,after = set(old[field]),set(new[field])
        for names,verb in ((after-before,"新增"),(before-after,"少了")):
            if names:
                parts.append(f"{step}，{verb}可买搭档" + "、".join(sorted(names)))
    return "。".join(parts)+"。" if parts else "两种首步都没有新增可买搭档。"
