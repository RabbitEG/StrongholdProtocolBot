"""Conditional acquisition odds under the pinned Ultimate Simulation shop model."""

from collections import Counter
from dataclasses import dataclass
from math import comb, fsum, prod
import re

from . import shop_history
from .ban_codes import current_bans, with_bans
from .ban_pool import BanPoolAnswer, parse_covenant_names
from .ban_questions import TAKEN_PASSIVE, ShopAcquisitionRequest, known_shop_bans
from .count_words import HAN_COUNT, count_value
from .pool_state import ban_states, determining_covenants, resolve_mode, shop_price, snapshot
from .probability import display_probability
from .question_edits import question_turns
from .shop_history import checked_misses, describe_misses
from .store import KnowledgeStore, normalize


@dataclass(frozen=True)
class ShopOdds:
    target: dict
    banned: list[str]
    state_count: int
    stock: Counter
    config: dict

    def rates(self, level: int, promotion_level: int | None = None,
              taken_copies: int = 0, other_same_tier_taken: int = 0) -> list[tuple[int, float, float]]:
        tier = self.target["tier"]
        slots = self.config["slots"][str(level)]
        promotion = self.config["promotion"]
        reward_tier = min((promotion_level or level) + promotion["tierOffset"], promotion["maxTier"])
        shares = []
        for (counts, eligible), weight in self.stock.items():
            # Observing ordinary copies in someone's hand rules out banned rosters.
            # No inference about how many rolls they needed to obtain them.
            if taken_copies and not eligible:
                shares.append((0, 0, 0))
                continue
            if other_same_tier_taken > (counts[tier - 1] - int(eligible)) * self.config["pool_copies"][str(tier)]:
                shares.append((0, 0, 0))
                continue
            copies = sum(count * self.config["pool_copies"][str(number)]
                         for number, count in enumerate(counts[:level], 1))
            remaining = self.config["pool_copies"][str(tier)] - taken_copies
            per_slot = remaining / (copies - taken_copies - other_same_tier_taken) if eligible and tier <= level and remaining else 0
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


def _shop_odds(store: KnowledgeStore, request: ShopAcquisitionRequest, not_banned_covenants=()) -> ShopOdds:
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
    required = rules.mask(with_bans(request.banned_covenants, version=data["asset_version"]))
    excluded = rules.mask(not_banned_covenants)
    if required & excluded:
        raise ValueError("同一盟约不能同时被指定为已禁用和未禁用。")
    requirements = tuple(rules.mask(determining_covenants(row["covenants"], rules)) for row in operators)
    states = [state for state in ban_states(rules, requirements)
              if state.disabled & required == required and not state.disabled & excluded]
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
        f"根据这些 Ban 位枚举了 {odds.state_count:,} 种战前状态，{name}留池概率为 {display_probability(target_states / odds.mass)}。",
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
        conditional_reach = fsum(
            weight * p for (_, eligible), (weight, p, _) in zip(odds.stock, odds.rates(level), strict=True)
            if eligible
        ) / target_states
        slots = config["slots"][str(level)]
        suffix = "，在目标未被禁的条件下" if target_states < odds.mass else ""
        conclusion = f"{level} 本{suffix}平均看 {average:.1f} 排普通商店见到{name}。"
        analysis = [
            f"每排有 {slots} 个干员格。目标留池时首排命中率 {display_probability(conditional_reach)}。"
            + (f"计入目标被禁的可能后，首排命中率为 {display_probability(reach)}，无条件等待期望为无穷大。"
               if target_states < odds.mass else ""),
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
        conclusion = f"{level} 本手动刷新 {rows} 次，至少见到一张{name}的估算为 {display_probability(odds.hit(level, rows=rows))}。"
        analysis.append(f"若再计一排免费商店，共 {rows + 1} 排，估算为 {display_probability(odds.hit(level, rows=rows + 1))}。")
    else:
        conclusion = f"{level} 本每排见到{name}约 {display_probability(odds.hit(level, rows=1))}。累计概率取决于实际看过几排和拿到几次晋升奖励。"
        samples = [4, 8]
        if day and level >= tier:
            buying = shop_price(config, name, tier)
            affordable = 1 + max(0, (config["income"][day] - buying) // config["refresh_price"])
            samples = sorted(set([min(4, affordable), affordable]) - {1})
            route = _upgrade_route(config, level)
            if route and route[-1][1] < day:
                budgeted_rows = affordable
                upgrades = "、".join(f"第 {round_number} 回合升 {new_level} 本花 {cost}" for new_level, round_number, cost in route)
                analysis.append(f"仅按基础收入可走{upgrades}。第 {day} 回合开始已在 {level} 本时，基础收入 {config['income'][day]}，留 {buying} 买{name}可刷新 {affordable - 1} 次，再加开场免费的一排。")
        analysis.extend(f"{_row_label(rows)}，约 {display_probability(odds.hit(level, rows=rows))}。" for rows in samples)
    promotion_level = tier - config["promotion"]["tierOffset"]
    if promotion_level in range(1, 7) and (request.shop_level is None or level == promotion_level):
        each = odds.hit(promotion_level, offers=1)
        bonus = config["first_promotion_bonuses"].get(request.strategy, 0)
        offers = 1 + bonus
        if bonus:
            analysis.append(f"{promotion_level} 本时，每个升精奖励是 {tier} 阶三选一，单次约 {display_probability(each)}。本回合第一次升精触发二重奏，共看 {offers} 个奖励，至少有一个出现{name}约 {display_probability(odds.hit(promotion_level, offers=offers))}。")
            if budgeted_rows is not None and request.shop_level is None:
                combined = odds.hit(level, rows=budgeted_rows, offers=offers, promotion_level=promotion_level)
                analysis.append(f"若升 {level} 本前实际拿过这 {offers} 个奖励，再加第 {day} 回合的 {budgeted_rows} 排普通商店，合计约 {display_probability(combined)}。")
        else:
            analysis.append(f"{promotion_level} 本时，若实际拿到一次 {tier} 阶升精奖励，见到{name}约 {display_probability(each)}。")
    if request.round_number is not None:
        appendix.append("这些概率以实际拿到对应次数的刷新和奖励为条件。此前回合的有效机会也可计入，累计概率取决于你的买牌和升精路线。")
    return BanPoolAnswer(title, conditions, conclusion, analysis, appendix)


SHOP_NAME = "calculate_shop_odds"
STOCK_SCOPE_NOTE = "社区库存表给出的是各阶常驻干员的共享初始张数，无法据此确定同局人数或共享人数。"


def stock_data(patch):
    data = snapshot()
    if patch != data["version"] or any("shop_copies" in row for row in data["operators"]):
        return None
    return {"source": "Stronghold-Protocol 社区模型，联合终极模拟共享初始库存，未作官服实测",
            "patch": patch, "asset_version": data["asset_version"],
            "scope": STOCK_SCOPE_NOTE,
            "copies_per_operator": dict(data["ultimate_shop"]["pool_copies"])}


def _taken_count(text):
    # A purchase goal ("想拿到三张") does not describe current stock.
    if not re.search(r"刷|抽|搜|商店|[dD]几|几面|几排|找到|见到|出货|看(?:了|过)?\s*(?:多少|\d+|[一二两三四五六七八九十]+)排|多少排", text):
        return None
    counts = re.findall(r"(?:拿掉|拿走|拿了|买走|买了|持有|占用|扣除|抓走|已有|(?:已经|已|队友|别人|我|他)拿到)"
                        r"了?[^，,。！？\d零〇一二三四五六七八九十两百]{0,12}?"
                        r"(\d{1,3}|[零〇一二三四五六七八九十两百]+)\s*(?:张|份)", text)
    if not counts:
        counts = TAKEN_PASSIVE.findall(text)
    if len(counts) != 1:
        return None
    token = counts[0]
    if token.isdecimal():
        return int(token)
    digits = dict(zip("零一二三四五六七八九", range(10)))
    digits["两"] = 2
    digits["〇"] = 0
    total = current = 0
    for char in token:
        if char in digits:
            current = digits[char]
        elif char in "十百":
            total += (current or 1) * (10 if char == "十" else 100)
            current = 0
        else:
            return None
    return total + current


def stock_question(text):
    if _taken_count(text) is not None:
        return True
    # A fixed-stock assumption is common in conditional probability
    # questions. Only a separate inventory request requires initial counts.
    text = re.sub(r"(?:固定|满)(?:初始|共享)?库存|(?:初始|共享)?库存(?:保持)?(?:固定|不变|不动|不变动|不变化|没变化|为满)"
                  r"|(?:未知|不考虑|忽略)(?:其他|共享)?库存变化", "", text)
    return bool(re.search(r"库存|每(?:种|个|人|名).{0,8}(?:几|多少)张|[一二三四五六1-6][本阶].{0,9}(?:几|多少)张", text)
                and re.search(r"本|阶|卡池|商店|调配池|牌|干员|每种", text))


def compares_sales(text):
    return bool(re.search(r"卖|出售|回池", text) and re.search(r"精锐|升精|三合一|合成", text)
                and re.search(r"刷新|[dD]|抽|保底|商店|[一二三四五六1-6]本", text))


def stock_summary(stock):
    if not stock:
        return "当前版本缺少可核对的初始库存。"
    values = "、".join(f"{tier}阶每种{n}张" for tier, n in stock["copies_per_operator"].items())
    return f"{stock['source']}（{stock['patch']}）。{values}。"


def observed_pool_actor(question, operators):
    """Return the sole target observed in this shop for a pure pool question."""
    text = normalize(question)
    if (not re.search(r"概率|几率|是否|是不是|会不会", text)
            or not re.search(r"被禁|出池|被ban|ban掉|被封|留池|还在池|未被禁", text, re.I)
            or not re.search(r"商店|刷新|刷|[一二三四五六1-6]本", text)
            or shop_history.RESTART.search(text)
            or re.search(r"后续|接下来|"
                         r"之后.{0,8}(?:见到|看到|刷到|命中|出现)|再刷|还能(?:见到|看到|刷到)|"
                         r"多少排|多少次|多少面|平均|期望", text)):
        return None
    matches = [name for name in set(operators or ()) if normalize(name) in text]
    if len(matches) != 1:
        return None
    name = matches[0]
    target = re.escape(normalize(name))
    for clause in re.split(r"[，,。；;！？?!]", text):
        if re.search(r"没有|没|未|不曾|从未|能否|能不能|有没有|未必|可能", clause):
            continue
        if re.search(
            rf"(?:已(?:经)?|刚|曾经?|早已|之前|刚才|先|商店).{{0,12}}"
            rf"(?:见过|看见|见到|刷到|看到|出现过|出过).{{0,6}}{target}(?!被(?:ban|禁|移出))"
            rf"|{target}.{{0,8}}(?:已经|已|曾经|刚).{{0,8}}(?:见过|刷到|出现过)", clause, re.I):
            return name
    return None


def shop_followup_context(question, previous_questions, operators):
    """Resolve only explicit shop conditions along a caller-verified parent chain."""
    state = dict(operator=None, levels=None, bans=None, taken_copies=None,
                 rows=None, missed_rows=None, row_scenarios=None, observed_level=None, missed_by_level=None,
                 rows_by_level=None, row_options=None,
                 ban_impossible=False, metric=None,
                 other_stock_unmodeled=False, other_stock_count=None, other_same_tier_taken=None,
                 seen_rows=None, first_hit_row=None, hit_ambiguous=None, not_banned_covenants=None,
                 ban_reset_names=None, target_retained=None)
    empty = state.copy()
    names = set(operators or ())

    def known_misses():
        if state["missed_by_level"]:
            return state["missed_by_level"].copy()
        counts = {n for _, n in state["row_scenarios"] or ()}
        count = next(iter(counts)) if len(counts) == 1 else state["missed_rows"]
        if not count:
            return {}
        past = state["observed_level"]
        return {str(past) if past else None: count}

    def record_misses(history):
        key = next(iter(history)) if len(history) == 1 else None
        state["observed_level"] = int(key) if key else None
        state["missed_by_level"] = dict(sorted(history.items())) if len(history) > 1 else None
        state["seen_rows"] = state["first_hit_row"] = state["hit_ambiguous"] = None
        state["missed_rows"] = sum(history.values())
        state["rows"] = state["row_scenarios"] = None
        state["rows_by_level"] = state["row_options"] = None

    def plan_rows(rows):
        if not rows:
            return
        state["rows_by_level"] = state["row_options"] = None
        if state["row_scenarios"]:
            state["row_scenarios"] = {(n, past) for n in rows for _, past in state["row_scenarios"]}
        elif state["missed_rows"]:
            state["row_scenarios"] = {(n, state["missed_rows"]) for n in rows}
            state["missed_rows"] = None
        else:
            state["rows"] = rows
            state["missed_rows"] = 0

    def set_segments(key, plan):
        if key == "row_options":
            plan_rows(set(plan.values()))
            state["levels"] = set(map(int, plan))
        else:
            plan_rows({sum(plan.values())})
            state["levels"] = {int(next(iter(plan)))}
        if len(plan) > 1:
            state[key] = plan

    def segments(text, previous):
        found = shop_history.planned_segments(text, previous)
        if not found:
            return False
        set_segments(*found)
        return True

    def observation_levels(text, end, previous):
        """Separate levels at the observation, not at the start of the question."""
        before, after = text[:end], text[end:]
        past = {count_value(s) for s in shop_history.LEVEL.findall(before)} or previous
        if upgrade := shop_history.UPGRADE.search(before):
            past = {count_value(upgrade[1])}
        state["observed_level"] = next(iter(past)) if past and len(past) == 1 else None
        future = {count_value(s) for s in shop_history.LEVEL.findall(after)}
        if future:
            state["levels"] = future
        elif past:
            state["levels"] = past

    turns = question_turns(question, previous_questions)
    for index, original in enumerate(turns):
        reset, text = shop_history.current_game(normalize(original))
        if reset:
            # The subject of a follow-up can stay the same across games.
            # Observations, stock, bans and plans belong to the old game.
            previous = {name for name in names if normalize(name) in reset.string[:reset.start()]}
            subject = next(iter(previous)) if len(previous) == 1 else state["operator"]
            state = empty.copy()
            if reset[0] not in ("不沿用", "不继承"):
                state.update(operator=subject, missed_rows=0, seen_rows=0, first_hit_row=0)
        if re.search(r"平均|期望|首次|第一次|每人|多人|几个人|[一二两三四五六1-6]人|分布|奖励|晋升|复奏|保底", text):
            state["metric"] = None
        elif (re.search(r"概率|几率|命中率|出货率", text)
              and re.search(r"至少(?:能)?(?:出现|出|命中|中|抽到|抽中|刷到|刷出|看到|见到|见|获得)?(?:一|1)(?:张|次)", text)):
            state["metric"] = "ordinary_at_least_one"
        mentions = {name for name in names if normalize(name) in text}
        if len(mentions) == 1:
            name = next(iter(mentions))
            if state["operator"] and name != state["operator"]:
                state["target_retained"] = None
                state["taken_copies"] = None
                state["other_same_tier_taken"] = None
                had_observation = bool(state["row_scenarios"] or state["missed_rows"]
                                       or state["seen_rows"] or state["first_hit_row"] or state["hit_ambiguous"])
                if state["row_scenarios"]:
                    future_rows = {rows for rows, _ in state["row_scenarios"]}
                    state["rows"] = future_rows if len(future_rows) == 1 else None
                state["row_scenarios"] = None
                state["observed_level"] = state["missed_by_level"] = None
                state["missed_rows"] = 0 if had_observation else None
                state["seen_rows"] = state["first_hit_row"] = 0 if had_observation else None
                state["hit_ambiguous"] = None
            state["operator"] = name
        elif len(mentions) > 1:
            # A multi-operator comparison cannot be collapsed to one target.
            state["operator"] = state["taken_copies"] = None
            state["target_retained"] = None
        if re.search(r"(?:未知|不知道|不确定|未确定|无法确定|无法确认|不能确认|不保证|未确认|没确认)"
                     r".{0,10}(?:留池|在池|被禁)|(?:留池|在池).{0,4}(?:未知|不确定|未确认)", text):
            state["target_retained"] = None
        elif re.search(r"(?:已知|确定|确认|假设|如果|若|保证).{0,16}(?:留池|在池|未被禁|没有被禁|没被禁)"
                       r"|(?:留池|在池|未被禁|没被禁).{0,8}(?:条件下|前提下|的情况下)", text):
            state["target_retained"] = True
        previous_levels = state["levels"]
        prior_misses = known_misses()
        active_plan = state["rows_by_level"] or state["row_options"]
        level_tokens = shop_history.LEVEL.findall(text)
        upgrade = shop_history.UPGRADE.search(text)
        if upgrade:
            state["levels"] = {count_value(upgrade[1])}
        elif len(level_tokens) == 1 and not re.search(r"(?:升|晋升|升级|达到|从)\s*[一二三四五六1-6]\s*本", text):
            state["levels"] = {count_value(level_tokens[0])}
            if not active_plan and state["observed_level"] and previous_levels == {state["observed_level"]}:
                # “换成五本重算” changes the whole scenario. “升到五本” does not.
                state["observed_level"] = count_value(level_tokens[0])
        elif len(level_tokens) > 1:
            if re.search(r"[一二三四五六1-6]\s*本\s*(?:和|与|及|、|/|，|,)\s*[一二三四五六1-6]\s*本", text):
                state["levels"] = {count_value(s) for s in level_tokens}
            else:
                state["levels"] = None
        if re.search(r"(?:更换|修改|重抽|重置|不沿用|无).{0,5}(?:禁用|ban|封禁)", text):
            state["bans"] = None
            state["ban_impossible"] = False
        if re.search(r"(?<!不是)(?<!并非)(?:没有(?:任何)?盟约(?:被)?禁用|未禁(?:用)?任何盟约|无盟约禁用|"
                     r"没有禁用任何盟约|不禁任何盟约|(?:不|没|没有)\s*ban(?:掉)?任何盟约|"
                     r"所有盟约都不\s*ban|没有\s*ban(?!名单|信息|条件|资料))", text):
            state["bans"] = None
            state["ban_impossible"] = True
        explicit_bans = set(known_shop_bans(text))
        if not explicit_bans:
            explicit_bans = set(known_shop_bans(re.sub(r"(?:呢|吗|么)[？?!！。]*$", "", text)))
        if explicit_bans:
            if re.search(r"(?:取消|撤销|放弃).{0,4}(?:ban|禁用|封禁)", text):
                state["bans"] = (state["bans"] or set()) - explicit_bans
                state["not_banned_covenants"] = (state["not_banned_covenants"] or set()) - explicit_bans
                state["ban_reset_names"] = (state["ban_reset_names"] or set()) | explicit_bans
            elif re.search(r"(?:再|还|额外|同时|另外|新增|多)\s*(?:ban|禁用|封禁)", text):
                state["bans"] = (state["bans"] or set()) | explicit_bans
                state["ban_reset_names"] = (state["ban_reset_names"] or set()) - explicit_bans
            else:
                state["bans"] = explicit_bans
                state["ban_reset_names"] = (state["ban_reset_names"] or set()) - explicit_bans
            state["ban_impossible"] = False
        reset_ban = re.search(r"(?:不再|不|未|没)(?:ban|禁用|封禁)"
                              r"([\u3400-\u9fff、]{1,12}?)(?:呢|吗|么)?[？?!！。]*$", text)
        if reset_ban:
            try:
                reset_names = set(parse_covenant_names(reset_ban[1]))
            except ValueError:
                reset_names = set()
            if reset_names:
                state["bans"] = (state["bans"] or set()) - reset_names
                state["not_banned_covenants"] = (state["not_banned_covenants"] or set()) - reset_names
                state["ban_reset_names"] = (state["ban_reset_names"] or set()) | reset_names
        guaranteed = re.search(r"(?:保证|确保)?([\u3400-\u9fff、]{1,10}?)(?:一定|绝对)?"
                               r"(?:不被|未被|没被)(?:ban|禁用|封禁)", text)
        if guaranteed:
            try:
                not_banned = set(parse_covenant_names(guaranteed[1]))
            except ValueError:
                not_banned = set()
            if not_banned:
                state["bans"] = (state["bans"] or set()) - not_banned
                state["not_banned_covenants"] = (state["not_banned_covenants"] or set()) | not_banned
                state["ban_reset_names"] = (state["ban_reset_names"] or set()) - not_banned
        if re.search(r"库存重置|清空库存|不考虑.{0,5}(?:库存|持有|拿走)", text):
            state["taken_copies"] = None
            state["other_stock_unmodeled"] = False
            state["other_stock_count"] = None
            state["other_same_tier_taken"] = None
        other_pattern = re.compile(
            r"(?:拿掉|拿走|拿了|买走|买了|持有|占用|扣除|抓走).{0,12}"
            r"(?:其他|其它|别的|别种|其余|非目标).{0,8}(?:干员|卡|牌)|"
            r"(?:其他|其它|别的|别种|其余|非目标).{0,8}(?:干员|卡|牌).{0,12}"
            r"(?:拿掉|拿走|拿了|买走|买了|持有|占用|扣除|抓走)")
        clauses = re.split(r"[,，。；;！？]|(?:另外|此外|同时)",text)
        other_cards = [clause for clause in clauses if other_pattern.search(clause)]
        if other_cards:
            state["other_stock_unmodeled"] = True
            other_text = "，".join(other_cards)
            state["other_stock_count"] = _taken_count("刷 " + other_text)
            if state["other_stock_count"] is None:
                passive_other = re.search(
                    r"(\d{1,3}|[一二两三四五六七八九十])\s*(?:张|份)"
                    r".{0,8}(?:其他|其它|别的|别种|其余|非目标).{0,8}(?:干员|卡|牌)"
                    r".{0,8}(?:拿掉|拿走|拿了|买走|买了|持有|占用|扣除|抓走)", other_text)
                if passive_other:
                    state["other_stock_count"] = count_value(passive_other[1])
            if (re.search(r"同阶|同级|同本", other_text) and not re.search(r"不(?:是|属于)?同阶|非同阶|不同阶", other_text)):
                state["other_same_tier_taken"] = state["other_stock_count"]
            else:
                state["other_same_tier_taken"] = None
        target_text = "，".join(c for c in clauses if c not in other_cards)
        taken = _taken_count("刷 " + target_text)
        if state["operator"] and re.search(re.escape(normalize(state["operator"])) +
                r"(?:一张也|一张都)?(?:没人|无人|没有人)(?:拿|买|抓|持有)",target_text):
            taken=0
        if taken is not None:
            state["taken_copies"] = taken
        # A question about the chance of missing all N offers does not
        # establish N previous misses. Never feed that count to the row parser.
        if index == len(turns) - 1 and (window := shop_history.promotion_window(text)):
            level, offers = window
            if prior_misses:
                record_misses(prior_misses)
            state.update(levels={level}, promotion_level=level, offers=offers, rows={0},
                         row_scenarios=None, rows_by_level=None, row_options=None, metric=None)
            break
        # An observed miss may be stated alongside the next roll, or on the
        # previous turn. Explicit observations supersede hypothetical rows.
        observed = shop_history.observed_miss(text, state["operator"]) if len(mentions) <= 1 else None
        if observed:
            after = text
            while observed:
                missed, end, incremental = observed
                observation_levels(after, end, previous_levels)
                past = state["observed_level"]
                key = str(past) if past else None
                # Never convert a proposed window into observations. An
                # explicit total or correction replaces the existing history.
                if not incremental or (key is None) != (None in prior_misses):
                    prior_misses = {}
                prior_misses[key] = prior_misses.get(key, 0) + missed
                previous_levels = {past} if past else None
                after = after[end:]
                observed = shop_history.observed_miss(after, state["operator"])
            record_misses(prior_misses)
            if not segments(after, previous_levels):
                plan_rows(shop_history.planned_rows(after, continuing=True))
            continue
        # Seeing a target is not the same as buying it. Bare “前三排出了”
        # leaves at-least-once versus first-on-third ambiguous.
        hit = re.search(rf"(?:前|第)\s*{shop_history.ROW_COUNT}\s*排"
                        r"[^，,。！？；;]{0,12}?(?:就|已经|已|首次|第一次|至少)?"
                        r"(?:出现|出了|见到|见过|刷到|看到|看见|抽到)(?:了|过)?", text)
        if hit and not re.search(r"没出|没有|未出|没中|未中|[未没](?:见|刷到|看)", hit[0]):
            observation_levels(text, hit.end(), previous_levels)
            future_rows = {rows for rows, _ in state["row_scenarios"]} if state["row_scenarios"] else set()
            if len(future_rows) == 1:
                state["rows"] = future_rows
            state["row_scenarios"] = None
            state["missed_rows"] = 0
            state["missed_by_level"] = None
            state["seen_rows"] = state["first_hit_row"] = state["hit_ambiguous"] = None
            n = count_value(hit[1])
            if re.search(r"首次|第一次", hit[0]):
                state["first_hit_row"] = n
            elif re.search(r"至少|前.{0,5}排.{0,5}(?:出现过|见过)", hit[0]):
                state["seen_rows"] = n
            else:
                state["hit_ambiguous"] = n
            after = text[hit.end():]
            if not segments(after, {state["observed_level"]} if state["observed_level"] else None):
                plan_rows(shop_history.planned_rows(after, continuing=True))
            continue
        if segments(text, previous_levels):
            continue
        if updated := shop_history.revised_segments(text, active_plan):
            set_segments("rows_by_level" if state["rows_by_level"] else "row_options", updated)
            continue
        # A level change or explicit replacement does not turn hypothetical
        # future rolls into real misses. The observation can be two turns old.
        completed = re.search(r"(?:计划的|说的那几排|这几排|那几排|刚才那批|两段|这两段)"
                              r"(?:也|都|全|还是|仍)*(?:未中|没中|没出|没见|没刷到)", text)
        if (completed and None not in prior_misses and len(previous_levels or ()) == 1
                and (state["rows_by_level"] or prior_misses and len(state["row_scenarios"] or ()) == 1)):
            used = state["rows_by_level"]
            if used:
                if not level_tokens:
                    state["levels"] = {int(next(reversed(used)))}
            else:
                (number, _), = state["row_scenarios"]
                used = {str(next(iter(previous_levels))): number}
            for key, count in used.items():
                prior_misses[key] = prior_misses.get(key, 0) + count
            record_misses(prior_misses)
        elif active_plan:
            # Don't attach an unallocated budget delta to a known split,
            # or keep a superseded split in a new one-level calculation.
            if not level_tokens and not shop_history.planned_rows(text, continuing=True):
                continue
            state["rows_by_level"] = state["row_options"] = None
            if planned := shop_history.planned_rows(text, continuing=True):
                plan_rows(planned)
                continue
        if shop_history.adjust_row_budget(state, text):
            continue
        if state["observed_level"] or prior_misses:
            plan_rows(shop_history.planned_rows(text, continuing=True))
            continue
        # More rows refer to the preceding measured window. An unspecified
        # earlier miss has both a cumulative and conditional interpretation.
        extra = re.search(rf"再刷\s*{shop_history.ROW_COUNT}\s*(?:次|下|排)", text)
        if extra:
            count = count_value(extra.group(1))
            previous_rows = state["rows"]
            totals = set(previous_rows or ())
            if state["missed_rows"] is not None and not previous_rows:
                totals.add(state["missed_rows"])
            if state["row_scenarios"]:
                totals.update(rows + missed for rows, missed in state["row_scenarios"])
            if totals:
                if re.search(r"(?:之前|前面|此前|已经|已看|都|还|前.{0,5}排|上排).{0,12}(?:没中|未中|没出|没刷到)", text):
                    state["row_scenarios"] = {(count, n) for n in totals}
                elif re.search(r"累计|总共|一共", text):
                    state["row_scenarios"] = {(n + count, 0) for n in totals}
                elif state["missed_rows"] and not previous_rows:
                    state["row_scenarios"] = {(count, n) for n in totals}
                else:
                    state["row_scenarios"] = {(n + count, 0) for n in totals} | {(count, n) for n in totals}
                state["rows"] = None
                state["missed_rows"] = None
            else:
                # The number of additional rolls is explicit even if the
                # preceding window wasn't specified.
                state["rows"] = {count}
                state["row_scenarios"] = state["missed_rows"] = None
            continue
        if planned := shop_history.planned_rows(text):
            state["rows"] = planned
            state["missed_rows"] = 0
            state["row_scenarios"] = None
    if (state["row_scenarios"] and state["operator"] and len(state["row_scenarios"]) == 1
            and re.search(r"(?:刷到|见到|看到|抽到).{0,10}(?:概率|几率)", normalize(question))
            and not re.search(r"平均|期望|首次|第一次|恰好|正好|分布|奖励|晋升|复奏|保底|[二两三四五六2-9]\s*[张次]", question)):
        state["metric"] = "ordinary_at_least_one"
    if match := current_bans():
        state.update(bans=set(match.names), ban_reset_names=None, not_banned_covenants=None, ban_impossible=False)
    return state


def _other_stock_python(context, results, answer):
    """Accept a labelled conditional Python result with the requested inputs."""
    count = context["other_stock_count"]
    if count is None or not context["operator"]:
        return False
    for name, result in results:
        if name != "calculate_python" or not isinstance(result, dict) or result.get("error"):
            continue
        body = result.get("result")
        for row in body.get("cases", []) if isinstance(body, dict) else ():
            if not isinstance(row, dict) or not isinstance(row.get("conditions"), dict):
                continue
            conditions = row["conditions"]
            text = normalize(str(conditions))
            if normalize(context["operator"]) not in text:
                continue
            def matches_field(pattern, value):
                return any(re.search(pattern, str(key), re.I) and v == value
                           for key, v in conditions.items())
            if not matches_field(r"(?:其他|其它|非目标|other).{0,12}(?:库存|份数|张数|数量|减少|removed)", count):
                continue
            levels = context["levels"]
            if levels and not any(matches_field(r"本数|商店等级|调度等级|^level$|shop_level", n) for n in levels):
                continue
            rows = context["rows"]
            if rows and not any(matches_field(r"排数|刷新次数|^rows$|refresh", n) for n in rows):
                continue
            if context["missed_rows"] and not matches_field(
                    r"未中|没出|missed", context["missed_rows"]):
                continue
            if context["row_scenarios"] and not any(
                    matches_field(r"排数|刷新次数|^rows$|refresh", rows)
                    and (not missed or matches_field(r"未中|没出|missed", missed))
                    for rows, missed in context["row_scenarios"]):
                continue
            bans = context["bans"]
            if bans and not all(normalize(name) in text for name in bans):
                continue
            if context["not_banned_covenants"]:
                explicit = conditions.get("not_banned_covenants")
                if not isinstance(explicit, (list, tuple, set)) or set(explicit) != context["not_banned_covenants"]:
                    continue
            if context["ban_reset_names"] and (
                    context["ban_reset_names"].intersection(conditions.get("banned_covenants", ())) or
                    context["ban_reset_names"].intersection(conditions.get("not_banned_covenants", ()))):
                continue
            value, unit = row.get("value"), str(row.get("unit", ""))
            if (type(value) not in (int, float) or not 0 <= value <= (100 if unit in ("%","％","百分比") else 1)
                    or not re.search(r"概率|probability|chance|命中率", str(row.get("metric", "")), re.I)):
                continue
            expected = value if unit in ("%","％","百分比") else value * 100
            shown = re.findall(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*[%％]", answer)
            if (any(abs(expected-float(s)) <= .500001 * 10**-len(s.partition(".")[2]) for s in shown)
                    and re.search(r"假设|若|如果|条件|视作|仅当", answer)
                    and re.search(r"其他|其它|非目标|其余", answer)):
                return True
    return False


def _hit_python_cases(context, results):
    """Validate explicitly labelled, executed Python conditions for both readings."""
    values = {"seen_rows": [], "first_hit_row": []}
    expected_n = context["hit_ambiguous"]
    for name, result in results:
        if name != "calculate_python" or not isinstance(result, dict) or result.get("error"):
            continue
        body = result.get("result")
        for row in body.get("cases", []) if isinstance(body, dict) else ():
            if not isinstance(row, dict) or not isinstance(row.get("conditions"), dict):
                continue
            c = row["conditions"]
            if c.get("operator") != context["operator"] or (context["levels"] and c.get("level") not in context["levels"]):
                continue
            if context.get("observed_level") and c.get("observed_level", c.get("level")) != context["observed_level"]:
                continue
            if context["rows"] and c.get("rows") not in context["rows"]:
                continue
            if (c.get("missed_rows", 0) != 0
                    or any(context[k] is not None and c.get(k) != context[k]
                           for k in ("taken_copies", "other_same_tier_taken"))
                    or (context["bans"] and set(c.get("banned_covenants", ())) != context["bans"])
                    or (context["not_banned_covenants"] and
                        set(c.get("not_banned_covenants", ())) != context["not_banned_covenants"])
                    or (context["ban_reset_names"] and (
                        context["ban_reset_names"].intersection(c.get("banned_covenants", ())) or
                        context["ban_reset_names"].intersection(c.get("not_banned_covenants", ()))))):
                continue
            v, unit = row.get("value"), row.get("unit", "")
            if (type(v) not in (int, float) or not 0 <= v <= (100 if unit in ("%","％","百分比") else 1)
                    or not re.search(r"概率|probability|chance|命中率", str(row.get("metric", "")), re.I)):
                continue
            for key, other in (("seen_rows","first_hit_row"), ("first_hit_row","seen_rows")):
                if c.get(key) == expected_n and not c.get(other):
                    values[key].append({"rows_only": v / 100 if unit in ("%","％","百分比") else v})
    return values


def matches_shop_conditions(context, inputs):
    """Use the same observed history, stock and pool when verifying and reporting."""
    if context.get("operator") and inputs.get("operator") != context["operator"]:
        return False
    if "offers" in context:
        if (inputs.get("offers") != context["offers"] or inputs.get("missed_offers")
                or inputs.get("promotion_level") != context["promotion_level"]
                or any(inputs.get(k, 0) != (context.get(k) or 0)
                       for k in ("missed_rows", "seen_rows", "first_hit_row"))):
            return False
    if context.get("missed_by_level") != inputs.get("missed_by_level"):
        return False
    if context.get("rows_by_level") != inputs.get("rows_by_level"):
        return False
    if options := context.get("row_options"):
        if inputs.get("rows") != options.get(str(inputs.get("level"))):
            return False
    for key in ("taken_copies", "other_same_tier_taken"):
        if context.get(key) is not None and inputs.get(key) != context[key]:
            return False
    if context.get("other_stock_unmodeled") and context.get("other_same_tier_taken") is None:
        return False
    if (inputs.get("target_retained") and not context.get("target_retained")
            and not (inputs.get("taken_copies") or context.get("seen_rows") or context.get("first_hit_row"))):
        return False
    for key, param in (("bans", "banned_covenants"), ("not_banned_covenants", "not_banned_covenants")):
        known = set(inputs.get(param, ()))
        if (context.get(key) and known != set(context[key])) or known.intersection(context.get("ban_reset_names") or ()):
            return False
    level = inputs.get("level")
    if context.get("levels") and level not in context["levels"]:
        return False
    if context.get("rows") and inputs.get("rows") not in context["rows"]:
        return False
    if context.get("row_scenarios") and (inputs.get("rows"), inputs.get("missed_rows", 0)) not in context["row_scenarios"]:
        return False
    for key in ("missed_rows", "seen_rows", "first_hit_row"):
        if context.get(key) is not None and inputs.get(key, 0) != context[key]:
            return False
        if inputs.get(key) and context.get("observed_level") and inputs.get("observed_level", level) != context["observed_level"]:
            return False
    return True


def _ordinary_shop_results(context, results):
    for name, r in results:
        if name != SHOP_NAME or not isinstance(r, dict) or r.get("error"):
            continue
        p = r.get("inputs") or {}
        if (not matches_shop_conditions(context, p) or p.get("offers") or p.get("missed_offers")
                or p.get("seen_rows") or p.get("first_hit_row")
                or p.get("tier_draws") or set(p.get("banned_covenants", ())) != set(context.get("bans") or ())
                or set(p.get("not_banned_covenants", ())) != set(context.get("not_banned_covenants") or ())
                or not all(k in r for k in ("retained_given_misses", "next_row", "rows_only"))):
            continue
        yield r


_CHANCE_LIMIT = re.compile(
    r"(过半|(?:超过|高于|达到|低于|不足|不到|未满)(一半|[一二三四五六七八九]成|\d{1,3}(?:\.\d+)?%))")
_OTHER_EVENT = re.compile(
    r"奖励|保底|晋升|复奏|期望|平均|恰好|分布|下排|下一排|"
    r"(?:留池|出池|被禁|未中|没出|不出|不中|没见到?)(?:的)?(?:率|概率|几率|能否?过半|过半)|"
    r"(?:至少|出|中|见到|刷到)(?:[二两三四五六七八九]|[2-9])(?:张|次)")


def _limit(match):
    token = match[2]
    if not token or token == "一半":
        return .5
    return count_value(token[0]) / 10 if token.endswith("成") else float(token[:-1]) / 100


_RATE_QUOTE = re.compile(
    r"(?<![\d.])(?:(不超过|不高于|不低于|超过|高于|大于|低于|小于|不足|不到|[<>＜＞])\s*)?"
    r"(\d{1,3}(?:\.\d+)?)\s*[%％]")


def _matches_rate(p, quote, miss=None):
    sign, number = quote
    value = float(number)
    step = 10 ** -len(number.partition(".")[2])
    if sign:
        above = sign in (">", "＞", "超过", "高于", "大于", "不低于")
        difference = (100*p - value) * (1 if above else -1)
        if difference == 0:
            return sign in ("不低于", "不超过", "不高于")
        return 0 < difference <= 1.000001 * step
    if value in (0, 100):
        return p == value / 100 and not (value == 100 and miss)
    return abs(100*p - value) <= .500001 * step


def window_probability(result, *, retained=False):
    suffix = "_if_retained" if retained else ""
    return display_probability(result["rows_only" + suffix], miss=result.get("rows_miss" + suffix))


def _planned_window(inputs):
    if plan := inputs.get("rows_by_level"):
        return "同局依次看" + describe_misses(plan)
    return f"在 {inputs['level']} 本再看 {inputs['rows']} 排"


def shop_decision_conflict(question, context, results, conclusion):
    """Check a direct verdict against one requested threshold and one measured event."""
    if not isinstance(conclusion, str) or not context.get("operator") or len(context.get("levels") or ()) != 1:
        return ""
    q = re.sub(r"\s+", "", normalize(question))
    limits = {_limit(m) for m in _CHANCE_LIMIT.finditer(q)}
    if (len(limits) > 1 or _OTHER_EVENT.search(q)
            or not (context.get("metric") == "ordinary_at_least_one" or
                    (context.get("row_scenarios") and re.search(r"命中率|出货率|概率|几率|刷到|见到", q)))):
        return ""
    windows = context.get("row_scenarios") or context.get("rows") or ()
    if len(windows) != 1:
        return ""
    records = list(_ordinary_shop_results(context, results))
    metric = "rows_only_if_retained" if context.get("target_retained") else "rows_only"
    chances = {r.get(metric) for r in records}
    if len(chances) != 1 or None in chances:
        return ""
    p, = chances
    text = re.sub(r"\s+", "", normalize(conclusion))
    if (_OTHER_EVENT.search(text)
            or re.search(r"如果|假如|若|只要|除非|改成|换成|另一|再多|差一点|才能|才会|还要|还得|"
                         r"不一定|未必|不保证|有没有|能否|能不能|是否|可能|[?？]", text)
            or not context.get("target_retained") and re.search(r"留池|在池|未被禁|没被禁", text)):
        return ""
    # Never turn the display precision of a single ordinary roll window
    # into a guarantee. Restrict this to explicit claims about that event.
    if (len(records) == 1 and context.get("metric") == "ordinary_at_least_one"
            and not re.search(r"不是|并非|不能|不代表|不等于|不必|并不|原先|之前说|错误|接近|约|舍入", text)):
        result = records[0]
        shown = window_probability(result, retained=context.get("target_retained"))
        quoted = _RATE_QUOTE.findall(text)
        exact = (float(quoted[0][1]) if len(quoted) == 1 and not quoted[0][0]
                 and re.search(r"(?:概率|命中率|几率|出货率)(?:为|是|等于)?(?:100|0)(?:\.0+)?%", text) else None)
        if ((shown == ">99.99%" and (exact == 100 or re.search(r"(?:必出|必中|一定能出)[。！!，,]?$", text)))
                or (shown == "<0.01%" and exact == 0)):
            r = result["inputs"]
            scope = "已知留池" if context.get("target_retained") else "按本题观察和库存"
            caveat = "仍可能刷不到" if p > .5 else "仍有机会刷到"
            return (f"{scope}，{_planned_window(r)}，{context['operator']}至少出现一次的概率"
                    f"{shown}，{caveat}。")
    if not limits:
        return ""
    limit, = limits
    if not 0 < limit < 1 or abs(p - limit) < 1e-10:
        return ""
    for match in _CHANCE_LIMIT.finditer(text):
        if _limit(match) != limit:
            continue
        prefix = text[:match.start()]
        if re.search(r"不是|并非|不能说|不代表|不等于|错误|原先|之前说", prefix):
            continue
        above = not match[0].startswith(("低于", "不足", "不到", "未满"))
        if re.search(r"(?:不|没|未|没法|没有|不会|不能|无法|未能|没能|并未)$", prefix):
            above = not above
        if above != (p > limit):
            r = records[0]["inputs"]
            scope = "已知留池" if context.get("target_retained") else "按本题观察和库存"
            side = "高于" if p > limit else "低于"
            display = display_probability(p) if abs(p - limit) >= .00005 else f"{p:.8%}"
            return (f"{scope}，{_planned_window(r)}，{context['operator']}至少出现一次的概率"
                    f"为 {display}，{side} {limit * 100:g}%。")
    return ""


def conditional_shop_table(context, results):
    """Keep the observed misses and requested future rolls separate in chat and reports."""
    from .battle_standings import MeasuredTables, _table

    scenarios = context.get("row_scenarios") or ()
    if (context.get("seen_rows") or context.get("first_hit_row") or context.get("hit_ambiguous")
            or len(scenarios) != 1 or len(context.get("levels") or ()) != 1 or not context.get("operator")
            or context.get("other_stock_unmodeled") and context.get("other_same_tier_taken") is None):
        return None
    rows, missed = next(iter(scenarios))
    if not missed or not rows:
        return None
    operator = context["operator"]
    level = next(iter(context["levels"]))
    past = context.get("observed_level") or level
    history = context.get("missed_by_level")
    values = {}
    for r in _ordinary_shop_results(context, results):
        p = r["inputs"]
        key = (p.get("taken_copies",0), p.get("other_same_tier_taken",0))
        if key not in values or p.get("target_retained"):
            values[key] = r
    if not values or len(values)>20:
        return None
    observed = describe_misses(history) if history else f"{past} 本 {missed} 排"
    plan = context.get("rows_by_level")
    future = f"接下来同局依次看{describe_misses(plan)}" if plan else f"只算接下来 {level} 本的 {rows} 排"
    note = (f"此前 {observed} 都没见到{operator}。{future}。"
            "按社区模型估算，库存固定。前两栏是目标和同阶其他卡被拿走的张数。")
    if any(t for t, _ in values):
        note += "有人买到目标就能确认它留池。比较库存影响时，双方都要按已留池算。"
    uncertain = any(0 < r["retained_given_misses"] < 1 for r in values.values())
    if uncertain:
        note += "禁用未知时看混合命中率，其中包括目标不在池的可能。确认目标在池后看已留池一栏。"
    lines = [[str(t), str(other), display_probability(r['retained_given_misses']), display_probability(r['next_row']),
              window_probability(r)] + (
                 [window_probability(r, retained=True) if r.get("rows_only_if_retained") is not None else "不适用"]
                 if uncertain else []) for (t,other),r in sorted(values.items())]
    title = (f"{level} 本 · {operator}｜前 {missed} 排未中" if past == level else
             f"{operator}｜{past} 本 {missed} 排未中，{level} 本再看 {rows} 排")
    if history:
        title = f"{operator}｜前 {missed} 排未中，{level} 本再看 {rows} 排"
    if plan:
        title = f"{operator}｜前 {missed} 排未中，升本前后再看 {rows} 排"
    table = _table("shop-window", title,
                   ["目标占用","同阶其他","留池概率","下排命中（混合）",f"后 {rows} 排（混合）"]
                   + ([f"后 {rows} 排（已留池）"] if uncertain else []), lines, note)
    lead = f"仅在其他条件相同时比较单项影响。{operator}和同阶其他卡的占用分别列在前两栏。"
    if len(values) == 1:
        (taken, other), r = next(iter(values.items()))
        lead = (f"{describe_misses(history)}都没见到{operator}。" if history
                else f"{past} 本前 {missed} 排未中{operator}。")
        if plan:
            lead += future + "。"
        elif history or past != level:
            lead += f"接下来按 {level} 本计算。"
        if context.get("target_retained") and r.get("rows_only_if_retained") is not None:
            lead += f"已知留池时，后 {rows} 排至少见一次的概率为 {window_probability(r, retained=True)}。"
        else:
            lead += f"后 {rows} 排至少见一次的概率为 {window_probability(r)}。"
            if uncertain and r.get("rows_only_if_retained") is not None:
                lead += f"若另有证据确认留池，则为 {window_probability(r, retained=True)}。"
        lead += f"按固定库存估算，目标已被拿走 {taken} 张，同阶其他卡被拿走 {other} 张。"
        for key, label in (("bans", "已禁用"), ("not_banned_covenants", "明确未禁用")):
            if context.get(key):
                lead += label + "、".join(sorted(context[key])) + "。"
    return MeasuredTables([table], set(), lead)


def plain_shop_details(context, measures, answer):
    """Move a single fully quoted estimate to the text appendix without losing its scope."""
    if (len(measures.tables) != 1 or context.get("metric") != "ordinary_at_least_one"
            or context.get("rows_by_level") or context.get("target_retained")
            or context.get("bans") or context.get("not_banned_covenants")):
        return None
    table, = measures.tables
    if table.get("id") != "measured-shop-window" or len(table["rows"]) != 1:
        return None
    row, = table["rows"]
    text = re.sub(r"\s+", "", normalize(answer))
    if (row[:2] != ["0", "0"] or normalize(context["operator"]) not in text or "满库存" not in text
            or not re.search(r"禁用(?:名单)?未知|不知道禁用|未提供禁用", text)
            or re.findall(r"[<>]?\d+(?:\.\d+)?%", text) != [row[4]]):
        return None
    text = re.sub(rf"{HAN_COUNT}(?=本|排)", lambda m: str(count_value(m[0])), text)
    (future, past), = context["row_scenarios"]
    level, = context["levels"]
    segments = context.get("missed_by_level") or {str(context.get("observed_level") or level): past}
    for old, n in segments.items():
        match = re.search(rf"(?<!\d){old}本(?:前|看了?|刷了?)?{n}排", text)
        if not match:
            return None
        text = text[match.end():]
    if not re.search(r"[没未](?:出|中|见|刷到|看到)", text) or not re.search(rf"(?<!\d){future}排", text):
        return None
    levels = {count_value(s) for s in shop_history.LEVEL.findall(text)}
    if (levels and levels != {level}) or (not levels and set(segments) != {str(level)}):
        return None
    return dict(table, appendix=True)


def _stock_attribution_gap(answer, operator, measured):
    """Check explicitly paired stock counts against just this shop and window."""
    rates = {}
    for r in measured:
        p = r["inputs"]
        if p.get("offers") or p.get("missed_offers") or p.get("tier_draws") or "rows_only" not in r:
            continue
        key = p.get("taken_copies",0), p.get("other_same_tier_taken",0)
        rates[key] = r
    if not rates:
        return ""
    pattern = (rf"(?:目标(?:卡|干员)?|{re.escape(operator)})\s*(\d+)\s*张[、，,和及与\s]*"
               r"同阶(?:其他|其它|非目标)(?:干员|卡牌|卡)?\s*(\d+)\s*张")
    for part in re.split(r"[。；;\n]|\\n", answer):
        pairs = re.findall(pattern, part)
        if len(pairs)!=1 or not re.search(r"\d\s*[%％]",part):
            continue
        key = tuple(map(int,pairs[0]))
        if key not in rates:
            return (f"没有目标 {key[0]} 张、同阶其他 {key[1]} 张的对应商店计算。"
                    "请核对表格前两栏，直接使用已计算的条件或补算这一组。")
        if re.search(r"下排|下一排|留池率|留池概率|单排|相对|提升|差距",part):
            continue
        values = _RATE_QUOTE.findall(part)
        r = rates[key]
        if len(values) == 1 and not _matches_rate(r["rows_only"], values[0], r.get("rows_miss")):
            return f"目标 {key[0]} 张、同阶其他 {key[1]} 张，本次后续排命中率为 {window_probability(r)}，请核对对应行。"
    return ""


def _pool_probability_scope_gap(answer, measured, *, requested_retained=False):
    """Catch mixed probability explicitly attributed to confirmed retention."""
    for r in measured:
        retained = r.get("retained_given_observations")
        if not isinstance(retained, (float, int)) or not 0 < retained < 1:
            continue
        pairs = [(r.get("next_row"), r.get("next_row_if_retained"), None, None),
                 (r.get("rows_only"), r.get("rows_only_if_retained"), r.get("rows_miss"), r.get("rows_miss_if_retained"))]
        if r.get("inputs", {}).get("offers"):
            pairs.append((r.get("offers_only"), r.get("offers_only_if_retained"),
                          r.get("offers_miss"), r.get("offers_miss_if_retained")))
        # Keep separate values under explicit comparison conditions separate.
        # The condition after a comma applies to the value following it, not
        # to the mixture immediately before it. A trailing "前提是" stays
        # attached to the preceding result so an incorrect assertion is caught.
        comparison = r"(?:但|而|不过)?(?:若|如果|假如|假设|已知|确定|确认)"
        clauses = re.split(rf"[。\n]|\\n|[，,；;]\s*(?={comparison})", answer)
        for clause in clauses:
            if not clause or re.search(r"不是|并非|不能|不可|并不|混合|包括|包含|未限定|未经确认|"
                                       r"不确定|无法确定|无法确认|不能确认|未确定|未确认|没确认|尚未确认|"
                                       r"未知|不知道|不保证|错误|不对|不等于", clause):
                continue
            confirmed = bool(re.search(r"前提.{0,12}(?:在池|留池|未被禁)|(?:已知|确定|确认|假设).{0,12}(?:在池|留池|未被禁)|"
                                       r"(?:在池|留池|未被禁).{0,8}(?:前提|条件|情况下)", clause))
            if not (confirmed or requested_retained):
                continue
            for quote in _RATE_QUOTE.findall(clause):
                for mixed, conditional, missed, missed_retained in pairs:
                    if (isinstance(mixed,(float,int)) and isinstance(conditional,(float,int))
                            and _matches_rate(mixed, quote, missed)
                            and not _matches_rate(conditional, quote, missed_retained)):
                        return (f"该命中率 {display_probability(mixed, miss=missed)} 已混合目标出池的情况。"
                                f"若额外确定目标留池，同一观察条件下对应命中率为 {display_probability(conditional, miss=missed_retained)}。"
                                "请将两种条件和数字分开写。")
    return ""


def shop_request_gap(question, results, operators, *, answer="", previous_question="", previous_questions=()):
    """Check only explicit, unambiguous shop inputs against the same calculation."""
    text = normalize(question)
    shops = [r for name, r in results if name == SHOP_NAME and isinstance(r, dict)
             and isinstance(r.get("inputs"), dict) and not r.get("error")]
    if not shops and not shop_history.promotion_window(text):
        return "尚未完成商店概率计算。"
    if compares_sales(question):
        return ""  # Tier draws, ordinary shop rows and offers have different units.
    chain = previous_questions or ((previous_question,) if previous_question else ())
    context = shop_followup_context(question, chain, operators)
    # A target already observed in an ordinary shop is present in that
    # roster. The number of earlier rows can be unknown, so do not invent a
    # seen_rows value for any subsequent hit probability.
    target = context.get("operator")
    direct_question = normalize(question)
    if target and answer and re.search(r"被禁|出池|被ban|禁掉", direct_question, re.I):
        _, observation_text = shop_history.current_game(direct_question)
        seen = any(
            re.search(rf"(?:已(?:经)?|刚|曾经?|早已|之前|刚才|先).{{0,8}}"
                      rf"(?:见过|看见|见到|刷到|看到|出现过|出过).{{0,6}}{re.escape(normalize(target))}"
                      rf"(?!被(?:ban|禁|移出))", clause, re.I)
            and not re.search(r"没有|没|未|不曾|从未|能否|能不能|有没有", clause)
            for clause in re.split(r"[，,。；;！？?!]", observation_text)
        )
        if seen and re.search(r"普通商店|商店|刷新|刷|本", direct_question):
            if not re.search(r"(?:被禁|被ban|出池|禁掉)[^。；;\n]{0,16}?(?:0(?:\.0+)?\s*[%％]|零(?:的)?概率|不可能|为零)"
                             r"|(?:0(?:\.0+)?\s*[%％]|零概率|不可能)[^。；;\n]{0,12}?(?:被禁|被ban|出池|禁掉)", answer, re.I):
                return "普通商店已经见到该干员意味着本局留池，被禁概率为 0%。请按这一观察条件重写。"
    if context["ban_impossible"]:
        return "终极模拟有固定禁用位，无法按没有任何禁用的条件计算。若禁用名单未知，可按可能的禁用组合加权。"
    unknown_other = context["other_stock_unmodeled"] and context["other_same_tier_taken"] is None
    if unknown_other and _other_stock_python(context, results, answer):
        return ""
    if unknown_other:
        return ("其他干员的库存已经变化，当前商店工具需要明确同阶其他卡的占用数，"
                "不能把这些变化当作目标被拿走。可用 Python 按明确条件另行计算并注明适用范围。")
    levels = context["levels"] or set()
    bans = context["bans"] or set()
    not_banned = context["not_banned_covenants"] or set()
    reset_bans = context["ban_reset_names"] or set()
    required = {key: context[key] for key in ("operator", "taken_copies", "other_same_tier_taken", "rows", "missed_rows",
                                               "seen_rows", "first_hit_row")
                if context[key] is not None}
    row_scenarios = context["row_scenarios"]
    observed_level = context["observed_level"]
    def matches(result, level):
        inputs = result["inputs"]
        return (level is None or inputs.get("level") == level) and matches_shop_conditions(context, inputs)
    requested_levels = levels or {None}
    missing = [level for level in sorted(requested_levels, key=lambda x: x or 0)
               if not any(matches(result, level) for result in shops)]
    python_hit = _hit_python_cases(context, results) if context["hit_ambiguous"] is not None else None
    if missing and python_hit and python_hit["seen_rows"] and python_hit["first_hit_row"]:
        missing = []
    if missing and context["hit_ambiguous"] is not None:
        n = context["hit_ambiguous"]
        return (f"『前{n}排出了』可能指前{n}排至少出现一次，也可能指第{n}排首次出现。"
                f"请分别计算 seen_rows={n} 和 first_hit_row={n}，说明库存固定且未购买的条件。")
    if missing:
        details = []
        if required.get("operator"):
            details.append(f"目标为{required['operator']}")
        if levels and "offers" not in context:
            details.append("本数为" + "、".join(str(level) for level in missing if level))
        if "offers" in context:
            details.append(f"在{context['promotion_level']}本碰{context['offers']}次按晋升奖励计算，"
                           "留池率、普通刷新和此前未中的记录都不能替代这组奖励")
        if plan := context.get("rows_by_level"):
            details.append(f"后续同局依次看{describe_misses(plan)}，合并传 rows_by_level，level 填起始本数")
        elif options := context.get("row_options"):
            details.append(f"分别比较{describe_misses(options)}，每个本数只配对应排数")
        if "taken_copies" in required:
            details.append(f"已占用{required['taken_copies']}张")
        if "other_same_tier_taken" in required:
            details.append(f"同阶非目标已占用{required['other_same_tier_taken']}张")
        if required.get("seen_rows"):
            details.append(f"此前{required['seen_rows']}排至少出现一次")
        if required.get("first_hit_row"):
            details.append(f"此前第{required['first_hit_row']}排首次出现")
        if "rows" in required and "offers" not in context:
            details.append("普通商店看" + "或".join(map(str, sorted(required["rows"]))) + "排")
        if context.get("missed_by_level"):
            details.append(f"此前{describe_misses(context['missed_by_level'])}均未中，分别填入 missed_by_level")
        elif observed_level:
            details.append(f"此前普通商店在{observed_level}本观察（observed_level={observed_level}），后续本数填 level")
        if row_scenarios is not None:
            if len(row_scenarios) == 1:
                future, past = next(iter(row_scenarios))
                details.append(f"此前{past}排未中，后续看{future}排" if past else f"累计看{future}排")
            else:
                details.append("区分累计排数与此前未命中的条件概率")
        if bans:
            details.append("已知禁用" + "、".join(sorted(bans)))
        if not_banned:
            details.append("明确未禁用" + "、".join(sorted(not_banned)))
        if reset_bans:
            details.append("撤销既定条件的盟约按未知状态加权" + "、".join(sorted(reset_bans)))
        if "offers" in context:
            return "尚未核实这组晋升奖励的概率。" + "，".join(details) + "。"
        return "商店计算未覆盖题目要求的同一条件，请补算" + "、".join(details) + "。"
    if answer:
        compatible = [r for r in shops if any(matches(r, level) for level in requested_levels)]
        if "offers" in context and re.search(r"(?:没(?:有)?|未|不)(?:找[到着]|看见|看到|见到?|出|命?中|抽到|拿到|刷到)", text):
            key = "offers_miss_if_retained" if context["target_retained"] else "offers_miss"
            rates = {r[key] for r in compatible if r.get(key) is not None}
            if len(rates) == 1:
                miss = rates.pop()
                if not any(_matches_rate(miss, quote) for quote in _RATE_QUOTE.findall(answer)):
                    return (f"按满库存模型，{context['promotion_level']}本的{context['offers']}次晋升奖励"
                            f"均未出现目标的概率为{display_probability(miss)}。")
        if problem := _pool_probability_scope_gap(answer, compatible, requested_retained=bool(context["target_retained"])):
            return problem
    if context["other_same_tier_taken"] is not None and answer and not re.search(r"同阶|同级|同本", answer):
        return "请说明结果按同阶非目标卡固定占用的条件计算。"
    if (answer and len(levels) == 1 and context["operator"]
            and any(matches(r, next(iter(levels))) and 0 < r.get("retained_given_misses",0) < 1 for r in shops)):
        target = re.escape(context["operator"])
        for sentence in re.split(r"[。！？\n]", answer):
            if (re.search(rf"(?:买走|拿走|买到|拿到|占用).{{0,5}}(?:{target}|目标卡|目标干员|目标本体)"
                          r"[^。；]{0,24}(?:降低|下降|变低|更低|更难|减少命中)",sentence)
                    and not re.search(r"已知留池|确定留池|确认留池|已留池|未被禁|已在池|同一局|同一池|不一定|未必|不代表|不能",sentence)):
                return ("需要区分库存与留池证据。禁用未知时，确认有人拿到目标会排除未留池情况。"
                        "请仅在已知留池且其他条件相同时说明库存减少的影响；跨条件比较需分别计算。")
    if context["hit_ambiguous"] is not None:
        n = context["hit_ambiguous"]
        compatible = [r for r in shops if matches(r, next(iter(levels)) if len(levels) == 1 else None)]
        observed = [r for r in compatible if r["inputs"].get("seen_rows") == n and not r["inputs"].get("first_hit_row")]
        first = [r for r in compatible if r["inputs"].get("first_hit_row") == n and not r["inputs"].get("seen_rows")]
        observed += python_hit["seen_rows"]
        first += python_hit["first_hit_row"]
        if not observed or not first:
            return (f"『前{n}排出了』可能指前{n}排至少出现一次，也可能指第{n}排首次出现。"
                    f"请分别计算 seen_rows={n} 和 first_hit_row={n}，说明库存固定且未购买的条件。")
        if answer:
            shown = _RATE_QUOTE.findall(answer)
            def reported(group):
                return any(_matches_rate(r["rows_only"], s)
                           for r in group if "rows_only" in r for s in shown)
            if (not re.search(r"至少|其中|前.{0,8}排", answer) or
                    not re.search(r"首次|第一次", answer) or not reported(observed) or not reported(first)):
                return "请分别报告前几排至少出现一次和该排首次出现两种条件的计算结果。"
    if (context["hit_ambiguous"] or context["seen_rows"] or context["first_hit_row"]) and answer and not re.search(
            r"未购买|没购买|没买|未买|不买|不购买|没有购买|固定库存|库存固定|库存不变", answer):
        return "看到目标不等于已购买，请说明结果按观察后未购买、库存固定的条件计算。"
    if row_scenarios is not None and answer:
        kinds = {(r["inputs"]["rows"], r["inputs"].get("missed_rows", 0))
                 for r in shops if matches(r, next(iter(levels)) if len(levels) == 1 else None)}
        conditional = bool(re.search(r"未中|没中|未出|没出|没刷到|[未没]见|没看到|条件概率|前\s*\d+\s*排没有", answer))
        window_text = answer
        if conditional and len(kinds)==1:
            future, past = next(iter(kinds))
            if past and future:
                window_text = re.sub(rf"(?:后|接下来|再看|再刷)\s*{future}\s*排(?:内|的)?\s*(?:累计|总共|一共)(?!\s*\d+\s*排)", "", answer)
        cumulative = bool(re.search(r"(?<!不是)(?<!并非)(?<!不算)(?:累计|总共|一共)", window_text))
        if not (cumulative or conditional):
            return "请说明概率是累计看过的排数，还是此前未中后再刷的条件概率。"
        if cumulative and not any(missed == 0 for _, missed in kinds):
            return "累计概率还缺包括先前排数在内的对应计算。"
        if conditional and not any(missed > 0 for _, missed in kinds):
            return "先前未中后的概率还缺按未中排数重新加权的计算。"
        if len(kinds)==1:
            future, past = next(iter(kinds))
            if past and future and len(levels)==1 and context["operator"]:
                matched = [r for r in shops if matches(r,next(iter(levels)))]
                if problem := _stock_attribution_gap(answer, context["operator"], matched):
                    return problem
            if past and future and re.search(r"(?<!不是)(?<!并非)(?:连同|合计|共计|共|合起来|总共|累计)"
                    rf"[^。；\n]{{0,10}}?{past+future}\s*排[^。；\n]{{0,9}}?(?:至少|命中|概率|出货)",answer):
                return (f"前{past}排已经确定未中。rows_only 仅表示接下来{future}排的条件概率，"
                        f"不能称为从头看{past+future}排的命中率。")
    if answer and re.search(r"(?<!不是)(?<!并非)(?:没有(?:任何)?盟约(?:被)?禁用|未禁(?:用)?任何盟约|无盟约禁用|"
                            r"没有禁用任何盟约|不禁任何盟约|未设置盟约禁用)", answer):
        return ("请改正禁用条件的说明。空名单是未指定已知禁用，按可能组合加权；部分名单仅固定已知项。"
                "已有对应结果时直接改正文，无需重复计算。")
    _, context_text = shop_history.current_game(" ".join(question_turns(question, chain)))
    if (answer and not re.search(r"不考虑(?:同行|队友|其他玩家|别人)", text)
            and re.search(r"(?:同行|队友|其他玩家|别人).{0,8}(?:也会买牌|会拿牌|也买牌|也拿牌)", context_text)
            and not re.search(r"假设|未知|未给|未说明|无法|不清楚|估算|可能影响|会影响|会改变|"
                              r"按.{0,10}库存", answer)):
        return "其他玩家买牌的种类与数量未知，请说明结果采用的固定库存条件及其局限。"
    # Check only an explicitly requested, ordinary cumulative probability. Do
    # not conflate it with a reward, a conditional miss or an expected wait.
    if (answer and ("rows" in required or row_scenarios is not None) and "operator" in required and len(levels) == 1
            and context["metric"] == "ordinary_at_least_one"
            and not re.search(r"奖励|晋升|复奏|保底", text)):
        metric_name = "rows_only_if_retained" if context["target_retained"] else "rows_only"
        expected = [r for r in shops if matches(r, next(iter(levels)))
                    and isinstance(r.get(metric_name), (float, int)) and not r["inputs"].get("offers")]
        shown = _RATE_QUOTE.findall(answer)
        miss_key = "rows_miss_if_retained" if context["target_retained"] else "rows_miss"
        if expected and not any(_matches_rate(r[metric_name], s, r.get(miss_key))
                                for r in expected for s in shown):
            values = {window_probability(r, retained=context["target_retained"]) for r in expected}
            return (f"请用符合题意的普通排数报告至少一次命中概率 {metric_name}，实测为"
                    + "或".join(sorted(values)) + "。")
    return ""


_PLAYER_COUNT = rf"(?:\d{{1,3}}|{HAN_COUNT}|双)"
_PLAYERS = rf"{_PLAYER_COUNT}(?:个?人|[名位个]玩家)"
_SHARING = re.compile(
    rf"{_PLAYERS}(?:一起|共同|之间)?(?:共池|同池|(?:共享|共用)(?=的?$|[()·]|.{{0,6}}(?:库存|池|张|份|牌)))"
    rf"|(?:共享|共池)人数(?:为|是|:){_PLAYER_COUNT}"
)


def _claims_stock_players(answer):
    # The co-op stock multiplier and the two buyers in a shopping plan
    # provide no evidence for how many players share the pool.
    for clause in re.split(r'[,。;!?\n"]', normalize(answer)):
        clause = re.sub(r"\s+", "", clause)
        if _SHARING.search(clause) and not re.search(
                r"假设|若|如果|题设|举例|例如|是否|不能|无法|不确定|不清楚|未确认|未核实|待核|并非|不是", clause):
            return True
    return False


def shop_gap(question, answer, stock, results, operators):
    sales = compares_sales(question)
    if not (sales or stock_question(question)):
        return ""
    if not stock:
        return "缺少匹配当前版本的库存快照。"
    context = shop_followup_context(question, (), operators)
    if context["other_stock_unmodeled"]:
        if context["other_same_tier_taken"] is not None:
            if any(name == SHOP_NAME and isinstance(result, dict) and
                   result.get("inputs", {}).get("other_same_tier_taken") == context["other_same_tier_taken"]
                   for name, result in results):
                return ""
            return "请按题目的同阶非目标占用份数调用 calculate_shop_odds。"
        if _other_stock_python(context, results, answer):
            return ""
        return ("其他干员的库存已变化，不能作为目标干员份数扣除。"
                "请用 Python 按明确条件计算并说明假设。")
    shops = [r for name, r in results if name == SHOP_NAME and r.get("stock") == stock]
    if operators:
        shops = [r for r in shops if r["inputs"]["operator"] in operators]
        if not shops:
            return "缺少题中干员的库存和留池核对，请按正式名称查询商店。"
    taken = _taken_count(question)
    if taken is not None and not sales and len(operators or ()) <= 1:
        levels = context["levels"] or set()
        measured = [r for r in shops if r["inputs"].get("taken_copies", 0) == taken
                    and matches_shop_conditions(context, r["inputs"])]
        if not measured or levels - {r["inputs"]["level"] for r in measured}:
            return (f"请对题中每个商店本数分别调用 calculate_shop_odds，传 taken_copies={taken}，"
                    "按实际剩余总库存逐局计算，不能由满库存命中率反推固定阶次权重。")
        if re.search(r"平均|期望|几面|几排|几刷", question):
            values = [float(v) for v in re.findall(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.%％])", answer)]
            for r in measured:
                mean = r["mean_rows_if_obtainable"]
                if levels and r["inputs"]["level"] not in levels:
                    continue
                if mean is not None and not any(abs(mean-v) <= .051 for v in values):
                    return "请逐本报告扣除占用后的 mean_rows_if_obtainable，至少保留一位小数。"
        return ""
    if sales:
        fixed = re.search(r"保底|(?:满|100)奇迹|奇迹.{0,5}100|只(?:看|算|考虑).{0,8}[一二三四五六1-6][本阶]", question)
        sizes = {int(n) for n in re.findall(r"(?<!\d)(\d{1,2})\s*种(?=\s*(?:[一二三四五六1-6][本阶]|同阶|干员|卡牌?|牌|[，,。；;]|$))", question)}
        sale_rows = [r["sale"] for r in shops if r.get("sale") and (
            r["inputs"]["tier_size"] in sizes if sizes else r["inputs"]["tier_size"] is None)]
        if fixed and not sale_rows:
            return ("还缺指定阶保底格的两种售卖策略对照。请给 calculate_shop_odds 传入 tier_draws。"
                    "仅当题目明确限定同阶种数时传入 tier_size，否则按禁用条件加权。")
        if fixed:
            draws = [int(n) for n in re.findall(r"(?:刷(?:新)?|抽|[dD])\s*(\d+)\s*(?:次|下|抽)", question)]
            samples = [sample for row in sale_rows for sample in [*row["checkpoints"], row]]
            if any(not any(s["draws"] == n for s in samples) for n in draws):
                return "还缺指定抽数的对照，请按题设次数设置 tier_draws。"
            values = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", answer)]

            def shown(pair):
                return all(any(abs(expected - v) <= 0.051 for v in values)
                           for expected in (pair["sell_single"], pair["sell_elite"]))
            def reported(sample):
                if sample["layers"]:
                    return all(shown(pair) for pair in sample["layers"].values())
                return shown(sample) or any(abs(abs(sample["lead_pct"])-float(p)) <= 0.051
                                            for p in re.findall(r"(\d+(?:\.\d+)?)\s*[%％]", answer))
            covered = {s["draws"] for s in samples if reported(s)}
            if (draws and not set(draws) <= covered) or (not draws and not any(reported(s) for s in sale_rows)):
                return "请按 sale.layers 逐项列出同一抽数下两种叠层期望和相对变化，保留两位。"
        elif not any(name == "calculate_python" and isinstance(r.get("result", {}).get("cases"), list)
                     and len(r["result"]["cases"]) >= 2 for name, r in results):
            return "普通商店买卖要用动态库存，需用 calculate_python 比较至少两种策略。"
    if stock_question(question):
        tiers = {str("一二三四五六".find(t)+1) if not t.isdigit() else t
                 for t in re.findall(r"([一二三四五六1-6])[本阶]", question)}
        if not tiers:
            tiers = {str(r["tier"]) for r in shops} or set(stock["copies_per_operator"])
        for tier in tiers:
            copies = stock["copies_per_operator"][tier]
            if not re.search(rf"(?<!\d){copies}\s*(?:张|份|枚)", answer):
                return f"请明确交代社区模型的{tier}阶初始库存，每种{copies}张。"
        if _claims_stock_players(answer):
            return STOCK_SCOPE_NOTE
    return ""


def _flat_gains(store, operator):
    """Only unconditional, fixed on-acquisition gains. Do not flatten scaling traits."""
    roster = getattr(store, "roster", None)
    if not roster or not store.status().get("available"):
        return {}
    matches = [r for r in roster() if operator in r["names"]]
    if len(matches) != 1:
        return {}
    gains = []
    for field in ("initial_trait", "elite_trait"):
        line = (matches[0].get(field) or "").split("\n", 1)[0]
        if not line.startswith("<获得时>"):
            return {}
        values = {}
        for part in line.removeprefix("<获得时>").split("，"):
            match = re.fullmatch(r"((?:【[^】]+】)+)层数\+(\d+)", part)
            if not match:
                return {}
            for name in re.findall("【([^】]+)】", match[1]):
                values[name] = int(match[2])
        gains.append(values)
    base, elite = gains
    if base.keys() != elite.keys() or not all(base.values()):
        return {}
    return {name: (n, elite[name]) for name, n in base.items()}


def _tier_sales(sizes, copies, draws, size, gains):
    """One guaranteed slot per draw. Average trajectories, not transition probabilities."""
    if not sizes or (size is not None and size not in sizes):
        raise ValueError("禁用条件下目标不能留池或指定同阶种数不可行。")
    weights = {size: 1} if size is not None else sizes
    total = sum(weights.values())
    # State k = copies held. On the third hit, sell and return all three.
    states = {n: [weight / total, 0., 0.] for n, weight in weights.items()}
    single_rate = fsum(p[0] / n for n, p in states.items())
    hits = triples = 0.
    first = None
    leads = dict.fromkeys(gains)
    samples = []
    for step in range(1, draws + 1):
        for n, p in states.items():
            a, b, c = (v * (copies-k) / (copies*n-k) for k, v in enumerate(p))
            hits += a + b + c
            triples += c
            states[n] = [p[0]-a+c, p[1]-b+a, p[2]-c+b]
        single, elite = step * single_rate, hits + triples
        if first is None and elite > single + 1e-10:
            first = step
        for name, (base, upgraded) in gains.items():
            if leads[name] is None and (hits-triples)*base + triples*upgraded > single*base + 1e-10:
                leads[name] = step
        if step in (10, 20, 50, 100, draws):
            layers = {}
            for name, (base, upgraded) in gains.items():
                a, b = single*base, (hits-triples)*base + triples*upgraded
                layers[name] = dict(sell_single=a, sell_elite=b, lead_pct=(b/a-1)*100, first_lead=leads[name])
            samples.append(dict(draws=step, sell_single=single, sell_elite=elite,
                                lead_pct=(elite / single - 1) * 100, elite_count=triples,
                                ordinary_hits=hits-triples, layers=layers))
    return dict(**samples[-1], first_lead=first, checkpoints=samples[:-1],
                on_acquire_normal_elite=gains,
                tier_size_weights=dict(sorted(weights.items())),
                conditions="只算每次一个指定阶保底格，目标已留池。同阶种数按禁用及未中条件加权或指定。"
                           "空手起步，每次按剩余份数抽，出售立即回池，无其他占牌。"
                           "单位为一次普通叠层，前两张各1，第三张按2替代普通。"
                           "实际固定叠层见 layers（需对应盟约生效）。空表表示未解析固定特质，须另查，"
                           "不能把双倍示例当实测。first_lead 仅指首次领先。")


SHOP_TOOL = {
    "type": "function", "name": SHOP_NAME, "strict": False,
    "description": "终极模拟商店。已被拿走的目标张数填 taken_copies，按每种禁用组合扣除。目标明确留池设 target_retained=true。"
                   "rows_only 和 next_row 是既定观察条件下包含出池可能的混合概率。对应 _if_retained 字段还要求目标留池。"
                   "返回各阶库存、留池、单排、期望排数、普通商店与晋升奖励命中率。"
                   "明确为目标同阶、非目标的固定占用总份数填 other_same_tier_taken，不明确同阶时不可填。"
                   "输入实际看到的排数和奖励次数，免费排也算。已知没中的排另填 missed_rows，不能重复计入 rows。"
                   "固定库存、观察后未购买时，先前某N排至少出现一次填 seen_rows；恰好第N排首次出现填 first_hit_row。两者互斥，且与 missed_rows 所代表的排数不重叠。"
                   "复奏首次升精共看两次奖励时填 offers=2，四阶三选一对应 promotion_level=3。",
    "parameters": {"type": "object", "additionalProperties": False,
        "required": ["operator", "level", "banned_covenants"],
        "properties": {
            "operator": {"type": "string", "description": "常驻干员名"},
            "banned_covenants": {"type": "array", "items": {"type": "string"}, "maxItems": 10,
                                 "description": "已知禁用项。空数组表示名单未知。其余随机禁用照常枚举。"},
            "not_banned_covenants": {"type": "array", "items": {"type": "string"}, "maxItems": 16,
                                     "description": "明确保证未被禁用的盟约。仅取消既定假设不代表保证未禁用。"},
            "level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "接下来要看的普通商店本数"},
            "rows_by_level": {"type": "object", "additionalProperties": False,
                "properties": {str(i): {"type": "integer", "minimum": 1, "maximum": 150} for i in range(1, 7)},
                "description": "同局先刷再升本时，按本数填后续各看几排，共用禁用与库存。level 填起始本数，省略 rows。此前已知未中另填。不同方案分别算。"},
            "observed_level": {"type": "integer", "minimum": 1, "maximum": 6,
                               "description": "此前观察未中或见到时的普通商店本数，默认同 level。升本后仍填升本前的本数，适用于 missed_rows、seen_rows、first_hit_row。"},
            "missed_by_level": {"type": "object", "additionalProperties": False,
                "properties": {str(i): {"type": "integer", "minimum": 1, "maximum": 150} for i in range(1, 7)},
                "description": "同一局多本数都未中时，按各本分别填实际排数，例如三本 8 排、四本 3 排填对应两项。共用固定库存。代替 missed_rows 和 observed_level，不含后续 rows。"},
            "taken_copies": {"type": "integer", "minimum": 0, "description": "普通商店目标已被自己或队友拿走的总份数，精锐按3份。默认0，其他卡按满库存。"},
            "target_retained": {"type": "boolean", "description": "题目明确已知或假设目标留池时设 true，不推断其他条件。"},
            "other_same_tier_taken": {"type": "integer", "minimum": 0,
                "description": "明确已占用的同阶非目标总份数。按该阶每种完整初始库存限制可行禁用状态，未建模拿牌路线。仅普通商店固定库存。"},
            "seen_rows": {"type": "integer", "minimum": 0, "maximum": 150,
                "description": "此前独立N排中至少出现过一次。库存全程固定，看到后未购买。0表示无此条件。"},
            "first_hit_row": {"type": "integer", "minimum": 0, "maximum": 150,
                "description": "此前独立观察中第N排首次出现，库存全程固定，看到后未购买。0表示无此条件。"},
            "promotion_level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "拿晋升奖励时的本数"},
            "tier_draws": {"type": "integer", "minimum": 1, "maximum": 10000,
                           "description": "仅算目标同阶保底格时填抽数，比较单卖与三合一后卖的期望。独立于普通商店 rows。"},
            "tier_size": {"type": "integer", "minimum": 1, "description": "可选，指定保底格同阶留池种数。默认按禁用条件加权。"},
            **{key: {"type": "integer", "minimum": 0, "maximum": 150}
               for key in ("rows", "offers", "missed_rows", "missed_offers")},
        }},
}


_DEFAULT_ROWS = object()


def _joint_rows(plan, rate_vectors, rates, mass):
    """Group by both row chances together. Index repeated rates to fit the sandbox input limit."""
    levels = list(map(int, plan))
    left, right = (rate_vectors[k] for k in levels)
    weights = Counter()
    for (_, p, _), (_, q, _), (weight, *_) in zip(left, right, rates, strict=True):
        if weight:
            weights[p, q] += weight
    first = {p: i for i, p in enumerate(sorted({p for p, _ in weights}))}
    second = {q: j for j, q in enumerate(sorted({q for _, q in weights}))}
    return dict(levels=levels, rates=[list(first), list(second)],
                weights=[[first[p], second[q], w / mass] for (p, q), w in sorted(weights.items())])


def calculate_shop_odds(store: KnowledgeStore, *, operator, level, banned_covenants=None, rows=_DEFAULT_ROWS, offers=0,
                        promotion_level=None, missed_rows=0, missed_offers=0, tier_draws=None, tier_size=None,
                        taken_copies=0, other_same_tier_taken=0, seen_rows=0, first_hit_row=0,
                        not_banned_covenants=None, target_retained=False, observed_level=None,
                        missed_by_level=None, rows_by_level=None) -> dict:
    """Reweight each roster at the observed level before pricing future rows."""
    if rows_by_level is not None:
        rows_by_level = shop_history.checked_rows(rows_by_level, "rows_by_level")
        total = sum(rows_by_level.values())
        if rows is not _DEFAULT_ROWS and (type(rows) is not int or rows != total):
            raise ValueError("rows 和 rows_by_level 后续各本排数的合计不一致，请省略 rows。")
        if str(level) != next(iter(rows_by_level)):
            raise ValueError("level 请填 rows_by_level 中接下来看的最低本数。")
        rows = total
        if len(rows_by_level) == 1:
            rows_by_level = None
    elif rows is _DEFAULT_ROWS:
        rows = 1
    if promotion_level is None:
        promotion_level = level
    if missed_by_level is not None:
        missed_by_level = checked_misses(missed_by_level)
        total = sum(missed_by_level.values())
        if type(missed_rows) is not int or missed_rows not in (0, total):
            raise ValueError("missed_rows 和各本未中排数的合计不一致。")
        missed_rows = total
        if len(missed_by_level) == 1 and not (seen_rows or first_hit_row):
            past = int(next(iter(missed_by_level)))
            if observed_level is not None and (type(observed_level) is not int or observed_level != past):
                raise ValueError("observed_level 与已知未中的本数不一致。")
            observed_level, missed_by_level = past, None
        elif observed_level is not None and not (seen_rows or first_hit_row):
            raise ValueError("多本数未中请只填 missed_by_level，不能再指定单一 observed_level。")
    if observed_level is None:
        observed_level = level
    if current_bans() and banned_covenants is None:
        banned_covenants = []
    if not_banned_covenants is None:
        not_banned_covenants = []
    if (type(target_retained) is not bool or not isinstance(operator, str) or not isinstance(banned_covenants, list) or len(banned_covenants) > 10
            or any(not isinstance(item, str) for item in banned_covenants)
            or not isinstance(not_banned_covenants, list) or len(not_banned_covenants) > 16
            or any(not isinstance(item, str) for item in not_banned_covenants)
            or any(type(n) is not int or not 1 <= n <= 6 for n in (level, promotion_level, observed_level))
            or any(type(n) is not int or not 0 <= n <= 150 for n in
                   (rows, offers, missed_rows, missed_offers, seen_rows, first_hit_row))):
        raise ValueError("请核对干员、已禁盟约、本数（1–6）和排数或奖励数（0–150）。")
    if seen_rows and first_hit_row:
        raise ValueError("seen_rows 与 first_hit_row 是不同的观察事件，请分别计算。")
    if ((tier_draws is not None and (type(tier_draws) is not int or not 1 <= tier_draws <= 10000))
            or (tier_size is not None and (tier_draws is None or type(tier_size) is not int or tier_size < 1))):
        raise ValueError("同阶保底抽数请填 1–10000 的整数，同阶种数只用于该保底格计算。")
    odds = _shop_odds(store, ShopAcquisitionRequest(operator, tuple(banned_covenants)), not_banned_covenants)
    _, _, ban_rules = resolve_mode("终极模拟", snapshot()["version"])
    not_banned_covenants = list(ban_rules.names(ban_rules.mask(not_banned_covenants)))
    tier = odds.target["tier"]
    copies = odds.config["pool_copies"][str(tier)]
    if type(taken_copies) is not int or not 0 <= taken_copies <= copies:
        raise ValueError(f"taken_copies 必须是 0–{copies} 之间的整数。")
    if type(other_same_tier_taken) is not int or not 0 <= other_same_tier_taken <= 10000:
        raise ValueError("other_same_tier_taken 必须是 0–10000 之间的整数。")
    if (taken_copies or other_same_tier_taken) and (tier_draws is not None or offers or missed_offers):
        raise ValueError("已拿走的份数只适用于普通商店，晋升奖励和保底格售卖请另算。")
    eligible_mass = sum(w for (_, yes), w in odds.stock.items() if yes)
    if taken_copies and not eligible_mass:
        raise ValueError("给定禁用条件下目标无法留池，与已拿走的份数矛盾。")
    if target_retained and not eligible_mass:
        raise ValueError("给定禁用条件下目标无法留池，与目标已留池的条件矛盾。")
    # A zero row chance can mean either ineligibility or a shop below the operator's tier.
    initial_rates = odds.rates(level, promotion_level, taken_copies, other_same_tier_taken)
    if target_retained:
        initial_rates = [(weight if eligible else 0, p, q)
                         for (_, eligible), (weight, p, q) in zip(odds.stock, initial_rates, strict=True)]
    stock_mass = fsum(weight for weight, _, _ in initial_rates)
    if not stock_mass:
        raise ValueError("已留池或占用条件下没有可行库存状态。请核对禁用和已占用份数。")
    # All rate vectors share the same roster order. Multiply the likelihoods
    # within a roster before normalizing once, including zero-rate rosters.
    history = missed_by_level or {str(observed_level): missed_rows}
    rate_vectors = {level: initial_rates}
    for requested in {*map(int, history), *map(int, rows_by_level or ()), observed_level}:
        if requested not in rate_vectors:
            rate_vectors[requested] = odds.rates(requested, promotion_level, taken_copies, other_same_tier_taken)
    windows = [(rate_vectors[int(k)], n) for k, n in history.items()]
    rates = []
    for i, ((_, eligible), (weight, p, q)) in enumerate(zip(odds.stock, initial_rates, strict=True)):
        likelihood = 1.0
        for vector, count in windows:
            likelihood *= (1-vector[i][1])**count
        weight *= likelihood * (1-q)**missed_offers
        past = rate_vectors[observed_level][i][1]
        if seen_rows:
            weight *= 1-(1-past)**seen_rows
        elif first_hit_row:
            weight *= (1-past)**(first_hit_row-1)*past
        rates.append((weight, p, q, eligible))
    mass = fsum(w for w, *_ in rates)
    if not mass:
        raise ValueError("在此前本数和库存假设下，给定观察不可能发生，条件概率无定义。")
    retained_mass = fsum(w for w, _, _, yes in rates if yes)
    # Only observed events reweight the roster. All planned rolls and
    # promotion rewards share that roster, including across upgrades.
    future = [(rate_vectors[int(k)], n) for k, n in (rows_by_level or {str(level): rows}).items()]
    misses = [prod((1-vector[i][1])**n for vector, n in future) for i in range(len(rates))]

    def average(values, *, retained=False):
        den = retained_mass if retained else mass
        return (fsum(w * v for (w, _, _, yes), v in zip(rates, values, strict=True)
                     if not retained or yes) / den if den else None)

    # Keep small nonzero tails even when the hit probability rounds to 1.
    hits = [1-miss for miss in misses]
    offer_misses = [(1-q)**offers for _, _, q, _ in rates]
    combined = [1-miss*other for miss, other in zip(misses, offer_misses, strict=True)]
    available = fsum(w for w, p, _, _ in rates if p > 0)
    mean = fsum(w / p for w, p, _, _ in rates if p > 0) / available if available else None
    reward = odds.config["promotion"]
    sizes = Counter()
    row_mass = Counter()
    for (counts, eligible), (weight, p, _, _) in zip(odds.stock, rates, strict=True):
        if weight > 0:
            row_mass[p] += weight
        if eligible and weight > 0:
            sizes[counts[tier-1]] += weight
    extra = {}
    # Under a known, fixed roster a named target is one of N names. The
    # complement of the displayed set has N-k slots, not N-k non-targets.
    if ((offers or missed_offers) and len(sizes) == 1 and
            min(promotion_level + reward["tierOffset"], reward["maxTier"]) == tier
            and all(yes for weight, _, _, yes in rates if weight > 0)):
        size, = sizes
        shown = min(size, reward["count"])
        extra["offer_draw"] = dict(
            names=size, other_names=size-1, shown=shown, unshown=size-shown,
            all_sets=comb(size, shown), missed_sets=comb(size-1, shown),
            meaning="目标只有1名。其余名字共 names−1 名；一次不重复展示 shown 名，"
                    "单次落空率是未展示席位数除以候选人数，也等于不含目标的组合数除以全部组合数。"
                    "不同次奖励按相同候选池独立重抽。",
        )
    if rows_by_level and len(rows_by_level) == 2:
        extra["joint_rows"] = _joint_rows(rows_by_level, rate_vectors, rates, mass)
    if tier_draws is not None:
        if level < tier:
            raise ValueError("指定阶保底格不能高于当前商店本数。")
        extra["sale"] = _tier_sales(sizes, copies, tier_draws, tier_size, _flat_gains(store, odds.target["name"]))
    plan = describe_misses(rows_by_level) if rows_by_level else f"{level}本"
    return {
        "stock": stock_data(snapshot()["version"]), "target_copies": copies, "remaining_copies": copies-taken_copies,
        "tier_size_weights_if_retained": dict(sorted(sizes.items())), **extra,
        # A game draws one roster. Preserve its row rate across repeated
        # rolls. The zero-rate group includes rosters missing the target.
        **({"window_scope": f"后续同局{plan}。rows_only 覆盖全部 {rows} 排，next_row 和平均等待只指固定在 {level} 本。"}
           if rows_by_level else {"row_distribution": [[p, weight / mass] for p, weight in sorted(row_mass.items())]}),
        "inputs": dict(operator=odds.target["name"], banned_covenants=odds.banned,
                       not_banned_covenants=list(not_banned_covenants), level=level,
                       tier_draws=tier_draws, tier_size=tier_size, taken_copies=taken_copies,
                       other_same_tier_taken=other_same_tier_taken,
                       target_retained=target_retained,
                       promotion_level=promotion_level,
                       observed_level=observed_level if not missed_by_level or seen_rows or first_hit_row else None,
                       **({"missed_by_level": missed_by_level} if missed_by_level else {}),
                       **({"rows_by_level": rows_by_level} if rows_by_level else {}),
                       rows=rows, offers=offers, missed_rows=missed_rows,
                       missed_offers=missed_offers, seen_rows=seen_rows, first_hit_row=first_hit_row),
        "tier": odds.target["tier"], "states": odds.state_count, "slots": odds.config["slots"][str(level)],
        "ban_condition": ("固定已知禁用" + "、".join(odds.banned) if odds.banned else "未提供禁用名单")
                         + "，其余禁用按可行组合加权。多排命中率逐局计算再取加权均值。",
        "reward_tier": min(promotion_level + reward["tierOffset"], reward["maxTier"]),
        "prior_retained": eligible_mass / odds.mass,
        "stock_feasible_mass_fraction": stock_mass / odds.mass,
        "retained_given_stock": fsum(weight for (_, yes), (weight, _, _) in zip(odds.stock, initial_rates, strict=True) if yes) / stock_mass,
        "miss_evidence_probability": None if seen_rows or first_hit_row else mass / stock_mass,
        "observation_probability": mass / stock_mass,
        "retained_given_misses": fsum(w for w, _, _, yes in rates if yes) / mass,
        "retained_given_observations": fsum(w for w, _, _, yes in rates if yes) / mass,
        "next_row": average(p for _, p, _, _ in rates),
        "next_offer": None if taken_copies or other_same_tier_taken else average(q for _, _, q, _ in rates),
        "rows_only": average(hits), "rows_miss": average(misses),
        "rows_miss_if_retained": average(misses, retained=True),
        "offers_only": average(1-miss for miss in offer_misses), "combined": average(combined),
        "offers_only_if_retained": average((1-miss for miss in offer_misses), retained=True),
        "offers_miss": average(offer_misses), "offers_miss_if_retained": average(offer_misses, retained=True),
        "next_row_if_retained": average((p for _, p, _, _ in rates), retained=True),
        "rows_only_if_retained": average(hits, retained=True),
        "combined_if_retained": average(combined, retained=True),
        "probability_scope": "next_row、rows_only、combined 按输入和观察后的全部可行状态混合；"
                             "带 _if_retained 的数值在相同条件基础上额外确定目标留池。"
                             "rows_miss 为后续普通排全未中概率，offers_miss 为本组晋升奖励全未中概率。"
                             "未中概率大于零时，即使命中率舍入为 1 也不能说必出。"
                             "留池概率不为1时，两者不能混称。",
        "mean_rows_if_obtainable": mean,
        "mean_rows_unconditional": None if any(w and not p for w, p, _, _ in rates) else mean,
        "assumptions": ("终极模拟社区模型。目标及明确同阶非目标份数从固定库存扣除，"
                        "占用量仅排除份数不足的状态，保留其余状态原有禁用先验，不按抽取或购买历史推断似然。"
                        "prior_retained 为观察库存前先验，retained_given_stock 为可行库存状态下的留池率。"
                        "其他阶按满库存，普通格按可刷阶剩余总份数有放回抽取，不含晋升奖励，官服权重待核实。"
                        if other_same_tier_taken else
                       "终极模拟社区模型。已持有普通池目标意味着留池，prior_retained 仅为拿牌前先验。其他卡满库存，"
                        "占用固定。普通格按所有可刷阶剩余总份数有放回抽取，逐局求期望再加权。不含晋升奖励，官服权重待核实。"
                        if taken_copies else
                       "终极模拟社区满库存模型。局内池固定，普通格独立有放回，晋升同阶不同名三选一。"
                       "后续概率按已知观察重新加权。未留池或本数不够时普通商店无有限期望。"
                       "除单列的 sale 外不含拿牌、锁定、共享库存变动，实际刷新权重待核实。"),
        "observation_assumptions": (f"此前{describe_misses(missed_by_level)}未中，后续按{plan}计算，同局库存固定。"
                                    if missed_by_level else
                                    f"此前普通商店按{observed_level}本观察，后续按{plan}计算，同局库存固定。"
                                    if observed_level != level and (missed_rows or seen_rows or first_hit_row) else "")
                                   + ("见到与买入不同。先前命中窗口、先前未中窗口及后续窗口互不重叠，"
                                    "这些窗口的库存均保持固定，假设看到后未购买。"
                                    if seen_rows or first_hit_row else ""),
    }
