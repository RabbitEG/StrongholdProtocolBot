"""Two preparations, one target, ordinary shop with whole-row freezing."""
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import comb, nextafter

from .match_pool import MATCH_FIELDS, match_pool
from .shop_budget import TOOL as BUDGET_TOOL, shop_window


NAME = "plan_shop_freeze"
TOOL = {
    "type": "function", "name": NAME, "strict": False,
    "description": "已知整局，单个干员还需买 1–3 张。比较现在买、冻结整排、直接过轮、继续刷，"
                   "计算本轮或下轮结束前买齐的概率。固定本数和普通买价，无升本、免费手刷或额外收入。",
    "parameters": {
        "type": "object", "additionalProperties": False,
        "required": ["level", "round_no", "budget", "operator", "need", "shown", "economy"],
        "properties": {
            **{k: MATCH_FIELDS[k] for k in ("level", "ban_code", "banned_covenants")},
            "operator": {"type": "string", "description": "本次只追这一个常驻干员。"},
            "round_no": {"type": "integer", "minimum": 1, "maximum": 14, "description": "当前回合编号，下一回合仍有商店。"},
            "budget": {"type": "integer", "minimum": 0, "maximum": 40, "description": "现在的余额，已包含本轮收入。"},
            "need": {"type": "integer", "minimum": 1, "maximum": 3, "description": "还须购买的张数，包含眼前尚未支付的。"},
            "shown": {"type": "integer", "minimum": 0, "maximum": 5, "description": "当前排还未买走的目标张数，没看到填 0。"},
            "empty_slots": {"type": "integer", "minimum": 0, "maximum": 5,
                            "description": "当前干员栏已经售出或为空的格数。锁店后这些格子下轮会补。"},
            "economy": {"enum": ["普通", "利滚利"], "type": "string",
                        "description": "默认按普通收入且余钱清零。仅当前坎诺特利滚利仍生效时选利滚利。"},
            "reserve": {"type": "integer", "minimum": 0, "maximum": 40,
                        "description": "本轮至少剩多少钱，买齐也不能动用。默认不限制，利滚利会另算留五。"},
            "taken": BUDGET_TOOL["parameters"]["properties"]["taken"],
        },
    },
}


@dataclass(frozen=True)
class Market:
    slots: int
    total: int
    copies: int
    price: int
    fee: int
    income: int
    carry: bool

    def next_funds(self, left):
        # Regulation I 1.0.1, 利滚利: capital=5, interest=1, max=1.
        return self.income + (left + int(left >= 5) if self.carry else 0)


@dataclass(frozen=True)
class Choice:
    buy: int
    action: str
    # Exact success by the next deadline, in the current prep, expected paid refreshes.
    score: tuple


def _solve(market, need, funds, shown, empty, reserve, *, rush=False):
    """Observe a row before optimizing. Only actual purchases change future draws."""
    m = market
    slots = m.slots
    zero, one = Fraction(0), Fraction(1)
    failure = (zero, zero, zero)

    def rank(choice):
        end, now, rolls = choice.score
        # At equal success, prefer earlier completion and then fewer paid rolls.
        primary = (now, end) if rush else (end, now)
        return (*primary, -rolls, choice.buy if end else -choice.buy, choice.action != "锁店")

    @lru_cache(None)
    def distribution(missing, fresh):
        sold = min(need - missing, m.copies)
        copies, stock = m.copies - sold, m.total - sold
        if not copies or not fresh:
            return ((0, one),)
        return tuple((hits, Fraction(comb(fresh, hits) * copies**hits * (stock-copies)**(fresh-hits), stock**fresh))
                     for hits in range(fresh+1) if copies < stock or hits == fresh)

    @lru_cache(None)
    def draw(later, money, missing, fresh, locked):
        totals = list(failure)
        for hits, weight in distribution(missing, fresh):
            values = best(later, money, missing, min(missing, hits+locked), 0).score
            for i, value in enumerate(values):
                totals[i] += weight * value
        return tuple(totals)

    def choices(later, money, missing, visible, blanks):
        floor = 0 if later else reserve
        if later:
            yield Choice(0, "停手", failure)
        for bought in range(min(visible, missing, (money-floor)//m.price) + 1):
            left = money - bought*m.price
            remaining = missing - bought
            if not remaining:
                yield Choice(bought, "买齐", (one, zero if later else one, zero))
                continue
            if not later:
                purse = m.next_funds(left)
                yield Choice(bought, "不锁过轮", draw(True, purse, remaining, slots, 0))
                if visible > bought:
                    # Freeze all unsold cards. A slot sold this turn also refills.
                    yield Choice(bought, "锁店", draw(True, purse, remaining, blanks+bought, visible-bought))
            if left >= floor + m.fee and (not later or left-m.fee >= remaining*m.price):
                end, now, rolls = draw(later, left-m.fee, remaining, slots, 0)
                yield Choice(bought, "再刷", (end, now, rolls + 1))

    @lru_cache(None)
    def best(later, money, missing, visible, blanks):
        return max(choices(later, money, missing, visible, blanks), key=rank)

    def probability(value):
        # Preserve the distinction between an extremely likely hit and certainty.
        result = float(value)
        return nextafter(1., 0.) if result == 1 and value < 1 else result

    def present(choice, money, blanks, visible):
        left = money - choice.buy*m.price
        end, now, rolls = choice.score
        row = dict(buy=choice.buy, action=choice.action, this_round=probability(now), by_next=probability(end),
                   expected_refreshes=float(rolls), left=left-(m.fee if choice.action == "再刷" else 0))
        if choice.action in ("锁店", "不锁过轮"):
            row.update(next_budget=m.next_funds(left),
                       next_fresh=blanks+choice.buy if choice.action == "锁店" else slots,
                       locked=visible-choice.buy if choice.action == "锁店" else 0)
        return row

    options = sorted(choices(False, funds, need, shown, empty), key=rank, reverse=True)
    menu = [present(c, funds, empty, shown) for c in options]
    result = dict(reserve=reserve, possible=bool(options[0].score[0]), best=menu[0], options=menu)
    money, missing = funds, need
    choice = options[0]
    misses = 0
    while choice.action == "再刷":
        money -= choice.buy*m.price + m.fee
        missing -= choice.buy
        misses += 1
        choice = best(False, money, missing, 0, 0)
    if misses:
        outcomes = dict(distribution(missing, slots))
        if 0 in outcomes:
            result["if_no_more_hits"] = dict(paid_refreshes=misses, stop_at=money, action=choice.action,
                                             next_budget=m.next_funds(money))
        if 1 in outcomes:
            left = menu[0]["left"]
            following = best(False, left, missing, 1, 0)
            result["if_next_row_has_one"] = present(following, left, 0, 1)
    # Do not retain a graph of exact fractions between requests.
    best.cache_clear()
    draw.cache_clear()
    distribution.cache_clear()
    return result


def plan_shop_freeze(store=None, *, level, round_no, budget, operator, need, shown, economy,
                     ban_code=None, banned_covenants=None, taken=None, empty_slots=0, reserve=0):
    pool = match_pool(store, ban_code, banned_covenants, level, None)
    config = pool.data["ultimate_shop"]
    slots = config["slots"][str(level)]
    for value, lo, hi, label in ((round_no,1,14,"当前回合"),(budget,0,40,"当前余额"),(need,1,3,"还要买的张数"),
                                 (shown,0,slots,"当前展示张数"),(empty_slots,0,slots,"空格数"),(reserve,0,budget,"本轮保留金额")):
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError(f"{label}须为 {lo} 到 {hi} 的整数。")
    if shown + empty_slots > slots:
        raise ValueError("展示张数加空格数超过本级商店的干员栏数。")
    if economy not in ("普通", "利滚利"):
        raise ValueError("仅支持普通经济，或当前仍生效的利滚利。")
    window, targets, occupied = shop_window(pool, [operator], taken, 0)
    name, card = next(iter(targets.items()))
    if card["reason"] and card["reason"] != "库存已空":
        raise ValueError(f"{name}{card['reason']}，无法在本局按这个本数追牌。")
    market = Market(slots, window.total, card["copies"], card["price"], window.fee,
                    config["income"][round_no+1], economy == "利滚利")
    def run(floor):
        return _solve(market, need, budget, shown, empty_slots, floor)
    main = run(reserve)
    result = dict(version=pool.data["version"], mode=pool.mode, ban_code=pool.code, level=level,
                  round_no=round_no, budget=budget, operator=name, need=need, shown=shown,
                  empty_slots=empty_slots, slots=slots, economy=economy, next_income=market.income,
                  taken=occupied, price=market.price, refresh_price=market.fee, copies=market.copies,
                  eligible_copies=market.total, **main,
                  scope="按社区引擎普通商店估算。两轮同本，只买目标，手牌有空，无额外收入、折扣、免费手刷或他人继续拿牌。"
                        "按下轮结束前买齐率最高选择，同率优先本轮买齐，再比平均手刷次数。每排看到后再决定。"
                        "冻结保留全部未售格，已展示牌即使库存归零也能买。未列占用按满库存。")
    result["rush"] = _solve(market, need, budget, shown, empty_slots, reserve, rush=True)["best"]
    if market.carry:
        result["carry_rule"] = "余钱结转，留够 5 额外得 1，每轮最多 1。"
        if reserve < 5 <= budget:
            result["save_five"] = run(5)["best"]
    if reserve:
        result["unrestricted"] = run(0)["best"]
    return result
