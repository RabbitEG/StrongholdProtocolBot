"""How much can leave the wallet now without missing a purchase target?"""
import re
from math import isfinite

from .cancellation import check_cancelled
from .probability import display_probability


def validate(value):
    if type(value) not in (float,int) or not 0 < value <= 1 or not isfinite(value):
        raise ValueError("另花钱后要保住的概率应大于 0 且不超过 1，八成填 0.8。")


def limit(confidence, turn, wallet, floor, solve):
    """After fixed payments and observed actions, search for the least sufficient cash.

    An extra coin cannot block an action. Carry and interest are nondecreasing,
    and neither the shop nor its odds change with this unrelated cash expense.
    """
    def trial(cash):
        check_cancelled()
        probability, action = solve(cash)
        return dict(left=cash,probability=probability,action=action)

    base = trial(wallet)
    result = dict(confidence=confidence,round_no=turn,wallet=wallet,required=floor,
                  baseline=base,max_spend=None)
    if base["probability"] < confidence:
        return result
    # Both ends retain their actual optimal move. In particular the limiting
    # move may require locking a card that was immediately affordable before.
    good = base
    bad = None
    lo = floor
    while lo < good["left"]:
        mid = (lo + good["left"]) // 2
        attempt = trial(mid)
        if attempt["probability"] >= confidence:
            good = attempt
        else:
            bad = attempt
            lo = mid + 1
    result.update(max_spend=wallet-good["left"],at_limit=good)
    if bad is not None:
        result["one_more"] = bad
    elif good["left"]:
        result["one_more"] = dict(left=good["left"]-1,feasible=False)
    return result


_DIGITS = "零一二三四五六七八九十"
_VALUE = (r"(?:[一二三四五六七八九十1-9]|10)成[一二三四五六七八九1-9]?|"
          r"(?:\d{1,3}(?:\.\d{1,6})?[%％])")
_GOAL = re.compile(r"(?:那|我|还|才|能|想|要|至少|有|只要|保证|保住?|达到|补齐率|买齐率|买到率){1,7}"
                   r"("+_VALUE+r")(?:的)?(?:把握|概率|机会|补齐率|买齐率|买到率|补齐|买齐|买到)?")
_SPEND = re.compile(r"(?:那|我|现在|这轮|本轮){0,4}最多(?:还|能|可以|再){0,4}"
                    r"(?:先|另外|另)?(?:花掉?|用掉|挪出|拿出)(?:几块|多少块钱?|多少钱|多少)"
                    r"(?:去|来)?(?:买别的|做别的|干别的|另用)?")
_CHANGE = re.compile(r"(?:那|改成|改为|只要|想要|保住?|换成){0,4}("+_VALUE+r")(?:呢|行吗)?")
_PUNCT = re.compile(r"[，,。？！?!；;]+")


def _rate(value):
    if "成" not in value:
        # Decimal percentages must not move the boundary by a float division.
        from decimal import Decimal
        return float(Decimal(value[:-1])/100)
    whole,tail = value.split("成")
    def num(s):
        return int(s) if s.isdigit() else _DIGITS.index(s)
    return (num(whole)*10 + (num(tail) if tail else 0))/100


def _request(text):
    parts = _PUNCT.split(text)
    if len(parts)<2:
        return
    a,b = parts[-2:]
    if _SPEND.fullmatch(a):
        a,b = b,a
    if (goal := _GOAL.fullmatch(a)) and _SPEND.fullmatch(b):
        return _rate(goal[1]),"。".join(parts[:-2])


def follow(question, previous, parse):
    """Only a complete spending question can start this kind of follow-up."""
    def clean(s):
        return re.sub(r"\s+","",s).rstrip("，,。？！?!；;")

    text = clean(question)
    if "最多" not in text and not (previous and len(text)<=24 and _CHANGE.fullmatch(text)):
        return
    current = _request(text)
    history = list(previous)
    value = None
    if not current:
        value = _rate(_CHANGE.fullmatch(text)[1]) if _CHANGE.fullmatch(text) else None
        if value is None:
            return
        while history and _CHANGE.fullmatch(clean(history[-1])):
            history.pop()
        if not history or not (current := _request(clean(history.pop()))):
            return
    if value is None:
        value = current[0]
    if not 0 < value <= 1:
        return
    if current[1]:
        history.append(current[1])
    else:
        # Repeating the complete question with a new percentage keeps the
        # original receipts. Do not consume intervening changes to the game.
        while history:
            prev = clean(history[-1])
            request = _request(prev)
            if request and request[1]:
                history[-1] = request[1]
                break
            if not request and not _CHANGE.fullmatch(prev):
                break
            history.pop()
    if not history:
        return
    origin = parse(history[-1],history[:-1])
    # Never jump over a stray turn, especially after a shop changed. Only an
    # independent starting question or a successfully replayed observation is safe.
    if len(history)>1 and not (origin.get("接续开店") or origin.get("本轮实况")):
        origin = parse(history[-1],())
    if (not origin.get("核对买到机会") or "budget" not in origin or "round_no" not in origin
            or {"另给待分","补钱时点","次轮对照","原条件"} & origin.keys()):
        return
    return dict(origin,另花门槛=value)


def _percent(value):
    from decimal import Decimal
    return format((Decimal(str(value))*100).normalize(),"f")+"%"


def table(plan):
    if not (main := plan.get("spend_limit")):
        return
    rows = []
    control = plan.get("without_freeze",{}).get("spend_limit")
    for rule,trial in [("可锁" if plan["allow_freeze"] else "禁锁",main),("禁锁",control)]:
        if not trial:
            continue
        bound = trial["max_spend"]
        if bound is None:
            rows.append([rule,"达不到",trial["baseline"]["action"],
                         display_probability(trial["baseline"]["probability"]),"—"])
            continue
        point = trial["at_limit"]
        below = trial.get("one_more")
        if below is None:
            extra = "钱已用完"
        elif below.get("feasible") is False:
            extra = "不够留款或必付"
        else:
            extra = display_probability(below["probability"])
            if extra == display_probability(trial["confidence"]):
                extra = "低于目标"
        rows.append([rule,f"{bound}块，余{point['left']}块",point["action"],
                     display_probability(point["probability"]),extra])
    goal = _percent(main["confidence"])
    title = f"想保{goal}，现在最多能另花多少"
    note = (f"第{main['round_no']}轮结清已报开销后有{main['wallet']}块。先另付一次，再按表中首步走。"
            "只扣钱，不换排、不动库存。多花一块按新余额重新选。")
    if any(row[1]=="达不到" for row in rows):
        note += "达不到时列出一块不花的最高概率。"
    return title,["条件","最多另花","接着做","达成率","多花1块"],rows,note


def note(plan):
    if not (summary := table(plan)):
        return ""
    title,_,rows,detail = summary
    lines = [title+"。"+detail]
    for rule,amount,move,odds,more in rows:
        if amount=="达不到":
            lines.append(f"{rule}时即使不另花，最高{odds}，达不到。")
        else:
            edge = "钱已用完。" if more=="钱已用完" else f"再多花一块，{more}。"
            lines.append(f"{rule}时最多另花{amount}，接下来{move}，达成率{odds}。"+edge)
    return "".join(lines)+"其余行动表按没有另花钱计算。"
