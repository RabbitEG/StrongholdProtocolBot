"""Conditional multi-round recruitment, using the ordinary regulation I shop."""
import json
import re

import numpy as np

from .cancellation import check_cancelled
from .level_route import _integer
from .match_pool import MATCH_FIELDS, NAMES, match_pool
from .pool_state import promotion_copies, shop_price, snapshot
from .round_budget import Plan
from .round_rewards import ECONOMY_FIELDS, base_income, settlements

NAME = "plan_collection"
TURN = {"type": "integer", "minimum": 1, "maximum": 14}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "联合终极从开局逐轮凑齐多人。以给定升本路线为基准，可同时搜索早升、晚升、留低本刷对子。模拟过渡买人、留对子碰精、免费三选一、"
                   "锁店与悬赏到账，自动给未吃赏金对照。再换升本轮和战力预算比较。须先确定全员留池的局。",
    "parameters": {"type": "object", "required": ["targets", "upgrades"], "additionalProperties": False,
        "properties": {
            **{k: MATCH_FIELDS[k] for k in ("ban_code", "banned_covenants")},
            "targets": dict(NAMES, minItems=1, maxItems=8, description="各拿到至少一张，含免费领取。"),
            "upgrades": {"type": "array", "items": TURN, "maxItems": 5, "uniqueItems": True,
                         "description": "依次升二至最高本的轮次。每轮最多升一次。"},
            "strategy": {"type":"string","enum":["普通","复奏","二重奏"],"description":"复奏策略每轮首次晋升额外一次奖励，不能和利滚利同选。"},
            "economy": {"type": "string", "enum": ["普通", "利滚利"], "description": "默认普通。"},
            "deadline": dict(TURN, description="默认14。"),
            "save_until": {"type": "integer", "minimum": 0, "maximum": 14,
                           "description": "利滚利到哪轮尽量留5停刷，仍可买目标。默认9。"},
            "fighters": {"type": "array", "maxItems": 14, "items": {"type": "integer", "minimum": 0, "maximum": 6},
                         "description": "从第1轮逐轮自然排额外买过渡干员的预算上限，默认[4]，如[4,0,3]。不保证买到或击倒。"},
            "bounties": dict(ECONOMY_FIELDS["bounties"], description="条件情景，另给零赏金对照。省略示例为3轮2块两场、9轮3块、11轮2块均自己击倒。空数组只算无赏。"),
            "pursue": {"type": "boolean", "description": "默认顺路买最后一张碰精，另跑不追对照。假则仅自然合成。"},
            "search": {"type":"boolean", "description":"常规运营首组默认搜索各升本点和低本找对子，独立验证。固定路线或仅作辅助试算时可关闭。"},
            "goal": {"type":"string", "enum":["fastest","by_deadline"], "description":"fastest 比较平均集齐轮次，by_deadline 比较截止轮集齐率。两者都不能证明理论最早轮次。"},
            "trials": {"type": "integer", "minimum": 1000, "maximum": 30000, "description": "每组默认一万局。"},
            "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647},
        }},
}


def best_case(text):
    """An explicitly favourable draw sequence calls for a feasibility argument."""
    return bool(re.search(r"最早|最快|最少.{0,4}(?:轮|回合)|极限.{0,4}(?:轮|回合)", text)
                and re.search(r"理论(?:上)?[，, ]?(?:最早|最快|最少)|极限|天胡|运气(?:足够|够|特别|非常|很|最|极)?好|"
                              r"好运|最优来牌|最好.{0,4}(?:情况|来牌)", text))


def relevant(text):
    return bool(re.search(r"拿到|集齐|拿齐|凑[齐出]|买[到齐]|抽[到齐]|找齐|成型|搜齐|碰对子|找对子|留对子|补战力", text)
                and (best_case(text) or re.search(r"尽快|最快|运营|每(?:个回合|回合|轮)|逐轮|逐回合|几轮|哪轮|跨轮|开局|几回合|第[一二三四五六七八九十0-9]+(?:轮|回合)", text)))


def search_arguments(raw, question, previous):
    """Expand once per task, keeping fixed-route calculations reproducible."""
    fixed = re.search(r"(?:固定|只算|严格按|不要改|不改|不比较).{0,16}(?:升本|路线|节奏|日程)", question)
    searched = any(name == NAME and data.get("search") for name, data in previous)
    try:
        args = json.loads(raw)
    except (ValueError, TypeError):
        return raw
    if not isinstance(args, dict) or not isinstance(args.get("upgrades"), list):
        return raw
    # Only a single requested strategy applies to every batch. In a comparison
    # each call may represent a different strategy, including the ordinary control.
    if (re.search(r"二重奏|策略(?:\s*·)?\s*复奏|复奏\s*(?:策略|[（(]策略[）)]|开局|局)|(?:用|玩|选|带)复奏", question)
            and not re.search(r"不(?:使用|采用|用|玩|带|选|考虑)|排除|对比|比较|换成|利滚利|坎诺特|"
                              r"策略\s*·(?!\s*(?:复奏|二重奏))|[两二三四五六七八九十多2-9]\s*[个种套]?策略", question)):
        args["strategy"] = "复奏"
    if args["upgrades"] and not fixed and not searched and not best_case(question):
        args.setdefault("search", True)
    elif "strategy" not in args:
        return raw
    return json.dumps(args, ensure_ascii=False)


def review(answer, measured):
    # A single conditional hit rate and an aside about bounties can coexist
    # with an overall forecast which ignores both. Request one factual check.
    mentions = (r"悬赏|赏金|奖励怪", r"三选一|碰精|晋升奖励|升精奖励|对子")
    excluded = re.search(r"(?:不计|未计|不含|不考虑|未考虑|忽略|排除|没有计入).{0,16}(?:赏金|悬赏|晋升奖励|升精奖励|三选一)", answer)
    if (not all(re.search(term, answer) for term in mentions)
            or (not measured and excluded) or not re.search(r"轮|回合|[Rr]\d|collection-", answer)):
        return ("核对逐轮拿人方案。对照补战力拿赏与没拿、碰精三选一免费补缺，说明如何影响升本和集齐。"
                "已有同口径结果就引用，若只算了单次奖励，可用 plan_collection 补算。遵守题设排除项。")
    return ""


def _schedule(upgrades, fighters, economy, deadline, credits=None):
    # Reserve mandatory costs without using knowledge of future bounty wins.
    steps = []
    for r in range(1, deadline + 1):
        lv = 1 + sum(t <= r for t in upgrades)
        step = dict(round_no=r, spend=fighters[r-1], end_level=lv, ceiling=lv)
        # With no carry each round is independent. This only checks money
        # available at the opening, never reduces a previous reserve.
        if economy == "普通" and credits and credits.get(r):
            step["extra"] = credits[r]
        steps.append(step)
    p = Plan(round_no=1, level=1, budget=base_income(1), deadline=deadline,
             upgrade_price=snapshot()["ultimate_shop"]["upgrade_prices"][0], economy=economy, steps=steps)
    if p.start_need() > p.budget:
        raise ValueError("不预支赏金时无法保证这套升本与战力预算。请推迟升本或减少过渡开销。")
    lv, quote = 1, p.quote
    for s in steps:
        r = s["round_no"]
        level, cost, quote = next(p.upgrades(r, lv, quote))
        yield dict(round_no=r, opening=lv, level=level, upgrade=cost,
                   fighters=s["spend"], reserve=p.floor(r, level, quote, 0))
        lv = level


class Market:
    def __init__(self, pool, targets, duet=False):
        self.duet = duet
        rows = sorted((r for r in pool.rows if not pool.blocked(r)), key=lambda r: r["tier"])
        names = [r["name"] for r in rows]
        if set(targets) - set(names):
            raise ValueError("本局普通商店出池：" + "、".join(sorted(set(targets) - set(names))))
        cfg = pool.data["ultimate_shop"]
        self.rules = cfg["promotion"]
        self.fee = cfg["refresh_price"]
        self.prices = cfg["upgrade_prices"]
        self.slots = {int(k): v for k, v in cfg["slots"].items()}
        # Column zero is an empty slot, never selectable.
        self.tier = np.array([0] + [r["tier"] for r in rows])
        self.price = np.array([0] + [shop_price(cfg, r["name"], r["tier"]) for r in rows])
        self.need = np.array([0] + [promotion_copies(r["name"], r["traits"]) for r in rows])
        self.stock = np.array([0] + [cfg["pool_copies"][str(r["tier"])] for r in rows])
        self.wanted = np.array([False] + [n in targets for n in names])
        self.ids = np.flatnonzero(self.wanted)
        self.deck = np.repeat(np.arange(len(self.stock)), self.stock)
        self.size = {lv: int(self.stock[self.tier <= lv].sum()) for lv in self.slots}
        if not self.size[1]:
            raise ValueError("本局缺一阶商店数据。")

    def reward_tier(self, level):
        return min(level + self.rules["tierOffset"], self.rules["maxTier"])


class Trials:
    def __init__(self, market, n, seed):
        self.m = market
        self.n = n
        self.rng = np.random.default_rng(seed)
        self.held = np.zeros((n, len(market.stock)), dtype=np.int8)
        self.row = np.zeros((n, max(market.slots.values())), dtype=int)
        self.cash = np.zeros(n, dtype=int)
        self.missing = np.full(n, len(market.ids))
        self.promotions = np.zeros(n, dtype=int)
        self.gifts = np.zeros(n, dtype=int)
        self.duet_used = np.zeros(n, dtype=bool)
        self.bonus = np.zeros(n, dtype=int)
        self.extra = np.zeros(n, dtype=int)
        self.low_rolls = np.zeros(n, dtype=int)
        self.held_third = np.zeros(n, dtype=bool)
        self.ready = np.zeros(n, dtype=bool)
        self.offer = np.zeros(n, dtype=bool)
        self.finished = np.zeros(n, dtype=int)

    def draw(self, ids, level, *, refill=False):
        """Independent slots weighted by remaining shares, including locked holes."""
        m = self.m
        width = m.slots[level]
        if refill:
            i, j = np.where(self.row[ids, :width] == 0)
            i = ids[i]
        else:
            i, j = np.repeat(ids, width), np.tile(np.arange(width), len(ids))
        while len(i):
            # Rejection against the handful of purchased copies avoids rebuilding
            # a full discrete CDF per trial and per refresh.
            pos = self.rng.integers(m.size[level], size=len(i))
            cards = m.deck[pos]
            ok = self.rng.random(len(i)) * m.stock[cards] >= self.held[i, cards]
            self.row[i[ok], j[ok]] = cards[ok]
            i, j = i[~ok], j[~ok]

    def gift(self, ids, level):
        """Weighted sampling without repeating a name; descend only on shortage."""
        m = self.m
        tier = m.reward_tier(level)
        left = m.stock - self.held[ids]
        priority = np.where((left > 0) & (m.tier <= tier), m.tier, -1)
        # Exponential races order each tier by stock; bounded tie term never
        # promotes a lower tier above an available higher one.
        keys = priority + np.exp(-self.rng.exponential(size=left.shape) / np.maximum(1, left))
        k = m.rules["count"]
        options = np.argsort(-keys, axis=1)[:, :k]
        options[np.take_along_axis(priority, options, axis=1) < 0] = 0
        have = self.held[ids[:, None], options]
        scores = 4 * (m.wanted[options] & (have == 0)) + 2 * (have + 1 == m.need[options]) + (options > 0)
        return options[np.arange(len(ids)), scores.argmax(axis=1)]

    def take(self, ids, columns, level):
        m = self.m
        cards = self.row[ids, columns]
        self.row[ids, columns] = 0
        self.cash[ids] -= m.price[cards]
        free = False
        pending = None
        while len(ids):
            hit = m.wanted[cards] & (self.held[ids, cards] == 0)
            self.missing[ids] -= hit
            if free:
                self.gifts[ids] += hit
            self.held[ids, cards] += 1
            merge = self.held[ids, cards] == m.need[cards]
            promoted = ids[merge]
            self.held[promoted, cards[merge]] = 3
            self.promotions[promoted] += 1
            # Draw each reward only after the preceding choice has updated
            # inventory. A chain can add normal offers but never a second bonus.
            if m.duet and len(promoted):
                first = promoted[~self.duet_used[promoted]]
                if len(first):
                    self.duet_used[first] = True
                    self.bonus[first] += 1
                    if pending is None:
                        pending = np.zeros(self.n, dtype=int)
                    pending[first] += 1
            if pending is None:
                ids = promoted
            else:
                pending[promoted] += 1
                ids = np.flatnonzero(pending)
                pending[ids] -= 1
            if not len(ids):
                break
            cards = self.gift(ids, level)
            ids, cards = ids[cards > 0], cards[cards > 0]
            free = True

    def buy(self, ids, level, keep, kind, cap=None, *, save_last=False):
        """Repeated best affordable target, natural filler, or a single last copy."""
        m = self.m
        for _ in range(1 if kind == "pair" else m.slots[level]):
            if not len(ids):
                break
            cards = self.row[ids]
            have = self.held[ids[:, None], cards]
            funds = self.cash[ids] - keep
            if cap is not None:
                funds = np.minimum(funds, cap[ids])
            valid = (cards > 0) & (m.price[cards] <= funds[:, None])
            if kind == "target":
                score = m.tier[cards] * (m.wanted[cards] & (have == 0))
            elif kind == "build":
                # Either turn a single into a pair, or start the special
                # two-copy recipe. Never consume the last card at a dead tier.
                valid &= (have + 1 == m.need[cards] - 1)
                score = 10 - m.price[cards]
            elif kind == "fighter":
                if save_last:
                    valid &= have + 1 < m.need[cards]
                # Prefer transitions that also build a pair.
                duplicate = (cards[:, :, None] == cards[:, None, :]).sum(axis=2) > 1
                score = (~m.wanted[cards] & (have < m.need[cards])) * (
                    1 + 4 * (have > 0) + 2 * duplicate + (m.need[cards] == 2))
            else:
                needed = m.ids[m.tier[m.ids] == m.reward_tier(level)]
                if not len(needed):
                    return
                valid &= (self.held[np.ix_(ids, needed)] == 0).any(axis=1)[:, None]
                score = (have + 1 == m.need[cards]) * (10 - m.price[cards])
            scores = valid * score
            cols = scores.argmax(axis=1)
            ok = scores.max(axis=1) > 0
            ids, cols = ids[ok], cols[ok]
            paid = m.price[self.row[ids, cols]]
            if cap is not None:
                cap[ids] -= paid
            if kind == "pair":
                self.extra[ids] += paid
            self.take(ids, cols, level)
            ids = ids[self.missing[ids] > 0]

    def run(self, schedule, economy, save_until, credits, pursue, *, farm=False, observe=0):
        m = self.m
        complete, spend, gifts = [], {}, {}
        for s in schedule:
            check_cancelled()
            self.duet_used.fill(False)
            r, old, lv = s["round_no"], s["opening"], s["level"]
            keep = s["reserve"]
            ids = np.flatnonzero(self.missing)
            self.cash[ids] += base_income(r) + credits.get(r, 0) - s["upgrade"]
            self.draw(ids, old, refill=True)
            if r == observe:
                # The choice must be observable BEFORE any spending or upgrading.
                opening = self.row[ids]
                copies = self.held[ids[:, None], opening]
                self.offer[ids] = ((opening > 0) & (copies > 0) & (copies < m.need[opening])).any(axis=1)
            # Natural offers survive an upgrade. If a lower reward tier is the
            # only useful one, process this whole row before upgrading.
            natural = old if old != lv and m.reward_tier(lv) not in m.tier[m.ids] else lv
            # Before any target is for sale, a low-level reroll can still
            # buy a pair. A ready third card can be frozen for the next tier.
            low = farm and lv < m.tier[m.ids].min()
            save_last = low and m.reward_tier(natural) not in m.tier[m.ids]
            if s["fighters"]:
                cap = np.full(self.n, s["fighters"])
                self.buy(ids, natural, keep, "fighter", cap, save_last=save_last)
                spend[r] = round(float((s["fighters"] - cap).mean()), 4)
            self.buy(ids, natural, keep, "target")
            while len(ids):
                if low:
                    self.buy(ids, natural, keep, "build")
                if lv < m.tier[m.ids].min():
                    held = self.held[ids]
                    self.ready[ids] |= ((held > 0) & (held == m.need - 1)).any(axis=1)
                if pursue:
                    self.buy(ids, natural, keep, "pair")
                cards = self.row[ids]
                lock = (m.wanted[cards] & (self.held[ids[:, None], cards] == 0)).any(axis=1)
                if low and r < len(schedule) and (m.reward_tier(lv) in m.tier[m.ids] or m.reward_tier(lv+1) in m.tier[m.ids]):
                    third = ((cards > 0) & (self.held[ids[:, None], cards] + 1 == m.need[cards])).any(axis=1)
                    self.held_third[ids] |= third
                    lock |= third
                self.row[ids[~lock]] = 0
                eligible = m.ids[m.tier[m.ids] <= lv]
                prices = np.where(self.held[np.ix_(ids, eligible)] == 0, m.price[eligible], 999)
                minimum = prices.min(axis=1, initial=999)
                if low:
                    minimum = np.where(self.missing[ids] > 0, 0, minimum)
                stop = 5 if economy == "利滚利" and r <= save_until else 0
                floor = np.maximum(stop, keep + (minimum if r == len(schedule) else 0))
                ids = ids[~lock & (minimum < 999) & (self.cash[ids] >= floor + m.fee)]
                if not len(ids):
                    break
                self.cash[ids] -= m.fee
                if low:
                    self.low_rolls[ids] += 1
                natural = lv
                self.draw(ids, lv)
                self.buy(ids, lv, keep, "target")
            self.finished[(self.finished == 0) & (self.missing == 0)] = r
            complete.append(round(float(np.mean(self.missing == 0)), 6))
            hits = int(np.count_nonzero(self.gifts))
            if hits and hits != next(reversed(gifts.values()), 0):
                gifts[r] = hits
            if economy == "利滚利":
                self.cash += self.cash >= 5
            else:
                self.cash.fill(0)
        self.finished[self.finished == 0] = len(schedule) + 1
        return dict(pursue=pursue, credits=credits, complete=complete, mean_bonus_offers=float(self.bonus.mean()), mean_fighter_cost=spend,
                    promoted=float(np.mean(self.promotions > 0)), free_target=float(np.mean(self.gifts > 0)),
                    gift_cumulative_counts=gifts, mean_pair_spend=float(self.extra.mean()))


def plan_collection(store=None, *, targets, upgrades, ban_code=None, banned_covenants=None, deadline=14,
                    economy="普通", save_until=9, fighters=None, bounties=None, pursue=True, trials=10000, seed=42,
                    search=False, goal="fastest", strategy="普通"):
    if strategy not in ("普通", "复奏", "二重奏") or strategy != "普通" and economy != "普通":
        raise ValueError("集齐模拟的策略参数仅支持普通或复奏，复奏不能叠加利滚利。")
    if type(search) is not bool or goal not in ("fastest", "by_deadline"):
        raise ValueError("请核对路线搜索开关与集齐目标。")
    _integer(deadline, 1, 14, "截止轮")
    _integer(save_until, 0, 14, "保息截止轮")
    _integer(seed, 0, 2147483647, "种子")
    _integer(trials, 1000, 30000, "样本数")
    if type(pursue) is not bool or economy not in ("普通", "利滚利"):
        raise ValueError("请核对经济模式和碰精开关。")
    if not isinstance(upgrades, list) or len(upgrades) > 5 or any(
            _integer(r, 1, deadline, "升本轮") <= prev for prev, r in zip([0]+upgrades, upgrades)):
        raise ValueError("升本轮必须递增且最多五次。")
    fighters = [4] if fighters is None else fighters
    if not isinstance(fighters, list) or len(fighters) > deadline:
        raise ValueError("过渡预算请从第一轮填到截止轮以内。")
    budgets = [_integer(v, 0, 6, "过渡预算") for v in fighters] + [0] * (deadline - len(fighters))
    pool = match_pool(store, ban_code, banned_covenants, 6, None)
    names = pool.names(targets)
    if not 1 <= len(names) <= 8:
        raise ValueError("请指定一至八名不同的目标。")
    market = Market(pool, names, duet=strategy != "普通")
    example = bounties is None
    if example:
        bounties = [dict(round_no=r, coin=c, outcomes=["自己"] * (2 if r == 3 else 1))
                    for r, c in ((3, 2), (9, 3), (11, 2)) if r < deadline]
    events = settlements(bounties)
    credits = {e["credit"]: e["mine"] for e in events if e["mine"] and e["credit"] <= deadline}
    scenarios = [{}, credits] if credits else [{}]
    try:
        schedule = list(_schedule(upgrades, budgets, economy, deadline))
    except ValueError:
        if not credits or economy != "普通":
            raise
        schedule = list(_schedule(upgrades, budgets, economy, deadline, credits))
        conditional = True
    else:
        conditional = False
    cases = [Trials(market, trials, seed).run(schedule, economy, save_until, income, chase)
             for income in scenarios if not conditional or income
             for chase in ([False, True] if pursue else [False])]
    result = dict(strategy="复奏" if market.duet else "普通", conditional_only=conditional, version=pool.data["version"], ban_code=pool.code, targets=list(names), economy=economy,
                save_until=save_until, seed=seed, trials=trials, schedule=schedule, settlements=events,
                illustrative=example, cases=cases,
                assumptions="模拟各目标至少一张。首轮升本价5，先留必需升级费，不预支赏金。complete从第1轮起为累计集齐率。按旧本自然排买过渡，"
                "优先凑对，目标按高阶优先，买不起锁店补空位。顺路追精每排至多另买一张，升本后奖励阶无目标则可升前碰。"
                "普通晋升按当时本数加一封顶六阶，按库存不重名三选一，优先免费补缺，能连合。"
                "利滚利保息只限制手刷，不限制买牌。悬赏只作给定击倒条件，未核实战力。"
                "社区库存模型，假定手牌与部署位足够，不计队友占池、卖牌、其他特质和额外刷新。")
    if market.duet:
        result["assumptions"] += "复奏每轮首次晋升额外一次三选一，连锁不重复触发。mean_bonus_offers 为局均额外奖励次数。"
    if search:
        from .collection_search import compare
        result["search"] = compare(market, upgrades, budgets, economy, save_until, scenarios,
                                   pursue, trials, seed, goal)
    return result
