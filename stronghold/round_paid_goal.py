"""Minimum shared allowance for a stated probability of buying a complete route."""
from math import isfinite

from .cancellation import check_cancelled
from .round_timing import _pct


CONFIDENCE = {"type":"number","exclusiveMinimum":0,"maximum":1,
              "description":"反推达标需允许付费刷几次。填成组率门槛，三成填0.3。与 paid_limit 二选一。"
                            "按原排、routes 或阵容目标、各轮 caps 和真实 played 计算，免刷不占付费名额。"}
SCOPE = ("最少次数指从现在起允许付费刷的上限。可以不用完。已付费次数另计。"
         "免刷优先，只占当轮手刷次数。不限付费总数仍保留现金、逐轮次数、库存和购买限制。"
         "按未取整的成组率判断，平均付费次数含未成组的局。按社区商店规则逐格有放回，买入扣池。")


def validate(value):
    if type(value) not in (int,float) or not 0<value<=1 or not isfinite(value):
        raise ValueError("成组率门槛应大于 0 且不超过 1，例如三成填 0.3。")


def minimum(confidence,used,probe):
    """Allowing another paid roll keeps every previous policy legal.

    An optimal unrestricted policy uses at most its largest path count.
    This is a sufficient upper bound, even with multiple free grants or
    interest. Averages do not bound what a particular branch can spend.
    """
    check_cancelled()
    unlimited,bound = probe(None)
    zero,_ = probe(0)
    result = dict(confidence=confidence,used=used,minimum=None,minimum_total=None,
                  zero=zero,unlimited=unlimited,reachable=False)
    if zero["probability"]>=confidence:
        result.update(reachable=True,minimum=0,minimum_total=used,at_limit=zero.copy())
    elif unlimited["probability"]>=confidence:
        lo,hi = 0,bound
        while hi-lo>1:
            check_cancelled()
            mid = (lo+hi)//2
            if probe(mid)[0]["probability"]>=confidence:
                hi = mid
            else:
                lo = mid
        result.update(reachable=True,minimum=hi,minimum_total=hi+used,
                      one_less=probe(lo)[0],at_limit=probe(hi)[0])
    selected = result.get("at_limit",unlimited)
    return dict(feasible=True,probability=selected["probability"],best_first=selected["action"],
                paid_requirement=result)


def _target(value):
    from decimal import Decimal
    full = Decimal(str(value))*100
    return format(full.normalize(),"f")+"%"


def _odds(line,target):
    value = line["probability"]
    if value==target:
        return _target(target)
    if abs(value-target)<.000001:
        for digits in (6,8):
            shown = f"{value*100:.{digits}f}".rstrip("0").rstrip(".")
            rounded = float(shown)/100
            if 0<rounded<1 and (rounded<target if value<target else rounded>target):
                return shown+"%"
        return ("低于" if value<target else "高于")+_target(target)
    return _pct(value)


def _conclusion(data):
    minimum = data["minimum"]
    goal = data["confidence"]
    if minimum is None:
        return f"不限付费总次数也只有{_odds(data['unlimited'],goal)}，达不到门槛。"
    line = data["at_limit"]
    cost = f"还需允许付费刷{minimum}次" if minimum else "不用再付费刷"
    return f"{cost}，成组率为{_odds(line,goal)}。"


def _overview(result):
    data = result["paid_requirement"]
    goal = data["confidence"]
    text = f"第{result['deadline']}轮末要达到{_target(goal)}。"
    if current:=result.get("resume"):
        text += (f"已付费刷{data['used']}次，现有{current['money']}块、{current['free']}次免刷。")
    text += _conclusion(data)
    if data["minimum"] is not None and data["used"]:
        text += f"连同已付费的，合计至少要允许{data['minimum_total']}次。"
    if other:=result.get("without_freeze"):
        text += "禁锁时，"+_conclusion(other["paid_requirement"])
    return text


def note(result):
    data = result["paid_requirement"]
    goal = data["confidence"]
    answer = _overview(result)
    if line:=data.get("at_limit"):
        answer += "达标走法为"+" → ".join(line["opening"])+f"。从现在起平均付费刷{line['paid']:.3f}次。"
    if less:=data.get("one_less"):
        answer += f"少一次时最高{_odds(less,goal)}，不够。"
    if data["reachable"]:
        answer += f"放开付费总限最高{_odds(data['unlimited'],goal)}。"
    return answer+"按未舍入概率判断。免刷仍占当轮次数，已有余额和各轮上限不变。"


def tables(result):
    data = result["paid_requirement"]
    goal = data["confidence"]
    rows = []
    for key in ("zero","one_less","at_limit","unlimited"):
        line = data.get(key)
        if not line or key in ("one_less","at_limit") and line["limit"]==0:
            continue
        label = "不限总数" if line["limit"] is None else f"{line['limit']}次"
        rows.append([label," → ".join(line["opening"]),_odds(line,goal),
                     "达标" if line["probability"]>=goal else "不够",f"{line['paid']:.3f}"])
    yield ("最少还要允许付费刷几次",["付费上限","开头怎么做","成组率","结果","平均付费刷"],
           rows,_overview(result)+"按未舍入概率判断。每轮次数和现金限制不变，免刷不占付费名额。")
    if shop:=data.get("next_shop"):
        from .round_paid import branch_tables
        yield from branch_tables(data["at_limit"],shop)
