"""Finite shop refresh queue and cash equivalent, Regulation I Ultimate Simulation."""
from collections import defaultdict
from math import isclose
import re

from .cancellation import check_cancelled
from .pool_state import snapshot


NAME = "plan_refresh_income"


def _aosta_grant(fired):
    # garrison_74_a/b, shared/garrisonUpgrades.js nextGarrisonUpgrade
    return min(1+2, 1 + fired//2)


def mechanism_reference():
    return {
        "来源": "规程Ⅰ 1.0.1 社区引擎 8c3c6696，属于模拟依据，不是官服实测。",
        "奥斯塔的至多三次": {
            "规则": "garrison_74_a/b 每两次升级，封顶限制单次新领数量。铃兰再次触发获得效果会再次发放，满档后仍发。",
            "依据": "shared/garrisonUpgrades.js nextGarrisonUpgrade 与 server/sim/content/garrisons/meta.js nextUpgrade",
            "此前累计触发数": list(range(7)),
            "现在这一次新发的免费次数": [_aosta_grant(i) for i in range(7)],
            "词条歧义": "每次领取数量单独计算。累计触发数、现有免刷余次和本次新领是三个量，没有累计领满即停的判断。"},
        "奇迹先后顺序": {
            "依据": "server/match/player/economy.js refresh 与 server/sim/content/bonds/addon/meta.js miraShip.onRefresh",
            "时序": ["先消耗一次已有免刷，没有则扣一块", "换排，若还有余次就不再判定奇迹",
                    "无余次才判定。成功给下一刷一次免费机会，刚结算的这一刷不退费。"]},
    }


_ROUND = {"type": "integer", "minimum": 1, "maximum": 15}
_COUNT = {"type": "integer", "minimum": 0, "maximum": 60}
_LAYERS = dict(_COUNT, maximum=999)


def _series(schema, desc):
    return {"anyOf": [schema, {"type":"array", "items":schema, "minItems":1, "maxItems":15}], "description":desc}


_PLAN = {"type":"object","additionalProperties":False,"required":["label","rolls"],"properties":{
    "label": {"type":"string"},
    "rolls": {"anyOf":[*_series(_COUNT,"")["anyOf"],{"type":"string","enum":["刷完"]}],
              "description":"每轮最多手刷几次，可逐轮给列表。刷完指每轮一直刷到免费次数和可花的现金都用完。"},
    "reserve": _series(_COUNT,"每轮留作买牌等用途、不拿来刷的钱。默认0。"),
    "initial_free": dict(_COUNT, description="第一轮进休整前剩余的免费次数。"),
    "extra_free": _series(_COUNT,"每轮开始确定获得的其他免费次数，不含铃兰。"),
    "miracle": _series(_LAYERS,"奇迹已激活时填起始层数或逐轮绝对层数，0层也有基础机会。省略表示未激活。"),
    "angelina": {"type":"string","enum":["初始","精锐"],"description":"安洁莉娜每轮都在场，按实际手刷次数为下一轮叠奇迹。填奇迹起始层数，不另填逐轮层数。"},
    "aosta": {"type":"integer","minimum":0,"maximum":2,
              "description":"每轮进休整时铃兰前方能触发几张奥斯塔，默认0。初始铃兰最多一格，精锐最多两格。"},
    "prior": dict(_LAYERS, description="此前奥斯塔获得特质累计实际触发次数，含买入和额外触发。aosta 非零时必填，4次起已满。"),
    "investor": _series(_LAYERS,"投资人已激活时填层数，省略表示未激活。只放大奥斯塔的获得效果。"),
}}
TOOL = {
    "type":"function", "name": NAME, "strict":False,
    "description":"终极模拟每轮基础收入、期望省钱和总等价经济。铃兰触发奥斯塔、投资人、奇迹连免和安洁莉娜，"
                  "免费次数跨轮。可比较1至4种假设。缺条件给标明假设的分支，不把部分Ban当成已开约。",
    "parameters":{"type":"object","additionalProperties":False,"required":["start","end","plans"],
                  "properties":{"start":_ROUND,"end":_ROUND,
                                "plans":{"type":"array","minItems":1,"maxItems":4,"items":_PLAN}}}
}


def _bounded(value, maximum):
    return type(value) is int and 0 <= value <= maximum


def _values(plan, key, length, maximum=60, default=0):
    if key not in plan:
        return [default] * length
    value = plan[key]
    rows = value if isinstance(value, list) else [value]*length
    if len(rows) != length or not all(_bounded(x, maximum) for x in rows):
        raise ValueError(f"{key} 请给0至{maximum}的整数，或按轮次列出{length}个值。")
    return rows


def _outcomes(cash, free, chance, cap):
    """Return mass, manual rolls, paid rolls and unused free charges.
    Exact finite-state recurrence. A fully spent round needs only four explicit
    steps for Angelina's cap, then independent geometric runs of free rolls.
    """
    if cap is None and chance >= 1 and cash + free:
        raise ValueError("奇迹已到100%连免，忽略时间时没有刷完的终点。请给每轮手刷次数上限。")
    live = {(cash, free): 1.0}
    steps = 4 if cap is None else cap
    for done in range(steps):
        next_states = defaultdict(float)
        for (money, left), prob in live.items():
            if not (money or left):
                yield prob, done, cash-money, 0
                continue
            if left > 1:
                next_states[money, left-1] += prob
                continue
            after = money - int(left == 0)
            if chance < 1:
                next_states[after, 0] += prob * (1-chance)
            if chance:
                next_states[after, 1] += prob * chance
        live = next_states
        if not live:
            return
    for (money, left), prob in live.items():
        if cap is None:
            # Only the last queued free charge can start a chain. Each paid
            # roll can do the same. Every chain consumes p/(1-p) free charges.
            expected = money + left + (money + bool(left)) * chance / (1-chance)
            yield prob, steps + expected, cash, 0
        else:
            yield prob, steps, cash-money, left


def _plan(plan, income, start):
    n = len(income)
    limit = [None]*n if plan["rolls"] == "刷完" else _values(plan,"rolls",n)
    reserve = _values(plan,"reserve",n)
    extras = _values(plan,"extra_free",n)
    mira = _values(plan,"miracle",n,999,None)
    invest = _values(plan,"investor",n,999,None)
    initial, copies, fired = plan.get("initial_free",0), plan.get("aosta",0), plan.get("prior",0)
    if not _bounded(initial,60) or not _bounded(copies,2) or not _bounded(fired,999) or (copies and "prior" not in plan):
        raise ValueError("请核对已有免费次数、铃兰前的奥斯塔张数和此前特质触发次数。已满可填 prior=4。")
    growth = 0
    if "angelina" in plan:
        if plan["angelina"] not in ("初始","精锐") or not _bounded(plan.get("miracle"),999):
            raise ValueError("自动追安洁莉娜的层数，请给初始或精锐形态，以及已开奇迹的单一起始层数。")
        growth = 1 if plan["angelina"] == "初始" else 2
    rows = []
    # Keep free charges and layers correlated when the cash limit cuts a run short.
    states = {(initial,mira[0]):1.0}
    for i, base in enumerate(income):
        check_cancelled()
        if reserve[i] > base:
            raise ValueError(f"第{start+i}轮基础收入只有{base}块，留钱不能超过这一轮的基础收入。")
        multiple = 1 if invest[i] is None else 2 + int(invest[i] >= 100)
        grants = [_aosta_grant(fired+j) for j in range(copies*multiple)]
        fired += len(grants)
        grant = sum(grants) + extras[i]
        bank, mean_layers, mean_chance = 0., 0., 0.
        rolls = paid = saved = carried = hit_cap = 0.
        following = defaultdict(float)
        for (unused, layers), mass in states.items():
            probability = 0 if layers is None else min(1, (72+layers)/400)
            mean_layers += mass * (layers or 0)
            mean_chance += mass * probability
            bank += mass * unused
            for prob, count, cost, tail in _outcomes(base-reserve[i], unused+grant, probability, limit[i]):
                weight = prob * mass
                rolls += weight*count
                paid += weight*cost
                saved += weight*(count-cost)
                carried += weight*tail
                hit_cap += weight*(count == limit[i])
                future = min(999, layers + growth*min(4, int(count))) if growth else mira[min(i+1,n-1)]
                following[tail,future] += weight
        if not isclose(sum(following.values()),1,abs_tol=1e-10) or not isclose(rolls,paid+saved,abs_tol=1e-10):
            raise ValueError("刷新概率或收支校验未通过。")
        rows.append(dict(round_no=start+i, cash=base, reserve=reserve[i], limit=limit[i],
                         bank=bank, aosta_grants=grants, other_free=extras[i], grant=grant,
                         miracle=mean_layers if mira[i] is not None else None, chance=mean_chance,
                         rolls=rolls, paid=paid, saved=saved, equivalent=base+saved, carried=carried,
                         reach=min(1,hit_cap) if limit[i] is not None else None))
        states = following
    total = {k: sum(r[k] for r in rows) for k in ("cash","rolls","saved","equivalent","paid")}
    total["after_refresh"] = total["cash"] - total["paid"]
    mean = {k: value/n for k, value in total.items()}
    return dict(label=plan["label"], rows=rows, mean=mean, total=total, remaining=rows[-1]["carried"])


_NUMBERS = {s: i for i, s in enumerate(("零", "一", "二", "三", "四", "五", "六", "七", "八", "九",
                                      "十", "十一", "十二", "十三", "十四", "十五")) if i}
_NUMBERS.update({str(n): n for n in range(1, 16)})
_SPAN = re.compile(r"(?<![\d一二三四五六七八九十])第?([\d一二三四五六七八九十]+)(?:回合|轮)?"
                   r"(?:到|至|[-~～—])第?([\d一二三四五六七八九十]+)(?:回合|轮)")


def interval_reference(question, members):
    """Counterfactual estimates for an unspecified composition, never infer fielded units."""
    if not {"奥斯塔", "铃兰"} <= members or not re.search("经济|省钱|预期|收益", question):
        return
    ranges = _SPAN.findall(re.sub(r"\s+", "", question))
    if len(ranges) != 1:
        return
    start, end = (_NUMBERS.get(token) for token in ranges[0])
    if not start or not end or end < start:
        return
    plans = []
    for rolls in (4, 8):
        line = dict(rolls=rolls, prior=4, aosta=1)
        plans.append(dict(label="未开奇迹", **line))
        if "安洁莉娜" in members:
            for form in ("初始", "精锐"):
                plans.append(dict(label=form+"安洁莉娜，奇迹从0层起", miracle=0, angelina=form, **line))
    for p in plans:
        p["label"] = f'每轮至多刷{p["rolls"]}次，' + p["label"]
    plans.append(dict(label="不手刷", rolls=0, prior=4, aosta=1))
    # Compute groups separately to respect the public limit on alternatives.
    rows = []
    for i in range(0, len(plans), 4):
        result = plan_refresh_income(start=start, end=end, plans=plans[i:i+4])
        for p in result["plans"]:
            rows.append([p["label"], round(p["total"]["saved"], 4), round(p["remaining"], 4),
                         round(p["total"]["equivalent"], 4)])
    return {"区间含首尾": [start, end], "基础资金合计": result["plans"][0]["total"]["cash"],
            "条件示例，玩家未必具备": "单靠阵营名不发钱。以下另假设铃兰每轮开始对准一张已触发至少4次的奥斯塔。"
                        "每轮新领3次，并非多轮合计上限。无投资人、无初始余次或其他赠送，未用结转。"
                        "另开奇迹的分支假设已满足激活，按安洁莉娜实际手刷在轮末叠层。若题设不同用 plan_refresh_income 另算。",
            "依次是方案、合计省费、末尾余次、含基础收入的总等价经济": rows, "口径": result["scope"]}


def plan_refresh_income(*, start, end, plans):
    if not _bounded(start,15) or not _bounded(end,15) or not 1 <= start <= end:
        raise ValueError("起止轮次请在第1至15轮内按先后给出。")
    labels = set()
    if not isinstance(plans,list) or not 1 <= len(plans) <= 4:
        raise ValueError("请比较一至四种刷店安排。")
    for p in plans:
        if (not isinstance(p,dict) or p.keys() - _PLAN["properties"].keys() or "rolls" not in p
                or not isinstance(label := p.get("label"),str) or not label.isprintable()
                or not 1 <= len(label.strip()) <= 32 or label != label.strip() or label in labels):
            raise ValueError("每组请给不同的简短名称和刷店安排。")
        labels.add(label)
    shop = snapshot("1.0.1")["ultimate_shop"]
    income = shop["income"][start:end+1]
    if len(income) != end-start+1 or shop["refresh_price"] != 1:
        raise ValueError("商店收入或刷新价格已改变，需要重新核对。")
    return dict(start=start, end=end, plans=[_plan(p,income,start) for p in plans],
                mechanisms=mechanism_reference(),
                scope="联合终极普通经济。现金只算各轮基础收入，余额不跨轮。每轮开店不算手刷，刷到指定次数或钱和免费次数耗尽即停。"
                      "免费次数先用，剩余跨轮。用完最后一次免费或付费手刷后才判定奇迹，按社区引擎估算。"
                      "cash 是发下的基础现金，扣掉付费手刷后才是当轮还能用于买牌等的金额。after_refresh 是扣后值，合计不跨轮共用。"
                      "total.saved 是整个区间实际用掉的免费次数，mean.saved 是每轮平均，remaining 是区间末剩余次数。"
                      "equivalent 为基础现金加节省额，不能拿去买人，奇迹产生的免费不重复入账。"
                      "reach 为刷够上限的概率。刷完模式忽略时间。只算明示的已激活盟约和触发，未计额外现金、利滚利、买卖及其他叠层。")
