"""Conditional acquisition odds under the pinned Ultimate Simulation shop model."""

from collections import Counter
from dataclasses import dataclass
from math import fsum

from .ban_pool import BanPoolAnswer
from .ban_questions import ShopAcquisitionRequest
from .pool_state import ban_states, determining_covenants, resolve_mode, snapshot
from .store import KnowledgeStore, normalize


@dataclass(frozen=True)
class ShopOdds:
    target: dict
    banned: list[str]
    state_count: int
    stock: Counter
    config: dict

    def rates(self, level: int, promotion_level: int | None = None) -> list[tuple[int, float, float]]:
        tier = self.target["tier"]
        slots = self.config["slots"][str(level)]
        promotion = self.config["promotion"]
        reward_tier = min((promotion_level or level) + promotion["tierOffset"], promotion["maxTier"])
        shares = []
        for (counts, eligible), weight in self.stock.items():
            copies = sum(count * self.config["pool_copies"][str(number)]
                         for number, count in enumerate(counts[:level], 1))
            per_slot = self.config["pool_copies"][str(tier)] / copies if eligible and tier <= level and copies else 0
            row = 1 - (1 - per_slot) ** slots
            distinct = counts[tier - 1]
            reward = min(promotion["count"], distinct) / distinct if eligible and reward_tier == tier and distinct else 0
            shares.append((weight, row, reward))
        return shares

    @property
    def mass(self) -> int:
        return self.stock.total()

    def hit(self, level: int, *, rows: int = 0, offers: int = 0, promotion_level: int | None = None) -> float:
        return fsum(weight * (1 - (1 - row) ** rows * (1 - reward) ** offers)
                    for weight, row, reward in self.rates(level, promotion_level)) / self.mass

    def expected_rows(self, level: int, *, already_missed: bool = False) -> float | None:
        available = [(weight * (1 - chance) if already_missed else weight, chance)
                     for weight, chance, _ in self.rates(level) if chance > 0]
        total = fsum(weight for weight, _ in available)
        return fsum(weight / chance for weight, chance in available) / total if total else None


def _shop_odds(store: KnowledgeStore, request: ShopAcquisitionRequest) -> ShopOdds:
    data = snapshot()
    status = store.status()
    if status.get("available") and status.get("patch") != data["version"]:
        raise ValueError("调度中心抽取模型对应规程序列Ⅰ 1.0.1，当前资料库补丁不同。")
    config = data["ultimate_shop"]
    operators = tuple(row for row in data["operators"] if not row["special"])
    candidates = [(index, row) for index, row in enumerate(operators)
                  if normalize(row["name"]) == normalize(request.operator)]
    if len(candidates) != 1:
        raise ValueError(f"请给出常驻干员全名。当前商店估算未覆盖「{request.operator}」的获取方式。")
    index, target = candidates[0]
    _, _, rules = resolve_mode("终极模拟", data["version"])
    required = rules.mask(request.banned_covenants)
    requirements = tuple(rules.mask(determining_covenants(row["covenants"], rules)) for row in operators)
    states = [state for state in ban_states(rules, requirements) if state.disabled & required == required]
    if not states:
        raise ValueError("这些禁用条件在终极模拟的战前抽取中无法同时成立。")
    tier_masks = tuple(sum(1 << slot for slot, row in enumerate(operators) if row["tier"] == tier)
                       for tier in range(1, 7))
    # This version starts each member of a tier with the same full copy stock.
    if any("shop_copies" in operator for operator in operators):
        raise ValueError("当前商店快照包含干员专属库存，请核对各干员的实际抽取权重。")
    target_bit = 1 << index
    stock = Counter()
    for state in states:
        stock[(tuple((state.present & mask).bit_count() for mask in tier_masks), bool(state.present & target_bit))] += state.weight
    return ShopOdds(target, rules.names(required), len(states), stock, config)


def _upgrade_route(config: dict, level: int) -> list[tuple[int, int, int]]:
    """Reach a level as early as possible using only each round's income and discount."""
    route = []
    day, last_upgrade, spent = 1, 1, 0
    for next_level, price in enumerate(config["upgrade_prices"][:level - 1], 2):
        while day < len(config["income"]):
            cost = max(0, price - (day - last_upgrade))
            if cost <= config["income"][day] - spent:
                route.append((next_level, day, cost))
                spent += cost
                last_upgrade = day
                break
            day += 1
            spent = 0
    return route


def _row_label(count: int) -> str:
    return f"只看 {count} 排普通商店" if count == 1 else f"合计看 {count} 排普通商店"


def answer_shop_acquisition(store: KnowledgeStore, request: ShopAcquisitionRequest) -> BanPoolAnswer:
    odds = _shop_odds(store, request)
    config = odds.config
    name, tier = odds.target["name"], odds.target["tier"]
    if request.strategy is not None and request.strategy not in config["first_promotion_bonuses"]:
        raise ValueError(f"「{request.strategy}」可能改变商店或获牌机会。当前已接入复奏的额外晋升奖励模型。")
    day = request.round_number
    if day is not None and not 1 <= day < len(config["income"]):
        raise ValueError("终极模拟休整回合按第 1–15 回合计算。")
    level = request.shop_level or tier
    if request.paid_refreshes is not None and not 0 <= request.paid_refreshes <= 150:
        raise ValueError("手动刷新次数按 0–150 次估算。")

    target_states = sum(weight for (_, eligible), weight in odds.stock.items() if eligible)
    tier_sizes = sorted({counts[tier - 1] for counts, eligible in odds.stock if eligible})
    conditions = [f"规程序列Ⅰ 1.0.1 · 终极模拟 · {name}是 {tier} 阶常驻。"]
    if odds.banned:
        conditions.append("已知禁用 " + "、".join(odds.banned))
    if request.strategy:
        conditions.append(f"策略 {request.strategy}（「二重奏」）")
    appendix = [
        f"根据这些 Ban 位枚举了 {odds.state_count:,} 种战前状态，{name}留池概率为 {target_states / odds.mass:.2%}。",
        "按社区模拟器 1.0.1 的满库存模型估算。普通栏位分别按可刷新干员的剩余份数抽取，同一排可同名。晋升奖励在指定阶内给出不同干员。",
        "实际结果会随队友和自己拿牌、共享库存、锁牌与特殊刷新变化。官服跨阶刷新权重尚未核实。",
    ]
    if tier_sizes:
        appendix.insert(1, f"目标留池时的 {tier} 阶名册人数为 " + "、".join(map(str, tier_sizes)) + "。普通商店也会刷该等级可出的其他等阶。")
    if request.average:
        average = odds.expected_rows(level)
        title = f"{level} 本平均几刷见到{name}"
        if average is None:
            return BanPoolAnswer(title, conditions, f"{level} 本的普通商店刷不到{name}。", [], appendix)
        reach = odds.hit(level, rows=1)
        slots = config["slots"][str(level)]
        suffix = "，在目标未被禁的条件下" if target_states < odds.mass else ""
        conclusion = f"{level} 本{suffix}平均看 {average:.1f} 排普通商店见到{name}。"
        analysis = [
            f"每排有 {slots} 个干员格，首排命中率 {reach:.2%}。",
            f"从刷新前开始计，免费的一排也算在内。若有一排免费的，平均要再付费 {average - 1:.1f} 次。",
        ]
        if (after_miss := odds.expected_rows(level, already_missed=True)) is not None:
            analysis.append(f"已经看过没出目标的一排才开始 D 时，平均约 {after_miss:.1f} 次普通刷新。")
        analysis.append("这算至少看到一张。购买费用另留。")
        return BanPoolAnswer(title, conditions, conclusion, analysis, appendix)

    title = f"第 {day} 回合抓到{name}的概率" if day else f"抓到{name}的概率"
    analysis = []
    budgeted_rows = None
    if request.paid_refreshes is not None:
        rows = request.paid_refreshes
        conclusion = f"{level} 本手动刷新 {rows} 次，至少见到一张{name}的估算为 {odds.hit(level, rows=rows):.2%}。"
        analysis.append(f"若再计一排免费商店，共 {rows + 1} 排，估算为 {odds.hit(level, rows=rows + 1):.2%}。")
    else:
        conclusion = f"{level} 本每排见到{name}约 {odds.hit(level, rows=1):.2%}。累计概率取决于实际看过几排和拿到几次晋升奖励。"
        samples = [4, 8]
        if day and level >= tier:
            buying = config["buy_prices"][str(tier)]
            affordable = 1 + max(0, (config["income"][day] - buying) // config["refresh_price"])
            samples = sorted(set([min(4, affordable), affordable]) - {1})
            route = _upgrade_route(config, level)
            if route and route[-1][1] < day:
                budgeted_rows = affordable
                upgrades = "、".join(f"第 {round_number} 回合升 {new_level} 本花 {cost}" for new_level, round_number, cost in route)
                analysis.append(f"仅按基础收入可走{upgrades}。第 {day} 回合开始已在 {level} 本时，基础收入 {config['income'][day]}，留 {buying} 买{name}可刷新 {affordable - 1} 次，再加开场免费的一排。")
        analysis.extend(f"{_row_label(rows)}，约 {odds.hit(level, rows=rows):.2%}。" for rows in samples)
    promotion_level = tier - config["promotion"]["tierOffset"]
    if promotion_level in range(1, 7) and (request.shop_level is None or level == promotion_level):
        each = odds.hit(promotion_level, offers=1)
        bonus = config["first_promotion_bonuses"].get(request.strategy, 0)
        offers = 1 + bonus
        if bonus:
            analysis.append(f"{promotion_level} 本时，每个升精奖励是 {tier} 阶三选一，单次约 {each:.2%}。本回合第一次升精触发二重奏，共看 {offers} 个奖励，至少有一个出现{name}约 {odds.hit(promotion_level, offers=offers):.2%}。")
            if budgeted_rows is not None and request.shop_level is None:
                combined = odds.hit(level, rows=budgeted_rows, offers=offers, promotion_level=promotion_level)
                analysis.append(f"若升 {level} 本前实际拿过这 {offers} 个奖励，再加第 {day} 回合的 {budgeted_rows} 排普通商店，合计约 {combined:.2%}。")
        else:
            analysis.append(f"{promotion_level} 本时，若实际拿到一次 {tier} 阶升精奖励，见到{name}约 {each:.2%}。")
    if request.round_number is not None:
        appendix.append("这些概率以实际拿到对应次数的刷新和奖励为条件。此前回合的有效机会也可计入，累计概率取决于你的买牌和升精路线。")
    return BanPoolAnswer(title, conditions, conclusion, analysis, appendix)
