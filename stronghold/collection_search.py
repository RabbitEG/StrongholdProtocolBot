"""Bounded neighbourhood search and fresh-sample checks of recruitment policies."""
from itertools import combinations

import numpy as np

from .collection import Trials, _schedule
from .round_rewards import base_income


def _routes(anchor, budgets, economy, income, prices):
    """Financial enumeration is cheap. Simulate representatives, not every calendar."""
    feasible = []
    for path in combinations(range(1, len(budgets)+1), len(anchor)):
        balance, last, level = 0, 1, 0
        for r, spend in enumerate(budgets, 1):
            balance += base_income(r) - spend
            if economy == "普通":
                balance += income.get(r, 0)
            if level < len(path) and path[level] == r:
                balance -= max(0, prices[level] - (r - last))
                level += 1
                last = r
            if balance < 0:
                break
            balance = balance + int(balance >= 5) if economy == "利滚利" else 0
        else:
            feasible.append(path)
    if not feasible:
        return 0, []

    def distance(path):
        return sum(abs(a-b) for a,b in zip(path, anchor)), path

    base = min(feasible, key=distance)
    paths = [base, min(feasible, key=lambda x: (x[-1], x)) if anchor else ()]
    for i, date in enumerate(base):
        for direction in (-1, 1):
            # Keep every other decision fixed whenever legal. Otherwise change
            # the smallest number of dates needed to restore affordability.
            choices = (x for x in feasible if (x[i]-date)*direction > 0)
            changed = min(choices, default=None, key=lambda x: (
                sum(a != b for a,b in zip(x, base)), sum(abs(a-b) for a,b in zip(x, base)), x))
            if changed:
                paths.append(changed)
    # A later economic breakthrough should also be checked with the
    # alternative opening. Recombine only schedules legal in this scenario.
    if base:
        fast = paths[1]
        for day in sorted({p[0] for p in paths}):
            crossed = (day,) + fast[1:]
            if crossed in feasible:
                paths.append(crossed)
    return len(feasible), list(dict.fromkeys(paths))


def _metrics(finished, end, goal):
    costs = finished if goal == "fastest" else (finished > end).astype(float)
    p = np.cumsum(np.bincount(finished, minlength=end+2)[1:end+1]) / len(finished)
    return dict(mean_turn=round(float(finished.mean()), 6), complete=p.round(6).tolist(),
                loss=float(costs.mean()), se=float(costs.std()/np.sqrt(len(costs))))


def _study(market, anchor, budgets, economy, save_until, income, pursue, n, seed, goal):
    end = len(budgets)
    count, paths = _routes(anchor, budgets, economy, income, market.prices)
    if not paths:
        return dict(credits=income, feasible=0, screened=0, verified=[], on_offer=None)
    schedules = {path: list(_schedule(path, budgets, economy, end, income)) for path in paths}
    base = paths[0]
    # Compare openings on the SAME continuation as the funded path.
    # The baseline can have a different date for every later upgrade.
    fastest = min(paths, key=lambda x: (x[-1], x)) if anchor else base
    early = fastest
    peers = [p for p in paths if p and p[0] != early[0] and p[1:] == early[1:]]
    alternative = min(peers, key=lambda p: abs(p[0]-early[0]), default=None)
    decision = min(early[0], alternative[0]) if alternative else 0
    if decision and schedules[early][:decision-1] != schedules[alternative][:decision-1]:
        decision = 0
    farm = bool(pursue and market.tier[market.ids].min() > 1)
    candidates = [(path, mode) for path in paths for mode in ([False,True] if farm else [False])]
    screen_seed, validation_seed = map(int, np.random.SeedSequence(seed).generate_state(2))
    screen_n = min(2000, max(500, n//8))

    def run(key, size, rng):
        path, active = key
        sim = Trials(market, size, rng)
        result = sim.run(schedules[path], economy, save_until, income, pursue, farm=active, observe=decision)
        return sim, dict(upgrades=list(path), farm=active, **_metrics(sim.finished, end, goal),
                         mean_bonus_offers=result["mean_bonus_offers"], promoted=result["promoted"], free_target=result["free_target"],
                         ready=float(sim.ready.mean()), low_rolls=float(sim.low_rolls.mean()),
                         held_third=float(sim.held_third.mean()))

    # Screening only nominates candidates. Keep the original calendar, the
    # matched early/late contrast, and the strongest change elsewhere.
    scores = {k: run(k, screen_n, screen_seed)[1]["loss"] for k in candidates}
    nominated = min(candidates, key=scores.get)
    selected = [(base, False), (base, farm), nominated, (fastest, farm)]
    if alternative:
        baseline_peer = (alternative[0],) + base[1:]
        if baseline_peer in schedules:
            selected.append((baseline_peer, farm))
        selected.extend([(alternative, False), (alternative, farm)])
    other = [k for k in candidates if k[0] not in (base, alternative)]
    if other:
        selected.append(min(other, key=scores.get))
    verified, branches = [], {}
    for key in dict.fromkeys(selected):
        sim, row = run(key, n, validation_seed)
        row["nominated"] = key == nominated
        verified.append(row)
        if decision and key[0] in (early, alternative) and key[1] == farm:
            branches[key[0]] = sim.offer, sim.finished

    adaptive = None
    if branches:
        early, late = sorted(branches)
        visible, before = branches[early]
        visible_late, after = branches[late]
        if np.array_equal(visible, visible_late) and visible.any() and not visible.all():
            # The rule is predeclared. Do not choose the better outcome
            # retrospectively per trial or tune it on the validation sample.
            fixed_rule = np.where(visible, after, before)
            groups = []
            for seen in (False, True):
                ids = visible == seen
                groups.append(dict(seen=seen, n=int(ids.sum()),
                                   early=_metrics(before[ids], end, goal), late=_metrics(after[ids], end, goal)))
            adaptive = dict(round=decision, early=list(early), late=list(late), farm=farm,
                            branches=groups, **_metrics(fixed_rule, end, goal))
    return dict(credits=income, earliest=list(fastest), feasible=count, screened=len(scores), screen_n=screen_n,
                screen_seed=screen_seed, validation_seed=validation_seed, verified=verified, on_offer=adaptive)


def compare(market, upgrades, budgets, economy, save_until, scenarios, pursue, n, seed, goal):
    result = dict(goal=goal, groups=[_study(market, tuple(upgrades), budgets, economy, save_until, income,
                                         pursue, n, seed, goal) for income in scenarios],
                guide="按相同过渡预算搜索各层升本时机，保留固定路线及首个升本早晚对照。feasible 是资金可行日程数，"
                "screened 是抽样初筛策略数，verified 另用新种子按 trials 局复核。nominated 仅指初筛首选，非全局最优。"
                "farm 为最早目标可买前用额外余款刷新凑对、锁第三张，low_rolls 是此阶段均刷数，ready 是曾持有待升精对子比例。"
                "on_offer 按首个分歧轮自然排有持牌同名则晚升、否则早升。branches 分有无同名的两组，各比早晚升。"
                "mean_turn 为集齐轮均值，未齐记截止轮+1。loss 越低越好，fastest 用 mean_turn，by_deadline 用未齐率。"
                "se 为该指标的抽样标准误。差距小于约两倍双方标准误之和时不分胜负。各赏金情景仅作条件对照。")
    from .decision_tree import recruitment
    policy = recruitment(result["groups"], budgets, economy, market, pursue)
    if policy:
        result["policy"] = policy
    return result
