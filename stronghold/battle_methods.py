"""Reviewed post-processing. The same source runs inside the numerical sandbox."""

from itertools import groupby
from math import ceil, isfinite, sqrt


def measure(value):
    if type(value) not in (float, int) or not isfinite(value) or value < 0:
        raise ValueError("缺少有效伤害值，不能把缺项当作零。")
    return value


def pair_summary(series):
    """Compare right relative to left. Intervals bracket observations, never extrapolate."""
    out = []
    for (target, plan), points in sorted(series.items()):
        if None in points and len(points) > 1:
            raise ValueError("扫描点与非扫描结果不能混排。")
        rows, brackets, equal, outcomes = [], [], [], []
        previous = None
        for x, pair in sorted(points.items()):
            if set(pair) != {0, 1}:
                raise ValueError("对照的一侧缺少相同目标或相同扫描点。")
            (a, sa, total), (b, sb, _) = pair[0], pair[1]
            diff = b - a
            se = None
            if len(sa) == len(sb) and len(sa) > 1:
                deltas = [measure(r)-measure(l) for l, r in zip(sa, sb)]
                avg = sum(deltas) / len(deltas)
                se = sqrt(sum((d-avg)**2 for d in deltas) / (len(deltas)*(len(deltas)-1)))
                outcomes.append([x, sum(d < 0 for d in deltas), deltas.count(0), sum(d > 0 for d in deltas)])
            row = [x, a, b, diff, 100*diff/a if a else None, se]
            if total is not None:
                row.extend([total, 100*a/total if total else None, 100*b/total if total else None])
            rows.append(row)
            if x is not None:
                if diff == 0:
                    equal.append(x)
                if previous and previous[1] * diff < 0:
                    brackets.append([previous[0], x])
                previous = x, diff
        out.append(dict(target=target, plan=plan, rows=rows, sign_changes=brackets, ties=equal,
                        paired_left_win_tie_right_win=outcomes,
                        max_abs_difference=max(abs(r[3]) for r in rows)))
    return out


def compare(rows, method, args):
    key = "slots" if method == "team_share" else "plans"
    labels = args.get(key)
    if (set(args) != {key} or not isinstance(labels, list) or len(labels) != 2
            or not all(isinstance(s, str) and s for s in labels) or labels[0] == labels[1]):
        raise ValueError(f"inputs.{key} 需要两个不同的名称，左为基准。")
    series = {}
    def samples(row, values):
        seeds = row.get("seeds")
        if (not isinstance(seeds, list) or not seeds
                or any(type(seed) is not int for seed in seeds)
                or len(set(seeds)) != len(seeds)
                or not isinstance(values, list) or len(values) != len(seeds)):
            raise ValueError("配对样本数与种子数不一致。")
        # Pair observations by seed rather than trusting their input order.
        return sorted(zip(seeds, values))

    for r in rows:
        plan, target, x = r["plan"], r["target"], r["x"]
        if key == "plans":
            if plan not in labels:
                continue
            side = labels.index(plan)
            point = series.setdefault((target, ""), {}).setdefault(x, {})
            if side in point:
                raise ValueError("同一方案含重复测量点。")
            point[side] = measure(r["focus_value"]), samples(r, r.get("focus_seeds", [])), None
            scope = tuple(r.get(k) for k in ("id", "metric", "window_s", "model", "comparison_scope"))
            if any(value is None for value in scope) or not isinstance(scope[-1],dict) or not scope[-1]:
                raise ValueError("缺少实验、指标、时窗、模型或目标条件，不能配对。")
            previous = point.setdefault("scope", scope)
            if previous != scope:
                raise ValueError("不同实验、指标、时窗、模型或目标条件不能直接配对。")
        else:
            if "equipment" in r:
                raise ValueError("装备矩阵请按方案分析，不能合并成同队扫描。")
            points = series.setdefault((target, plan), {})
            if x in points or not all(slot in r["units"] for slot in labels):
                raise ValueError("同队槽位缺失或扫描点重复。请按实测 units 的键指定 slots。")
            units = [r["units"][slot] for slot in labels]
            points[x] = {i: (measure(u["value"]), samples(r, u.get("seed_values", [])), measure(r["team"]))
                         for i, u in enumerate(units)}
    if not series:
        raise ValueError("实测行中找不到指定方案。")
    for points in series.values():
        for point in points.values():
            point.pop("scope", None)
            if set(point) != {0, 1}:
                raise ValueError("对照的一侧缺少相同目标或相同扫描点。")
            if [s for s, _ in point[0][1]] != [s for s, _ in point[1][1]]:
                raise ValueError("配对双方的种子集合不一致。")
            for side in (0, 1):
                value, seeded, total = point[side]
                point[side] = (value, [v for _, v in seeded], total)
    fields = ["x", "left", "right", "right_minus_left", "change_pct", "paired_se"]
    if key == "slots":
        fields.extend(["team", "left_pct", "right_pct"])
    return dict(labels=labels, columns=fields, series=pair_summary(series))


def gear_regret(rows, args):
    top = args.get("top", 5)
    if set(args) - {"top"} or type(top) is not int or not 1 <= top <= 50:
        raise ValueError("inputs.top 需为 1–50。")
    values, best = {}, {}
    for r in rows:
        gear = tuple(sorted(r.get("equipment", [])))
        target = r["target"]
        if not gear or r["x"] is not None or target in values.setdefault(gear, {}):
            raise ValueError("需单次完整装备矩阵，每种配装对每个状态恰好一条测量。")
        v = measure(r["focus_value"])
        best[target] = max(best.get(target, 0), v)
        values[gear][target] = v
    if not best or min(best.values()) == 0:
        raise ValueError("存在没有正伤害基准的状态，请检查目标和命中。")
    order = []
    for gear, scores in values.items():
        if scores.keys() != best.keys():
            raise ValueError("装备的目标覆盖不齐，不能公平排名。")
        loss, target = max((100*(1-scores[t]/v), t) for t, v in best.items())
        order.append((loss, gear, target, scores[target]))
    order.sort()
    return dict(candidates=len(values), best_by_target=best,
                ranking=[dict(items=g, worst_pct=d, worst_target=t, value_at_worst=v)
                         for d, g, t, v in order[:top]],
                tied_at_cut=len(order)>top and order[top-1][0]==order[top][0])


def marginal_layers(rows, args):
    tolerance = args.get("tolerance_pct", 5)
    if set(args) - {"tolerance_pct"} or type(tolerance) not in (int, float) or not 0 <= tolerance <= 100:
        raise ValueError("tolerance_pct 需要 0–100 之间的百分数。")
    series = {}
    for r in rows:
        x = r["x"]
        points = series.setdefault((r["target"], r["plan"]), {})
        if type(x) is not int or x in points or x < 0:
            raise ValueError("需要不重复的 sweep 层数和同一方案的实测伤害。")
        points[x] = measure(r["focus_value"])
    result = []
    for (target, plan), points in series.items():
        if len(points) < 2 or not max(points.values()):
            raise ValueError("至少需要两档层数及一个非零伤害基准。")
        ordered = sorted(points)
        peak = max(points.values())
        near = [x for x in ordered if (peak - points[x])*100 <= peak*tolerance]
        steps = []
        for a, b in zip(ordered, ordered[1:]):
            delta = points[b]-points[a]
            steps.append([a, b, delta, delta*10/(b-a), 100*delta/points[a] if points[a] else None])
        result.append(dict(target=target, plan=plan, peak=peak, peak_at=[x for x in ordered if points[x]==peak],
                           first_near_peak=near[0], later_below=[x for x in ordered if x>near[0] and x not in near],
                           steps=steps))
    return dict(tolerance_pct=tolerance, columns=["from","to","delta","per_10_layers","change_pct"], series=result)


def gear_budget(rows, args):
    budgets = args.get("budgets")
    if (set(args) != {"budgets"} or not isinstance(budgets, list) or not 1 <= len(budgets) <= 12 or
            any(type(x) is not int or x < 0 for x in budgets)):
        raise ValueError("budgets 需要 1–12 档非负整数预算。")
    prices, scores, unavailable, unknown = {}, {}, set(), set()
    for r in rows:
        target, label = r["target"], r["plan"]
        if not r.get("equipment") or r["x"] is not None or label in scores.setdefault(target, {}):
            raise ValueError("需要完整装备矩阵，每个目标每套装备只测一组。")
        cost = r.get("shop_cost")
        if cost is not None and (type(cost) is not int or cost < 0):
            raise ValueError("基础件成本无效。")
        info = (cost, tuple(r["equipment"]))
        if prices.setdefault(label, info) != info:
            raise ValueError("跨状态装备或价格不一致。")
        if cost is None:
            unavailable.add(label)
            unknown.update(r.get("unpriced_items", []))
        scores[target][label] = measure(r["focus_value"])
    if not prices or any(group.keys() != prices.keys() for group in scores.values()):
        raise ValueError("装备矩阵目标不齐。")
    by_target = {}
    for target, group in scores.items():
        candidates = sorted((prices[k][0], -value, k) for k, value in group.items() if k not in unavailable)
        order, prev = [], None
        for budget in sorted(set(budgets)):
            options = [(value, cost, k) for cost, value, k in candidates if cost <= budget]
            if not options:
                order.append([budget, None, None, None, None, None])
                continue
            neg, paid, label = min(options)
            gain = -neg-prev[1] if prev else None
            per_coin = gain/(paid-prev[0]) if prev and paid>prev[0] else None
            order.append([budget, paid, prices[label][1], -neg, gain, per_coin])
            prev = (paid, -neg)
        by_target[target] = order
    return dict(columns=["budget","spent","items","damage","gain","per_extra_coin"],
                by_target=by_target, candidates=len(prices), excluded_unpriced=len(unavailable),
                unpriced_items=sorted(unknown),
                basis="仅受测成品所需普通商店材料，未计刷新、折扣、持有物和赠品。相同伤害取更便宜者。")


def damage_risk(rows, args):
    side = args.get("side", "focus")
    if set(args) - {"side"} or side not in ("focus", "team"):
        raise ValueError("side 请选择 focus 或 team。")
    points = []
    for row in rows:
        values = sorted(measure(v) for v in row.get("focus_seeds" if side == "focus" else "team_seed_values", []))
        n = len(values)
        if n != len(row["seeds"]) or n < 2:
            raise ValueError("需要同一方案至少两个种子的完整样本，建议增加到 32 个以上。")
        stats = dict(target=row["target"], plan=row["plan"], x=row["x"], mean=sum(values)/n,
                     p10=values[ceil(.1*n)-1], p50=values[ceil(.5*n)-1], p90=values[ceil(.9*n)-1])
        if "goal" in row:
            goal = row["goal"][side]
            if goal["trials"] != n or not 0 <= goal["reached"] <= n:
                raise ValueError("达标样本与种子不符。")
            p, z = goal["reached"]/n, 1.95996398454
            den = 1 + z*z/n
            center = (p+z*z/(2*n))/den
            radius = z*sqrt(p*(1-p)/n+z*z/(4*n*n))/den
            stats.update(leader_goal=row.get("damage_goal") or row["rules"]["damage_goal"],
                         reached=goal["reached"], rate=p,
                         wilson95=[0 if p == 0 else max(0, center-radius), 1 if p == 1 else min(1, center+radius)])
        points.append(stats)
    return dict(side=side, rows=points, note="经验分位数。达标率仅看主目标。区间只反映种子抽样误差。")


def summarize(inputs):
    method = inputs["method"]
    args = inputs["parameters"]
    conditions = {}

    def checked(rows):
        for row in rows:
            scope = (row["metric"], row["window_s"], row["model"], row["seeds"])
            if conditions.setdefault(row["id"], scope) != scope:
                raise ValueError("目标指标、时窗、模型或种子不一致。")
            yield row

    output = []
    for ident, rows in groupby(checked(inputs["battle_rows"]), key=lambda row: row["id"]):
        reducers = {"gear_regret": gear_regret, "gear_budget": gear_budget,
                    "marginal_layers": marginal_layers, "damage_risk": damage_risk}
        values = reducers[method](rows, args) if method in reducers else compare(rows, method, args)
        metric, seconds, model, seeds = conditions[ident]
        output.append(dict(id=ident, metric=metric, window_s=seconds, model=model, n=len(seeds), **values))
    if not output:
        raise ValueError("没有实测行。")
    return dict(method=method, experiments=output)
