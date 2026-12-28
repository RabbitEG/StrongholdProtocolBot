"""Select pool evidence by what was counted and conditioned on, not its title."""
from dataclasses import dataclass
import re

from . import equipment_shop, item_draws
from .ban_pool import BAN_POOL_TOOL, describe_ban_pool, describe_pool_queries
from .ban_questions import is_ban_query, uses_hypothetical_pool


_PROBABILITY = re.compile(r"概率|几率|机率|可能性|百分之|有多大机会")
_CONDITION = re.compile(r"已知|假设|如果|假如|前提|条件下|情况下|那么|要是|若|倘若")
_COUNT = re.compile(r"期望|平均|分布|最多|最少|最坏|最好|多少(?:人|张|名|个)")
_PLAN = re.compile(r"推荐|怎么选|优先|策略|收益|为什么|对比.{0,8}差|差(?:多少|几个|几人)|提升|多多少|下降|增加|减少|翻倍|每一位|分别有哪些")
_DRAW = re.compile(r"刷新|抓到|抽到|刷到|见到|看到|出现|[0-9一二两三四五六七八九十]+排")
_EXPLANATION = re.compile(r"(?:什么|哪(?:些|种|个)|怎样的?|如何)(?:条件|前提|情况)(?:下)?")


def native_request(question, names):
    """A pool membership statistic can use the real pool under a generic draw plan."""
    return bool(not uses_hypothetical_pool(question)
                and (_PROBABILITY.search(question) or _COUNT.search(question))
                and not _DRAW.search(question)
                and not re.search(r"自定义|假想池|假想卡池|有放回|改成抽|改为抽|按我给|覆盖|伤害|DPS|攻击力|叠层速度",question,re.I)
                and is_ban_query(question, operators=bool(names)))
_DIRECT = ("events","metric","combinations","item_draw","equipment_shop")


def _basis(r):
    return bool(r.get("given") or r.get("known_banned") or r.get("known_active"))


@dataclass
class PoolReview:
    results: list
    missing: str = ""
    derived: bool = False
    legacy: dict | None = None

    def exact(self):
        # A second-stage result needs the model's explanation. Returning a
        # preliminary lookup here previously erased actual conditional odds.
        if self.missing or self.derived:
            return None
        return describe_ban_pool(self.legacy) if self.legacy else describe_pool_queries(self.results)


def _uses_pager(event):
    if not isinstance(event, dict):
        return False
    return ("pager" in event or _uses_pager(event.get("not"))
            or any(_uses_pager(child) for op in ("all", "any") for child in event.get(op, ())))


def review(question, names, tools, observed=None):
    valid = [(name, data) for name, data in tools if isinstance(data,dict) and not data.get("error")]
    if not observed and any((name == "plan_shop_budget" and "threshold" in data)
                            or (name == "plan_roster_coverage" and "best" in data)
                            or (name == "plan_hammer_rewards" and "probabilities" in data
                                and "锤" in question and not _DRAW.search(question))
                            or (name == "plan_beacon_gift" and "leaders" in data)
                            or (name == "plan_reward_chain" and "options" in data)
                            or (name == "plan_shop_freeze" and "options" in data)
                            or (name == "plan_collection" and data.get("cases"))
                            or (name == "plan_round_hunt" and "feasible" in data)
                            or (name == "plan_joint_shops" and "prefer_first" in data) for name, data in valid):
        return PoolReview([], derived=True)
    if (not observed and not _PROBABILITY.search(question) and not re.search(r"期望|分布|平均", question)
            and any((name == "plan_lineup" and "feasible" in data)
                    or (name == "plan_pair_lineups" and "best" in data) for name, data in valid)):
        # Even an impossible board is a measured result. A Ban-only answer
        # would drop the player's held cards, slot budget and substitutions.
        return PoolReview([], derived=True)
    queries = [r for name,r in valid if name == BAN_POOL_TOOL["name"] and "universe_states" in r
               and any(r.get(k) for k in (*_DIRECT, "roster"))]
    computed = any(r.get("execution") == "isolated_python" and r.get("result") is not None
                   for _,r in valid)
    numeric = bool(_PROBABILITY.search(question) or _COUNT.search(question))
    derived = bool(computed or _PLAN.search(question) or _DRAW.search(question))
    if observed:
        # Conditioning on the observed event is exact. Do not assume a
        # number of previously visited rows or a shop sampling process.
        witnessed = [r for r in queries if r.get("individual",{}).get("name") == observed
                     and r.get("given_description") == observed+"留池"]
        if not witnessed:
            return PoolReview([], f"本局普通商店已出现{observed}，请以其留池为 query.given，再用 metric.operators.names 查同一人。")
        return PoolReview(witnessed)
    if equipment_shop.operator_gift(question):
        # A shop result cannot establish the distribution of an on-gain reward.
        return PoolReview(queries, "" if computed else equipment_shop.GIFT_GUIDE, derived=True)
    question = _EXPLANATION.sub("", question)
    conditional_requested = bool(_CONDITION.search(question))
    if not numeric:
        return PoolReview(queries, derived=derived)
    # Catalog/eligibility lookups can be useful inputs but are not themselves
    # estimates. Leave a valid independent derivation available for synthesis.
    measurements = [r for r in queries if any(r.get(k) for k in _DIRECT)]
    if any(r.get("equipment_shop") or r.get("item_draw") for r in measurements):
        return PoolReview(measurements, derived=True)
    pager = any(_uses_pager(item.get("definition")) for r in measurements for item in r.get("events", {}).values())
    if pager:
        return PoolReview(measurements, derived=True)
    if not computed:
        if "寻呼" in question and re.search(r"必出|保底|稳定|保证|必中|必拿", question):
            return PoolReview(measurements, "若求寻呼保底，请用 query.events 的 pager 核对佩戴者和所有候选，分前提重算。"
                              "若求刷出寻呼模块本身，改用 query.equipment_shop。")
        if equipment_shop.relevant(question):
            return PoolReview(measurements, "若问刷出装备本身，用 query.equipment_shop。若问使用后获牌，用 query.item_draw。")
        if item_draws.relevant(question):
            return PoolReview(measurements, "若问装备抽中目标的概率，用 query.item_draw 算实际抽取。留池率或普通商店刷新不能替代。")
    if not measurements:
        legacy = [r for name,r in valid if name == BAN_POOL_TOOL["name"] and r.get("probabilities")]
        if conditional_requested and not computed and not any(r.get("banned_covenants") for r in legacy):
            return PoolReview([], "已知盟约状态需要在 query.known_banned 或 known_active 中指定，再查询目标事件。")
        if not derived and not names and len(legacy)==1 and len(legacy[0]["probabilities"]["individual"])==1:
            return PoolReview([], legacy=legacy[0])
        if computed or legacy:
            return PoolReview([], derived=True)
        return PoolReview([], "只查了卡池名单或规则。请用 lookup_ban_pool 的 query.events 或 query.metric 实算所问条件。")
    if conditional_requested and _PROBABILITY.search(question):
        conditional = [r for r in measurements if _basis(r)]
        if conditional:
            # Keep unconditional baselines if the player explicitly wants
            # them too. A summary across different bases needs context.
            if re.search(r"原来|无条件|不加条件|对比|相比|增加|减少|差多少", question):
                derived = True
            else:
                measurements = conditional
        elif not computed and (len(names)>=2 or re.search(r"已知|条件下|前提|情况下",question)):
            return PoolReview(measurements, "只算了无条件或联合概率。已知某干员是否留池放到 query.given，"
                              "已知盟约状态放到 known_banned 或 known_active。每种前提单独查目标事件。")
    elif len(names)==1 and _PROBABILITY.search(question) and not derived:
        # Explaining what would remove an operator is not evidence that one
        # of the relevant covenants has already been disabled this match.
        unconditioned = [r for r in measurements if not _basis(r)]
        if unconditioned and not re.search(r"(?:被禁|ban|禁掉|禁用).{0,10}(?:后|时|下|，|,)",question,re.I):
            measurements = unconditioned
    if len(names)==1 and _PROBABILITY.search(question) and not (computed or _PLAN.search(question)):
        # A named marginal should not disappear behind the event for one
        # of its covenants. Compound questions can still ask for other events.
        operator = next(iter(names))
        direct = [r for r in measurements if operator in r.get("determining_covenants", {})]
        if direct and not re.search(r"分别|各自|同时|各有|还要|以及|另外", question):
            measurements = direct
        elif not direct and not re.search(r"自选|人数|职业|几人|多少人|盟约被|至少|至多|恰好|组合",question):
            return PoolReview(measurements, f"未直接核对{operator}。在相同已知条件下用 query.metric.operators.names"
                              f"=[“{operator}”] 核算其出池与留池概率。")
    if re.search(r"最多|最少|最大|最小",question) and any(r.get("combinations") for r in measurements):
        if not computed and not any(r.get("metric") for r in measurements):
            return PoolReview(measurements, "组合总数不等于最优值。请在相同条件下补查 query.metric 的最小值和最大值，保留实测名单。")
    return PoolReview(measurements, derived=derived)
