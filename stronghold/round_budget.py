"""A conditional spending plan with shared decisions until a reward is known."""
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
from math import inf

from .level_route import _integer
from .pool_state import snapshot
from .round_rewards import ECONOMY_FIELDS, base_income, settlements

NAME = "plan_round_budget"
_CASH = {"type": "integer", "minimum": 0, "maximum": 200}
_R = {"type": "integer", "minimum": 1, "maximum": 15}
_LEVEL = {"type": "integer", "minimum": 1, "maximum": 6}
_STEP = {
    "round_no": _R,
    "income": dict(_CASH, description="指定未来当轮的基础收入总数，替换而非追加。未写按终极基础值。"),
    "extra": dict(_CASH, description="未来当轮在首笔付款前确定的额外现金。"),
    "due": dict(_CASH, description="先付这笔钱，之后才能领late。"),
    "late": dict(_CASH, description="付完due才到账，仅可用于之后的操作。"),
    "spend": dict(_CASH, description="另须付的金额，不含due、手刷和升本。"),
    "reserve": dict(_CASH, description="本轮结束至少剩余的现金，不扣款。"),
    "free": dict(_CASH, description="该轮新领免费手刷次数。当前已有的只填initial_free。"),
    "rolls": dict(_CASH, description="这一轮必须手刷几次，不含自然开店。"),
    "opening_level": dict(_LEVEL, description="本轮自然开店最低本数。"),
    "end_level": dict(_LEVEL, description="最迟本轮结束前应达本数。"),
    "ceiling": dict(_LEVEL, description="本轮结束允许的最高本数，可限制暂缓升级。"),
}
_REWARD = {
    "type": "object", "required": ["round_no", "kind", "options"], "additionalProperties": False,
    "properties": {
        "round_no": _R, "kind": {"type": "string", "enum": ["任选", "随机"]},
        "options": {"type": "array", "minItems": 2, "maxItems": 6, "items": {
            "type": "object", "additionalProperties": False, "required": ["label"], "properties": {
                "label": {"type": "string", "maxLength": 30},
                "cash": dict(_CASH, description="该结果在due前领到的现金。"),
                "late": dict(_CASH, description="该结果付完due才领到的钱。"),
                "free": dict(_CASH, description="可用于本轮的免费手刷次数。"),
                "probability": {"type": "number", "minimum": 0, "maximum": 1,
                                "description": "只填题中明确随机概率，须全填且和为1。未知全部省略。"},
            }}},
    },
}
FIELDS = {
    **ECONOMY_FIELDS,
    "round_no": _R, "deadline": dict(_R, description="要核算至哪一轮，含该轮。"),
    "budget": dict(_CASH, description="现在现金，已含本轮已发收入。"),
    "initial_free": dict(_CASH, description="手中尚余的免费手刷次数。"),
    "level": dict(_LEVEL, description="当前本数。不涉及升本时可不填。"),
    "upgrade_price": dict(_CASH, description="当前面板升一本的价格，不从轮次推测。"),
    "target": dict(_LEVEL, description="要升到的本数；未指定且各轮没等级要求则不升。"),
    "by_opening": {"type": "boolean", "description": "目标轮自然开店时须达标，默认允许当轮再升。"},
    "economy": {"type": "string", "enum": ["普通", "利滚利", "只结转"],
                "description": "普通清零。利滚利全程带钱留5多1。只结转限题设本金全带无息。"},
    "steps": {"type": "array", "maxItems": 15, "items": {"type": "object", "required": ["round_no"],
                                                        "properties": _STEP, "additionalProperties": False}},
}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "卫戍终极多轮行动预算。比较升级时点、现金与免费手刷上限、先付后领、奖励任选或随机、"
                   "实际余钱和断点。不算出货率。问最多能刷几次时只把必刷次数写入rolls。",
    "parameters": {"type": "object", "required": ["round_no", "deadline", "budget"],
                   "properties": {**FIELDS, "reward": _REWARD}, "additionalProperties": False},
}


@dataclass(frozen=True)
class Grant:
    label: str = ""
    cash: int = 0
    late: int = 0
    free: int = 0
    probability: float | None = None


NONE = Grant()


def _rewards(reward, start, end):
    if reward is None:
        return 0, "", (NONE,)
    if not isinstance(reward, dict) or set(reward) != {"round_no", "kind", "options"}:
        raise ValueError("请给出奖励轮次、任选或随机，以及各结果。")
    when = _integer(reward["round_no"], start, end, "奖励轮次")
    kind, items = reward["kind"], reward["options"]
    if kind not in ("随机", "任选") or not isinstance(items, list) or not 2 <= len(items) <= 6:
        raise ValueError("奖励可任选或随机给出，两到六种结果。")
    grants = []
    for v in items:
        if not isinstance(v, dict) or v.keys() - {"cash", "free", "late", "label", "probability"}:
            raise ValueError("每个选项请列名字、现金、晚到账金额或免费次数。")
        name = v.get("label")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 30 or any(g.label == name.strip() for g in grants):
            raise ValueError("请为各个结果提供不重复的短名称。")
        prob = v.get("probability")
        if "probability" in v and (kind != "随机" or type(prob) not in (int, float) or not 0 <= prob <= 1):
            raise ValueError("只能给随机结果指定0到1的概率。")
        grants.append(Grant(name.strip(), *(_integer(v.get(k, 0), 0, 200, "奖励数量")
                                            for k in ("cash", "late", "free")), prob))
    if any(g.probability is not None for g in grants):
        if any(g.probability is None for g in grants) or abs(sum(g.probability for g in grants) - 1) > 1e-10:
            raise ValueError("随机奖励的概率须全部给出且合计为1，未知时全部省略。")
        grants = [g for g in grants if g.probability]
    return when, kind, tuple(grants)


class Plan:
    """minimum() returns the cash needed from the prior turn, including interest."""

    def __init__(self, *, round_no, deadline, budget, level=None, upgrade_price=None,
                 target=None, by_opening=False, economy="普通", steps=None, initial_free=0,
                 deferred=False, bounties=None):
        self.start = _integer(round_no, 1, 15, "当前轮次")
        self.end = _integer(deadline, round_no, 15, "结束轮次")
        self.budget = _integer(budget, 0, 200, "当前余额")
        self.free = _integer(initial_free, 0, 200, "当前免费次数")
        if economy not in ("普通", "利滚利", "只结转") or type(by_opening) is not bool:
            raise ValueError("请核对结转条件和目标开店时点。")
        self.economy = economy
        self.bounty_rows = settlements(bounties, deferred)
        self.deferred = deferred
        if deferred and economy == "利滚利":
            raise ValueError("得闲饮茶与利滚利是不同策略，请分开计算。")
        self.bonus = {x["credit"]: x["mine"] for x in self.bounty_rows if self.start < x["credit"] <= self.end}
        self.cfg = snapshot("1.0.1")["ultimate_shop"]
        self.prices = [0, *self.cfg["upgrade_prices"], 0]
        self.fee = self.cfg["refresh_price"]
        if steps is None:
            steps = []
        if not isinstance(steps, list) or len(steps) > 15:
            raise ValueError("请逐轮填写条件。")
        self.turns = {}
        for item in steps:
            if not isinstance(item, dict) or item.keys() - _STEP.keys():
                raise ValueError("请检查逐轮条件的字段。")
            r = _integer(item.get("round_no"), self.start, self.end, "条件轮次")
            if r in self.turns:
                raise ValueError("同一轮的条件请放在一起。")
            if r == self.start and ("income" in item or "extra" in item):
                raise ValueError("本轮已到账的钱请只计入budget，付完首笔才领的另填late。")
            self.turns[r] = {k: _integer(v, _STEP[k]["minimum"], _STEP[k]["maximum"], k)
                             for k, v in item.items() if k != "round_no"}
        requested = [s[k] for s in self.turns.values() for k in ("opening_level", "end_level") if k in s]
        self.has_level = level is not None
        if level is None and (target is not None or requested or upgrade_price is not None or
                              any("ceiling" in s for s in self.turns.values())):
            raise ValueError("涉及升本，请提供当前本数。")
        self.level = _integer(level if level is not None else 1, 1, 6, "当前本数")
        if by_opening and target is None:
            raise ValueError("请填写开店时的目标本数。")
        if target is not None:
            requested.append(_integer(target, self.level, 6, "目标本数"))
            last = self.turns.setdefault(self.end, {})
            key = "opening_level" if by_opening else "end_level"
            last[key] = max(last.get(key, 1), target)
        self.target = max([self.level, *requested])
        if self.target > self.level and upgrade_price is None:
            raise ValueError("缺当前面板升本价。请补价，或用plan_level_route按面板价分档，不能从轮次推断。")
        self.quote = _integer(0 if upgrade_price is None else upgrade_price, 0, self.prices[self.level], "面板价")
        self.when = 0
        self.grants = (NONE,)
        self.minimum = lru_cache(None)(self._minimum)

    def credited(self, r):
        s = self.turns.get(r, {})
        if r == self.start:
            return 0
        return s.get("income", base_income(r, self.deferred)) + s.get("extra", 0) + self.bonus.get(r, 0)

    def income_details(self):
        if not (self.bounty_rows or self.deferred):
            return {}
        return dict(deferred=self.deferred, settlements=self.bounty_rows,
                    income_note="当前轮已结算。只加未来本人确定能领的赏金，击倒后下一轮领。未知按零。"
                                "替代收入仅覆盖基础，其他收入与赏金分列。")

    def carry(self, cash):
        if self.economy == "普通":
            return 0
        return cash + int(self.economy == "利滚利" and cash >= 5)

    def before_carry(self, needed):
        if needed <= 0:
            return 0
        if self.economy == "普通" or needed == inf:
            return inf
        return needed - int(self.economy == "利滚利" and needed >= 6)

    def upgrades(self, r, level, quote):
        s = self.turns.get(r, {})
        if level < s.get("opening_level", 1):
            return
        cost = 0
        for end in range(level, min(self.target, s.get("ceiling", 6)) + 1):
            if end >= s.get("end_level", 1):
                yield end, cost, max(0, quote - 1)
            cost += quote
            if end < 6:
                quote = self.prices[end + 1]

    def floor(self, r, end, next_quote, free):
        keep = self.turns.get(r, {}).get("reserve", 0)
        if r < self.end:
            keep = max(keep, self.before_carry(self.minimum(r + 1, end, next_quote, free)))
        return keep

    def choices(self, r, level, quote, free, grant, rolls=0, fixed=None):
        s = self.turns.get(r, {})
        free += grant.free + s.get("free", 0)
        count = s.get("rolls", 0) + rolls
        paid, left = max(0, count - free), max(0, free - count)
        for end, cost, nxt in self.upgrades(r, level, quote):
            if fixed is not None and fixed != end:
                continue
            keep = self.floor(r, end, nxt, left)
            expense = cost + paid * self.fee + s.get("spend", 0)
            yield end, nxt, cost, paid, left, keep, expense

    def _minimum(self, r, level, quote, free, rolls=0, fixed=None):
        s = self.turns.get(r, {})
        def requirement(g):
            need = min((keep + expense for *_, keep, expense in
                        self.choices(r, level, quote, free, g, rolls, fixed)), default=inf)
            before = s.get("due", 0) + max(0, need - s.get("late", 0) - g.late)
            return max(0, before - self.credited(r) - g.cash)
        # Only decisions *after* the draw can depend on its outcome.
        return max(requirement(g) for g in (self.grants if r == self.when else (NONE,)))

    def start_need(self, rolls=0, fixed=None):
        return self.minimum(self.start, self.level, self.quote, self.free, rolls, fixed)

    def limits(self, fixed=None):
        """Maximum spend and maximum hand refreshes are two separate witnesses."""
        need = self.start_need(fixed=fixed)
        valid = need <= self.budget
        result = dict(feasible=valid, minimum=need if need < inf else None,
                      shortfall=max(0, need - self.budget) if need < inf else None)
        if not valid:
            return result
        s = self.turns.get(self.start, {})
        caps = []
        for g in self.grants if self.when == self.start else (NONE,):
            funds = self.budget + g.cash + g.late + s.get("late", 0) - s.get("due", 0)
            caps.append(funds - min(keep + expense for *_, keep, expense in
                                    self.choices(self.start, self.level, self.quote, self.free, g, fixed=fixed)))
        low, high = 0, self.free + s.get("free", 0) + max(g.free for g in self.grants) + min(caps) // self.fee + 1
        while high - low > 1:
            mid = (low + high) // 2
            if self.start_need(mid, fixed) <= self.budget:
                low = mid
            else:
                high = mid
        result.update(spend_now=min(caps), extra_rolls=low)
        return result

    def replay(self, grant=NONE, *, rolls=0, optional=0, fixed=None):
        rows = []
        cash, level, quote, free = self.budget, self.level, self.quote, self.free
        for r in range(self.start, self.end + 1):
            s = self.turns.get(r, {})
            g = grant if r == self.when else NONE
            income = self.credited(r)
            due, late = s.get("due", 0), s.get("late", 0) + g.late
            hand = cash + income + g.cash
            row = dict(round_no=r, carried=cash if r != self.start else 0, income=income, reward=g.cash,
                       opening=hand, due=due, late=late, spend=s.get("spend", 0), optional=optional,
                       free_start=free + s.get("free", 0) + g.free, rolls=s.get("rolls", 0) + rolls)
            if s.get("reserve"):
                row["reserve"] = s["reserve"]
            if self.has_level:
                row.update(before=level, quote=quote if self.target > level else None)
            if hand < due:
                return rows, dict(round_no=r, reason="首笔付款不足，不能提前领后款", gap=due - hand, step=row)
            available = hand - due + late - optional
            moves = list(self.choices(r, level, quote, free, g, rolls, fixed))
            if not moves:
                return rows, dict(round_no=r, reason="开店本数或本轮升级限制不满足", step=row)
            possible = [m for m in moves if m[5] + m[6] <= available]
            if not possible:
                # For an impossible route, still show an affordable prefix. A later failure
                # on this witness is not necessarily the minimum subsidy across all plans.
                possible = [m for m in moves if m[6] + s.get("reserve", 0) <= available]
                if not possible:
                    cost = min(m[6] for m in moves) + s.get("reserve", 0)
                    return rows, dict(round_no=r, reason="不够支付本轮操作或留款", gap=cost - available,
                                      required=cost, available=available, step=row)
                move = min(possible, key=lambda m: (m[5] + m[6], -m[0]))
            else:
                move = possible[-1]
            end, nxt, up, paid, remain, keep, expense = move
            closing = available - expense
            carried = self.carry(closing) if r < self.end else 0
            row.update(upgrade=up, paid=paid, refresh_cost=paid * self.fee, free_left=remain,
                       closing=closing, keep=keep if keep < inf else None, next_cash=carried,
                       interest=max(0, carried - closing))
            if self.has_level:
                row.update(after=end, next_quote=nxt if self.target > end else None)
            rows.append(row)
            cash, level, quote, free = carried, end, nxt, remain
            rolls = optional = 0
            fixed = None
        return rows, None

    def evaluate(self, grants, *, detail=True):
        self.grants = grants
        self.minimum.cache_clear()
        answer = self.limits()
        if not detail:
            return answer
        if self.target > self.level:
            answer["first"] = [dict(after=k, **self.limits(k)) for k in range(self.level, self.target + 1)]
        rows, failure = self.replay(grants[0])
        if failure:
            answer.update(prefix=rows, failure=failure)
        elif answer["feasible"]:
            answer.update(plan=rows)
            for key, kwargs in (("spend_plan", {"optional": answer["spend_now"]}),
                                ("roll_plan", {"rolls": answer["extra_rolls"]})):
                route, failure = self.replay(grants[0], **kwargs)
                if failure:
                    raise RuntimeError("预算上限复算未通过。")
                if route != rows:
                    answer[key] = route
        return answer


def plan_round_budget(*, reward=None, **kwargs):
    plan = Plan(**kwargs)
    when, kind, grants = _rewards(reward, plan.start, plan.end)
    plan.when = when
    result = dict(version="1.0.1", **plan.income_details(), round_no=plan.start, deadline=plan.end, budget=plan.budget, economy=plan.economy,
                  initial_free=plan.free, refresh_price=plan.fee,
                  scope="终极模拟。按题给条件覆盖基础收入，未列额外收支及连免不计。当前余额已入账。"
                        "先付due再领late。免费手刷强制先扣且能跨轮，想留免时不能付钱刷，不能抵买价。普通余钱清零，利滚利留满5多1，只结转无息。"
                        "自然排先于升级，换轮下档面板价减1。第15轮以进隐藏为前提。"
                        "plan只做必需操作并尽早升本。spend_now与extra_rolls分别是额外现金和额外手刷上限，不能相加。"
                        "不可行时failure是所列路线断点，shortfall才是当前最少应补金额，空值表示仅加当前现金也无解。")
    if extra_free := {str(r): step["free"] for r, step in plan.turns.items() if step.get("free")}:
        result["free_grants"] = extra_free
    if not kind:
        return {**result, **plan.evaluate(grants)}
    result.update(reward_round=when, kind=kind, alternatives=[])
    if fixed := plan.turns.get(plan.start, {}).get("rolls"):
        result["required_rolls_now"] = fixed
    for g in grants:
        detail = plan.evaluate((g,))
        # Keep the conditional witnesses compact. Results before the reward are conditional, not a policy.
        rows = detail.get("roll_plan", detail.get("plan", []))
        branch = {k: v for k, v in detail.items() if k not in {"first", "plan", "roll_plan", "spend_plan"}}
        if rows:
            branch["at_roll_limit"] = rows
        result["alternatives"].append(dict(option=g.__dict__, **branch))
    if kind == "任选":
        result["decision"] = "各路线只能选一项。比较各项可行性。extra_rolls含免费及付费，看at_roll_limit第一行，不能在此基础上再加付费次数。"
        return result
    result["decision"] = ("alternatives是假如已知结果的条件上限。随机结果揭晓前须走同一路线。"
                          "guarantee为所有可能结果都能达成的共同上限，未知概率不加权。")
    robust = plan.evaluate(grants, detail=False)
    result["guarantee"] = robust
    if robust["feasible"]:
        robust["at_roll_limit"] = []
        for g in grants:
            rows, failure = plan.replay(g, rolls=robust["extra_rolls"])
            if failure:
                raise RuntimeError("随机奖励的先行操作无法重放。")
            robust["at_roll_limit"].append(dict(label=g.label, rows=rows))
    if all(g.probability is not None for g in grants):
        # At most 63 nonempty subsets. Only add probabilities backed by one shared prefix.
        best, allowed = 0, ()
        for n in range(len(grants), 0, -1):
            for subset in combinations(grants, n):
                chance = sum(g.probability for g in subset)
                if chance > best and plan.evaluate(subset, detail=False)["feasible"]:
                    best, allowed = chance, subset
            if best >= 1 - 1e-12:
                break
        result["feasible_probability"] = min(1, best)
        result["covered"] = [g.label for g in allowed]
        if allowed and not robust["feasible"]:
            plan.evaluate(allowed, detail=False)
            result["common_prefix"] = [r for r in plan.replay(allowed[0])[0] if r["round_no"] < when]
    return result
