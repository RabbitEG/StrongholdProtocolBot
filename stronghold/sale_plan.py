"""Immediate, distinct-name shop purchase with an exact final board and sell order."""
from itertools import combinations

from .cancellation import check_cancelled
from .lineup_search import BOARD, CAP, _counts
from .match_pool import NAMES
from .pool_state import shop_price, snapshot


NAME = "plan_sale"
HAND = 10
# Pinned regulation I. Checked against Match.gd, SERVER_GAIN, SERVER_PRICE,
# SERVER_CHESS_SOLD, and placeableTokens in both forms. A stack takes one slot.
_STACK = frozenset("渡桥 伺夜 罗比菈塔 凯瑟琳 温蒂 涤火杰西卡 白铁 夜莺 Mon3tr 可露希尔 鸿雪 浊心斯卡蒂 机械师 缪尔赛思".split())
_FIXED = {"温蒂": (3, 6), "铸铁": (2, 4)}
_CEILINGS = {"宴": (3, 6), "海沫": (4, 8)}
_NEXT = frozenset(("褐果", "波登可"))
_CASH = {"type": "integer", "minimum": 0, "maximum": 200}
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "买眼前一张新干员并上场，求最少卖谁、腾手牌和换人的顺序。可指定买后留钱和在场盟约人数。"
                   "给当前场上、手牌、精锐及保护名单，均不重名。满手先腾格，另算不卖精锐和不留钱。不算刷新概率。",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["owned","hand","offer","budget"],
        "properties": {
            "owned": dict(NAMES, maxItems=CAP, description="当前上场常驻干员，可用存队。"),
            "hand": dict(NAMES, maxItems=HAND, description="可参与换阵的所有常规手牌干员。未参与的格数用 other_hand。"),
            "offer": {"type": "string","description": "已亮出的、还没持有的一位常驻干员。"},
            "elite": dict(NAMES, description="场上和手牌中已精锐的名字，其他人按初始。"),
            "keep": dict(NAMES, description="不许出售的人，仍允许换下或上场。"),
            "fixed": dict(NAMES, description="必须一直在场的人，不能卖。"),
            "sellable": dict(NAMES, description="指定时只允许卖名单内的人，仍要遵守 keep 和 fixed。"),
            "budget": dict(_CASH, description="现在有几块。"),
            "reserve": dict(_CASH, description="买完至少留几块，默认0。"),
            "price": dict(_CASH, description="眼前的买价，缺省按普通店和干员特质。"),
            "sell_prices": {"type":"object","additionalProperties":_CASH,
                            "description":"面板实际售价。宴、海沫随休整改变，可卖时需要给。"},
            "max_sales": {"type":"integer","minimum":0,"maximum":18},
            "other_hand": {"type":"integer","minimum":0,"maximum":10,
                           "description":"固定占住且不参与的其他普通手牌格数，默认零。手满时与 hand 合计10。"},
            "targets": {"type":"object","additionalProperties":{"type":"integer"},"maxProperties":3,
                        "description":"买入换人后要在场的盟约人数下限，可省略。"},
        }},
}


def _names(raw, valid, what):
    if (not isinstance(raw, list) or len(raw) > CAP + HAND
            or any(not isinstance(n, str) or n not in valid for n in raw) or len(set(raw)) != len(raw)):
        raise ValueError(f"请核对{what}，只用不重名、符合条件的常驻干员本名。")
    return tuple(raw)


def _number(value, maximum=200):
    return type(value) is int and 0 <= value <= maximum


def sale_price(name, elite, shown):
    if name in _CEILINGS and shown is None:
        raise ValueError(f"{name}的售价随休整变化。请给当前面板售价，或明确把{name}放进不卖名单。")
    if name in _CEILINGS and not 1 <= shown <= _CEILINGS[name][int(elite)]:
        raise ValueError(f"{name}的售价超出这一形态的范围，请核对精锐和面板。")
    return _FIXED.get(name, (1,1))[int(elite)] if shown is None else shown


def _steps(owned, hand, offer, budget, paid, prices, sold, final, other):
    """Sell first. A full hand needs a temporary deployment before buying.
    Withdraw surplus first, fill empty tiles, then swap using the hand slot.
    """
    board, bench = list(owned), list(hand)
    steps = []
    tokens = 0

    def record(action, who, out=None):
        assert 0 <= len(bench) + other + tokens <= HAND and len(board) <= CAP and budget >= 0
        steps.append(dict(action=action, name=who, out=out, cash=budget, hand_used=len(bench)+other+tokens))

    for n in sold:
        (board if n in board else bench).remove(n)
        budget += prices[n]
        record("卖出", n)
    if len(bench) + other == HAND:
        # Prefer an operator who will stay on the board. A deployable summon
        # creates a token stack in the vacated slot, so cannot free it here.
        free = min((n for n in bench if n not in _STACK), key=lambda n: n not in final)
        bench.remove(free)
        board.append(free)
        record("先上场腾格", free)
    budget -= paid
    bench.append(offer)
    record("买入", offer)
    outgoing = [n for n in board if n not in final]
    incoming = sorted((n for n in final if n not in board), key=lambda n: n in _STACK)
    while len(outgoing) > len(incoming):
        n = outgoing.pop()
        board.remove(n)
        bench.append(n)
        record("撤回", n)
    empty = len(incoming) - len(outgoing)
    for i, n in enumerate(incoming):
        out = None if i < empty else outgoing[i-empty]
        if out:
            board.remove(out)
            bench.append(out)
        bench.remove(n)
        board.append(n)
        tokens += int(n in _STACK)
        record("换上" if out else "上场", n, out)
    assert set(board) == set(final)
    return steps, bench, tokens


def _search(owned, hand, offer, elite, fixed, prices, targets, bonds, other, limit, budget, paid, reserve):
    # Every final lineup contains the offer. For a fixed lineup and number
    # of sales, the highest remaining prices give an exact cash upper bound.
    # A prefix of that list attains it. If all hand cards make token stacks,
    # the first sale MUST be from hand to make a slot before buying.
    current = frozenset(owned)
    pool = [n for n in (*owned, *hand) if n not in fixed]
    full = len(hand) + other == HAND
    must_sell_hand = full and not any(n not in _STACK for n in hand)
    order = sorted(prices, key=lambda n: (-prices[n], n in elite, n in current))
    results, examined, eligible = {}, 0, 0
    if len(fixed) == CAP:
        return results, examined, eligible
    for size in range(min(len(pool), CAP - len(fixed) - 1), -1, -1):
        for group in combinations(pool, size):
            if examined % 256 == 0:
                check_cancelled()
            examined += 1
            final = (*fixed, *group, offer)
            counts = _counts(final, targets, bonds)
            if any(counts[k] < want for k, want in targets.items()):
                continue
            eligible += 1
            members = frozenset(final)
            left = len(current - members)
            added = len(members - current) - 1
            required = len(pool) - size + other + len((members-current) & _STACK) - HAND
            for protect in ([False, True] if elite & prices.keys() else [False]):
                sellers = [n for n in order if n not in members and not (protect and n in elite)]
                if must_sell_hand:
                    first = next((n for n in sellers if n in hand), None)
                    if not first:
                        continue
                    sellers.remove(first)
                    sellers.insert(0,first)
                balance = budget - paid
                for k in range(min(limit, len(sellers)) + 1):
                    if k:
                        balance += prices[sellers[k-1]]
                    if k < max(required, int(must_sell_hand)):
                        continue
                    for goal in ((reserve, 0) if reserve and not protect else (reserve,)):
                        key = protect, goal, k
                        score = (max(0, goal-balance), left, added, -balance,
                                 sum(n in elite for n in sellers[:k]), sum(n in current for n in sellers[:k]))
                        if key not in results or score < results[key][0]:
                            results[key] = (score, tuple(sellers[:k]), final, counts, balance)
                    if balance >= reserve:
                        break
    return results, examined, eligible


def plan_sale(*, owned, hand, offer, budget, reserve=0, price=None, elite=None, keep=None, fixed=None,
              sellable=None, sell_prices=None, targets=None, max_sales=18, other_hand=0):
    data = snapshot("1.0.1")
    bonds = {r["name"]: frozenset(r["covenants"]) for r in data["operators"] if not r["special"]}
    owned = _names(owned, bonds, "在场名单")
    hand = _names(hand, bonds, "手牌")
    held = (*owned, *hand)
    if len(owned) > CAP or not _number(other_hand, HAND) or len(hand)+other_hand > HAND:
        raise ValueError("上场限8人，普通手牌含其他占用共10格。")
    if len(set(held)) != len(held) or not isinstance(offer, str) or offer not in bonds or offer in held:
        raise ValueError("只算眼前新买一张常驻干员，场上、手牌和买入者不能重名。对子晋升请另算。")
    if not _number(budget) or not _number(reserve) or not _number(max_sales, 18) or price is not None and not _number(price):
        raise ValueError("余额、留钱和买价须为0至200的整数，最多卖0至18人。")
    targets = {} if targets is None else targets
    if not isinstance(targets,dict) or len(targets)>3 or any(
            k not in BOARD or not _number(v, CAP) or v == 0 for k,v in targets.items()):
        raise ValueError("请给至多三个按不同名在场人数计的盟约，目标1至8人。")
    keep = _names([] if keep is None else keep, held, "不卖名单")
    fixed = _names([] if fixed is None else fixed, owned, "留场名单")
    elite = frozenset(_names([] if elite is None else elite, held, "精锐名单"))
    allowed = held if sellable is None else _names(sellable, held, "允许卖出的名单")
    shown = {} if sell_prices is None else sell_prices
    if not isinstance(shown,dict) or any(n not in held or not _number(v) for n,v in shown.items()):
        raise ValueError("请按已有干员的名字填面板实际售价，范围为0至200的整数。")
    tier = next(r["tier"] for r in data["operators"] if r["name"] == offer)
    paid = price if price is not None else shop_price(data["ultimate_shop"], offer, tier)
    prices, excluded = {}, {}
    for n in allowed:
        if n in keep or n in fixed or max_sales == 0:
            continue
        if n in ("伊桑","吉星"):
            excluded[n] = "售出触发随机拿人或特殊招募，未列作卖出选项"
            continue
        prices[n] = sale_price(n, n in elite, shown.get(n))
    results, examined, eligible = _search(owned, hand, offer, elite, fixed, prices, targets, bonds, other_hand,
                                           max_sales, budget, paid, reserve)

    def best(protect=False, goal=reserve):
        if protect and not elite.intersection(prices):
            protect = False
        choices = [(max(0,goal-row[-1]), k, row) for (safe,target,k),row in results.items()
                   if safe == protect and target == goal]
        if not choices:
            if len(fixed) == CAP:
                reason = "8个在场位置都已锁定，无法上新人。"
            elif not eligible:
                reason = "现有人员和这张新牌无法同时达到在场人数要求。"
            else:
                reason = "在允许出售和换人的范围内，无法同时腾出买牌、上场及召唤物所需的位置。"
            return dict(feasible=False, reason=reason)
        short, count, (_, sold, final, counts, cash) = min(choices)
        if short:
            return dict(feasible=False, short=short, short_to_buy=max(0,-cash), max_income=cash+paid-budget,
                        reason=f"满足位置和盟约条件后，买入并留{goal}块还差{short}块。")
        steps, bench, tokens = _steps(owned, hand, offer, budget, paid, prices, sold, final, other_hand)
        fewer = [max(0,goal-x[-1]) for _,k,x in choices if k<count]
        return dict(feasible=True, sales=count, sell=list(sold), sold_elite=sorted(elite.intersection(sold)),
                    gain=cash+paid-budget, cash=cash, reserve=goal, fewer_short=min(fewer) if fewer else None,
                    board=list(final), hand=bench, tokens=tokens, counts=counts, steps=steps,
                    next_extra=sum(1 + (n in elite) for n in sold if n in _NEXT))

    plan = best()
    result = dict(offer=offer, price=paid, budget=budget, reserve=reserve, elite=sorted(elite),
                  keep=list(keep), fixed=list(fixed), other_hand=other_hand, targets=targets, current=_counts(owned,targets,bonds),
                  prices=prices, excluded=excluded, examined=examined, eligible=eligible, best=plan,
                  scope="规程序列Ⅰ联合终极，按眼前已亮牌和不同名常驻干员算。只卖列出的可卖者，普通和精锐基础售价均为1块，特质和面板另计。"
                        "先少卖，再少换下、少调手牌上场，同档多留钱。只看最终在场人数，调和只加已有核心。"
                        "可重排到合法地面格。原有召唤物已放好，新上场的召唤物各留一格。"
                        "无装备、机变、临时区或额外奖励，不处理随机售出效果。留钱是余额要求，不保证有利息。")
    if elite.intersection(prices):
        result["protect_elite"] = best(True)
    if reserve:
        result["without_reserve"] = best(goal=0)
    return result
