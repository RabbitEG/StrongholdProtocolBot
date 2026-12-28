"""Condition cross-round completion on a promotion that has already appeared."""
from dataclasses import replace
from functools import lru_cache
from math import isclose
import re

from .ban_codes import VERSION
from .cancellation import check_cancelled
from .match_pool import match_pool
from .pool_state import snapshot
from .probability import display_probability
from .round_funding import option_steps
from .shop_budget import shop_window
from .shop_finish import _routes

PROMOTION = {
    "type":"object", "additionalProperties":False, "required":["options","hand_space"],
    "description":"普通晋升三选一已经亮出，立即免费领一位再跨轮补位。赠送也占purchase_limit。"
                  "按领取前的库存、原排和手刷次数填，不预扣奖励。只计不同名，不合成，后续有地方放。",
    "properties":{
        "options":{"type":"array","minItems":3,"maxItems":3,"items":{"type":"string"},
                   "description":"已亮出的三个不同名字，另列于此，不并入当前商店offers。"},
        "hand_space":{"type":"boolean","description":"领取前手牌是否有空位，满手不能直接领。"},
        "chosen":{"type":"string","description":"已经选定时只算这位，资源仍从领取前起算。"},
    },
}


def _validate(pool, promotion, owned):
    if not isinstance(promotion,dict) or promotion.keys()-PROMOTION["properties"].keys():
        raise ValueError("请用 options 列出三个晋升人选，hand_space 说明手牌是否有空，已经领了才填 chosen。")
    if type(promotion.get("hand_space")) is not bool:
        raise ValueError("请确认领取前手牌是否有空位。")
    if not promotion["hand_space"]:
        raise ValueError("手牌已满，先腾出一格再领。若为此卖人或花钱，请按腾完后的阵容和库存重算。")
    choices = list(pool.names(promotion.get("options")))
    rules = pool.data["ultimate_shop"]["promotion"]
    if len(choices)!=rules["count"]:
        raise ValueError("请列出已展示的三个不同晋升选项。")
    ceiling = min(rules["maxTier"],pool.level+rules["tierOffset"])
    full = replace(pool,level=rules["maxTier"])
    rows = {r["name"]:r for r in pool.rows}
    for n in choices:
        if full.blocked(rows[n]) or rows[n]["tier"]>ceiling:
            raise ValueError(f"{n}本局出池或超过当前晋升可出的最高阶，请核对本数、禁用和来源。")
    result = dict(options=choices,hand_space=True)
    if "chosen" in promotion:
        chosen, = pool.names([promotion["chosen"]])
        if chosen not in choices:
            raise ValueError("已经领取的名字必须在给出的晋升三选一中。")
        result["chosen"] = chosen
    if owned is not None and set(pool.names(owned)).intersection(selected(result)):
        raise ValueError("已上阵同名干员涉及重复持有或合成，请另算。这里只比较补进不同名干员。")
    return result


def selected(promotion):
    return [promotion["chosen"]] if "chosen" in promotion else promotion["options"]


def routes_after(pool, target, kwargs, info, grant, limit):
    # A displayed reward may be one tier above the current shop, or its last
    # copy may have been taken. Only the unpaid part must still be obtainable.
    raw, _ = _routes(pool,*(kwargs.get(k) for k in ("routes","owned","targets","slots","candidates")))
    limit = min(limit,info.get("slots",limit))
    valid = []
    for group in sorted(raw):
        need = set(group)-{grant}
        if len(need)<limit and not need.intersection(info["unavailable"]):
            valid.append(group)
    names = sorted(set().union(*valid,{grant}))
    quotes = {n:v for n,v in info.get("purchase_prices",{}).items() if n in names}
    _,info["details"],_ = shop_window(replace(pool,level=target),names,info["taken"],0,
                                      purchase_prices=quotes or None)
    info["unavailable"].pop(grant,None)
    info.pop("blocked_lineup",None)
    info["original_groups"] = [list(g) for g in sorted(raw)]
    return valid


def _blocked(trial,grant):
    limit = min(trial["purchase_limit"],trial.get("slots",trial["purchase_limit"]))
    groups = [set(g)-{grant} for g in trial["original_groups"] if len(set(g)|{grant})<=limit]
    if not groups:
        return "名额不够" if trial["original_groups"] else "无合适人选"
    missing = {n:trial["unavailable"][n] for g in groups for n in g if n in trial["unavailable"]}
    if len(missing)==1:
        name,reason = next(iter(missing.items()))
        if reason=="库存已空":
            return name+"缺货"
        if "超过" in reason:
            return name+"未解锁"
        if reason=="本局出池":
            return name+"出池"
    return "无可行组"


def compare(store, code, banned, level, picks, group, promotion, solve):
    if level is None:
        raise ValueError("晋升补位请给当前本数。")
    pool = match_pool(store,code,banned,level,picks)
    promotion = _validate(pool,promotion,group.get("owned"))
    outcomes = []
    for grant in selected(promotion):
        check_cancelled()
        trial = solve(dict(group,grant=grant))
        if not trial["feasible"]:
            raise ValueError(trial["reason"])
        if not outcomes:
            # Publish common conditions only. Each branch has its own inventory,
            # viable combinations, effects and immediate action.
            result = {k:v for k,v in trial.items() if k not in {
                "details","unavailable","rows","routes","requested_routes","original_groups",
                "first","best_first","gain_effects","probability","already_met","reason",
                "disabled_gain","without_freeze","free_after","pending","stock_after","opening"}}
            result.update(promotion=promotion,routes=trial["original_groups"],reward_choices=outcomes)
        remaining = sorted({tuple(n for n in r if n!=grant) for r in trial["routes"]})
        if () in remaining:
            remaining = [()]
        else:
            singles = {g[0] for g in remaining if len(g)==1}
            remaining = [g for g in remaining if len(g)==1 or not singles.intersection(g)]
        item = {k:trial[k] for k in ("probability","best_first","first","without_freeze","pending",
                                    "stock_after","free_after","gain_effects","reason","opening") if k in trial}
        item.update(choice=grant,remaining=[list(g) for g in remaining],
                    total=trial["stock_after"][level],unavailable=trial["unavailable"])
        if not remaining:
            item["blocked"] = _blocked(trial,grant)
        if not item["probability"] and remaining:
            item.update(best_first="无法按时补齐",reason="当前收支、手刷和锁店条件下没有能按时买齐的走法。")
        outcomes.append(item)
    best = max(o["probability"] for o in outcomes)
    winners = [o["choice"] for o in outcomes if best and isclose(o["probability"],best,rel_tol=2e-14)]
    result.update(probability=best,best_choices=winners,best_first=_headline(promotion,winners),
                  first=[dict(action="领"+o["choice"],probability=o["probability"]) for o in outcomes],
                  scope="已亮出的普通晋升立即免费选一人，占一份库存和一个名额，不改原排。按首次获得，不合成、不出售，后续有位置。"
                        "普通店按社区模型逐格有放回，结果是题设下的成组率。")
    return result


def _headline(promotion,winners):
    if chosen := promotion.get("chosen"):
        return "已领"+chosen
    if not winners:
        return "三种选法都无法按时补齐"
    if len(winners)==1:
        return "先领"+winners[0]
    return "、".join(winners)+"并列"


def _needs(row):
    groups = row["remaining"]
    if not groups:
        return row["blocked"]
    if groups==[[]]:
        return "已齐"
    items = ["＋".join(g) for g in sorted(groups,key=lambda names:(len(names),names))]
    return "，或".join(items[:6])+("等%d组"%len(items) if len(items)>6 else "")


def _action(row):
    if not row["probability"]:
        return "无法补齐"
    if row["best_first"]=="锁店":
        next_buy = row.get("opening",{}).get("next_buy")
        return "锁店，下轮买"+"和".join(next_buy) if next_buy else "锁到下轮"
    return row["best_first"]


def note(plan):
    rows = plan["reward_choices"]
    line = plan["best_first"]+"。"
    for row in rows:
        if len(rows)>1:
            line += "领"+row["choice"]+"后，"
        if row["remaining"]==[[]]:
            line += "已经成组。"
        else:
            line += ("还缺" if row["remaining"] else "")+_needs(row)+"，"+_action(row)+"，成组率"+display_probability(row["probability"])+"。"
        if row.get("without_freeze") is not None and row["without_freeze"]!=row["probability"]:
            line += "禁锁时"+display_probability(row["without_freeze"])+"。"
    return line+plan["scope"]+("计入已支持的获得时刷新。" if plan["on_gain"] else "未计获得时刷新。")


def tables(plan):
    rows = plan["reward_choices"]
    fixed = "chosen" in plan["promotion"]
    title = "晋升三选一 · "+plan["best_first"]
    limit = min(plan["purchase_limit"],plan.get("slots",plan["purchase_limit"]))
    text = (f"第{plan['round_no']}轮有{plan['budget']}块，到第{plan['deadline']}轮末连领带买最多{limit}人。"
            "免费领一位，原排不变。按手牌有空、后续放得下、不合成估算。")
    if receipt:=plan.get("_merge_receipt"):
        from .round_claim import describe
        text = (describe(receipt)+f"算到第{plan['deadline']}轮末，另买最多{limit-1}人。"
                "只算已亮出的奖励，免费领取不再开格。")
        if plan.get("upgrade_price") is not None:
            text += f"升本费{plan['upgrade_price']}块尚未扣。"
    if plan["deadline"]==plan["round_no"]+1:
        text += f"下轮到账{plan['credits'][str(plan['deadline'])]}块。"
    if not plan["allow_freeze"]:
        text += "全程不锁店。"
    values = []
    for r in rows:
        need = _needs(r)
        if len(need)>9:
            text += f"领{r['choice']}后可补{need}。"
            need = f"{len(r['remaining'])} 种补法"
        values.append([r["choice"],need,_action(r),display_probability(r["probability"]),str(r["total"])])
    yield title,["已领" if fixed else "先领","还缺","下一步","成组率","领后池"],values,text
    more = "普通店按社区模型逐格有放回。领后池只计当前本数的剩余份数，亮牌不扣库存。"
    more += "计入已支持的获得时刷新。" if plan["on_gain"] else "未计获得时刷新。"
    if plan["allow_freeze"] and plan["round_no"]<plan["deadline"]:
        yield "锁店能多留多少机会",["领取","可锁","禁锁","提高"],[
            [r["choice"],display_probability(r["probability"]),display_probability(r["without_freeze"]),
             f'{max(0.,r["probability"]-r["without_freeze"])*100:.2f} 个百分点'] for r in rows],more
    else:
        yield "领完后能做什么",["领取","可用免刷","下一刷保底","候选组数"],[
            [r["choice"],str(r["free_after"]),r["gain_effects"].get(r["choice"],{}).get("covenant","无"),
             "已齐" if r["remaining"]==[[]] else str(len(r["remaining"]))] for r in rows],more


@lru_cache(maxsize=1)
def _names():
    return {op["name"] for op in snapshot(VERSION)["operators"] if not op["special"]}


def _trio(text):
    names = re.split("[、,，/]",text)
    if len(set(names))==len(names)==3 and set(names).issubset(_names()):
        return names


def _pairs(text):
    groups = []
    for part in re.split("[，,。；;！]",text):
        raw = re.sub(r"^(?:目标是|想凑齐|要买齐|买齐)","",part)
        if not re.search("[加和与+＋]",raw):
            continue
        pairs = [re.split("[加和与+＋]",p) for p in re.split("、|或者?",raw)]
        if all(len(set(g))==len(g)==2 and set(g).issubset(_names()) for g in pairs):
            if groups:
                return
            groups = pairs
    if groups:
        return sorted(sorted(g) for g in groups)


_OFFER = re.compile(r"(?:晋升|升精)(?:奖励)?(?:三选一|3选1)(?:是|有|给了|开了|为|[：:])([^。；;，,？?]+)")
_STOCK = re.compile(r"(?:其他人|别人|队友)(?:合计|总共|一共)?(?:占了?|拿走了?|拿了)(\d{1,3}|[一二两三四五六七八九十])(?:份|张)([^，,。；;？?呢]+)")
_SHOP = re.compile(r"(?:现在|目前|眼前)?(?:商店|这排)(?:里)?(?:只有|只剩|有|是)([^，,。；;？?呢]+)")
_LIMIT = re.compile(r"(?:连领带买|领[和加]买)(?:改成|一共)?最多([1-4一二两三四])个?人")


def follow(question,previous,parse,number):
    """Only replay a contiguous sequence of explicit pre-purchase observations."""
    turns = [*previous[-6:],question]
    if not any("三选一" in q or "3选1" in q for q in turns):
        return
    for start in range(len(turns)-1,-1,-1):
        if "轮" in turns[start] and "块" in turns[start]:
            break
    else:
        return
    lines = [re.sub(r"\s+","",s) for s in turns[start:]]
    opening = lines[0]
    separate = not _OFFER.search(opening)
    if separate and len(lines)<2:
        return
    text = "。".join(lines[:1+separate])
    shown = _OFFER.findall(text)
    if len(shown)!=1 or not (choices:=_trio(shown[0])):
        return
    if not re.search("手牌(?:还)?有空(?:位|格)?|手牌没满",text) or re.search(
            "手牌(?:已|已经)?满|手牌没空|能不能不领|不占(?:池|库存)|不领|放弃|合成|卖掉|换局|新局|另开|(?:已(?:经)?|刚)(?:领|选|拿)了",text):
        return
    levels = re.findall("([1-6一二三四五六])本",opening)
    if len(levels)!=1 or not (pairs:=_pairs(opening)) or not re.search(r"下(?:一)?轮(?:末|结束前|前)?(?:买齐|凑齐|补齐)",opening):
        return
    if len(pairs)>1 and not re.search("任(?:意)?一|任选|都行|都算|或者?",opening):
        return
    origin = parse(opening,())
    if (not origin.get("跨轮组合") or "budget" not in origin or origin["round_no"]>=15
            or {"另给待分","原条件","次轮对照","补钱时点","本轮实况","补位范围"} & origin.keys()):
        return
    for k in ("备选组合","双人目标","备选条件","双人商店","备选明牌"):
        origin.pop(k,None)
    gift = dict(options=choices,hand_space=True)
    params = dict(level=number(levels[0]),deadline=origin["round_no"]+1)
    if limit := _LIMIT.search(text):
        origin["purchase_limit"] = number(limit[1])
    if re.search("不触发额外效果|不算获得时|不计获得时|只算普通排",text):
        params["on_gain"] = False
    if re.search("没免费|没免刷|没(?:有)?免费刷新",text):
        origin["initial_free"] = 0
    for count,n in _STOCK.findall(opening):
        if n not in _names() or n in params.get("taken",{}):
            return
        params.setdefault("taken",{})[n] = number(count)
    if re.search("(?:商店|这排)(?:没有|没|无)目标",opening):
        params["offers"] = []
    elif m := _SHOP.search(opening):
        names = m[1].split("、")
        if not set(names).issubset(_names()):
            return
        params["offers"] = names
    for line in lines[1+separate:]:
        part = re.sub(r"^(?:那|如果|要是|改成)?","",line).rstrip("呢？?。！")
        if m := _STOCK.fullmatch(part):
            if m[2] not in _names():
                return
            params.setdefault("taken",{})[m[2]] = number(m[1])
        elif m := _SHOP.fullmatch(part):
            names = m[1].split("、")
            if not set(names).issubset(_names()):
                return
            params["offers"] = names
        elif re.fullmatch(r"(?:现在)?(?:商店|这排)(?:没有|没|无)目标",part):
            params["offers"] = []
        elif m := re.fullmatch(r"(?:我)?(?:已经|已|刚刚|刚)(?:选|拿|领)(?:了)?([^，,]+)(?:[，,](?:接下来|下一步|然后)(?:怎么做|怎么办)?)?",part):
            if m[1] not in choices or gift.get("chosen",m[1])!=m[1]:
                return
            gift["chosen"] = m[1]
        elif m := re.fullmatch(r"(?:晋升)?三选一(?:换成|改成|改为)(.+)",part):
            if "chosen" in gift or not (choices:=_trio(m[1])):
                return
            gift["options"] = choices
        elif m := _LIMIT.fullmatch(part):
            origin["purchase_limit"] = number(m[1])
        elif part in ("可锁","可锁店","不锁","不锁店","禁锁","禁止锁店"):
            origin["allow_freeze"] = part.startswith("可")
        else:
            return
    return dict(origin,晋升选择=gift,晋升组合=pairs,领奖条件=params)


def _same(groups,pairs):
    try:
        return isinstance(groups,list) and all(isinstance(r,list) for r in groups) and sorted(sorted(r) for r in groups)==pairs
    except TypeError:
        return False


def defaults(context,args):
    if not (gift:=context.get("晋升选择")):
        return {}
    params = context["领奖条件"]
    if (not _same(args.get("routes"),context["晋升组合"])
            or args.get("budget")!=context["budget"] or args.get("deadline")!=params["deadline"]
            or args.get("level",params["level"])!=params["level"]
            or args.get("ban_code",context.get("ban_code"))!=context.get("ban_code")
            or "merge_now" in args
            or any(k in args for k in ("played","missed_rows","route_scores","occupancy_limit",
                                        "spend_confidence","compare_next","banned_covenants"))
            or args.get("funding_times") or args.get("compare_pair")):
        return {}
    extras = dict(params,promotion=gift)
    for key in ("initial_free","allow_freeze","economy"):
        if key in context:
            extras[key] = context[key]
    result = {k:v for k,v in extras.items() if k not in args}
    if context.get("碰精实购") and isinstance(args.get("taken"),dict) and set(args["taken"])<=_names():
        result["taken"] = {**params["taken"],**args["taken"]}
    if steps := option_steps(context,args.get("steps",[]),params["deadline"]):
        result["steps"] = steps
    return result


def matches(context,plan):
    if not (gift:=context.get("晋升选择")):
        return True
    actual = plan.get("promotion",{})
    if (gift.get("chosen")!=actual.get("chosen") or sorted(gift["options"])!=sorted(actual.get("options",[]))
            or not _same(plan.get("routes"),context["晋升组合"])):
        return False
    for k,v in context["领奖条件"].items():
        if k=="offers":
            if sorted(v)!=sorted(plan.get(k,[])):
                return False
        elif k=="taken":
            if any(plan.get(k,{}).get(n,0)!=v.get(n,0) for n in set(plan.get(k,{}))|set(v)):
                return False
        elif plan.get(k)!=v:
            return False
    return True
