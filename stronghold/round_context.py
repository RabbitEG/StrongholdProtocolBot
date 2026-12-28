"""Extract explicit round anchors from player turns without deciding the plan."""
import json
import re

from . import round_claim, round_clear, round_clear_context, round_clear_pair, round_choice, round_duo, round_funding, round_gift, round_levels, round_merge, round_pairs, round_paid, round_paid_goal, round_sale, round_sale_context, round_spares, round_share, round_spend, round_stock, round_timing, round_timing_context, round_value
from .ban_codes import MODE, VERSION, current_bans, decode
from .pool_state import determining_covenants, excluded, resolve_mode, snapshot
from .probability import display_probability

_ROUND = re.compile(r"(?<![\d再刷看等过剩连上下每])第?([1-9]|1[0-5]|十[一二三四五]?|[一二三四五六七八九])(?:轮|回合)")
_NEXT = re.compile(r"下(?:一|个|一个)?(?:轮|回合)")
_CASH = re.compile(r"(?:手[上里头]|现(?:在|金|有)|余额|还有|入账后|领完|我有|[一二三四五六1-6]本[，,、]?|^)"
                   r"(?:[还只已]?有|只?剩下?|是)?(\d{1,3}|十[一二三四五六七八九]?|[一二三四五六七八九])[块元金]")
_PLANNERS = ("plan_round_budget", "plan_round_hunt", "plan_level_route")


def _number(s):
    if s == "两":
        return 2
    if s.isdigit():
        return int(s)
    return (10 if s.startswith("十") else 0) + ("零一二三四五六七八九".index(s[-1]) if s[-1] != "十" else 0)


_COUNT = r"(\d{1,3}|十[一二三四五六七八九]?|[一二两三四五六七八九])"


_FINISH = re.compile(
    r"买齐|凑齐|买下.{1,12}和.{1,10}各|各买一张|都买下|全买下|两个都要|每人一张|"
    r"这(?:俩|两(?:个?人|个|位|张))(?:都|一起|全)?(?:拿下|买下)|"
    r"整组|不能混搭|成对|搭配|必须有.{1,20}二选一|补(?:满|两|2|齐)|空[两2]格|再上[两2]人|"
    r"可以买[两2]张|只能买[两2]张|多买一张|买到任意一|任选其一|任意?一(?:个|人|位)就行|任意一个|任选一人")
_NEXT_CHANGE = re.compile(r"(?:手里|手上|现在|当前|余额)(?:实际|其实|改成|只有|改为|是|剩|有)*" + _COUNT + "[块金元]")


def multi_round(text):
    return bool(_FINISH.search(text) and re.search(r"下轮|下回合|下一轮|两轮|跨轮|(?:轮|回合)[\s\S]{0,110}(?:轮|回合)", text)
                and re.search("刷|本|商店|锁|满池|过轮|出货",text))


_OPENING_PLAN = re.compile(
    r"(?<!不)(?<!别)(?<!不用)(?<!不要)(?:从开局|从第?[一1](?:轮|回合)|开局(?:起|开始|路线)|重开一局)")
_LIVE_SHOP = re.compile(
    r"这(?:一)?排(?:里|只|还|有|没|已|空)|眼前(?:这排|只有|的牌|有|没)|"
    r"(?:当前|现在|这轮)(?:的)?(?:商店|店里|[一二三四五六1-6]本)|(?:商店|店里)(?:里|中)?(?:还|只|有|没)")
_WALLET = re.compile(r"(?:本轮|手头|手上|手里)(?:还|只|有|剩|下|是)*" + _COUNT + r"[块金元]")


def shop_starts(question, text, context):
    """Separate a live shop and its wallet from a plan starting at round one."""
    opening = bool(_OPENING_PLAN.search(question))
    # Switching back to the opening must not inherit a previous late-game wallet.
    source = question if opening else text
    start = (anchors(question) if opening else context).get("round_no")
    current = bool(_LIVE_SHOP.search(source) or (start and start > 1)
                   or (not opening and start != 1 and _WALLET.search(source)))
    return current, opening

def shop_schedule_hint(text):
    """Identify an explicit in-game shopping schedule for the model classifier."""
    if (not multi_round(text) or not re.search(r"手刷|锁店|不锁|升本|满池|开店",text)
            or not re.search(r"[一二三四五六1-6]本|本数",text)
            or not re.search(r"买齐|凑齐|买到|拿下|买下|各买|补位|成对|搭配|空[两2]格|再上[两2]人",text)):
        return ""
    return ("涉及卫戍局内商店的轮次、本数、刷新或锁店与购买目标。块是局内资金。"
            "按玩家原问判断是否要用 stronghold 和 shop 计算跨轮买到率或比较首步。")


def finish_guide(text):
    if not multi_round(text):
        return ""
    advice = ("\n这是跨轮的买齐或任选问题。首选一次 plan_round_hunt 同时给出各候选和原排，"
              "不用先拆成单人概率或只算眼前。按玩家约定买齐用routes同一组，任一人成功则每人各列一组。"
              "原排可买的牌用offers，写‘这排没空格’指商店empty_slots=0，不推断手牌满。"
              "首步比较取同一次first，初始满池也会在买走后减库存。单独用开局分母会偏。"
              "逐轮手刷上限含免费用caps，已有免刷填initial_free，轮末必须留钱填各轮reserve。")
    if re.search("搭配|补|空.{1,2}格|再上|留着|阵容",text):
        advice += ("已知阵容和盟约门槛直接给owned、slots、targets，可同时找补位并算概率，"
                   "只要传了owned，初始每人默认扣一份。若另列routes则用taken保留在场总占用。列出所有合格搭档和本次买得起的名单。")
    if re.search("先交|交完|先付|付完|起手另发",text):
        advice += "下轮起手另发X块按新到账总数income=X核对，结转和利息自动加，先交due后领late，不拿晚到账的钱垫付。"
    if re.search("另给|额外|总数|总共",text):
        advice += "分清次轮全部收入steps.income与基础外另加steps.extra。若两种理解会改变答案，分开比较并写出实际到账总数。"
    if re.search("成对|不能混搭|多买|最多.{0,4}买|转路",text):
        advice += "最多买两张和多买一张再改追分别看purchase_limit=2和3。未明说时两种都报，不能混搭。"
    return advice


_SAVED = re.compile(r"(?:^|\n)本题已上阵干员为([^\n。]{1,160})。$")
_LIST = re.compile(r"(?:^|[，。；,、])(?:我方|我)?(?:已有|已上阵|场上有|在场有|保留)"
                   r"([^。，,；\n]{1,120}?)各(?:占|有|算)?[一1](?:张|份)")
_EACH = re.compile(r"(?:除(?:了)?(?:我方|我)?(?:场上|在场|已上阵)?|我(?:的)?(?:场上|在场)|(?:场上|在场)干员)"
                   r"([一二两三四五六七八1-8])?人?各(?:占|有|算)?[一1](?:张|份)")
_CHANGED = re.compile(r"换下|换掉|换人|替换|下场|卖掉|卖出|已卖|不占(?:池|库存)|不扣(?:池|库存)|不算在场|"
                      r"不带原|不再保留|重开|换局|换队|上阵改|阵容改|卖了|(?:改为|改成|各占)[二两三四2-4][份张]|"
                      r"(?:升为|改为|改成|已是|变成)精锐")


def _stated_stock(questions):
    """Use a stated count or the ordinary saved-board default with no other holdings."""
    stock = {}
    for text in questions:
        saved = _SAVED.search(text)
        if _CHANGED.search(text) or any(n+"换成" in text for n in stock):
            stock = {}
            continue
        inline = _LIST.search(text)
        if saved or inline:
            stock = {}
        each = _EACH.search(text)
        if (saved and not each and not inline and re.search(r"没有(?:别的|其他)占用[。，！,]",text)
                and not re.search(r"精锐|赠送|占[零一二两三四0-4]|[零一二两三四0-4][张份]|假如|如果|是否",text)):
            names = saved[1].split("、")
        elif saved and each:
            names = saved[1].split("、")
            if each[1] and len(names) != _number(each[1]):
                continue
        elif inline:
            names = inline[1].split("、")
            if saved and set(names) != set(saved[1].split("、")):
                continue
        else:
            continue
        pool = {o["name"] for o in snapshot(VERSION)["operators"] if not o["special"]}
        if 1 <= len(names) <= 8 and len(set(names)) == len(names) and set(names) <= pool:
            stock = dict.fromkeys(names,1)
    return stock


def _pool_stock(context, code, *, include_board=True):
    stock = dict(context.get("在场占用",{})) if include_board else {}
    stock.update(context.get("题设总占用",{}))
    if not stock or not code:
        return {}
    rules = resolve_mode(MODE, VERSION)[2]
    banned = rules.mask(decode(code).names)
    return {row["name"]:stock[row["name"]] for row in snapshot(VERSION)["operators"]
            if row["name"] in stock and not row["special"]
            and not excluded(rules.mask(determining_covenants(row["covenants"], rules)), banned)}


def with_stock(raw, context, aliases=None):
    """Carry missing total stock once. Board routes already account for owned members."""
    if not (context.get("在场占用") or context.get("题设总占用")):
        return raw
    try:
        args = json.loads(raw)
        if not isinstance(args, dict) or not (args.get("routes") or args.get("owned")):
            return raw
        taken = args.get("taken", {})
        if not isinstance(taken, dict):
            return raw
        current = current_bans()
        code = args.get("ban_code") or (current.code if current else context.get("ban_code"))
        # In a comparison, explicitly listing the earlier player's complete
        # stock is a baseline trial. A call without stock gets the latest state.
        old = context.get("原条件",{}).get("题设总占用")
        if old and old.items() <= taken.items() and not (taken.keys() & (context["题设总占用"].keys()-old.keys())):
            context = _original(context)
        expected = _pool_stock(context, code, include_board="owned" not in args)
        explicit = {aliases.name_for_tool(k, kind="operator") if aliases else k for k in taken}
        defaults = {k:v for k,v in expected.items() if k not in explicit}
        if not defaults:
            return raw
        args["taken"] = {**defaults,**taken}
        return json.dumps(args,ensure_ascii=False)
    except (TypeError, ValueError, AttributeError):
        return raw


def with_constraints(raw, context, aliases=None):
    """Supply omitted, unambiguous restrictions for the same multi-buy horizon."""
    raw = with_stock(raw, context, aliases)
    if target := context.get("另花门槛"):
        try:
            given = json.loads(raw)
        except (ValueError,TypeError):
            return raw
        if (isinstance(given,dict) and "spend_confidence" not in given
                and given.get("round_no")==context["round_no"] and given.get("budget")==context["budget"]
                and not any(given.get(k) for k in ("funding_times","compare_next","compare_pair"))):
            raw = json.dumps(dict(given,spend_confidence=target),ensure_ascii=False)
    if not context.get("跨轮组合"):
        return raw
    try:
        args = json.loads(raw)
    except (ValueError, TypeError):
        return raw
    if not isinstance(args, dict) or not (args.get("routes") or args.get("owned")):
        return raw
    start, end = args.get("round_no"), args.get("deadline")
    if (type(start) is not int or type(end) is not int or start != context.get("round_no")
            or not 1 <= start <= end <= 15):
        return raw
    # Keep explicit comparison runs intact, including an explicit zero cap.
    defaults = {}
    if "原条件" in context and isinstance(args.get("steps"), list):
        # An explicit old income/free grant identifies a baseline call. Give it
        # the old omitted caps, even when the writer submits the new trial first.
        before = _original(context)
        for step in args["steps"]:
            if not isinstance(step, dict) or type(r := step.get("round_no")) is not int:
                continue
            for field, key in (("income","题设未来到账"), ("free","题设新领免费次数"), ("extra","额外收入"),
                               ("income","另给待分"), ("extra","另给待分")):
                if (field in step and step[field] == before.get(key, {}).get(r)
                        and step[field] != context.get(key, {}).get(r)):
                    context = before
    defaults.update(round_timing_context.defaults(context,args))
    defaults.update(round_clear_context.defaults(context,args))
    defaults.update(round_sale_context.defaults(context,args))
    defaults.update(round_merge.defaults(context,args))
    defaults.update(round_gift.defaults(context,args))
    defaults.update(round_levels.defaults(context,args))
    if "补位范围" in context.get("原条件",{}) and isinstance(args.get("taken"),dict):
        # An explicit pre-depletion count identifies a comparison at the same purchase point.
        old = _original(context)
        extra = round_stock.added(old,context)
        if extra and all(args["taken"].get(k)==old["补位范围"]["taken"].get(k,0) for k in extra):
            context = old
    defaults.update(round_stock.defaults(context,args))
    defaults.update(round_pairs.defaults(context,{**args,**defaults}))
    defaults.update(round_duo.defaults(context,args))
    if "purchase_prices" not in args and isinstance(args.get("routes"), list) and (price := context.get("指定买价")):
        names = {name for group in args["routes"] if isinstance(group,list) for name in group if isinstance(name,str)}
        if price.keys() <= names:
            defaults["purchase_prices"] = price
    if "allow_freeze" not in args and context.get("allow_freeze") is False:
        defaults["allow_freeze"] = False
    if "purchase_limit" in context and "purchase_limit" not in args:
        defaults["purchase_limit"] = context["purchase_limit"]
    if "caps" not in args:
        limits = context.get("手刷上限", {})
        if context.get("禁手刷") and not any(limits.values()) and end == start + 1:
            defaults["caps"] = 0
        elif "每轮上限" in context or all(r in limits for r in range(start, end + 1)):
            values = [limits.get(r, context.get("每轮上限")) for r in range(start, end + 1)]
            defaults["caps"] = values[0] if "每轮上限" in context and len(set(values)) == 1 else values
    defaults.update(round_duo.funding_defaults(context,{**args,**defaults},end))
    options = context.get("次轮对照")
    if (options and start < end and args.get("compare_next",options) == options
            and ("cap" not in options or defaults.get("caps",args.get("caps")) is not None)):
        if "compare_next" not in args:
            defaults["compare_next"] = options
        if steps := round_funding.option_steps(context,defaults.get("steps",args.get("steps",[])),end):
            defaults["steps"] = steps
    return json.dumps({**args, **defaults}, ensure_ascii=False) if defaults else raw


def _missing_stock(context, plan):
    if not context.get("在场占用"):
        return False
    known = set(plan.get("taken",{})) | set(plan.get("owned_out_of_pool",()))
    return bool(_pool_stock(context,plan.get("ban_code")).keys() - known)


def _credits_match(context, plan):
    return round_funding.matches(context,plan)


def _free_matches(context, plan):
    return all(plan.get("free_grants", {}).get(str(r), 0) == n
               for r,n in context.get("题设新领免费次数", {}).items())


_PAYMENT_FIELDS = (("income", "基础收入"), ("due", "先付"), ("late", "后领"), ("reserve", "轮末留款"))


def _payment_difference(context, plan):
    """Compare one run at a time so neither timing nor conditional payments can be spliced."""
    moves = {s["round_no"]: s for s in plan.get("dry_route", ())}
    changes = []
    for r, step in sorted(context.get("逐轮收支", {}).items()):
        actual = moves.get(r, plan.get("payments", {}).get(str(r), {}))
        if r > plan.get("deadline", r):
            changes.append(f"本次未算到第{r}轮。")
            continue
        for field, label in _PAYMENT_FIELDS:
            if field not in step:
                continue
            if field == "income":
                value = plan.get("base_credits", plan.get("credits", {})).get(str(r))
            else:
                value = actual.get(field, 0)
            if value != step[field]:
                shown = "未列出" if value is None else f"{value}块"
                changes.append(f"第{r}轮{label}{shown}，题设为{step[field]}块。")
    for r, step in context.get("未来必做候选", {}).items():
        if "reserve" in step and "reserve" not in context.get("逐轮收支", {}).get(r, {}):
            actual = moves.get(r,plan.get("payments",{}).get(str(r),{}))
            if (moves or plan.get("funding_times")) and actual.get("reserve",0) != step["reserve"]:
                changes.append(f"第{r}轮留款与题设的{step['reserve']}块不同。")
    return "".join(changes[:3])


def _payment_note(context):
    lines = []
    for r, step in sorted(context.get("逐轮收支", {}).items()):
        cash = "、".join(f"{label}{step[key]}块" for key, label in _PAYMENT_FIELDS if key in step)
        lines.append(f"第{r}轮{cash}")
    if not lines:
        return ""
    note = "。".join(lines) + "。同一轮的条件合在一条 steps 里，基础收入填 income，轮末留款填 reserve。"
    if any("due" in step for step in context["逐轮收支"].values()):
        note += "先付款填 due，付款后才领的填 late。不能用净额代替先付再领。"
    return note


def _finish_matches(context, plan):
    # One actual run must satisfy the whole question. The model can also explore
    # counterfactuals, which must not supply missing fields for the main result.
    if "另花门槛" in context and plan.get("spend_limit",{}).get("confidence")!=context["另花门槛"]:
        return False
    if not round_timing_context.matches(context,plan):
        return False
    if not round_clear_context.matches(context,plan) or not round_sale_context.matches(context,plan):
        return False
    if not round_merge.matches(context,plan) or not round_gift.matches(context,plan):
        return False
    if not round_share.matches(context,plan) or not round_value.matches(context,plan):
        return False
    if not _credits_match(context, plan) or not _free_matches(context, plan):
        return False
    if not context.get("跨轮组合"):
        return True
    if context.get("末轮空排")!=plan.get("missed_rows") or not round_funding.option_matches(context,plan):
        return False
    if (round_stock.difference(context,plan) or round_stock.board_difference(context,plan)
            or round_pairs.difference(context,plan) or round_duo.difference(context,plan)):
        return False
    if (price := context.get("指定买价")) and plan.get("purchase_prices") != price:
        return False
    return (_hunt_matches(plan, context) and not round_levels.difference(context,plan)
            and not _payment_difference(context, plan) and not _missing_stock(context, plan)
            and all(plan.get(key) == context[key] for key in ("round_no", "budget", "initial_free", "economy", "purchase_limit")
                    if key in context))


def partner_shop(previous):
    """Replay a confirmed purchase and settlement before interpreting a new live row."""
    from .round_hunt import plan_round_hunt

    if not previous or any(re.search(r"假如|假设|要是|如果|万一|换局|重开|新一局|或许",q) for q in previous):
        return {}
    if any(re.search(r"另(?:外)?(?:花|付|买|拿|支出)|还要(?:花|付|买)|买装备|其他开销|升本后",
                     re.sub(r"(?:没有|没|无)其他开销","",q)) for q in previous):
        return {}
    c = anchors(previous[-1],previous[:-1])
    board = c.get("补位范围")
    if (not board or not c.get("本轮实况") or board["deadline"]!=c["round_no"]+1
            or not c.get("economy") or c.get("allow_freeze") is not False
            or {"升本要求","另给待分","指定买价","单独报价","次轮对照","未来必做候选"} & c.keys()):
        return {}
    # A played first purchase, then a single compulsory pass. Don't search for
    # purchases on an unreported intermediate row or choose a carry rule.
    start,end = c["round_no"],board["deadline"]
    args = dict(round_no=start,deadline=end,level=board["level"],ban_code=c["ban_code"],
                budget=c["budget"],economy=c["economy"],initial_free=c.get("initial_free",0),
                owned=list(c["在场占用"]),targets=board["targets"],slots=2)
    terms = c.get("逐轮收支",{})
    if any(re.search(r"留(?:下|足)?"+_COUNT+r"[块金元]",q) for q in previous) and not any(
            "reserve" in term for term in terms.values()):
        return {}
    if terms:
        args["steps"] = [dict(v,round_no=k) for k,v in terms.items()]
    args = json.loads(with_constraints(json.dumps(args),c))
    caps = args.get("caps")
    if (caps!=0 and not (isinstance(caps,list) and len(caps)==2 and caps[0]==0)
            or not args.get("played") or len(board["routes"])<2):
        return {}
    try:
        plan = plan_round_hunt(**args)
    except ValueError:
        return {}
    shop = plan.get("last_shop")
    if not shop or shop["cap"] is None or not _finish_matches(c,plan):
        return {}
    anchor = shop["anchor"]
    resume = plan["resume"]
    if (resume["held"]!=[anchor] or not resume["remaining"] or any(len(g)!=1 for g in resume["remaining"])
            or resume["total"]!=shop["total"]):
        return {}
    taken = dict(plan["taken"])
    taken[anchor] = taken.get(anchor,0)+1
    return dict(ban_code=plan["ban_code"],level=resume["level"],budget=shop["money"],reserve=shop["reserve"],
                free_refreshes=shop["free"],max_refreshes=shop["cap"],taken=taken,
                alternatives=[g[0] for g in resume["remaining"]],
                receipt=dict(anchor=anchor,turn=end,fee=shop["fee"],slots=shop["slots"],
                             missed=shop["missed"],paid=shop.get("paid_used",0),free=shop.get("free_used",0)))


def report_plan(context, plan):
    """Label an alternative calculation on both its action and probability tables."""
    if "另花门槛" in context and plan.get("spend_limit",{}).get("confidence")!=context["另花门槛"]:
        plan = dict(plan,_condition_comparison=True)
    if context.get("跨轮组合") and "routes" in plan:
        rounds = (context.get("另给待分") or context.get("额外收入") or plan.get("extra_credits"))
        if rounds:
            plan = dict(plan,_funding_label="。".join(round_funding.label(plan,int(r)) for r in rounds))
    if context.get("跨轮组合") and "routes" in plan and not _finish_matches(context, plan):
        compared = dict(plan, _condition_comparison=True)
        if ("原条件" in context and _finish_matches(_original(context),plan)
                and ("补位范围" in context["原条件"] or round_funding.partners(plan) or round_funding.last_slot(plan))):
            compared["_prior_goal"] = True
        elif not round_funding.option_matches(context,plan):
            compared["_funding_difference"] = "这组试算的下轮选项与提问不一致。"
        elif plan.get("_funding_label") and not _credits_match(context,plan):
            compared["_funding_difference"] = "这次试算的收入与题设不同。"
        if difference := round_duo.difference(context,plan):
            if "双人目标" in context.get("原条件",{}) and _finish_matches(_original(context),plan):
                compared["_prior_goal"] = True
            else:
                compared["_duo_difference"] = difference
        if difference := round_pairs.difference(context,plan):
            compared["_pair_difference"] = difference
        if difference := round_stock.difference(context,plan) or round_stock.board_difference(context,plan):
            if compared.get("_prior_goal") and "补位范围" in context.get("原条件",{}):
                compared["_stock_difference"] = "按队友增加占用之前的库存计算。"
            else:
                compared["_stock_difference"] = difference
        if difference := _payment_difference(context, plan):
            compared["_payment_difference"] = difference
        if difference := round_levels.difference(context,plan):
            compared["_level_difference"] = difference
        if (price := context.get("指定买价")) and plan.get("purchase_prices") != price:
            names = sorted(price.keys() | plan.get("purchase_prices", {}).keys())
            actual = "、".join(f"{n}{plan['details'][n]['price']}块" for n in names if n in plan.get("details",{}))
            wanted = "、".join(f"{n}{v}块" for n,v in price.items())
            compared["_price_difference"] = (f"本次按{actual}，" if actual else "本次未列出对应买价，") + f"题设只指定{wanted}。"
        return compared
    if (receipt:=context.get("碰精实购")) and plan.get("promotion") and _finish_matches(context,plan):
        plan = dict(plan,_merge_receipt=receipt)
    if arrived := context.get("接续开店"):
        plan = dict(plan,_arrival=arrived)
    if context.get("补位范围") and plan.get("resume") and not plan.get("owned"):
        plan = dict(plan,_board_roll=True)
    if context.get("下轮落空") and any("after_miss" in s for s in plan.get("partner_search",())):
        plan = dict(plan,_focus_miss=True)
    if context.get("直接过轮") and plan.get("partner_search"):
        plan = dict(plan,_focus_pass=True)
    if context.get("只问不锁") and plan.get("partner_search"):
        plan = dict(plan,_focus_no_lock=True)
    if when := context.get("首次同排"):
        reveal = plan.get("next_row") or {}
        if reveal.get("two_targets") and (when != "手刷" or reveal["manual"]):
            plan = dict(plan, _show_together=True)
    if context.get("purchase_limit") == 2 and "if_third_allowed" in plan:
        return {k:v for k,v in plan.items() if k != "if_third_allowed"}
    return plan


def _shared_price(context, plan):
    prices = plan.get("purchase_prices", {})
    return context.get("单独报价") and len(prices) > 1 and len(set(prices.values())) == 1


def partner_rows(plan):
    """Only count fresh slots where the target can still be paid for."""
    rows = []
    for action in plan.get("first", ()):
        for batch in action.get("partner_draws", ()):
            when = "买" + batch["anchor"] + ("后" if batch["paid"] else "前")
            source = batch["source"] + str(batch["fresh"]) + "格"
            rows.append([action["action"], when, source, "、".join(batch["targets"]),
                         f"{batch['copies']}/{batch['total']}"])
    return rows


def partner_note(plan):
    lines = []
    for move in plan.get("first", ()):
        draws = move.get("partner_draws")
        if not draws:
            continue
        groups = []
        for batch in draws:
            key = batch["paid"], batch["targets"], batch["copies"], batch["total"]
            if not groups or groups[-1][0] != key:
                groups.append((key, []))
            groups[-1][1].append(batch)
        stages, factors = [], []
        previous_paid = None
        for (paid,targets,copies,total), batches in groups:
            when = "买" + batches[0]["anchor"] + ("后" if paid else "前")
            how = "、".join(f"{b['source']}{b['fresh']}格" for b in batches)
            if paid == previous_paid:
                when = ""
            previous_paid = paid
            stages.append(f"{when}看{how}，找{'、'.join(targets)}")
            factors.append(f"(1−{copies}/{total})^{sum(b['fresh'] for b in batches)}")
        count = sum(b["fresh"] for b in draws)
        lines.append(f"先{move['action']}，第{plan['deadline']}轮最多看{count}格。" + "。若没中，".join(stages)
                     + "。买齐率1−" + "×".join(factors) + "≈" + display_probability(move["probability"]))
    return "。".join(lines)


def _resale_conflict(plan, answer):
    """A player sale cannot explain the inventory left by a first purchase."""
    for move in plan.get("first", ()):
        if len(move.get("buy", ())) != 1 or not move.get("partner_draws"):
            continue
        name, = move["buy"]
        total = move["partner_draws"][0]["total"]
        claim = (rf"(?:^|[，,；;：:])(?:先)?卖(?:掉|出|回){re.escape(name)}(?:之)?后[，,]?"
                 rf"(?:[一二三四五六1-6]本)?(?:卡?池|库存)(?:中|里|内|总数)?(?:为|是|剩下?|有|还剩){total}份")
        for sentence in re.split(r"[。！!\n]",re.sub(r"[ \t*]","",answer)):
            if re.search(r"[?？]|如果|假设|若|并非|不是|不对|有误|错误|不要|不能",sentence):
                continue
            if re.search(claim,sentence):
                return f"核对买卖方向。{move['action']}后池里剩{total}份，这里是玩家买入。" + partner_note(plan)
    return ""


def _purchase_formula(plan):
    """Give the one-row calculation only when it also matches the exact policy."""
    sample = plan.get("next_row") or {}
    if (not sample or sample.get("round_no") != plan.get("deadline") or sample.get("locked")
            or plan.get("gain_effects") or not sample.get("fresh")):
        return ""
    action = next((a for a in plan["first"] if a["action"] == plan["best_first"]), None)
    if not action or len(action.get("buy", ())) != 1:
        return ""
    level = sample["level"]
    stock = action.get("stock_after_buy", {})
    total = stock.get(level, stock.get(str(level)))
    rows = plan["rows"]
    market = rows.get(level, rows.get(str(level)))
    if not total or not market:
        return ""
    # A target that would still require another draw cannot be counted as a hit.
    need = {n for n, move in sample["alone"].items()
            if move.get("probability") == 1 and move.get("buy") == [n]}
    if not need or need.intersection(action["buy"]) or not need <= market["copies"].keys():
        return ""
    good = sum(market["copies"][n] for n in need)
    draw = sample["fresh"]
    if not 0 < good < total or abs(1 - (1 - good / total) ** draw - action["probability"]) > 1e-12:
        return ""
    return (f"{action['action']}后，{level}本按{total}份抽。能买齐的{'、'.join(sorted(need))}合计{good}份，"
            f"至少一张的概率 1−(1−{good}/{total})^{draw}={display_probability(action['probability'])}")


def _stale_denominator(plan, answer):
    """Flag a pre-sale denominator only on the purchase branch."""
    for action in plan.get("first", ()):
        if len(action.get("buy", ())) != 1:
            continue
        for level, left in action.get("stock_after_buy", {}).items():
            rows = plan["rows"]
            market = rows.get(level, rows.get(str(level)))
            if not market or market["total"] <= left:
                continue
            old = market["total"]
            divided = rf"(?:\d+\s*[/÷]\s*|分母(?:为|是|按)?\s*){old}(?!\d)"
            for match in re.finditer(divided, answer):
                phrase = re.split(r"[。！？\n]", answer[:match.start()])[-1]
                # A player can skip the purchase now, lock, and pay next round.
                # Only the last actual purchase before this formula changes its pool.
                pos = phrase.rfind(action["action"])
                if pos >= 0:
                    end = pos + len(action["action"])
                    if re.search(r"(?:未|没|没有|不|不曾|禁止|别|并非|不要)$",phrase[:pos]) or phrase[end:].startswith(("前","之前")):
                        continue
                    phrase = phrase[pos:]
                    if ("锁店补位" in phrase and any(
                            d["source"] == "锁店补位" and not d["paid"] and d["total"] == old
                            for a in plan["first"] for d in a.get("partner_draws", ()))):
                        continue
                if re.search(r"未买|不买|买前|买入前|购买前|原池|直接过|未购|不能用|并非|不要用|卖回|放回", phrase):
                    continue
                if "过轮" in phrase and action["action"] not in phrase:
                    continue
                if (action["action"] in phrase or
                        (plan["best_first"] == action["action"] and not any(
                            a["probability"] for a in plan["first"] if not a["buy"]))):
                    return (f"核实公式分母。{old}份是{level}本买入前库存，{action['action']}后剩{left}份。"
                            "未买就过轮的分支才沿用原库存。正文、算式和图表须采用相同条件。"
                            + (partner_note(plan) or _purchase_formula(plan)))
    return ""


def first_draw_note(plan):
    """Describe the first new row on the chosen path, only one new target at a time."""
    row = plan.get("next_row") or {}
    hits = row.get("alone", {})
    if not plan.get("probability") or not hits:
        return ""
    groups = {}
    for name, move in hits.items():
        action = "买下" if move.get("buy") == [name] else move["action"]
        groups.setdefault(action, []).append(name)
    if set(groups) == {"买下"}:
        return ""
    cases = "，".join("来" + "或".join(sorted(names)) + "就" + move for move, names in groups.items())
    suffix = "两种目标同时来时看来牌表。" if round_pairs.joint_rows(plan) else "多种目标同排时另看。"
    return (f"从{plan['best_first']}开始，第一次来新牌是在第{row['round_no']}轮，手上{row['money']}块。"
            f"若新牌中只出一种目标，{cases}。" + suffix)


def opening_steps(plan):
    """Explain the exact operations before a different row can change the decision."""
    rows, notes = [], []
    for decision in plan.get("first", ()):
        entry = decision.get("opening")
        if not entry:
            continue
        path = []
        for step in entry["actions"]:
            if "buy" in step:
                path.append("买" + "和".join(step["buy"]) + f"花{step['cost']}块")
            elif "to" in step:
                path.append(f"升{step['to']}本花{step['cost']}块")
            elif "rolls" in step:
                path.append(f"手刷花{plan['refresh_price']}块" if step["paid"] else "免费刷")
            else:
                path.append(step["action"])
        last = entry["actions"][-1]
        if last.get("action") == "锁店":
            after = f"第{entry['round_no']}轮补{entry['fresh']}格"
            if last["keep"]:
                after += "，留有" + "、".join(last["keep"])
        elif "fresh" in entry:
            after = f"第{entry['round_no']}轮{entry['level']}本新抽{entry['fresh']}格"
        else:
            after = "本轮已买齐"
        rows.append([" → ".join(path), f"{entry['left']}块", after, display_probability(decision["probability"])])
        if prior := entry.get("same_as"):
            notes.append(f"先{prior}和先{decision['action']}，按表操作后到下一排时条件相同。")
    return rows, "".join(notes)


def opening_guarantees(plan):
    """A guaranteed replacement depends on the cards still frozen after this purchase."""
    facts = []
    for label, scenario in (("可锁" if plan["allow_freeze"] else "禁锁", plan),
                            ("禁锁", plan.get("without_freeze", {}))):
        for decision in scenario.get("first", ()):
            opening = decision.get("opening", {})
            bonus = opening.get("guarantee")
            if not bonus:
                continue
            covenant = plan["gain_effects"][bonus["source"]]["covenant"]
            facts.append(f"{label}时先{decision['action']}，第{opening['round_no']}轮新抽{opening['fresh']}格。"
                         f"首次保底仅这排生效，整排都没有{covenant}才替换最后一个新格。"
                         f"此时池里{bonus['total']}份，替换只从{bonus['copies']}份{covenant}里抽一次。")
            if hit := opening.get("partner_draw"):
                odds = display_probability(hit["natural"] + hit["extra"])
                facts.append(f"仅这排见到{hit['name']}的机会为{odds}，含保底多出的{100*hit['extra']:.2f}个百分点。后续刷新恢复普通抽取。")
    return "".join(facts)


def opening_comparison(plan):
    """Skip a duplicate ledger when a single path or ordinary refresh suffices."""
    first = [a for a in plan.get("first", ()) if a.get("opening")]
    if not plan.get("probability") or sum(bool(a["probability"]) for a in first) < 2:
        return False
    return any(a["opening"].get("same_as") or a["action"] == "锁店"
               or any(s.get("action") == "锁店" or "to" in s for s in a["opening"]["actions"])
               for a in first)


def _partner_inventory(plan):
    """Track both names after each of the two mutually exclusive first purchases."""
    routes = plan.get("routes", ())
    if (len(routes) != 1 or len(routes[0]) != 2 or not plan.get("rows")
            or plan.get("level") != plan.get("max_level")):
        return {}, ""
    level = plan["level"]
    rows = plan["rows"]
    market = rows.get(level, rows.get(str(level)))
    if not market:
        return {}, ""
    copies = market["copies"]
    branches = {}
    available = {}
    for first in plan["first"]:
        if len(first.get("buy", ())) != 1 or not first["probability"] or not first.get("stock_after_buy"):
            continue
        bought, = first["buy"]
        missing = set(routes[0]) - {bought}
        if len(missing) != 1 or bought not in copies:
            continue
        name, = missing
        remaining = first["stock_after_buy"]
        total = remaining.get(level, remaining.get(str(level)))
        if name not in copies or total is None:
            continue
        # A displayed card can still be sold when no further copies are drawable.
        removed = market["total"] - total
        if removed != min(1, copies[bought]):
            continue
        available[name] = copies[name]
        branches[bought] = (f"买{bought}后还缺{name}，池中有{name}{copies[name]}份，"
                            f"{bought}剩{copies[bought] - removed}份。")
    return (available, "".join(branches.values())) if len(branches) == 2 else ({}, "")


def pending_partner(plan):
    """Compare what is still missing, never the copies of the purchased name."""
    return _partner_inventory(plan)[1]


def _partner_conflict(plan, answer):
    """Check only explicit stock comparisons true or false under either purchase."""
    stocks, summary = _partner_inventory(plan)
    if not stocks:
        return ""
    a, b = stocks
    # If the order can change or become a tie after one sale, timing matters.
    if abs(stocks[a] - stocks[b]) <= 1:
        return ""
    stock = r"的?(?:在)?(?:卡?池[中内里]?)?(?:剩余)?(?:份数|库存|余量)"
    sentences = re.split(r"[。；;！!\n]", re.sub(r"[ \t*]", "", answer))
    for subject, other in ((a, b), (b, a)):
        smaller = stocks[subject] < stocks[other]
        wrong = "多" if smaller else "少"
        left, right = re.escape(subject), re.escape(other)
        comparison = (rf"(?:^|[，,：:])(?:因为|由于|当前|现在|而)?"
                      rf"(?:{left}{stock}比{right}|{left}比{right}{stock})(?:更|还)?{wrong}(?=[，,]|$)")
        for sentence in sentences:
            if re.search(r"[?？]|假如|如果|假设|若|并非|不能说|不对|有误|错误|恰好相反|假定|原以为|举例", sentence):
                continue
            if re.search(comparison, sentence):
                return ("请核对池内份数的大小关系。" + summary
                        + "比较首步时看接下来还要找谁，买齐率以对应分支的实算为准。")
    return ""


def _same_setup(old, new, changes, *, goal_change=False, stock_change=False):
    # Older runs lack the quote and the actual opening/end constraints.
    if not old.get("level") or (old["level"] != old.get("max_level") and "upgrade_price" not in old):
        return False
    fixed = ("version", "mode", "ban_code", "picks", "level", "max_level", "target", "budget",
             "round_no", "deadline", "economy", "initial_free", "refresh_price", "allow_freeze",
             "purchase_limit", "offers", "empty_slots", "routes", "details", "purchase_prices",
             "rows", "taken", "elite", "owned", "owned_out_of_pool", "on_gain", "gain_effects",
             "deferred", "settlements", "level_requirements", "upgrade_price", "played", "missed_rows")
    if goal_change:
        # Gaining the first member can affect the next draw only if a second is required.
        fixed = tuple(k for k in fixed if k not in ("routes","gain_effects"))
    if stock_change:
        # Each run already matched its own exact inventory and legal routes.
        # Only those derived fields may vary. Keep all purchase terms fixed.
        fixed = tuple(k for k in fixed if k not in ("routes","rows","taken","details")) + ("targets","slots")
    if any(old.get(k) != new.get(k) for k in fixed):
        return False
    rounds = range(old["round_no"], old["deadline"] + 1)

    def unchanged(plan):
        ledger = plan.get("dry_route", [])
        if not ledger and plan.get("already_met") and plan.get("resume"):
            ledger = [dict(round_no=r,**plan.get("payments",{}).get(str(r),{})) for r in rounds]
        if [step["round_no"] for step in ledger] != list(rounds):
            return None
        result = {}
        for i, step in enumerate(ledger):
            r = step["round_no"]
            result[r,"收支"] = tuple(step.get(k,0) for k in ("due","late","spend","reserve"))
            result[r,"新发"] = plan["credits"].get(str(r))
            result[r,"新领免费手刷"] = plan.get("free_grants", {}).get(str(r),0)
            caps = plan.get("caps")
            result[r,"手刷上限"] = caps[i] if isinstance(caps,list) else caps
        for r, field, _, _ in changes:
            if field in ("额外","另给"):
                field = "新发"
            if (r, field) not in result:
                return None
            del result[r,field]
        return result
    return (base := unchanged(old)) is not None and base == unchanged(new)


def _unique_plan(condition, results):
    matches = [p for name,p in results if name == "plan_round_hunt"
               and (p.get("first") or p.get("already_met") and p.get("resume"))
               and _finish_matches(condition,p) and not _shared_price(condition,p)]
    if matches and all(p == matches[0] for p in matches[1:]):
        return matches[0]


def _income_pair(context, results):
    if len(context.get("另给待分",{})) != 1:
        return
    plans = [_unique_plan(c,results) for c in round_funding.variants(context)]
    r, = context["另给待分"]
    if all(plans) and _same_setup(*plans,[(r,"新发",None,None)]):
        return plans


def finish_table(context, results):
    """Fit both readings of the same grant into the brief, before a follow-up changes it."""
    if "原条件" in context:
        return finish_change(context,results)
    pair = _income_pair(context,results)
    if not pair:
        return
    r, = context["另给待分"]
    bought = bool(pair[0].get("resume"))
    details = [round_funding.last_slot(p) if bought else round_funding.partners(p) for p in pair]
    if not all(details) or details[0]["anchor"]!=details[1]["anchor"]:
        return
    anchor = details[0]["anchor"]
    rows = []
    for label,plan,detail in zip(("总额","增发"),pair,details):
        amount = str(plan["credits"][str(r)])+"块"
        if bought:
            cells = ["、".join(detail["buy"]) or "无",display_probability(plan["probability"])]
        else:
            cells = [row[-1] for row in detail["rows"]]
        rows.append([label,amount,*cells])
    if bought:
        note = (f"已买{anchor}。按两种收入分别看最后一格能买谁，只需买一位。"
                f"可买份数分别为{details[0]['copies']}和{details[1]['copies']}，购后共{details[0]['total']}份。")
        cols = ["可买搭档","买齐率"]
    else:
        note = f"先买{anchor}后，"
        note += "。".join("按"+row[0]+("可买"+"、".join(d["buy"]) if d["buy"] else "买不起搭档")
                         for row,d in zip(rows,details))+"。"
        cols = ["先买"+anchor,"先过轮"]
    return dict(income_options=True,rows=rows,round_no=r,headers=["口径","到账",*cols],note=note)


def _income_change(context, results):
    """Four real trials. Compare like with like on both axes."""
    before = _original(context)
    if before.get("另给待分",{}).keys() != context["另给待分"].keys():
        return
    current, old = _income_pair(context,results), _income_pair(before,results)
    if not current or not old:
        return
    r, = context["另给待分"]
    rows, notes = [], []
    for i,condition in enumerate(round_funding.variants(context)):
        change = finish_change(condition,results)
        if not change or len(_changes(_original(condition),condition)) != 1:
            return
        kind = ("当作总额","额外再发")[i]
        cash = "→".join(str(p["credits"][str(r)]) for p in (old[i],current[i]))
        chances = "→".join(row[3] for row in change["rows"])
        rows.append([kind,cash+"块",chances,change["delta"]])
        if change.get("note"):
            notes.append(kind+"时，"+change["note"])
    return dict(income_split=True,rows=rows,round_no=r,note="".join(notes))


def finish_change(context, results):
    """Compare the best policies of two observed runs, never two rounded labels."""
    if "原条件" not in context:
        return None
    if context.get("另给待分"):
        return _income_change(context, results)
    before = _original(context)
    changes = _changes(before, context)
    goal_change = "双人目标" in context["原条件"]
    occupied = round_stock.added(before,context) if "补位范围" in context["原条件"] else {}
    if not changes and not goal_change and not occupied:
        return None
    pair = [_unique_plan(c,results) for c in (before,context)]
    if (goal_change and not changes and not occupied and pair[1]
            and (alt := pair[1].get("other_goal")) and alt["routes"] == before["双人目标"]):
        # The tool solved this pair with identical input apart from routes.
        pair[0] = alt
    elif not all(pair) or not _same_setup(*pair,changes,goal_change=goal_change,stock_change=bool(occupied)):
        return None
    points = 100 * (pair[1]["probability"] - pair[0]["probability"])
    if points == 0:
        delta = "成功率不变" if goal_change else "买齐率不变"
    else:
        size = "不足0.01" if abs(points) < .01 else f"{abs(points):.2f}"
        delta = ("提高" if points > 0 else "降低") + size + "个百分点"
    rows = []
    for i, plan in enumerate(pair):
        labels = [round_funding.label(plan,r) if field == "额外" else
                  f"第{r}轮{field}{values[i]}" + ("块" if field == "新发" else "次")
                  for r,field,*values in changes]
        if goal_change:
            labels.append(round_duo.label(plan["routes"]))
        if occupied:
            labels.extend(f"{n}已占{plan['taken'].get(n,0)}份" for n in occupied)
        action = plan["best_first"] if plan["probability"] else ("无法达成" if goal_change else "无法买齐")
        if goal_change and action=="手刷":
            current = pair[1]
            free = current.get("resume",{}).get("free",current["initial_free"])
            action = "免费手刷" if free else "付费手刷"
        rows.append([("原条件","更改后")[i], "，".join(labels), action, display_probability(plan["probability"])])
    change = dict(rows=rows, delta=delta, points=points)
    if any(field in ("新发","额外") for _,field,*_ in changes) and (note := round_funding.added(pair)):
        change["note"] = note
    if occupied:
        change["note"] = ("队友买光" + "、".join(occupied) + "后，符合人数和库存条件的补法从"
                          f"{len(pair[0]['routes'])}组变为{len(pair[1]['routes'])}组。")
        old_slot,new_slot = map(round_funding.last_slot,pair)
        if old_slot and new_slot:
            change["note"] += (f"已买{new_slot['anchor']}，下轮可花{new_slot['funds']}块。"
                               f"可买搭档从{old_slot['copies']}/{old_slot['total']}变为{new_slot['copies']}/{new_slot['total']}。")
            if old_slot["buy"]==new_slot["buy"] and old_slot["copies"]==new_slot["copies"]:
                change["note"] += "能买的搭档没少，池子变小了。"
            elif lost := sorted(set(old_slot["buy"])-set(new_slot["buy"])):
                change["note"] += "少了能买的"+"、".join(lost)+"。"
    if goal_change:
        change["goal_change"] = True
        change["note"] = round_duo.switch_note(pair[1])
    return change


def _change_note(change):
    if change.get("income_split"):
        return f"第{change['round_no']}轮到账和最优买齐率，" + "。".join("，".join(row) for row in change["rows"])+"。"+change["note"]
    old, new = change["rows"]
    if change.get("goal_change"):
        return f"原目标{old[1]}，{old[2]}，{old[3]}。改成{new[1]}，{new[2]}，{new[3]}。改目标后{change['delta']}。" + change.get("note","")
    return (f"原条件{old[1]}，{old[2]}，买齐率{old[3]}。更改后{new[1]}，{new[2]}，"
            f"买齐率{new[3]}。按未舍入值比较，{change['delta']}。" + change.get("note",""))


def finish_note(results, context=None):
    context = context or {}
    if context.get("另给待分"):
        if len(context["另给待分"]) != 1:
            return "\n"+round_funding.guide(context)
        pair = _income_pair(context,results)
        change = finish_change(context,results)
        if pair is None or ("原条件" in context and not change):
            return "\n尚未核齐两种收入。" + round_funding.guide(context)
        r, = context["另给待分"]
        lines = []
        for plan in pair:
            actions = "、".join(a["action"]+display_probability(a["probability"]) for a in plan["first"])
            line = round_funding.label(plan,r)+"，"+actions+"。"
            if detail := round_funding.partners(plan):
                line += detail["note"] + "先买后的可选搭档为" + ("、".join(detail["buy"]) or "无") + "。"
            if slot := round_funding.last_slot(plan):
                line += slot["note"]
            lines.append(line)
        return "\n‘另给’口径未定。"+"".join(lines)+(_change_note(change) if change else "")+"逐格有放回，买走才扣库存。"
    for name, p in reversed(results):
        if name != "plan_round_hunt" or "routes" not in p:
            continue
        if not _finish_matches(context, p) or _shared_price(context, p):
            continue
        if p.get("next_choice"):
            return "\n"+round_choice.note(p)
        if p.get("paid_requirement"):
            return "\n"+round_paid_goal.note(p)
        if p.get("paid_strategy"):
            return "\n"+round_paid.note(p)
        if p.get("timing"):
            return "\n"+round_timing.note(p)
        if p.get("clear_choices"):
            return "\n"+round_clear_pair.note(p)
        if p.get("clear_decision"):
            return "\n"+round_clear.note(p)
        if p.get("sale_options"):
            return "\n"+round_spares.note(p)
        if p.get("sale_strategy"):
            return "\n"+round_sale.note(p)
        if p.get("merge_decision"):
            return "\n"+round_merge.note(p)
        if p.get("promotion"):
            receipt = context.get("碰精实购")
            return "\n"+(round_claim.describe(receipt) if receipt else "")+round_gift.note(p)
        if p.get("route_strategy"):
            return "\n"+round_value.note(p)
        if p.get("occupancy_limit"):
            return "\n"+round_share.note(p)
        if p.get("spend_limit"):
            return "\n"+round_spend.note(p)
        if p.get("resume"):
            marked = report_plan(context,p)
            change = finish_change(context,results)
            if remaining := round_funding.remaining_note(marked):
                return "\n"+(_change_note(change) if change else "")+remaining+round_funding.option_note(p)
            return ("\n" + (_change_note(change) if change else "") + round_duo.search_note(marked)
                    + round_pairs.played_note(marked) + round_funding.option_note(p)
                    + ("。" + slot["note"] if (slot := round_funding.last_slot(p)) else ""))
        if funding := round_duo.funding_table(p):
            return "\n" + funding[2] + ("原条件下，" + p["reason"] if not p.get("feasible") else "")
        if detail := round_funding.option_note(p):
            return "\n" + detail
        if p.get("feasible") is False:
            return "\n" + p["reason"] + "先说明硬性条件的缺口，补足该缺口仍须另算买人费用。"
        if failures := round_stock.no_routes(p):
            reasons = "。".join(f"{names}买齐率为{chance}，{reason}" for names,reason,chance in failures)
            if p.get("targets"):
                return "\n" + reasons + "。保留现有阵容，只在空位补人，同时满足各项人数要求。"
            return "\n" + reasons + "。按原组合判断，买到一部分不能算整组成功。"
        if not p.get("routes") or not p.get("first"):
            continue
        p = report_plan(context,p)
        facts = []
        if context.get("双人目标"):
            facts.extend([round_duo.label(context["双人目标"]),round_duo.payment(p),round_duo.first_gap(p),round_duo.buy_lock_note(p)])
            if windows := round_duo.windows(p):
                facts.append("前面一直未出目标，首次命中后按这一排行动。"
                             + "。".join(f"{at}，来{seen}，{move}，此后成功率{chance}" for at,seen,move,chance in windows))
            facts = [v for v in facts if v]
        if stock := round_stock.note(p):
            facts.append(stock)
        if fresh := round_stock.opening_partners(p):
            rows,note = fresh
            facts.append("最后一格。" + "。".join(f"{names}，{price}，共{count}，看到{seen}，{state}"
                                              for names,price,count,seen,state in rows) + "。" + note)
        if first := round_stock.lineup_rows(p):
            rows,description = first
            choices = []
            for seen,left,buy,wait,move in rows:
                paid = left if buy=="—" else f"买后{left}，买齐率{buy}"
                choices.append(f"只来{seen}，{paid}，先{wait}，建议{move}")
            facts.append(description + "。".join(choices))
        if pair := round_stock.together_rows(p):
            rows, note = pair
            if p.get("_show_together"):
                facts.append(note + "。".join(
                    f"{names}同排，先买前者{a}，先买后者{b}，先不买选{wait}，建议{choice}"
                    for names,a,b,wait,choice in rows))
            elif context.get("首次同排") == "手刷" and not p["next_row"]["manual"]:
                facts.append("最优首步为过轮。同排表是自然开店后的条件，不能当作本轮手刷。")
        if goals := p.get("level_requirements"):
            facts.append(round_levels.describe(goals))
        if gap := p.get("payment_gap"):
            facts.append(gap)
        if search := round_duo.search_note(p):
            facts.append(search)
        if payments := round_duo.payment_breakdown(p):
            facts.append(payments[2] + "。只比较截止轮以前买齐两人。先付不够时不能提前用后领的钱")
        for plan in (p, p.get("without_freeze"), p.get("if_third_allowed")):
            if not plan:
                continue
            scope = ("限买三张" if plan is p.get("if_third_allowed") else
                     "禁锁" if plan is p.get("without_freeze") else
                     ("可锁" if p.get("allow_freeze") else "禁锁") + f"、全程累计限买{p['purchase_limit']}张")
            facts.append(scope + "，" + "、".join(
                a["action"] + display_probability(a["probability"]) for a in plan["first"]))
        for action in p["first"]:
            if inventory := action.get("stock_after_buy"):
                left = "、".join(f"{level}本剩{count}份" for level,count in inventory.items())
                facts.append(f"首步{action['action']}后按本数看总库存，{left}")
        if opening_comparison(p):
            rows, ties = opening_steps(p)
            facts.append("按主条件逐行看首步到下次见牌的操作，不能跨行拼接。" + "。".join(
                f"{steps}，余{left}，{after}，按时买齐率{odds}" for steps, left, after, odds in rows) + "。" + ties)
        if bonus := opening_guarantees(p):
            facts.append(bonus)
        if branch := first_draw_note(p):
            facts.append(branch)
        if summary := round_pairs.summary(p):
            facts.append(summary)
            for option in (p,p.get("if_third_allowed",{})):
                if joint := round_pairs.joint_rows(option):
                    title, rows, note = joint
                    if option is not p and (alone := first_draw_note(option)):
                        facts.append(f"单独放宽到{option['purchase_limit']}张，" + alone)
                    facts.append(title + "。" + note + "。".join(
                        f"{seen}，{action}，买齐率{value}" for seen,action,value in rows))
        if partners := pending_partner(p):
            facts.append(partners + "比较首步时看还要找谁。买走一张只扣那名干员的库存")
            if p.get("allow_freeze"):
                facts.append("另一人若还在锁住的原排，付得起就可直接买，无需再刷出")
        if p.get("_funding_label"):
            facts.append(p["_funding_label"])
        if detail := round_funding.partners(p):
            facts.append(detail["note"] + "。".join(f"{a}后，可选搭档为" + ("、".join(detail[key]) or "无")
                                                   for (a,_,_),key in zip(detail["rows"],("buy","pass"))))
        if formula := partner_note(p) or _purchase_formula(p):
            facts.append(formula)
        if p.get("economy") == "普通":
            facts.append("普通经济余钱清零，买下的牌保留，可跨轮分别付款")
            if len(p["dry_route"]) > 1:
                now, nxt = p["dry_route"][:2]
                facts.append(f"空排走法本轮结余{now['closing']}块清零。第{nxt['round_no']}轮开局{nxt['opening']}块来自新发")
        elif p.get("economy") in ("利滚利","只结转"):
            facts.append("利滚利须余钱满5才加1，只结转则无利息。先留足下一轮的先付款，再领后发款。"
                         "若本轮有目标但买入分支不可行，核对提前花钱后能否付下一笔")
        if change := finish_change(context,results):
            facts.append(_change_note(change))
        elif context.get("原条件"):
            facts.append("尚未核实同一局面下两组唯一结果。按原条件和更改后各重算一次再报差，不能拿两种首步作差")
        elif len(p["first"]) == 2 and not (context.get("双人目标") and round_duo.first_gap(p)):
            one, two = p["first"]
            delta = abs(one["probability"] - two["probability"])
            facts.append(f"两种首步按未舍入原值相差{delta*100:.2f}个百分点")
        if p.get("allow_freeze"):
            facts.append("锁整排保留全部未售牌，只补空格和已售格。锁住后没有整排新牌，别把锁和不锁两条路线拼起来")
        for source, effect in p.get("gain_effects", {}).items():
            if family := effect.get("covenant"):
                facts.append(f"获得{source}后，下一排已有{family}就不变，否则仅在可补格保底一次。不能全按普通格解释")
        for mode, scenario in (("可锁" if p.get("allow_freeze") else "禁锁", p), ("禁锁", p.get("without_freeze") or {})):
            if "ordinary_only" in scenario:
                facts.append(f"{mode}且关闭获得时刷新效果才是{display_probability(scenario['ordinary_only'])}")
        if context.get("比较锁店"):
            facts.append("两种锁店规则各给首步和概率，不只报禁锁下的做法")
        if len(p["first"]) == 1:
            facts.append("只有一个合法首步，不列题设不允许的动作")
        if isinstance(p.get("caps"),list):
            facts.append(f"从本轮起手刷次数上限依次为{p['caps']}，含免费。0次的轮次不能刷")
        wallet = "、".join([f"{r}轮新发{v}" for r,v in p.get("credits", {}).items()]
                          + [f"{r}轮新领{v}次免费手刷" for r,v in p.get("free_grants", {}).items()])
        prices = "、".join(f"{op}{info['price']}块" for op,info in p["details"].items())
        return (f"\n按同一组比较，{p['round_no']}轮现有{p['budget']}，{wallet}。买价{prices}。"
                + "。".join(f.rstrip("。") for f in facts)
                + "。逐格有放回，购买才扣份数。只固定第一次动作，没出新目标才照空排路线走。"
                  "只说玩家要比较的首步、概率差和关键操作。勿推断未比较的操作必输，勿罗列程序字段或自行延长期限。"
                  "比较前后条件时用未舍入原值求百分点差。动作表优先选新条件，原条件另标。购买扣池与卖回池须分清。"
                  "普通独立格至少一次命中按 1−(1−目标剩余份数/抽取前池总数)^格数 检查。"
                  "只有玩家要求比较或未限定张数时，才说明放宽上限是否翻转首步及两组概率。")
    return ""


def finish_review(context, results, answer):
    if not context.get("跨轮组合"):
        return ""
    plans = [p for name,p in results if name == "plan_round_hunt" and "routes" in p]
    if not plans:
        return ""
    ratio = r"1[−-]C[(（]\d+[,，]\d+[)）][/÷]C[(（]\d+[,，]\d+[)）]"
    if (re.search(r"(?<!不是)(?<!并非)(?<!而非)(?:不放回|无放回|逐格扣(?:除)?库存)", answer)
            or re.search(ratio, re.sub(r"\s+", "", answer))):
        return "请核对抽取口径。普通店按剩余份数逐格有放回，实际购买才扣库存。不要补未查过的阶数或盟约。"
    if (price := context.get("指定买价")) and all(p.get("purchase_prices") != price for p in plans):
        return f"核对题设买价{price}，其他人按常规价。"
    plans = [p for p in plans if _finish_matches(context, p)]
    if issue := round_funding.review(context,plans,answer):
        return issue
    if len(plans) == 1:
        if context.get("双人目标") and (issue := round_duo.review(plans[0],answer)):
            return issue
        if issue := round_pairs.review(plans[0],answer):
            return issue
        if round_stock.partial_claim(plans[0],answer):
            return "请核对原定买齐目标。" + finish_note(results,context)
        if (branch := first_draw_note(plans[0])) and re.search(
                r"(?<!不要)(?<!不能)(?<!不是)(?:遇到|看到|见到|刷到|出了?)(?:任一|任意一[个张]?)?目标(?:都|就)买",answer):
            return f"注意多目标后续并非见到就买。{branch}只说实际有依据的分支。"
        if advice := (_stale_denominator(plans[0], answer) or _partner_conflict(plans[0], answer)
                      or _resale_conflict(plans[0], answer)):
            return advice
    if (change := finish_change(context,results)) and not change.get("income_split"):
        clauses = re.split(r"[。！？\n]",re.sub(r"[ \t]+","",answer))
        if change.get("goal_change") and plans:
            moves = [a["action"] for a in plans[0]["first"]]
            if len(moves)==2:
                clauses = [s for s in clauses if not all(move in s for move in moves)]
        claimed = re.findall(r"(提高|提升|增加|降低|下降|减少|多了|少了)了?约?(\d+(?:\.\d+)?)个百分点", "。".join(clauses))
        if len(claimed) == 1:
            verb, amount = claimed[0]
            points = change["points"]
            sign = 1 if verb in ("提高","提升","增加","多了") else -1
            digits = len(amount.partition(".")[2])
            if sign * points < 0 or abs(float(amount) - abs(points)) > 0.5 * 10 ** -digits + 1e-10:
                return _change_note(change) + "核对百分点的方向和数值，别用同一条件的两种首步相减。"
    if context.get("比较锁店") and not any(p.get("without_freeze") for p in plans):
        return "玩家还要比较可锁的做法。用相同起手和收入，allow_freeze=true会同时计算两种，分别报最优首步、几率。"
    if plans and all(p.get("economy") == "普通" for p in plans) and re.search(
            r"(?<!不能)(?<!不会)(?<!别)(?<!不要)(?<!不是)(?:余额|余钱|剩钱|[留剩余]下?\d+块)(?:会|能|可)?(?:不清零|结转到|带到下|带进第|带入第)", answer):
        return "普通经济轮末清零。请核对锁住的是牌，剩余资金不会带到下一轮。"
    if plans and re.search(r"锁店只会?保留(?:未售|未买)?目标",answer):
        return "锁整排时保留所有没卖出的牌，包括无关牌。下轮只补已售格和空格。"
    if plans and re.search(r"(?<!不是)(?<!不能)(?<!不要)能锁就锁", answer):
        return "可以锁只表示有这个选择。逐一对照首步和未命中的动作，不要建议无条件锁店。"
    if plans and all(_shared_price(context, p) for p in plans):
        prices = plans[-1]["purchase_prices"]
        return f"核对买价范围。你给了相同的覆盖价{prices}，题中是否只改了眼前那人？只给明确指定者填purchase_prices，其他沿用常规价。"
    return ""


def _commitments(clause):
    """Return separate, explicitly dated obligations for the writer to check."""
    step = {}
    head = re.split(r"下(?:一)?轮|这轮|现在|[。！？?]", clause)[0]
    if re.search("假如|如果|要是|可能|最多|还是|任选|随机|或者|不再|不用|不必", head):
        return step
    patterns = {
        "opening_level": r"(?:自然开店|开门|开局|开店)(?:就|已|要|得|是|上|到|必须)*([1-6一二三四五六])本",
        "rolls": r"(?:还得|要|必须|得|需要|务必)(?:先)?(?:手)?刷" + _COUNT + "[排次]",
        "spend": r"(?:再花|另花|并花|还得买|另付|得买|再付)" + _COUNT + "[块元金]",
        "reserve": r"(?:最后|轮末|结束时|结束前|末尾)(?:还|必须|至少|要|得)*留(?:足|下)?" + _COUNT + r"[块元金](?!买|给|用)",
    }
    for key, pattern in patterns.items():
        matches = list(re.finditer(pattern, head))
        if len(matches) == 1:
            step[key] = _number(matches[0][1])
    return step


def _caps_and_pool(origin, text, dates):
    if not origin.get("核对买到机会"):
        return
    if re.search(r"手刷(?:最多|至多|上限)|手刷.{0,6}(?:最多|至多)|(?:不许|没法)手刷|(?:最多|至多|只能?|限|不|禁|不能|不再)(?:手)?刷|(?:刷|看)[0-9一二三四五六七八九十两]+(?:排|次)(?!免费|够|才|就能)", text):
        origin["有手刷限制线索"] = True
    allow = re.search(r"(?<!不)(?:可以|允许|能一直|可)锁(?:店|整排)?", text)
    deny = re.search(r"(?<!能)(?<!可)(?:禁止锁|禁锁|不(?:许|让|能|可|准|允许)锁|不锁)(?:店|整排)?", text)
    if deny and (re.search(r"同样算|对比|再算|也算|比较|分别算|顺便", text)
                 or allow and re.search(r"差多少|差几|还是|分别|哪种|两种",text)):
        origin["比较锁店"] = True
        origin["allow_freeze"] = True
    elif (deny and not re.search(r"如果|假如|要是|假设|没说|没有说", text[max(0,deny.start()-5):deny.start()])
          and re.match(r"(?:了|牌)?(?:[，,、。！]|$)", text[deny.end():])):
        origin.pop("比较锁店", None)
        origin["allow_freeze"] = False
    elif allow and re.match(r"了?(?:[，,、。！]|$)", text[allow.end():]):
        origin.pop("比较锁店", None)
        origin["allow_freeze"] = True
    if match := current_bans():
        origin["ban_code"] = match.code
    else:
        codes = set(re.findall(r"(?<![A-Za-z])([A-Z]{4})(?![A-Za-z])", text))
        if len(codes) == 1:
            try:
                origin["ban_code"] = decode(codes.pop()).code
            except ValueError:
                pass
        elif codes:
            origin.pop("ban_code", None)
    if re.search(r"(?:两轮都?(?:不许|不准|没法|禁止|不能|不)|(?:均|都)(?:不许|不准))手刷(?!吗|么|还是|[？?])",text):
        origin["禁手刷"] = True
        origin.pop("手刷上限", None)
        origin.pop("每轮上限", None)
    elif re.search(r"(?<!能)(?:不能|禁止)手刷(?=[，,、。！]|$)", text) and not re.search(
            r"(?:轮|回合)(?:不能|禁止)手刷|(?:本轮|这轮|下轮).{0,4}不能手刷|"
            r"(?:本轮|这轮|下(?:一)?轮|第?[一二三四五六七八九十\d]+轮)[^。！？?]{0,40}"
            r"(?:[发给领]|总收入|总共只有)[^。！？?]{0,22}[，,、](?:我|也)?(?:不能|禁止)手刷", text):
        origin["禁手刷"] = True
    if origin.get("跨轮组合"):
        # Keep relative limits across follow-ups that only change a free refresh.
        # Don't promote "this round" to a ban on every round.
        start = origin["round_no"]
        every = re.search(r"每轮(?:(?:最多|至多|只能?|限)手刷|手刷(?:上限|最多|至多))" + _COUNT
                          + r"次(?=[，,、。！]|$)", text)
        if every:
            origin.pop("禁手刷", None)
            origin.pop("手刷上限", None)
            origin["每轮上限"] = _number(every[1])
        both = re.search(r"两轮(?:每轮|都|各)(?:最多|至多|只能?|限|能)手刷" + _COUNT
                         + r"次(?=[，,、。！]|$)", text)
        if both and start < 15:
            origin.pop("禁手刷", None)
            origin.setdefault("手刷上限", {}).update(dict.fromkeys((start, start+1), _number(both[1])))
        pair = re.search(r"手刷(?:(?:次数)?上限(?:为|是)?)?[，,、]?(?:本轮|这轮)(?:最多|至多)?" + _COUNT
                         + r"次[，,、]?下(?:一)?轮(?:最多|至多)?" + _COUNT + r"次(?=[，,、。！]|$)", text)
        if pair and start < 15:
            origin.pop("禁手刷", None)
            origin["手刷上限"] = {**origin.get("手刷上限", {}), start:_number(pair[1]), start+1:_number(pair[2])}
        # Scope a trailing restriction to the named round, never to a different
        # relative date sharing its sentence or to a question about permission.
        events = [(d.end(), _number(d[1])) for d in dates]
        events.extend((d.end(), start+1) for d in _NEXT.finditer(text))
        for pos, r in events:
            if not start <= r <= 15:
                continue
            # A wallet mentioned before the roll allowance is not itself an allowance.
            dated = re.match(r"(?:在(?:正常|基础)收入(?:之?外|之?上|以外)[，,、]?)?"
                             r"(?:额外|另外|另|只|总共|一共)?(?:有|给|发|领|加)" + _COUNT + r"[块元金][、，,]?(?:也)?"
                             r"(?:(不能|没法|不许|不准|不)手刷|(?:能|最多|至多)手刷" + _COUNT
                             + r"次)(?=[，,、。！]|$)", text[pos:])
            if dated:
                if r > start and origin.get("economy") == "普通" and dated[0].startswith("有"):
                    origin.setdefault("题设未来到账", {})[r] = _number(dated[1])
                origin.setdefault("手刷上限", {})[r] = 0 if dated[2] else _number(dated[3])
                origin["有手刷限制线索"] = True
            if not _INCOME.match(text, pos):
                continue
            clause = re.split(r"本轮|这轮|下(?:一)?轮|第?[一二三四五六七八九十\d]+轮|[。！？?]", text[pos:pos+64], 1)[0]
            if (re.search(r"[，,、](?:我|也|都)?(?:不准|不许|不能|禁止|不再|不)手刷(?=[，,、]|$)", clause)
                    and not re.match(r"[？?]", text[pos+len(clause):])):
                origin.setdefault("手刷上限", {})[r] = 0
                origin["有手刷限制线索"] = True
        for hint in re.finditer(r"(本轮|这轮|下(?:一)?轮)(?:我|现在|也|改成|改为|，|,)*"
                                r"(?:不许|不准|没法|禁止|不能|不再|不)手刷(?!吗|么|[？?]|还是|的话)",text):
            r = start + int(hint[1].startswith("下"))
            if r <= 15:
                origin.setdefault("手刷上限", {})[r] = 0
                origin["有手刷限制线索"] = True
        for hint in re.finditer(r"(本轮|这轮|下(?:一)?轮)(?:(?!下轮|下一轮|这轮|本轮|第.{1,3}轮|每轮|两轮|各)[^。！？?]){0,23}?"
                                r"手刷(?:上限|最多|至多)(?:为|是)?" + _COUNT + r"次(?!吗|么|[？?]|还是)",text):
            r = start + int(hint[1].startswith("下"))
            if r <= 15:
                limits = origin.setdefault("手刷上限", {})
                if origin.pop("禁手刷",False) and origin.get("次轮"):
                    limits.update({start:0,start+1:0})
                limits[r] = _number(hint[2])
                origin["有手刷限制线索"] = True
        # A later permission can supersede a previous prohibition for one round only.
        for limit in re.finditer(r"(下(?:一)?轮|这轮|本轮|第(\d{1,2})轮)"
                                 r"(?:改成|改为|现在|也|允许|能|可以|准我|最多|至多|只许|只|，|,){1,5}"
                                 r"手刷" + _COUNT + r"次(?!吗|么|还是|[？?])",text):
            start = origin["round_no"]
            r = int(limit[2]) if limit[2] else start + int(limit[1].startswith("下"))
            if not start <= r <= 15:
                continue
            caps = origin.setdefault("手刷上限", {})
            if origin.pop("禁手刷",False) and origin.get("次轮"):
                caps.update({start:0,start+1:0})
            caps[r] = _number(limit[3])
            origin["有手刷限制线索"] = True
    for i, date in enumerate(dates):
        r = _number(date[1])
        if r < origin["round_no"]:
            continue
        clause = text[date.end():dates[i+1].start() if i+1<len(dates) else len(text)]
        if cap := re.match(r"[，,、]?(?:我)?(?:最多|至多|只|仅能)(?:手)?刷" + _COUNT + r"[次排](?!吗|么|还是|[？?])", clause):
            origin.setdefault("手刷上限", {})[r] = _number(cap[1])
        elif re.match(r"[，,、]?(?:我|现在|也|都|改成)*(?:不再|不能|不|禁止)手刷(?!吗|么|还是|[？?])", clause):
            origin.setdefault("手刷上限", {})[r] = 0


def _hunt_matches(plan, origin):
    if not plan or plan.get("error"):
        return False
    if origin.get("跨轮组合") and "routes" not in plan:
        return False
    if origin.get("ban_code") and plan.get("ban_code") != origin["ban_code"]:
        return False
    if "allow_freeze" in origin and plan.get("allow_freeze") != origin["allow_freeze"]:
        return False
    caps = plan.get("caps")
    if origin.get("禁手刷") and caps != 0 and not (isinstance(caps,list) and caps and not any(caps)):
        return False
    if not origin.get("有手刷限制线索") and not origin.get("手刷上限") and not origin.get("禁手刷"):
        if caps is not None or (origin.get("allow_freeze") is None and plan.get("allow_freeze") is False):
            return False
    limits = origin.get("手刷上限", {})
    if "每轮上限" in origin:
        start = plan.get("round_no", origin["round_no"])
        end = plan.get("deadline", start)
        limits = {r:limits.get(r, origin["每轮上限"]) for r in range(start, end+1)}
    for r, n in limits.items():
        idx = r - plan.get("round_no", 0)
        if (caps[idx] if isinstance(caps,list) and 0 <= idx < len(caps) else caps) != n:
            return False
    return True


_INCOME = re.compile(
    r"[，,、]?(?:开店|起手)?(?:实际(?:上)?|其实)?(?:"
    r"(?:总收入|收入总数|总数)(?:(?:由|从)[\d一二三四五六七八九十两]+[块元金]?)?(?:改成|改到|改为|为|是|只有|有)?|"
    r"(?:总共|一共|共|只|能|改成|改为|改)?(?:发|给|领|拿到)|"
    r"(?:总共|一共)只有)" + _COUNT + r"[块元金](?!吗|么|还是|或|[？?])")


def _purchase_limit(origin, text):
    """Count a stated whole-plan ceiling, never limits on a particular row or turn."""
    quantity = r"([1-4一二两三四])(?:张|人|名)(?!同名|相同|相异|一阶|二阶|三阶|四阶)"
    cap = re.compile(r"(?:最多(?:就)?(?:只能|能|可)?买|只能买|限买|购买上限(?:改为|为|是)?)" + quantity)
    changed = re.compile(r"(?:允许|可以|能|准许)多买[一1](?:张|人|名)(?=转|改|换|了|[，,。！]|$)")
    updates = []
    for clause in re.split(r"[，,、。；;！]", text):
        match = cap.search(clause) or changed.search(clause)
        if not match:
            continue
        if re.search(r"(?:每|本|这|下|一|单|第.{1,3})(?:一)?(?:轮|排|回合)|同一人|每人|每张|每位|每个|同名|每家|块|手头|眼前|这点钱|预算|本排", clause):
            continue
        if re.search(r"不是|能不能|可不可以|吗|么|还是|假如|如果|要是|不允许|不能多买|不再|取消|[？?]",clause):
            continue
        if match.re is cap:
            updates.append(_number(match[1]))
        elif origin.get("purchase_limit") and origin["purchase_limit"] < 4:
            updates.append(origin["purchase_limit"] + 1)
    comparison = re.search(r"[一二两三四1-4][张人](?:和|或|还是|与|、)[一二两三四1-4][张人]|"
                           r"(?:对比|分别算|两种).{0,8}(?:多买|上限|限买)",text)
    if len(updates) > 1 or comparison:
        origin.pop("purchase_limit", None)
    elif updates:
        origin["purchase_limit"] = updates[0]
    elif re.search(r"(?:取消|去掉|不再|解除)(?:购买|买人|买牌|全程)?(?:上限|限买|限制)|不限张数", text):
        origin.pop("purchase_limit", None)


def _group_credits(origin, text, dates):
    """Track stated total pay. An extra reward is not a replacement income."""
    start = origin["round_no"]
    events = [(d.end(), _number(d[1])) for d in dates]
    events.extend((d.end(),start+1) for d in _NEXT.finditer(text))
    round_funding.read(origin,text,events,_number,_INCOME)
    for pos, r in sorted(events):
        if not start < r <= 15:
            continue
        if re.match(r"(?:改成|改为)?(?:不再|不|没有)(?:额外|再)?(?:发|送|给|领|新发)(?:任何|一[次排])?免费(?:手)?刷(?!吗|么|[？?])",text[pos:]):
            origin.setdefault("题设新领免费次数", {})[r] = 0
        if re.match(r"(?:准我|允许|最多|能)手刷" + _COUNT + r"次[，,、]无免费(?:手?刷)?(?=[，,。！]|$)",text[pos:]):
            origin.setdefault("题设新领免费次数", {})[r] = 0


_PAY_THEN_COLLECT = re.compile(
    r"(?:^|[，,、]|必须|需要|改成|改为|起手|开头|开店|还得)先(?:交|付|支付|缴)" + _COUNT
    + r"[块金元]?[，,、]?(?:交完|付完|支付后|之后|后)?(?:才能|才可|才|能|可以|可)?再?领(?:到|取)?"
    + _COUNT + r"[块金元]?(?=[，,、。；;！]|$)")
_KEEP_CASH = re.compile(r"(?:必须|至少|还要|还得|要|得)?留(?:下|足)?" + _COUNT + r"[块金元](?=[，,、。；;！]|$)")
_BASE_PAY = re.compile(r"^(?:[，,、]|开门|开店|起手|改成|改为)*(?:(?:没有|无|不发)(?:新发的?)?基础(?:收入|资金)|"
                       r"基础(?:收入|资金)(?:为|是|只有|改成|改为)?" + _COUNT
                       + r"[块元金]?|另发[零0][块元金])(?=[，,、。；;！]|$)")
_UNCERTAIN_CASH = re.compile(r"如果|假如|要是|假设|若|可能|还是|或者|随机|是否|对比|分别算")


def _cash_timing(origin, text, dates):
    """Extract fixed cash obligations only within one explicit round at a time."""
    start = origin["round_no"]
    terms = origin.get("逐轮收支", {})
    # A paired reserve covers both rounds even when a roll limit intervenes.
    both = re.search(r"两轮(?:各[^。！？?，,、]{1,14}[，,、])?(?:各|都|每轮)" + _KEEP_CASH.pattern, text)
    if both and start < 15 and not _UNCERTAIN_CASH.search(text[max(0, both.start()-5):both.start()]):
        for r in (start, start + 1):
            terms.setdefault(r, {})["reserve"] = _number(both[1])
    events = [(m.start(), m.end(), _number(m[1])) for m in dates]
    events.extend((m.start(), m.end(), start+1) for m in _NEXT.finditer(text))
    events.extend((m.start(), m.end(), start) for m in re.finditer(r"本轮|这轮", text))
    events.sort()
    round_levels.read(origin, text, events, _number)
    for i, (left, pos, r) in enumerate(events):
        if not start <= r <= 15:
            continue
        end = events[i+1][0] if i+1 < len(events) else len(text)
        # A final question about buying the pair does not qualify a preceding fact.
        clause = re.split(r"[。！；;]|[，,](?=能买|还能|可否|可以|怎么|买齐)", text[pos:end], maxsplit=1)[0]
        prefix = re.split(r"[。！？?；;]", text[max(0, left-5):left])[-1]
        if _UNCERTAIN_CASH.search(prefix + clause) or re.search(r"[？?]|(?:吗|么|呢)$", clause):
            continue
        step = dict(terms.get(r, {}))
        if r > start and (base := _BASE_PAY.match(clause)):
            step["income"] = _number(base[1]) if base[1] else 0
            origin.get("题设未来到账", {}).pop(r, None)
        elif _INCOME.match(clause) or re.match(r"基础(?:收入|资金)", clause):
            step.pop("income", None)
        if re.search(r"(?:不用|无需|不必|不再)先(?:付|交)", clause):
            step.pop("due", None)
            step.pop("late", None)
        elif len(found := list(_PAY_THEN_COLLECT.finditer(clause))) == 1:
            step.update(due=_number(found[0][1]), late=_number(found[0][2]))
        if re.search(r"(?:不用|无需|不必|不再)留", clause):
            if "reserve" in step:
                step["reserve"] = 0
        elif keep := re.search(r"(?:最后|轮末|结束时|结束前|末尾|必须|改成|改为|至少|^(?:[，,、])?(?=(?:还要|要|得)留))" + _KEEP_CASH.pattern, clause):
            step["reserve"] = _number(keep[1])
        if step:
            terms[r] = step
        else:
            terms.pop(r, None)
    if terms:
        origin["逐轮收支"] = terms
    else:
        origin.pop("逐轮收支", None)


def _named_price(origin, text):
    """Only exact operator names in a definite, single-person price correction."""
    if last := origin.get("指定买价"):
        name = next(iter(last))
        reset = re.search(r"(?:^|[，,。]|这次|全部|都|" + re.escape(name)
                          + r")(?:改回|恢复|按|也是|仍是)(?:常规|正常|普通|原)价",text)
        if reset or re.search(re.escape(name) + r"(?:现在|也|的买价)?(?:改成|改为|调整到)", text):
            origin.pop("指定买价")
            origin.pop("单独报价", None)
    quote = re.search(r"只有([\u3400-\u9fff·]{1,10})改(?:成|为)" + _COUNT + r"[块元金]一张(?=[，,。！]|$)",text)
    if not quote:
        quote = re.search(r"只有([\u3400-\u9fff·]{1,10})在(?:店|商店|本排)[，,、]?(?:售价|买价)"
                          r"(?:按题设|为|是)?" + _COUNT + r"[块元金](?=[，,。！]|$)",text)
    if (quote and _number(quote[2]) <= 60 and not re.search(r"如果|假设|假如|是否|要是|还是",text[:quote.start()])
            and any(row["name"] == quote[1] for row in snapshot(VERSION)["operators"])):
        origin["指定买价"] = {quote[1]:_number(quote[2])}
        origin["单独报价"] = True


_CHANGE_QUESTION = re.compile(
    r"(?:提高|提升|增加|减少|降低|下降|多|少|差|变化)了?(?:多少(?!块|钱|次|人|个搭配|种|张|排|格)|几(?:个)?百分点)|"
    r"(?:多|少|高|低)了?几(?:个)?点|(?:概率|买齐率)会变吗|多(?:了|买到)哪几(?:组|种)")
_CHANGE_FIELDS = ("题设未来到账","额外收入","另给待分", "题设新领免费次数", "手刷上限", "每轮上限", "禁手刷")


def _limited_turns(origin):
    start = origin["round_no"]
    if origin.get("禁手刷"):
        return {start:0, start+1:0}
    limits = origin.get("手刷上限", {})
    if "每轮上限" in origin:
        return {start:origin["每轮上限"], start+1:origin["每轮上限"], **limits}
    return limits


def _changes(before, after):
    """Only compare replacements. Missing instructions are not zeroes."""
    changes = []
    for label, key in (("新发","题设未来到账"), ("额外","额外收入"), ("另给","另给待分"),
                       ("新领免费手刷","题设新领免费次数"), ("手刷上限","手刷上限")):
        old, new = ((_limited_turns(p) if key == "手刷上限" else p.get(key, {})) for p in (before,after))
        # A new clarification, e.g. "no free roll", is not proof of a change.
        # Unpaired values must still agree in both actual trials.
        changes.extend((r, label, old[r], new[r]) for r in sorted(old.keys() & new.keys()) if old[r] != new[r])
    return changes


def _original(context):
    if "双人目标" in context["原条件"]:
        return {**{k:v for k,v in context.items() if k!="原条件"}, **context["原条件"]}
    return {**{k:v for k,v in context.items() if k not in (*_CHANGE_FIELDS,"原条件")}, **context["原条件"]}


def anchors(question, previous=()):
    if timing := round_timing_context.follow(question,previous,_plan_anchors,_number):
        return timing
    if clear := round_clear_context.follow(question,previous,_plan_anchors,_number):
        return clear
    if sale := round_sale_context.follow(question,previous,_plan_anchors,_number):
        return sale
    if merge := round_merge.follow(question,previous,_plan_anchors,_number):
        return merge
    if gift := round_gift.follow(question,previous,_plan_anchors,_number):
        return gift
    if scored := round_value.follow(question,previous,_plan_anchors):
        return scored
    if share := round_share.follow(question,previous,_plan_anchors,_number):
        return share
    if spend := round_spend.follow(question,previous,_plan_anchors):
        return spend
    return _plan_anchors(question,previous)


def _plan_anchors(question, previous):
    question, options = round_funding.split_options(question, _number)
    previous = tuple(part for q in previous if (part := round_funding.split_options(q, _number)[0]))
    if not options and previous and (current := re.fullmatch(r"(?:那)?现在(?:如果)?(.+)",question.strip())):
        rest,choice = round_funding.split_options("下轮"+current[1],_number)
        if choice and not rest:
            observed = round_pairs.board_follow("",previous,choice,_anchors,_number)
            if observed and observed.get("末轮空排"):
                return observed
    if not options and (fresh := round_pairs.next_opening(question,previous,_anchors,_number)):
        return fresh
    if observed := round_pairs.board_follow(question,previous,options,_anchors,_number):
        return observed
    if observed := round_pairs.follow_played(question,previous,_anchors,_number):
        if options and observed.get("跨轮组合") and observed["round_no"]<15:
            observed["次轮对照"] = options
        return observed
    # A switch with an unreadable observation in front of it cannot safely
    # restart from the opening shop. Leave the missing facts to the player.
    if previous and (round_duo.goal_switch(question) or round_duo.switch_with_action(question)):
        return {}
    origin = _anchors(question, previous)
    if origin.get("跨轮组合") and round_duo.funding_request(origin,question):
        origin["补钱时点"] = True
        return origin
    if (options and origin.get("跨轮组合") and origin["round_no"]<15
            and not re.search(r"新一局|换局|重开|新局",question)):
        origin["次轮对照"] = options
        return origin
    if (origin.get("补位范围") and not origin["补位范围"]["offers"]
            and (focus := round_stock.together_question(question))):
        origin["首次同排"] = focus
    if previous and origin.get("双人目标") and re.search("改|照旧|其他不变|任意?一|都要",question):
        before = _anchors(previous[-1],previous[:-1])
        if (before.get("双人目标") and before["双人目标"] != origin["双人目标"]
                and set().union(*before["双人目标"]) == set().union(*origin["双人目标"])
                and {**before,"双人目标":origin["双人目标"]} == origin):
            origin["原条件"] = {k:before[k] for k in (*_CHANGE_FIELDS,"双人目标") if k in before}
            return origin
    if not previous or not origin.get("跨轮组合") or not _CHANGE_QUESTION.search(question):
        return origin
    if re.search(r"先买谁|两种首步|先手刷还是|目标改|改追|买到任意|不(?:用|必|要|需要)比较|换局|重开",question):
        return origin
    # Store only explicit game conditions. Do not chain previous comparison requests.
    before = _anchors(previous[-1], previous[:-1])

    def fixed(p):
        return {k:v for k,v in p.items() if k not in (*_CHANGE_FIELDS, "次轮","有手刷限制线索")}

    if round_stock.added(before,origin):
        varying = ("题设总占用","补位范围")
        def same(c):
            return {k:v for k,v in c.items() if k not in varying}
        if same(before) == same(origin):
            origin["原条件"] = {k:before[k] for k in (*_CHANGE_FIELDS,*varying) if k in before}
            origin["原条件"].setdefault("题设总占用",{})
    elif fixed(before) == fixed(origin) and _changes(before,origin):
        origin["原条件"] = {k:before[k] for k in _CHANGE_FIELDS if k in before}
    return origin


def _anchors(question, previous=()):
    """Keep an already-paid balance separate from the next opening's income."""
    origin = {}
    combined = ""
    for text in (*previous[-4:], question):
        text = re.sub(r"\s+", "", text)
        combined += text
        dates = list(_ROUND.finditer(text))
        if origin and not dates and multi_round(combined) and (change := _NEXT_CHANGE.search(text)):
            if not _NEXT.search(text[:change.start()]) and not (
                    re.search("买了|买下|拿了|拿下|已买",text[:change.start()]) and "剩" in change[0]):
                origin["budget"] = _number(change[1])
        joint = re.search(r"(\d{1,2})轮(?:和|与|、|到|及)第?(\d{1,2})轮各" + _COUNT + "[块金元]",text)
        if joint and 1 <= int(joint[1]) < int(joint[2]) <= 15:
            origin = dict(round_no=int(joint[1]),budget=_number(joint[3]))
            origin["题设未来到账"] = {int(joint[2]): _number(joint[3])}
        for i, date in enumerate(dates):
            r = _number(date[1])
            clause = text[date.end():dates[i+1].start() if i+1<len(dates) else len(text)]
            clause = _NEXT.split(clause, maxsplit=1)[0][:48]
            clause = clause.lstrip("，,、。")
            # An upgrade quote can precede the actual wallet in the same sentence.
            cash = _CASH.search(clause)
            if cash and re.search(r"(?:升级?|上)[一二两三四五六1-6]本?(?:要|需|花|，|,)*$",clause[:cash.start()]):
                cash = _CASH.search(clause,cash.end())
            if not cash:
                cash = re.search(r"(?:^|[，,。])(?:有|仅有|只剩)" + _COUNT + "[块元金]",clause)
            if not cash and multi_round(combined):
                cash = re.search(r"(?:^|[，,。])" + _COUNT + r"[块元金](?:只够|够不够|能买)",clause)
            if not cash and re.search(r"(?:本轮|这轮|手上|手里|现在|当前)[^，。！？]{0,10}(?:没钱|没有钱|身无分文|没余额|没余钱)",clause):
                origin = dict(round_no=r, budget=0)
                break
            if not cash or re.search(r"下轮|支付|要买|只领|只给|多给|随机|再领|需[要付]|先付",clause[:cash.start()]):
                continue
            if not date[0].startswith("第") and date.start() and text[date.start()-1] in "用第多约":
                continue
            origin = dict(round_no=r, budget=_number(cash[1]))
            free = re.search(r"(?:已有|攒了|还有|手上有|[，、,]有?)" + _COUNT + r"(?:次免费(?:手)?刷|免)", clause)
            if free and not re.search(r"选|或者|随机", clause[:free.start()]):
                origin["initial_free"] = _number(free[1])
            break
        if not origin:
            continue
        if re.search(r"(?:付完|交完|付款|扣完|过了).{0,10}(?:之后|后).{0,5}(?:领|到|给)", text):
            origin["时点"] = "核实先付再领，先付填due，款项后到填late，同一笔不能再计到income"
        if origin["round_no"] < 15 and (_NEXT.search(text) or "两轮" in text):
            origin.setdefault("次轮", origin["round_no"] + 1)
        grants = re.finditer(r"(下(?:一|个|一个)?(?:轮|回合)|第?(\d{1,2}|十[一二三四五]?|[一二三四五六七八九])(?:轮|回合))"
                             r"(?:确定|开门|开店|开局|还|能|另|又|再|会|额外|可|将)*"
                             r"(?:领到?|给|新发|送|拿到?)" + _COUNT + r"(?:次|排)?免费(?:手)?刷", text)
        for grant in grants:
            r = _number(grant[2]) if grant[2] else origin["round_no"] + 1
            if origin["round_no"] < r <= 15 and not re.match(r"新?(?:吗|么|不|？|\?)", text[grant.end():]):
                origin.setdefault("题设新领免费次数", {})[r] = _number(grant[3])
        if re.search(r"买到|先升还是|先手刷|第一步|先用吗|只缺|哪轮来就买|出货", text) and re.search("刷|店|升", text):
            origin["核对买到机会"] = True
        if multi_round(combined):
            origin["核对买到机会"] = origin["跨轮组合"] = True
            _named_price(origin, text)
            if re.search(r"只有.{1,10}(?:在店|在商店|在本排).{0,6}(?:买价|售价|一张)", text):
                origin["单独报价"] = True
            _group_credits(origin, text, dates)
            _cash_timing(origin, text, dates)
            _purchase_limit(origin, text)
            modes = {mode for mode, pattern in (("利滚利",r"(?<!不)(?<!没)(?<!无)利滚利"),
                                                ("只结转",r"只结转(?:本金)?|只带本金"),
                                                ("普通",r"普通(?:清零|不结转)"))
                     if re.search(pattern, text)}
            if len(modes) == 1 and not re.search(r"对比|(?<!买价)(?<!售价)分别|换成.+吗|还是|比较", text):
                origin["economy"] = modes.pop()
            elif modes:
                origin.pop("economy", None)
        _caps_and_pool(origin, text, dates)
        for i,date in enumerate(dates):
            r = _number(date[1])
            if r <= origin["round_no"]:
                continue
            clause = text[date.end():dates[i+1].start() if i+1<len(dates) else len(text)][:26]
            step = _commitments(clause)
            if r in origin.get("升本要求", {}):
                # The dated constraint already owns this fact, including later corrections.
                step.pop("opening_level", None)
            if step:
                origin.setdefault("未来必做候选", {}).setdefault(r, {}).update(step)
            amount = re.match(r"(?:[，,、]|自然开店|开店前?|开门|开局|只|按|在|入账|领|拿|有|收入|给|到账){1,8}(\d{1,3})(?:[块元金]|[，,。]|$)",clause)
            if (amount and r not in origin.get("额外收入",{}) and r not in origin.get("另给待分",{})
                    and re.search("只|入账|收入|给|到账|领",clause[:amount.start(1)])
                    and not re.match("吗|么|还是|或|[？?]",clause[amount.end():])):
                origin.setdefault("题设未来到账", {})[r] = int(amount[1])
    if origin.get("跨轮组合"):
        questions = (*previous[-4:], question)
        if stock := _stated_stock(questions):
            origin["在场占用"] = stock
        round_stock.read(origin,questions,_number)
        round_stock.read_board(origin,questions,_number)
        round_pairs.board_purchase(origin,questions,_number)
        round_pairs.read(origin,questions,_number)
        round_duo.read(origin,questions,_number)
    return origin


def refers_to_plan(question, previous):
    """A change to the previous round plan can omit the original balance."""
    if not previous or len(question) > 128 or anchors(question):
        return False
    text = re.sub(r"\s+", "", question)
    if round_timing_context.follow(question,previous,_plan_anchors,_number):
        return True
    if round_clear_context.follow(question,previous,_plan_anchors,_number):
        return True
    if round_sale_context.follow(question,previous,_plan_anchors,_number):
        return True
    if round_merge.follow(question,previous,_plan_anchors,_number):
        return True
    if round_gift.follow(question,previous,_plan_anchors,_number):
        return True
    if round_value.follow(question,previous,_plan_anchors):
        return True
    if round_share.follow(question,previous,_plan_anchors,_number):
        return True
    if round_spend.follow(question,previous,_plan_anchors):
        return True
    if round_pairs.next_opening(question,previous,_anchors,_number):
        return True
    if round_pairs.follow_played(question,previous,_anchors,_number):
        return True
    if re.search("开店|第一排|首排|刷了|现在",text) and anchors(question,previous).get("末轮空排"):
        return True
    if re.search("买|拿",text) and (board := _anchors(question,previous)).get("补位范围") and board.get("本轮实况"):
        return True
    if round_stock.stock_update(text) and anchors(question,previous).get("题设总占用"):
        return True
    if round_duo.funding_question(text) and anchors(question,previous).get("补钱时点"):
        return True
    if round_funding.split_options(text,_number)[1] and anchors(question,previous).get("次轮对照"):
        return True
    if round_stock.together_question(text) and anchors(question,previous).get("首次同排"):
        return True
    if multi_round("".join(previous[-3:])) and _NEXT.search(text) and _PAY_THEN_COLLECT.search(_NEXT.split(text)[-1]):
        return True
    if multi_round("".join(previous[-3:])) and re.search(
            r"改走|多买[一两\d]+[张人]|另给|改成|其他照旧|实际是|任意一个|改主意|(?:其他|其余)不变|多了哪几种|换成|照旧|"
            r"(?:正常|基础)收入.{0,5}额外(?:加|给|发)" + _COUNT + r"[块元金]|"
            r"(?:下(?:一)?轮|第.{1,3}轮)改(?:给|发|领)" + _COUNT + r"[块元金]|"
            r"更正.{0,18}(?:必须|还得|需要)[留付]" + _COUNT + r"[块元金]", text):
        return True
    if not re.search(r"手刷|开店|锁店|刷新|免费刷|升本|买到|刷几|能花|能付|能留|留几|留钱", text):
        return False
    if not re.search(r"还是这|沿用|保持|仍按|其他不变|其它不变|更正|改成|改为|都不让|现在也不|那笔|那[下第]|还会再领", text):
        return False
    return bool(anchors(previous[-1], previous[:-1]))


def lock_note(context, results):
    """Separate the requested policy from the restrictive counterfactual."""
    if not context or not context.get("核对买到机会") or context.get("allow_freeze") is False:
        return ""
    for name, plan in reversed(results):
        if (name != "plan_round_hunt" or not _hunt_matches(plan, context) or not plan.get("miss_route")
                or (plan.get("round_no"), plan.get("budget")) != (context["round_no"], context["budget"])):
            continue
        control = plan.get("without_freeze") or {}
        if not control.get("feasible") or plan["probability"] <= control["probability"]:
            continue
        row = plan["miss_route"][0]
        count = sum(move.get("rolls",0) for move in row["actions"])
        return (f"\n从第{row['round_no']}轮起的这组条件，可锁店买到率{display_probability(plan['probability'])}，"
                f"一直没出时本轮手刷{count}次。禁止锁店才是{display_probability(control['probability'])}。"
                "普通店允许锁住目标。问最优且没说禁止锁时，不能选用禁止锁店的对照来回答。"
                "只改留款的追问也保留原锁店规则。请核对比较采用的参数。")
    return ""


def wallet_conflict(results, answer):
    """Flag an explicit claim of immediate affordability against a locked opening."""
    for name, result in reversed(results):
        if name != "plan_round_hunt" or result.get("economy") != "普通":
            continue
        for row in result.get("miss_route", ()):
            if (not row.get("on_natural") or row["on_natural"][0]["action"] != "锁店"
                    or row["opening"] + row.get("late", 0) >= result["buy_price"]):
                continue
            sentence = rf"(?<!\d)第?{row['round_no']}轮(?:(?!第?\d+轮)[^。！？\n]){{0,32}}"
            if re.search(sentence + r"(?:(?<!不)可以买|正好够|就能买|凑够|正好\d+块|到\d+块|就够买|直接买下)", answer):
                return (f"表中第{row['round_no']}轮只有{row['opening']}块，目标卖{result['buy_price']}块。"
                        "检查正文有没有把上一轮余钱结转到这一轮。按命中分支逐轮核实实际能买的时间。"
                        + wallet_note([(name,result)]))
    return ""


def wallet_note(results):
    for name, result in reversed(results):
        if name=="plan_round_hunt" and "routes" not in result and result.get("spend_limit"):
            return "\n"+round_spend.note(result)
        if name != "plan_round_hunt" or result.get("economy") != "普通" or not result.get("miss_route"):
            continue
        rows = result["miss_route"]
        locked = [s for s in rows if s.get("on_natural") and s["on_natural"][0]["action"] == "锁店"]
        if not locked:
            return ""
        message = "\n普通经济按轮清零，不能把上一轮余钱加到下一轮。"
        for row in rows:
            for move in row.get("actions", ()):
                hit = move.get("on_last_hit", ())
                if len(hit) > 2:
                    route = "，".join(f"第{s['round_no']}轮{s['action']}" for s in hit)
                    message += f"若第{row['round_no']}轮这段的最后一刷命中，{route}。锁的是货，余钱清零。"
        for step in locked[:3]:
            end = step["on_natural"][-1]
            message += (f"第{step['round_no']}轮开店时只有{step['opening']}块。"
                        f"这排命中须锁，按该路线第{end['round_no']}轮才买。")
        return message
    return ""


def guide(context):
    if not context:
        return ""
    r = context["round_no"]
    fee = snapshot("1.0.1")["ultimate_shop"]["refresh_price"]
    priority = ""
    if reward:=context.get("次轮二选一"):
        priority += (f"下轮奖励二选一。用 plan_round_hunt 传 choose_next={json.dumps(reward,ensure_ascii=False)}，"
                     f"routes={context['时点目标']}，操作前原排和实况{context['时点原排']}。"
                     "按原收入和已有免刷填 steps。不能先加奖励，不用 compare_next。"
                     "看 next_choice.selected 对应的首步和概率。cash、free 是现在就选，after 是过轮前再选。"
                     "gain_points 已是百分点。branches 只能按本轮已买和锁店决定，不能提前看下轮新格。"
                     "若必须现在选，按 preferred 比较预选项，不能建议等到过轮。")
    if "付费概率门槛" in context:
        priority += (f"反推最低付费次数。用 plan_round_hunt 传 paid_confidence={context['付费概率门槛']}，"
                     f"routes={context['时点目标']}，原排和实况{context['时点原排']}。不要另给 paid_limit。"
                     "paid_requirement.minimum 是从现在起的最低允许次数，minimum_total 含已付。"
                     "at_limit、one_less、zero、unlimited 分别看达标、少一次、零付费和放开总限的结果。"
                     "以 reachable 判定，不能按舍入后的百分数或平均付费次数判断。")
    if "付费总上限" in context:
        priority += (f"跨轮共用付费次数，按题设截止轮计算。用 plan_round_hunt 传 paid_limit={context['付费总上限']}，"
                     f"routes={context['时点目标']}，操作前条件和实况{context['时点原排']}。"
                     "免刷计入各轮 caps，不占付费总数。已付的由 played 扣，不预扣。"
                     "用 paid_strategy.flex 报开头和成组率，看 next_shop.branches 按来牌区分下一步。"
                     "none 不再付费，now 只本轮付费，later 只以后付费。看 used、left 核对实际次数。")
    if "成组时点" in context:
        priority += (f"两种时点共用原排。用 plan_round_hunt 传 compare_timing={context['成组时点']}，"
                     f"routes={context['时点目标']}，原排条件{context['时点原排']}。"
                     "按 timing.early 和 deadline 分别给开头和没出新目标怎么办。"
                     "by_checkpoint 加 later 得最终概率，rescue_if_missed 只算早期没成的局。"
                     "early_gain 和 final_cost 乘100给出早成多了几个百分点、最终少了几个百分点。")
    if cards := context.get("两张腾格"):
        priority += (f"两张杂牌都在原排。用 plan_round_hunt 传 clear_offers={json.dumps(cards,ensure_ascii=False)}，"
                     f"routes={context['腾格目标']}，按原排条件{context['原排条件']}。交易前不预扣钱或加卖款。"
                     "看 clear_choices.best 对应的 exact 行，按 steps 顺序报先付、卖回和余额，再给 best_first。"
                     "one、two 分别是最多一张、最多两张的达成率，advantage 乘100得到增加的百分点。"
                     "禁锁另看 without_freeze，不能把两条走法混用。")
    if card := context.get("腾格"):
        priority += (f"杂牌还在原排。用 plan_round_hunt 传 clear_offer={json.dumps(card,ensure_ascii=False)}，"
                     f"routes={context['腾格目标']}，按原排条件{context['原排条件']}。预算不预扣。"
                     "看 clear_decision.best 比较 direct、keep、resell。先付全价，选中后再按 best_first 走。"
                     "空格只在锁店过轮时补，手刷会换整排。")
    if spares := context.get("两张闲牌"):
        priority += (f"两张闲牌均未卖。给 plan_round_hunt 传 spares={json.dumps(spares,ensure_ascii=False)}，"
                     f"max_sales={context['max_sales']}，routes={context['卖牌目标']}，按卖前条件{context['卖前条件']}。"
                     "余额不含卖价。按 sale_options.chosen 给首步，比较 one 与允许时的 two。"
                     "extra_chance 乘100得到提高的百分点。卖出情况看 keep_both、sell_only、sell_both。"
                     "允许卖两张也可以留牌。path 按未出新目标往下看。")
    if protected := context.get("保护闲牌"):
        priority += f"按要求保留{protected}，仍计入卖前总占用，只允许卖另一张。"
    if spare := context.get("闲牌"):
        priority += (f"闲牌未卖，给 plan_round_hunt 传 spare={json.dumps(spare,ensure_ascii=False)}，"
                     f"routes={context['卖牌目标']}，按卖前条件{context['卖前条件']}。不用把卖价加进余额。"
                     "报 sale_strategy.flex 的首步和达成率，和一直不卖、立刻卖、缺买价才卖对照。"
                     "sale_rate 是卖出率。按 path 说明没刷到和只刷到一人时下一步怎么办。")
    if merge := context.get("碰精决策"):
        priority += (f"奖励还没亮，用 plan_round_hunt 传 merge_now={json.dumps(merge,ensure_ascii=False)}，"
                     f"routes={context['碰精目标']}，按碰精前条件{context['碰精条件']}。"
                     "先给 merge_decision.best，比较 direct 和 merge 的总达成率。offer_hit 只看奖励是否出现目标，"
                     "after_miss 是没出目标时还能买到的条件概率。purchase_limit 只数另买的目标。")
        if merge.get("compare_upgrade"):
            priority += (f"给当前面板价 upgrade_price={context['升本面板价']}，另列 upgraded 先升一级再碰的总达成率。"
                         "三条都从原排和原余额出发。没要求升本时别加硬目标。")
    if receipt := context.get("碰精实购"):
        priority += (round_claim.describe(receipt)+f"碰精已经发生，按实购后、领取前的条件传budget={receipt['left']}，"
                     f"level={receipt['level']}，purchase_limit={context['purchase_limit']}含一次免费领取。"
                     "不能再扣买价和已付的升本费，也不用merge_now或played。")
    if gift := context.get("晋升选择"):
        priority += (f"晋升已亮，给plan_round_hunt传promotion={json.dumps(gift,ensure_ascii=False)}，"
                     f"routes={context['晋升组合']}，按领取前条件{context['领奖条件']}。连领带买合计受限。"
                     "已领只算选定人。按reward_choices逐人报余下人选、下一步和成组率，不再乘奖励出现率。")
    if scores := context.get("组合分值"):
        priority += (f"按玩家分值传route_scores={scores}。无成组得零分。按期望分选首步用route_strategy.best和first，"
                     "两组成组率依次对应其中routes，miss是都没成，expected是平均分。先后按opening操作到下一排。"
                     "外层first不区分分值，只对照买齐率。限买张数和锁店沿用玩家条件。")
    if target := context.get("占用门槛"):
        priority += (f"传occupancy_limit={target}。taken只填已知占用，不要预扣试算的上限。"
                     "读occupancy_limit的ranges、max_total、additional、at_limit和one_more。"
                     "区别其他人已占、合计和还能多拿，空区间表示达不到。禁锁看without_freeze。")
    if target := context.get("另花门槛"):
        priority += (f"要反推本轮一次性能另花的上限，传spend_confidence={target}，budget和steps不要预扣。"
                     "只算不动排面和库存的开销。读spend_limit的max_spend、at_limit和one_more，"
                     "空值表示一块不花都不够，零表示能达标但不能再花。禁锁看without_freeze。")
    if grants := context.get("题设新领免费次数"):
        priority += f"各轮新领免费手刷按{grants}给steps.free，0表示不再新领。区别于自然开店和已有免刷。"
    if context.get("核对买到机会"):
        if context.get("比较锁店"):
            priority += "对照可锁与不可锁，传allow_freeze=true读主结果和without_freeze。"
        if context.get("跨轮组合"):
            priority += _payment_note(context) + round_levels.guide(context) + round_stock.guide(context) + round_pairs.guide(context)
            priority += round_duo.guide(context) + round_funding.guide(context)
            if missed := context.get("末轮空排"):
                priority += (f"直接过轮后开店起已连续{missed}排没出搭档，传missed_rows={missed}，不计入本轮played。"
                             "已见空排不再算入机会。只看last_shop的余额、剩余手刷和可买搭档。")
            if options := context.get("次轮对照"):
                priority += (f"下轮只是比较几种选择，按原条件填steps和caps，另传compare_next={json.dumps(options,ensure_ascii=False)}。"
                             "不要提前加钱或送免刷。看next_options中每种选择的最优首步和百分点变化。"
                             "免刷仍计入手刷上限，放宽上限不送钱。")
            if (old := context.get("原条件",{})) and (given := old.get("额外收入") or old.get("另给待分")):
                priority += f"原来给{given}，用同一口径和新值作比较。"
            if ("原条件" in context and not {"双人目标","补位范围"}.intersection(context["原条件"])
                    and not context.get("另给待分")):
                priority += ("这次问的是改条件后的买齐率变化。用plan_round_hunt按原条件和更改后各算一次，"
                             "原排、购买目标和库存保持一致。按两次最优概率的未舍入值计算百分点差。")
            if (limit := context.get("purchase_limit")) and not context.get("碰精决策") and not context.get("碰精实购"):
                priority += f"全程累计购买上限是{limit}张，传purchase_limit={limit}，不要混入其他上限的结果。"
            board = context.get("补位范围")
            if stock := context.get("在场占用"):
                compare = "手刷和过轮" if board and not board["offers"] else "买和过轮"
                if board and context.get("本轮实况"):
                    compare = "实购后剩下的走法" if board["offers"] else "手刷后这排可选的走法"
                priority += (f"按在场占用{stock}。追问对比也保留所有在场成员，优先用owned、targets、slots、offers，"
                             f"同时在first读{compare}。改列routes时另填taken，别把占用清掉或扣两次。")
            if board and (fresh := context.get("接续开店")):
                priority += (f"上轮已买{fresh['bought']}，未锁直接过轮。余款清零，起点改成第{r}轮开店后，"
                             f"round_no={r}，budget={context['budget']}，level={board['level']}，deadline={board['deadline']}。"
                             f"已买的人计入owned，targets={board['targets']}，只剩一格，slots=1，offers={board['offers']}。"
                             "手刷次数重新计算。上轮操作不要再填played，已见开店排不再计入概率。")
            elif board:
                priority += (f"目标{board['targets']}，还有两格，按全部{len(board['routes'])}组补位核算。"
                             "不要用candidates截短名单。")
                if context.get("本轮实况") and not board["offers"]:
                    priority += ("两格和预算都按操作前填，offers填空列表，手刷来牌只记在played的roll里。"
                                 "看resume.held和remaining判断还差谁，同排两名替补未必能配成一组。"
                                 "从现在起算，不再乘这排出现的概率。")
                elif context.get("本轮实况"):
                    priority += "两格是操作前的名额，已经买下的人占一格。用购后库存和实际可花的钱找最后一人。"
                elif board["offers"]:
                    priority += "先买和先过轮能付的组合分别看。"
                else:
                    priority += "眼前没有目标。buy_or_wait是已知首次只来一种目标后的机会，别当作起手胜率。"
                    if context.get("首次同排"):
                        priority += ("问首次两种目标同排，保留原排为空。按next_row.two_targets比较先买谁和暂不买，"
                                     "核对手刷或自然开店。两名替补不能当成一组。")
            if expected := context.get("题设未来到账"):
                override = [dict(round_no=k, income=v) for k,v in expected.items()]
                priority += (f"按最新题面核实指定到账，将{override}合入steps。起点已经到账，起点轮不能填income。"
                             "追问只改限买张数、库存或目标时也保留每一轮给定收入，别退回基础收入。")
            if context.get("单独报价"):
                priority += "仅当前牌有指定买价，purchase_prices只列被明确改价的干员，其余用正常标价。"
            elif price := context.get("指定买价"):
                priority += f"按指定买价purchase_prices={price}，核对两张明牌的付款次序。"
        if "allow_freeze" in context:
            priority += "允许锁店。" if context["allow_freeze"] else "禁止锁店，传allow_freeze=false。"
        if code := context.get("ban_code"):
            priority += f"本题已给有效短码，按ban_code={code}算这一局，不跨局平均。"
        if context.get("禁手刷"):
            priority += "题目禁止手刷，caps=0，当前排已看后每过一轮至多一排新的自然店。不增加队友商店。"
        if "每轮上限" in context:
            priority += f"每轮手刷上限为{context['每轮上限']}次，另有限制的轮次按单轮修正。"
        if limits := context.get("手刷上限"):
            priority += f"题设每轮手刷上限（含免费）{limits}。"
            if context.get("跨轮组合") and set(limits) >= {r,r+1}:
                priority += f"前两轮依次为{[limits[r], limits[r+1]]}，改变赠刷不改变手刷次数上限。"
        if not context.get("有手刷限制线索") and not context.get("手刷上限") and not context.get("禁手刷"):
            priority += ("题目未见明确手刷次数限制，省略caps，由规划器决定何时停。不能用当轮买得起的次数当上限。"
                         "通常可以锁到下轮再买，没禁止锁店就比较允许和禁止两种。")
        priority += ("跨轮找货优先plan_round_hunt，同时核实买价、限刷、升级和锁店，"
                     "卡池按本局禁用码，手刷上限用caps数组，不要填steps.rolls。")
    return (f"\n题中起点为第{r}轮，手上{context['budget']}块已到账。{priority}‘本轮还能花’问这时可花的上限。"
            "逐轮先按题干时点填条件。指定收入只用指定数，付款后才领的部分移到 late。"
            "后面轮次的收入不能倒推作当前余额。更正只改玩家指定的条件，不能沿用答复中错开的轮次。"
            "先用 plan_round_budget 或 plan_round_hunt 逐轮核对。不要把分轮假设压成一次商店预算。"
            "下轮指起点的下一轮，‘两轮’包括当前轮。自然开店时达标要在上轮完成升级。"
            "没有要求查看官服基础收入时，题设覆盖了规则就不附另一套收入表。"
            f"规程每次付费手刷{fee}块。某轮另花的钱填那轮steps.spend，必刷填rolls，不能把买价当手刷费。"
            "免费必先扣完才能付费，不能跳过剩余免费强行付费。涉及免费或必刷兼升本用plan_round_budget，"
            "带上initial_free、各轮steps和升级条件。plan_level_route单独算不出免费结转。"
            "未来必做候选要结合玩家最新要求确认，别漏掉目标轮的购买。"
            "手刷上限含免费次数，不能用额外现金突破次数限制。玩家改为不刷就按0次，不另加假设。锁店、付款和未出货三条分支要分清。")


def inspect(context, results):
    """Offer corrections to the writer, never override a submitted calculation."""
    if not context:
        return ""
    plans = [r for name,r in results if name in _PLANNERS and not r.get("error")]
    groups = []
    if context.get("跨轮组合"):
        groups = [p for name,p in results if name == "plan_round_hunt" and "routes" in p and not p.get("error")]
        if not groups:
            return "请按原排和逐轮条件，用plan_round_hunt一次核对整组目标。routes组内都买，组间任选。已有阵容则按owned、targets、slots反推。"
        if (price := context.get("指定买价")) and all(p.get("purchase_prices") != price for p in groups):
            return f"题设指定买价{price}，请核对purchase_prices，其他干员保留常规价。"
        if context.get("双人目标") and all(round_duo.difference(context,p) for p in groups):
            return round_duo.difference(context,groups[-1]) + round_duo.guide(context)
        if (context.get("备选组合") or context.get("本轮实况")) and all(round_pairs.difference(context,p) for p in groups):
            return round_pairs.difference(context,groups[-1]) + round_pairs.guide(context)
        if context.get("补位范围") and all(round_stock.board_difference(context,p) for p in groups):
            return round_stock.board_difference(context,groups[-1])
        if context.get("题设总占用") and all(round_stock.difference(context,p) for p in groups):
            return round_stock.difference(context,groups[-1]) + round_stock.guide(context)
        if context.get("升本要求") and all(round_levels.difference(context,p) for p in groups):
            return round_levels.difference(context,groups[-1]) + "按实际开店或轮末期限重算，不能只给可选的最高本数。"
        if context.get("逐轮收支") and all(_payment_difference(context, p) for p in groups):
            return "这组试算没有同时符合逐轮收支。请重新核对，" + _payment_note(context)
        if all(_missing_stock(context, p) for p in groups):
            return (f"这次试算未覆盖在场占用{context['在场占用']}。用原阵容owned、targets和当前排offers一起算，"
                    "直接指定搭配则用taken填实际总占用。过轮与先买不能混用扣库存前后的分母。")
        if context.get("另给待分") and (not _income_pair(context,results)
                or ("原条件" in context and not finish_change(context,results))):
            return "两种口径的试算还没核齐或其他条件不一致。" + round_funding.guide(context)
        if "补位范围" in context.get("原条件",{}) and not finish_change(context,results):
            return "队友增加占用前后还缺同一局面的两组结果。" + round_stock.guide(context)
        if context.get("额外收入") and not any(_credits_match(context,p) for p in groups):
            return round_funding.guide(context)
        if context.get("额外收入") and context.get("原条件") and not finish_change(context,results):
            return "请把增发前后各算一次，核对两次的基础收入和其他条件。" + round_funding.guide(context)
        expected = context.get("题设未来到账", {})
        if expected and not any(_credits_match(context, p) for p in groups):
            credits = groups[-1].get("credits",{})
            return (f"刚才实算的新入账为{credits}，题设为{expected}，切勿把两者的概率和首步表混用。"
                    "请保留当前购买上限，用steps.income覆盖默认收入后重算，并核对追问中未改变的条件。")
    if context.get("题设新领免费次数"):
        expected = context["题设新领免费次数"]
        if not any(_free_matches(context, p) for p in plans):
            return f"请按额外免费次数{expected}核对逐轮预算，写入对应轮次的steps.free。题设奖励不等于基础发放。"
    if groups and not any(_finish_matches(context, p) for p in groups):
        return (f"请把同一套题设放入一次plan_round_hunt核算。核对{context}，"
                "起点余额、之后收入、禁用和刷店限制须同时成立。正文与附表取同一次结果，其他试算只用于明确要求的对照。")
    if context.get("核对买到机会") and not any(name == "plan_round_hunt" and _hunt_matches(v,context) for name,v in results):
        return (f"请用plan_round_hunt核对买到率。题设{context}，未明确限次时省略caps，遵守锁店条件。"
                "可锁就能下轮再买，不能按本轮立即买入的余额反推手刷上限。实际商店原样带入禁用码，"
                "题设固定概率用row_chance和buy_price。各轮手刷上限放caps数组，非steps.rolls。")
    if not plans:
        return ""
    if not any((r.get("round_no"),r.get("budget")) == (context["round_no"],context["budget"]) for r in plans):
        return (f"逐轮工具尚未从题中第{context['round_no']}轮、已领完的{context['budget']}块算起。"
                "请重新核对 round_no、budget、deadline，下一轮的收入放 steps.income。")
    steps = context.get("未来必做候选", {})
    if (context.get("initial_free") or any(s.get("rolls") for s in steps.values())) and not any(
            name in _PLANNERS[:2] and not result.get("error") for name, result in results):
        return "免费次数和必刷要一起算。请用plan_round_budget复核各轮的rolls、spend和升级时点，读取extra_rolls。"
    return ""
