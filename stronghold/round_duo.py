"""Two named targets: both required, or stop as soon as either is bought."""
from functools import lru_cache
import re

from . import round_stock
from .ban_codes import VERSION
from .pool_state import snapshot
from .probability import display_probability


@lru_cache(maxsize=1)
def _names():
    names = {x["name"] for x in snapshot(VERSION)["operators"] if not x["special"]}
    part = "(" + "|".join(map(re.escape,sorted(names,key=lambda x:(-len(x),x)))) + ")"
    return re.compile(part + r"(?:以及|和|与|加|、|或)?"+part)


def _pair_prices(names, questions, number):
    """Only bind an explicit quote for both visible cards, then exact corrections."""
    name = "(" + "|".join(map(re.escape, names)) + ")"
    count = r"(\d{1,3}|[零一二两三四五六七八九十])"
    start = r"(?:^|[，,、；;])(?:题设|更正|改成|现在|这次)?"
    end = r"(?=[，,、；;]|$)"
    price = r"(?:的?(?:买价|售价)(?:改为|改成|为|是)?|改为|改成)"
    direct = re.compile(start + name + price + count + r"[块元金](?:一张)?" + end)
    each = re.compile(start + name + count + r"[块元金]一张" + end)
    ordered = re.compile(start + name + r"(?:和|与|、)" + name + r"[，,]?的?(?:买价|售价)分别(?:为|是)?"
                         + count + r"[块元金]?(?:和|与|、|，|,)" + count + r"[块元金]" + end)
    reset = re.compile(start + name + r"(?:的?买价)?(?:恢复|改回|按)(?:原|正常|常规|普通)价" + end)
    prices = {}
    for raw in questions:
        text = re.sub(r"\s+", "", raw)
        if re.search(r"新一局|重开|换局|换了局|换目标|换人|改追|另一组", text):
            prices.clear()
        for sentence in re.findall(r"[^。？！?!\n]+(?:[。？！?!]|$)", text):
            if sentence.endswith(("？","?")):
                # A question about the purchase decision can follow two firm
                # price statements. A question about the prices cannot set them.
                parts = re.split(r"[，,]",sentence)
                if len(parts)<2 or not re.search("买齐|凑齐|先买谁",parts[-1]) or re.search("买价|售价|块",parts[-1]):
                    continue
                sentence = "，".join(parts[:-1])
            if re.search(r"如果|假如|假设|要是|还是|是否|并非|不是|对比|比较",sentence):
                continue
            sentence = sentence.rstrip("。！!")
            if re.search(r"(?:^|[，,]|两人都?|两张都?|全部|都)(?:恢复|改回|按)(?:原|正常|常规|普通)价",sentence):
                prices.clear()
            for n in reset.findall(sentence):
                prices.pop(n,None)
            pairs = direct.findall(sentence) + each.findall(sentence)
            for left,right,a,b in ordered.findall(sentence):
                pairs.extend(((left,a),(right,b)))
            if pairs and (prices or set(dict(pairs)) == set(names)):
                if len(pairs)!=len(dict(pairs)) or any(number(v)>60 for _,v in pairs):
                    prices.clear()
                else:
                    prices.update((n,number(v)) for n,v in pairs)
    return prices


def read(origin, questions, number):
    """Only bind a complete, unambiguous two-name request. Leave alternatives to the planner."""
    if origin.get("备选组合") or origin.get("在场占用"):
        return
    names = visible = goal = None
    facts = {}
    for raw in questions:
        text = re.sub(r"\s+","",raw)
        if re.search(r"新一局|重开|换局|换了局",text):
            names = visible = goal = None
            facts.clear()
        if re.search("替补|代替|替换|可换|二选二|改追|改买|换目标|换人|换成|阵容|任选两|或是|另一组|四选",text):
            names = visible = goal = None
            facts.clear()
            continue
        if re.search(r"不再需要|改成只需要|改成只要|改成只买|只买其中|不要之前|不需要买齐|如果改为|假如改成",text):
            names = goal = None
            continue
        if (re.search(r"任意?一|任选",text)
                and re.search(r"不改|不要改|假如|如果|假设|要是|(?:个|人|张|位)?先买|先买(?:任|选)",text)
                and not goal_switch(text)):
            goal = None
            continue
        pairs = list(_names().finditer(text))
        if len({tuple(sorted(m.groups())) for m in pairs}) > 1:
            names = visible = goal = None
            facts.clear()
            continue
        for m in pairs:
            pair = sorted(m.groups())
            if pair[0] == pair[1]:
                continue
            left, right = text[:m.start()],text[m.end():]
            if (re.search(r"不(?:用|要|必|再|想)?(?:买齐|买下|买|追|拿)$", left)
                    or re.match(r"(?:和|与|加|、|或|以及|还有|[+＋])",right)
                    or re.match(r"(?:各[一1]张)?[，,](?:另外)?还有(?![零一二两三四五六七八九十0-9]|钱|免费|几|多少|空格)",right)):
                names = goal = None
                continue
            if re.search(r"别(?:买齐|追|拿)$", left):
                names = goal = None
                continue
            offered = re.search(r"(?:这排|本排|眼前|当前排|店里|商店里?)(?:有|是)?$",left)
            if offered and (re.search(r"如果|假如|要是|假设|队友|对面|别人|上轮|上一轮|下轮|刚才那排",re.split(r"[，,。；;]",left)[-1])
                            or re.match(r"(?:各[一1]张)?(?:吗|么|[？?])",right)):
                offered = None
            if not offered and not re.match(r"(?:吗|么|[？?])", right):
                # Bind a present, observed row. A teammate's, earlier or
                # hypothetical sighting is not an offer in the current shop.
                clause = r"(?:^|[，,。；;])(?:眼前|本轮|这排|现在|当前排)?"
                offered = re.search(clause + r"已(?:经)?(?:见到?|看到)$",left) or (
                    re.search(clause + r"$",left) and re.match(
                        r"(?:各[一1]张)?(?:都)?已(?:经)?在(?:店里|商店里?|本排)(?=[，,。；;！!]|$)",right))
            both = re.search(r"(?:买齐|凑齐|集齐)$",left) or re.match(
                r"各(?:要|买|拿)(?:一|1)张|都(?:要|买下|拿到|要买)|买齐",right)
            if (re.search(r"(?:要买下?|买下)$",left) and re.match(r"各[一1](?:张|份)(?=[，,。！；;]|$)",right)
                    and not re.search(r"如果|要是|假设|假如|上轮|队友|别人|对手|不要|不用|不需要|不必|别买|不买",
                                      re.split(r"[，,。；;]",left)[-1])):
                both = True
            either = re.match(r"(?:里|中)?(?:买到)?(?:任意?一|任选其?一|二选一)",right)
            if not (offered or both or either):
                continue
            if names and names != pair:
                goal = visible = None
            names = pair
            if offered:
                visible = pair
            if both or either:
                goal = "任一" if either else "买齐"
        if re.search("眼前没货|这排都没用|这排没目标|当前一张目标都没有|本排没有目标",text):
            visible = []
        elif names and (one := re.search(
                r"(?:^|[，,。；;])(?:[一二三四五六1-6]本|这排|眼前|现在|当前排)?只有([^，,。；;？?]{1,12})在(?:商)?店里?(?=[，,。；;！!]|$)",text)):
            visible = [one[1]] if one[1] in names else None
        elif names and "只有" in text and (shown := [round_stock.observed(part,origin["round_no"])
                for part in re.split(r"[，,。；;！!]",text) if "只有" in part and round_stock.SHOP_ROW.search(part)]):
            visible = shown if len(shown)==1 and shown[0] in names else None
        elif not pairs and re.search("这排有|眼前有|当前排改|店里有|换排|现在出",text):
            visible = None
        if re.search(r"(?:两人|两个|两位|他俩|他们|俩|这俩)(?:都要|都买下|都得买|都拿到)|买齐(?:他俩|这两人)",text):
            goal = "买齐"
        if visible and visible == names and not re.search(r"(?:不要|不必|不再|不想|不用|不需要|并非|不是|只买|只要|只拿|不求|不要求|别)(?:再|都)?(?:把|让|这|买|凑|拿)",text):
            if re.search(r"买齐(?:他们|这?两(?:张|个?人|位|个))|这(?:俩|两(?:个?人|个|位|张))(?:都|一起|全)?(?:买齐|凑齐|买下|拿下)",text):
                goal = "买齐"
        if re.search(r"(?:任意?一|任选一)(?:个|人|位|张)?(?:就行|就好|就算|即可|也行|够了)|改成(?:两人里|两人中|他俩里|俩里)?(?:买到)?(?:任意?一|任选一)",text):
            goal = "任一"
        if re.search(r"不要改|不是(?:任|只|买齐)|不改成|不用买齐|不再买齐|只买[^，,。]{1,5}就行|改为只追", text) and not re.search("任意一.{0,2}就行",text):
            goal = None
        if re.search("对比|比较|分别算|还是",text) and re.search("任意?一|任选其?一|二选一",text):
            goal = None
        if re.search(r"(?<![非不没])满池",text) and not re.search("其余满池|其他满池|除.+外满池|占用|已拿|买走",text):
            facts["满池"] = True
        if re.search("占用|拿走|买走|不是满池|非满池",text):
            facts.pop("满池",None)
        if re.search(r"没(?:有)?空格|满格",text):
            facts["空格"] = 0
        elif holes := re.search(r"(?:空了?|留出)([0-5一二两三四五])格",text):
            facts["空格"] = number(holes[1])
        if re.search(r"(?:^|[，,。])(?:没(?:有)?|无)免费(?:手)?刷(?=[，,。！]|$)",text):
            facts["无免刷"] = True
        if re.search(r"(?:另|再|会|新)?(?:给|发|送|领|有)[一二两三四五六0-9次]{0,4}免费(?:手)?刷",text) and "没有免费" not in text:
            facts.pop("无免刷",None)
        if re.search(r"不升",text):
            facts["不升"] = True
        if re.search(r"(?<!不)(?:升到?|上)[一二三四五六1-6]本|允许升级",text):
            facts.pop("不升",None)
        if level := re.search(r"(?:^|[，,。]|轮|满池|终极)([1-6一二三四五六])本",text):
            facts["本数"] = number(level[1])
        if end := re.search(r"第?(\d{1,2})轮(?:结束前?|末)(?:[，,。]|把|前|要|能|买|凑|.{0,8}各买)",text):
            facts["截止"] = int(end[1])
        if re.search(r"延后|推迟|延期|最晚改|截止改|延长",text):
            facts.pop("截止",None)
        if re.search(r"(?:^|[，,。；;]|满池)(?:无|没有)(?:其他|额外)效果(?=[，,。；;！!]|$)",text):
            facts["关闭获得时"] = True
        if re.search(r"(?:^|[，,。；;])(?:不计|忽略|关闭|不考虑)(?:任何|所有)?获得时(?:触发|效果|特性)(?=[，,。；;]|$)",text):
            facts["关闭获得时"] = True
        elif re.search("恢复获得时|重新计入获得时|按正常触发|改回正常效果",text):
            facts.pop("关闭获得时",None)
        if re.search(r"不计|忽略|无额外效果|没有额外效果|关掉|关闭|不算特|不考虑",text):
            facts["另算效果"] = True
        if re.search(r"改价|改为\d+块一张|买价|售价|打折|折扣|降价",text):
            facts["另算价格"] = True
    if not (names and goal):
        return
    if visible is not None and set(visible) <= set(names):
        facts["眼前"] = visible
    if origin.get("题设总占用"):
        facts.pop("满池",None)
    origin["双人目标"] = [names] if goal=="买齐" else [[n] for n in names]
    origin["双人商店"] = facts
    if visible == names and not origin.get("单独报价") and (prices := _pair_prices(names,questions,number)):
        origin["指定买价"] = prices
        facts["另算价格"] = True


# A new success condition is not a purchase. Only accept a complete statement
# that leaves the shop, the two names and all resource constraints intact.
_SWITCH = re.compile(
    r"(?:我?又?改主意了[，,。]?)?(?:那|现在)?(?:(?:把)?目标)?(?:改成|改为|改回|换成|还是)?"
    r"(?:(?:这?两(?:个?人|位|个|张)|这?俩|他俩)(?:里|中)?)?"
    r"(?:(?:只要|只需)?(?:买到|拿到)?(?P<one>任意?一|任选其?一)(?:个|人|位|张)?(?:就行|就好|就够了?|即可|够了)?"
    r"|都(?:要|买下|得买|拿到)|买齐(?:他俩|这?两(?:个?人|位|个|张)))"
    r"(?:[，,。](?:其余|其他|其它|别的)(?:条件)?(?:都)?(?:不变|不改|照旧))?"
    r"(?:[，,。？?](?:首步(?:不变吗|变吗|变了吗|一样吗)|怎么走|接下来呢|(?:概率|几率|成功率)(?:变|差|提高|提升|能有|有|是)?多少)){0,2}[。！!?？]?")


def goal_switch(line):
    text = re.sub(r"\s+","",line)
    if re.search("改|换成|还是|就行|就好|即可|够了|就够|都要|都得买",text):
        if match := _SWITCH.fullmatch(text):
            return "任一" if match["one"] else "买齐"


def switch_with_action(line):
    """One declared change alongside a separate, still unverified action."""
    if (len(line)>160 or not re.search("任意?一|任选|都要|都得买|买齐",line)
            or re.search(r"第.{1,3}轮|轮末|上限|重开|换局|如果|要是|假如|假设|不改成|不要改",line)):
        return
    for split in re.finditer("[，,。；;！!?？]",line):
        left,right = line[:split.start()],line[split.end():]
        for update,action in ((left,right),(right,left)):
            if re.search("买了|拿了|买下了|拿下了|已买|刷|升了",action) and (goal := goal_switch(update)):
                return goal,action


def label(routes):
    if len(routes)==1 and len(routes[0])==2:
        return "买齐" + "和".join(routes[0])
    if len(routes)==2 and all(len(group)==1 for group in routes):
        return "买到" + "或".join(group[0] for group in routes) + "任一人"
    return ""


def defaults(context, args):
    seen = context.get("双人商店",{}).get("眼前")
    if not seen or "offers" in args or not isinstance(args.get("routes"),list):
        return {}
    try:
        routes = sorted(sorted(group) for group in args["routes"])
    except TypeError:
        return {}
    if routes in (context["双人目标"],context.get("原条件",{}).get("双人目标")):
        return {"offers":seen}
    return {}


def guide(context):
    if not (routes := context.get("双人目标")):
        return ""
    tip = f"双人目标为{label(routes)}，routes={routes}。"
    if context.get("补钱时点"):
        tip += "保持未补钱时的余额、收入与必付时点，传funding_times=true。extra依次为本轮起手、下轮先交前、下轮交完后的单次最小补款，空值表示该时点无解。"
    shop = context["双人商店"]
    if "眼前" in shop:
        tip += f"眼前目标offers={shop['眼前']}。"
    if old := context.get("原条件",{}).get("双人目标"):
        tip += f"按新目标传compare_pair=true，other_goal给出同条件下原目标routes={old}的独立试算。分别比较最优首步和成功率。"
    return tip


def difference(context, plan):
    if not (routes := context.get("双人目标")):
        return ""
    if plan.get("requested_routes",plan.get("routes")) != routes:
        return "本次目标不同。题设要求" + label(routes) + "。"
    if plan.get("played") and not context.get("本轮实况") and context.get("原条件",{}).get("双人目标"):
        return "尚未确认本轮已执行的操作，不能据此比较两种目标。"
    if context.get("补钱时点") and not plan.get("funding_times"):
        return "这次试算没有比较补钱时点。"
    shop = context["双人商店"]
    if "眼前" in shop and set(plan.get("offers",())) & set().union(*routes) != set(shop["眼前"]):
        return "题设这排" + ("有" + "、".join(shop["眼前"]) if shop["眼前"] else "没有目标") + "，本次明牌不同。"
    if "空格" in shop and plan.get("empty_slots")!=shop["空格"]:
        return f"题设原排有{shop['空格']}个空格。"
    if shop.get("满池") and any(plan.get("taken",{}).values()):
        return "题设满池，本次另扣了库存。"
    if shop.get("无免刷") and plan.get("initial_free"):
        return "题设起手没有免费手刷。"
    if "截止" in shop and plan.get("deadline") != shop["截止"]:
        return f"题设截止第{shop['截止']}轮。"
    if "本数" in shop and plan.get("level") != shop["本数"]:
        return f"题设从{shop['本数']}本开始。"
    if shop.get("不升") and plan.get("level") != plan.get("max_level"):
        return "题设不升级。"
    if shop.get("关闭获得时") and plan.get("gain_effects"):
        return "题设关闭获得时效果，本次仍计入了触发。"
    if (not shop.get("另算效果") and (plan.get("disabled_gain") and len(routes)==1
            or plan.get("other_goal") and plan.get("on_gain") is False)):
        return "本次关闭了获得时刷新效果。请按正常效果核对。"
    if "眼前" in shop and plan.get("purchase_prices") and not (shop.get("另算价格") or context.get("指定买价")):
        return "本次另改了买价，请核对标准售价。"
    if (shop.get("无免刷") or "initial_free" in context) and not context.get("题设新领免费次数") and plan.get("free_grants"):
        return "起手免费刷与下一轮另送次数分开算，题设没有另送。"
    return ""


def _miss_table(plan, opt):
    who = opt["target"]
    money, cost = opt["available"], opt["cost"]
    parts = []
    if opt["free"]:
        parts.append(f"免费{opt['free']}次")
    if opt["paid"]:
        parts.append(f"付费{opt['paid']}次")
    if not opt["copies"]:
        parts.clear()
    path = "、".join(parts) or "不再刷"
    chance = display_probability(opt["direct"])
    attempts = opt["free"]+opt["paid"] if parts else 0
    opening = f"首排{opt['slots']}格" + (f"＋最多{attempts}刷" if attempts else "")
    rows = [["开店前",opening,chance]]
    if opt["after_miss"] is not None:
        rows.append(["开店没出",path,display_probability(opt["after_miss"])])
    note = (f"已买{opt['bought']}，从现在不锁直接过轮。第{plan['deadline']}轮可花{money}块，"
            f"首排见{who}的概率为{display_probability(opt['first_seen'])}。")
    if "locked" in opt and opt["locked"]>opt["direct"]:
        note += f"现在锁住{who}则能买齐。"
    if opt["total"]:
        note += f"普通格出{who}的概率为{opt['copies']}/{opt['total']}。"
    if not opt["copies"]:
        note += f"普通池里已经没有{who}，手刷也不会出。"
    elif money<cost:
        note += f"买{who}要{cost}块，还差{cost-money}块，见到也买不起。"
    else:
        note += f"留{cost}块买{who}。"
        if opt["after_miss"] is None:
            note += "首排必出。"
        elif parts:
            note += "首排没出再手刷。第二行只算这之后的机会。"
        elif plan.get("caps")==0 or isinstance(plan.get("caps"),list) and plan["caps"][-1]==0:
            note += "下轮不能手刷，只有开店这一排。"
        else:
            note += f"付费刷要{plan['refresh_price']}块，刷完就买不起。"
    if opt.get("source"):
        note += f"{opt['source']}的保底只影响开店首排。"
    title = f"第{plan['deadline']}轮开店没出{who}怎么办"
    return title,["时点","剩余机会","买齐率"],rows,note


def buy_lock_note(plan):
    """Compare only the two actions that actually reach a priced partner draw."""
    routes = plan.get("routes",())
    if len(routes)!=1 or len(routes[0])!=2 or plan.get("played"):
        return ""
    moves = {m["action"]:m for m in plan.get("first",())}
    lock = moves.get("锁店")
    if not lock or not (locked := lock.get("partner_draws")):
        return ""
    purchase = moves.get("买"+locked[0]["anchor"])
    if not purchase or not (bought := purchase.get("partner_draws")):
        return ""
    points = (purchase["probability"]-lock["probability"])*100
    if abs(points)<.01:
        return ""
    new = lock["opening"]["fresh"]
    count = sum(d["fresh"] for d in bought)
    other = sum(d["fresh"] for d in locked)
    note = f"先{purchase['action']}，下轮最多看{count}个新格。"
    note += f"先锁店只补{new}格" if new else "原排已满，先锁店不补新牌"
    note += f"，下轮最多看{other}个新格。"
    winner = "先买" if points>0 else "先锁"
    return note + f"按未舍入值算，{winner}的买齐率高{abs(points):.2f}个百分点。"


def search_table(plan):
    """Separate seeing a partner on the first new row from paying by the end."""
    options = plan.get("partner_search")
    if not options or plan.get("funding_times") or plan.get("next_options"):
        return
    if options[0].get("unseen") or plan.get("_focus_miss"):
        return _miss_table(plan, options[0])
    seen = bool(plan.get("resume",{}).get("held"))
    locking = plan["allow_freeze"]
    header = ["已买 → 再找" if seen else "先买 → 再找","首排见到","最多手刷","不锁过轮"]
    if locking:
        header.append("锁住买齐")
    rows = []
    why = []
    details = []
    for opt in options:
        who, cost = opt["target"], opt["cost"]
        extra = []
        if opt["free"]:
            extra.append(f"免费{opt['free']}")
        if opt["paid"]:
            extra.append(f"付费{opt['paid']}")
        attempts = "+".join(extra) or "0次"
        if not opt["copies"]:
            attempts = "没货"
            details.append(f"{who}只在这排，刷掉就买不到了。")
        cells = [f"{opt['bought']} → {who}",display_probability(opt["first_seen"]),
                 attempts,display_probability(opt["direct"])]
        if locking:
            cells.append(display_probability(opt["locked"]))
        rows.append(cells)
        reason = f"普通格出{who}的概率为{opt['copies']}/{opt['total']}" if opt["total"] else f"找{who}时池已空"
        why.append(reason)
        if opt["available"] < cost:
            details.append(f"买{who}要{cost}块，下轮可花{opt['available']}块，还差{cost-opt['available']}块。")
        if source := opt.get("source"):
            effect = plan["gain_effects"][source]["covenant"]
            delta = opt["first_change"]*100
            direction = "多" if delta>=0 else "少"
            details.append(f"{source}的保底只管首排。整排没出{effect}才从{opt['family_stock']}份里重抽最后一格，"
                           f"首排见{who}的概率{direction}{abs(delta):.2f}个百分点。")
    note = f"表中按拿一人后就过轮计算。不锁店时，第{plan['deadline']}轮先看{options[0]['slots']}格，没中再按表手刷。"
    if all(not opt["copies"] for opt in options):
        note = "保留眼前的明牌才有机会买齐。"
    if seen:
        best = plan.get("without_freeze",plan)
        if best["probability"]>options[0]["direct"]+1e-12:
            note = (f"不锁也能现在{best['best_first']}，买齐率{display_probability(best['probability'])}。"
                    f"不锁店直接过轮则为{display_probability(options[0]['direct'])}。"+note)
    if len(options)==2:
        a,b=sorted(options,key=lambda x:-x["direct"])
        points=100*(a["direct"]-b["direct"])
        if points>=.01:
            note += f"不锁店，先买{a['bought']}比先买{b['bought']}高{points:.2f}个百分点。"
    note += "，".join(why)+"。"
    funds = {(x["available"],x["cost"]) for x in options}
    if len(funds)==1:
        money,price = next(iter(funds))
        if money>=price:
            note += f"下轮可花{money}块，先留{price}块买人。"
    else:
        for opt in options:
            if opt["available"]>=opt["cost"]:
                note += f"先买{opt['bought']}，下轮可花{opt['available']}块，需留{opt['cost']}块买{opt['target']}。"
    note += "".join(details)
    if locking:
        note += "锁住就保留未买的搭档。"
    title = "不锁店直接过轮，还能买齐吗" if plan.get("_focus_pass") else "买下一人后，搭档还能买到吗"
    if plan.get("_focus_no_lock"):
        title = "不锁店，还能买齐吗"
    return title,header,rows,note


def search_note(plan):
    if not (table := search_table(plan)):
        return ""
    _,_,rows,note = table
    if plan["partner_search"][0].get("unseen") or plan.get("_focus_miss"):
        return note + "。".join(f"{at}，{action}，买齐率{value}" for at,action,value in rows)+"。"
    facts = []
    for opt,(_,seen,rolls,chance,*lock) in zip(plan["partner_search"],rows):
        name,target = opt["bought"],opt["target"]
        cond = f"已买{name}" if plan.get("resume",{}).get("held") else f"先买{name}"
        locked = f"，锁住买齐率{lock[0]}" if lock else ""
        more = "手刷也没货" if rolls=="没货" else f"最多手刷{rolls}"
        facts.append(f"{cond}，不锁店直接过轮，首排见到{target}为{seen}，{more}，买齐率{chance}{locked}。")
    return note + "".join(facts) if plan.get("_focus_no_lock") else "".join(facts) + note


def switch_note(plan):
    state = plan.get("resume")
    if not state:
        return ""
    note = (f"本轮已刷{state['rolls_used']}次，手上还剩{state['money']}块。"
            "两种目标都从这排往后算。")
    rows = plan.get("dry_route",[])
    if (len(rows)!=2 or plan["economy"]!="普通" or plan["level"]!=plan["max_level"]
            or state["held"] or len(plan["details"])!=2 or plan["purchase_limit"]<2):
        return note
    prices = [v["price"] for v in plan["details"].values()]
    last = rows[1]
    later = last["opening"]-last["due"]+last["late"]-last["spend"]-last["reserve"]
    cash = state["money"]-state["required_cash"]
    if (not state["seen"] and not state["free"] and state["can_roll_now"]
            and cash>=plan["refresh_price"] and cash-plan["refresh_price"]<min(prices)):
        note += f"现在付费刷，刷后最多还能花{cash-plan['refresh_price']}块，买一人至少要{min(prices)}块。"
    elif cash<min(prices):
        note += f"本轮能花{cash}块，买一人至少要{min(prices)}块。"
    else:
        return note
    if later<sum(prices):
        note += f"下轮能花{later}块，两人合计要{sum(prices)}块。"
    return note


def first_gap(plan):
    if len(plan.get("first",())) != 2:
        return ""
    a,b = sorted(plan["first"],key=lambda a:-a["probability"])
    points = 100*(a["probability"]-b["probability"])
    if points < .01:
        return ""
    return f"{a['action']}比{b['action']}高{points:.2f}个百分点。"


def payment(plan):
    """Show a cash threshold for an ordinary two-round shop, before any refresh fees."""
    ledger = plan.get("dry_route",[])
    routes = plan.get("routes",())
    if (len(routes)!=1 or len(routes[0])!=2 or len(ledger)!=2 or plan.get("economy")!="普通"
            or plan.get("level") != plan.get("max_level") or set(routes[0])-set(plan.get("offers",()))):
        return ""
    total = sum(plan["details"][n]["price"] for n in routes[0])
    last = ledger[1]
    money = last["opening"]-last["due"]+last["late"]-last["spend"]-last["reserve"]
    gap = total-money
    return (f"本轮一张不买，第{last['round_no']}轮不计刷新可花{money}块，两人合计{total}块，"
            + (f"还差{gap}块。" if gap>0 else "钱够买两人，还要看是否都在店里。"))


def funding_question(question):
    text = re.sub(r"\s+", "", question)
    return (not re.search(r"新一局|新局|换局|重开|换人|改追|队友|不要算|不用算|不考虑补|不补钱|不是问|卖掉|出售",text)
            and re.search(r"补钱|补多少|补几块|多给几块|多给多少|只准补一次|交完才给|交完再给",text)
            and re.search(r"多少|几块|什么时候|哪一?轮|哪个时候|来得及|还是|最少|至少|分别|各差",text))


def funding_request(context, question):
    routes = context.get("双人目标",[])
    shop = context.get("双人商店",{})
    return (len(routes)==1 and len(routes[0])==2 and shop.get("眼前")==routes[0]
            and context.get("allow_freeze") is not False and context["round_no"] < 15
            and shop.get("截止",context["round_no"]+1) == context["round_no"]+1
            and not context.get("升本要求") and not context.get("另给待分")
            and funding_question(question))


def funding_defaults(context, args, end):
    if (not context.get("补钱时点") or end != context["round_no"]+1
            or args.get("funding_times",True) is not True or not args.get("allow_freeze",True)
            or args.get("max_level",args.get("level")) != args.get("level")):
        return {}
    routes,offers = args.get("routes"),args.get("offers")
    pair = context["双人目标"][0]
    if routes not in ([pair],[pair[::-1]]) or not isinstance(offers,list) or not all(n in offers for n in pair):
        return {}
    out = {"funding_times":True}
    if steps := funding_steps(context,args.get("steps",[]),end):
        out["steps"] = steps
    return out


def funding_steps(context, steps, end, *, include_candidates=True):
    from .round_funding import option_steps
    steps = option_steps(context,steps,end)
    if steps is None:
        return
    dated = {s["round_no"]:s for s in steps}
    keys = ("逐轮收支","未来必做候选") if include_candidates else ("逐轮收支",)
    for name in keys:
        for r, fields in context.get(name,{}).items():
            if context["round_no"] <= r <= end:
                for k,v in fields.items():
                    if k=="income" and "extra" in dated.get(r,{}):
                        continue
                    if k in ("income","due","late","spend","reserve") and type(v) is int:
                        dated.setdefault(r,{"round_no":r}).setdefault(k,v)
    return list(dated.values())


def funding_table(plan):
    options = plan.get("funding_times")
    if not options:
        return
    same = options[1]["cost"] == options[2]["cost"]
    rows = []
    for i, item in enumerate(options):
        if same and i==2:
            continue
        label = ("先锁两张" if not i else "现在买齐" if i==3 else
                 "先买任一张" if same else "先买"+item["now"][0])
        cells = ["来不及" if v is None else "不用补" if not v else f"补{v}块" for v in item["extra"]]
        if item["extra"][0] is None:
            cells[0] = "留不到下轮"
        rows.append([label,*cells])
    last = next((s for s in plan.get("dry_route",()) if s["round_no"] == plan["deadline"]),
                plan.get("payments",{}).get(str(plan["deadline"]),{}))
    note = "三列各算一次。只补一次钱，要买齐且付清所有开销。没买齐就锁住整排。"
    if due := last.get("due"):
        note += f"下轮先交{due}块。交完才补的钱能买人，不能付这{due}块。"
    else:
        note += "下轮不用先交钱，起手补和后领都能用来买人。"
    note += {"利滚利":"本轮余钱满5块才生息1块。","普通":"本轮余钱过轮清零。","只结转":"余钱只结转本金。"}[plan["economy"]]
    explanation = "补钱时点依次为本轮起手、下轮起手、下轮后领。" + note
    explanation += "。".join("，".join(row) for row in rows) + "。"
    return rows,note,explanation


def payment_breakdown(plan):
    """Make the first missed payment visible, including on a zero-chance plan."""
    options = plan.get("payment_options", ())
    if not options:
        return None
    first, last = plan["dry_route"]
    rows, lines = [], []
    same_price = options[1]["cost"] == options[2]["cost"]
    for i, item in enumerate(options):
        if same_price and i == 2:
            continue
        if not item["now"]:
            name = "先不买"
        elif not item["later"]:
            name = "现在买齐"
        else:
            name = "先买" + ("任一张" if same_price else item["now"][0])
        buy = name + (f"花{item['cost']}块" if item["now"] else "")
        left = f"{item['left']}块" if "left" in item else "—"
        minimum = f"{item['keep']}块" if item["keep"] is not None else "过轮清零"
        flow = "—"
        if "opening" in item:
            flow = f"{item['opening']}"
            if item["failed_at"] == "先付":
                flow = f"起手{flow}块"
            else:
                for key, sign in (("due","−"), ("late","+"), ("spend","−"), ("reserve","−")):
                    if amount := last[key]:
                        flow += sign + str(amount)
                if "available" in item:
                    flow = flow + f"={item['available']}" if flow != str(item["opening"]) else flow + "块"
        if item["failed_at"]:
            outcome = f"{item['failed_at']}差{item['shortfall']}块"
        elif item["later"]:
            outcome = f"够付{item['later_cost']}块"
        else:
            outcome = "已买齐"
        rows.append([buy,left,minimum,flow,outcome])
        detail = [buy]
        if "left" in item:
            detail.append(f"余{left}")
            if item["keep"] is not None:
                detail.append(f"至少留{minimum}")
            detail.append(f"下轮起手{item['opening']}块" + ("（含1块利息）" if item["interest"] else ""))
            if "available" in item:
                detail.append(f"可花{item['available']}块，补买需{item['later_cost']}块")
        detail.append(outcome)
        if item.get("spare"):
            detail.append(f"本轮还可另花{item['spare']}块")
        lines.append("，".join(detail))
    rule = {"普通":"余钱过轮清零。","只结转":"余钱只结转本金。","利滚利":"本轮余钱满5块才加1块利息。"}
    note = "没买齐就锁住整排，不手刷。" + rule[plan["economy"]]
    for turn in (first,last):
        bills = [f"{desc}{turn[key]}块" for key,desc in (("due","先交"),("late","再领"),("spend","另付"))
                 if turn[key]]
        if turn is first and bills:
            bills.append(f"买人前有{options[0]['left']}块")
        if turn["reserve"]:
            bills.append(f"至少留{turn['reserve']}块")
        if bills:
            note += f"第{turn['round_no']}轮" + "，".join(bills) + "。"
    if any(r.get("spare") for r in options):
        note += "能买齐时，余钱超过须留的部分才可另花。"
    return rows, note, note + "。".join(lines) + "。"


def review(plan, answer):
    if not label(plan.get("routes",[])):
        return ""
    for clause in re.split(r"[。！？\n]",re.sub(r"\s+","",answer)):
        if re.search("普通|独立|相同概率",clause) and not re.search("不能|并非|不是|不可|不全|不应|不计|关掉|关闭|忽略|对照",clause):
            if re.search(r"\d+格(?:都|全|全部|一律)(?:是|按|当|算)|(?:全|都)按普通格",clause) and any(
                    a.get("opening",{}).get("guarantee") for v in (plan,plan.get("without_freeze",{}))
                    for a in v.get("first",())):
                return "请核对首次保底。获得时效果只影响下一排，之后恢复普通刷新。"
        if payment(plan) and not re.search("留[下够]?|另花|先交|刷完|还要付|含刷新|不到|没有|不足|少于|低于|不满|并非|不是",clause):
            total = sum(plan["details"][n]["price"] for n in plan["routes"][0])
            if re.search(rf"(?<!\d){total}块(?:或更少的?钱?|也|仍然|还|还是)?(?:买不起|不够|凑不齐|买不下)",clause):
                return f"核对两张牌合计{total}块，可花{total}块且两张都在店里时正好够。" + payment(plan)
        if (plan.get("economy")=="普通" and re.search(r"(?:留|余|剩)下?\d+块(?:钱)?带进第\d+轮",clause)
                and not re.search("不能|别|没有|不会|不是|不可以|无法",clause)):
            return "普通经济余钱清零，请把过轮前的结余和下轮新发的钱分开。"
        if gap := first_gap(plan):
            names = [a["action"] for a in plan["first"]]
            if all(n in clause for n in names) and not re.search("原来|此前|旧条件|禁锁|不锁|如果|假设|假如",clause):
                match = re.search(r"(?:相?差|提高|高出?|多了?)约?(\d+\.\d{2})个百分点",clause)
                if match and match[1] != re.search(r"(\d+\.\d{2})个百分点",gap)[1]:
                    return gap + "比较这两种首步时按原值相减。"
    return ""


def windows(plan):
    rows=[]
    for step in plan.get("hit_windows",()):
        where = f"{step['round_no']}轮" + (f"第{step['index']}刷" if step["manual"] else "开店")
        if step["manual"]:
            where += "（免费）" if step["free"] else "（付费）"
        where += f"，余{step['money']}块"
        if step["reserve"]:
            where += f"，留{step['reserve']}块"
        choices = step["choices"]
        if len(choices)==3 and len(plan["routes"])==2:
            if all(r.get("probability")==1 and r.get("steps") and r["steps"][0].get("complete") for r in choices):
                rows.append([where,"任一人","直接买一人","100.00%"])
                continue
            if all(r.get("probability")==1 and r.get("next_buy") and r["steps"][0].get("action")=="锁店" for r in choices):
                rows.append([where,"任一人","锁店，下轮买一人","100.00%"])
                continue
        if len(choices)==3 and all(r.get("probability")==0 for r in choices):
            rows.append([where,"即使都来","已来不及","0.00%"])
            continue
        for outcome in step["choices"]:
            held = "和".join(outcome["seen"])
            if "probability" not in outcome:
                rows.append([where,held,"还要看同排其他牌","—"])
                continue
            moves=[]
            for action in outcome["steps"]:
                if "buy" in action:
                    moves.append("买" + "和".join(action["buy"]))
                elif "rolls" in action:
                    moves.append("付费刷" if action["paid"] else "免费刷")
                elif "action" in action:
                    moves.append(action["action"])
            if outcome.get("next_buy"):
                moves.append("下轮买" + "和".join(outcome["next_buy"]))
            if outcome.get("probability")==0:
                moves=["已来不及"]
            rows.append([where,held,"，".join(moves),display_probability(outcome["probability"])])
    return rows
