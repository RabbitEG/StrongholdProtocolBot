"""Check requested outputs independently of whether an engine call succeeded."""

from collections import Counter
from dataclasses import dataclass
from math import comb, fsum, isfinite
import re

from .experiment_matrix import _rank
from .chart_requests import chart_preference
from .mitigation import measurement_issue


@dataclass(frozen=True)
class Ranking:
    top: int
    choose: int
    all_items: bool

    @classmethod
    def parse(cls, question):
        q = re.sub(r"\s+", "", question.lower())
        # A skill question can explicitly say it has no equipment. That is
        # not evidence that a nearby time or attack count is an item ranking.
        positive = re.sub(r"(?:不带|不携带|不使用|不用|无需|不穿|无|没有|禁止|不含)"
                          r"(?:任何|其他|额外)?(?:装备|配装|套装)", "", q)
        if not re.search(r"装备|配装|套装", positive):
            return None
        q = re.sub(r"(?:不需要|不用|不要|无需|不求|不必)[^，。；？！]*", "", q)
        m = None
        for candidate in re.finditer(r"(?:前|top)(\d{1,3}|[一二三四五]?十[一二三四五六七八九]?|[一二三四五六七八九])(?![\d.])", q):
            before, after = q[:candidate.start()], q[candidate.end():]
            # Do not let regex backtracking convert 前100战斗秒 into 前10.
            if re.match(r"(?:战斗|现实|实际|倒计时)?(?:秒|分钟|分|小时|帧|回合|轮|波|次|发|下|刀|攻击|命中|"
                        r"层|级|潜|段|击|%|％)", after):
                continue
            clause = re.split(r"[，,。；;？！?!]", before)[-1]
            explicit = re.match(r"(?:名|位|个(?:装备|组合|方案)|件(?:装备)?|套|组|的?(?:装备|配装|组合|方案))", after)
            context = re.search(r"排行|排名|榜|列|给|显示|选|排|取|top", clause + candidate[0], re.I)
            if explicit or context:
                m = candidate
                break
        if not m or re.search(r"干员(?:排名|排行|输出榜)|前\d+(?:位|个)干员", q):
            return None
        value = m[1]
        if value.isdigit():
            top = int(value)
        elif "十" in value:
            tens, ones = value.split("十")
            top = 10 * ("零一二三四五".index(tens) if tens else 1)
            top += "零一二三四五六七八九".index(ones) if ones else 0
        else:
            top = "零一二三四五六七八九".index(value)
        limited = re.search(
            r"限定|只(?:从|考虑|用|选|在)|以下|给定|仅(?:从|在|限|考虑)|候选.{0,6}(?:为|是|有|共|[:：])", q
        )
        full = re.search(r"(?:所有|全部|全池|全量|穷举|遍历)(?:可用|合法|的)?(?:装备|配装|组合)|全装备", q)
        choose = (
            2
            if re.search(
                r"(?:两|二|2|双)(?:件|个|格|槽)?装备|装备(?:栏)?(?:两|2)(?:件|格|槽)|(?:带|选|给|装)(?:两|2)件",
                q,
            )
            else 0
        )
        return cls(top, choose, bool(full and not limited)) if top else None

    def gap(self, result):
        matrix = result.get("matrix", {})
        gear = matrix.get("equipment")
        if not gear:
            return f"尚未逐组合核验装备前 {self.top} 名，请用 matrix.equipment 生成完整排名。"
        if self.all_items and not gear["all_items"]:
            return "题设要求全部装备，请使用 pool=all。"
        variants = gear["variants"]
        sizes = {len(v) for v in variants.values()}
        if len(sizes) != 1 or self.choose and sizes != {self.choose}:
            return "装备件数不符，请按题设设置 choose。"
        k = next(iter(sizes))
        # pool_size is already the wearable candidate count. Older receipts
        # mixed rejected single items with excluded combinations.
        rejected = gear.get("excluded_combinations")
        if rejected is None:
            rejected = {key: value for key, value in gear["excluded"].items()
                        if key not in {"消耗品", "穿戴限制"}}
        expected = comb(gear["pool_size"] + k - 1, k) - sum(rejected.values())
        if (
            not result.get("complete")
            or len(variants) != expected
            or len({tuple(sorted(items)) for items in variants.values()}) != expected
            or any(item not in gear["names"] for items in variants.values() for item in items)
            or len(result["plans"]) != expected
            or set(variants) != {p["label"] for p in result["plans"]}
            or not result["targets"]
        ):
            return "合法组合与实测清单未对齐，请检查缺失批次。"
        for plan in result["plans"]:
            owners = [u for u in plan.get("roster", ()) if u.get("uid") == gear["slot"]]
            if len(owners) != 1 or Counter(owners[0].get("items", [])) != Counter(variants[plan["label"]]):
                return "榜单组合与实际佩戴装备不符，请核对受测干员装备栏。"
            if len(plan.get("points", [])) != 1:
                return "装备排名需要每个组合在同一固定条件下的实测结果。"
            values = plan["points"][0].get("target_values", {})
            if any(
                type(values.get(key, {}).get("value")) not in (int, float)
                or not isfinite(values[key]["value"])
                or values[key]["value"] < 0
                for key in result["targets"]
            ):
                return "有目标缺少实测伤害，不能发布完整榜单。"
        # The renderer's top count does not affect the underlying samples.
        gear["top"] = max(self.top, gear["top"])
        matrix["rankings"] = _rank(result)
        return ""


def chart_requested(question):
    return chart_preference(question) is True


def _amount(x):
    return type(x) in (int, float) and 0 <= x <= 1e100 and isfinite(x)


def _fight_gap(fight, plan, result, expected):
    """Check independently serialized quantities. Engine numbers round to 0.001."""
    metric, n = result["metric"], len(result["seeds"])
    unit_rows = fight.get("units", {})
    if not plan.get("focus") or not set(plan["focus"]) <= unit_rows.keys():
        return "缺少所选干员的伤害明细。"
    for side, seed_key in (("focus", "seed_values"), ("team", "team_seed_values")):
        group = fight.get(side, {})
        total, seeds = group.get(metric), fight.get(seed_key, [])
        if not _amount(total) or not isinstance(seeds, list) or len(seeds) != n or not all(map(_amount, seeds)):
            return "伤害或逐种子记录无效。"
        if abs(fsum(seeds) / n - total) > .0011:
            return "逐种子伤害均值与汇总不符。"
        for key, types in (("damage", "types"), ("leader_damage", "leader_types")):
            if key not in group:
                continue
            value = group[key]
            if not _amount(value):
                return "伤害总量无效。"
            if types in group:
                if not isinstance(group[types], dict):
                    return "伤害类型明细无效。"
                pieces = group[types].values()
                if not all(map(_amount, pieces)) or abs(fsum(pieces)-value) > .00051*(len(pieces)+1):
                    return "伤害类型分项之和与汇总不符。"
            if fight.get("timeline"):
                last = fight["timeline"][-1].get(("team_" if side == "team" else "")+key)
                if not _amount(last) or abs(last-value) > .0011:
                    return "累计伤害曲线终点与汇总不符。"
    focus, team = fight["focus"][metric], fight["team"][metric]
    if abs(focus-expected) > .0011 or focus > team + .0011:
        return "受测伤害与目标记录或全队总量不符。"
    if team and "focus_share" in fight:
        share = fight["focus_share"]
        if not _amount(share) or abs(share - focus/team) > .00051:
            return "伤害占比与同场全队分母不符。"
    elif not team and fight.get("focus_share") not in (None, 0):
        return "全队零伤害时受测伤害占比无效。"
    if any(a > b + .0011 for a, b in zip(fight["seed_values"], fight["team_seed_values"])):
        return "受测逐种子伤害超过同场全队伤害。"
    if "range" in fight:
        bounds = fight["range"]
        if (not isinstance(bounds, list) or len(bounds) != 2 or not all(map(_amount, bounds))
                or abs(bounds[0] - min(fight["seed_values"])) > .0011
                or abs(bounds[1] - max(fight["seed_values"])) > .0011):
            return "逐种子伤害范围与记录不符。"
    for slot, unit in unit_rows.items():
        # Slim and old archives may omit optional columns on non-focus units.
        value = unit.get(metric)
        if value is None:
            continue
        if not _amount(value):
            return "干员伤害无效。"
        samples = unit.get("seed_values")
        if samples is not None:
            if (not isinstance(samples, list) or len(samples) != n or not all(map(_amount, samples))
                    or abs(fsum(samples) / n - value) > .0011):
                return "干员逐种子伤害与汇总不符。"
            if any(v > total + .0011 for v, total in zip(samples, fight["team_seed_values"])):
                return "干员逐种子伤害超过同场全队伤害。"
        if "team_share" in unit:
            share = unit["team_share"]
            if team:
                # Unit share is calculated from unrounded samples, while the
                # published numerator and denominator are rounded to 0.001.
                tolerance = .000001 + .0011 / team
                if not _amount(share) or abs(share - value/team) > tolerance:
                    return "干员伤害占比与同场全队分母不符。"
            elif share is not None and share != 0:
                return "全队零伤害时干员占比无效。"
        for key, types in (("damage", "types"), ("leader_damage", "leader_types")):
            if key in unit and types in unit:
                pieces = unit[types]
                if (not _amount(unit[key]) or not isinstance(pieces, dict)
                        or not all(map(_amount, pieces.values()))
                        or abs(fsum(pieces.values()) - unit[key]) > .00051*(len(pieces)+1)):
                    return "干员伤害类型分项之和与汇总不符。"
        if issue := measurement_issue(unit, metric):
            return issue
    # A mean remains meaningful even when older archives omit its seed values
    # or team share. Known contributions cannot exceed their aggregate;
    # unattributed team effects mean the reverse inequality is not required.
    for key, types in (("damage", "types"), ("leader_damage", "leader_types")):
        focus_group, team_group = fight["focus"], fight["team"]
        known = [u[key] for u in unit_rows.values() if key in u]
        if any(not _amount(value) for value in known):
            return "干员伤害无效。"
        if key in team_group and fsum(known) > team_group[key] + .00051*(len(known)+1):
            return "同场干员伤害之和超过全队伤害。"
        selected = [unit_rows[slot][key] for slot in plan["focus"] if key in unit_rows[slot]]
        if key in focus_group and (
            fsum(selected) > focus_group[key] + .00051*(len(selected)+1)
            or len(selected) == len(plan["focus"])
            and abs(fsum(selected)-focus_group[key]) > .00051*(len(selected)+1)
        ):
            return "受测干员伤害之和与受测汇总不符。"
        breakdowns = [u[types] for u in unit_rows.values() if types in u]
        if any(not isinstance(row, dict) or not all(map(_amount, row.values())) for row in breakdowns):
            return "干员伤害类型明细无效。"
        selected_types = [unit_rows[slot][types] for slot in plan["focus"] if types in unit_rows[slot]]
        for group, contributors, exact in (
            (team_group, breakdowns, False),
            (focus_group, selected_types, len(selected_types) == len(plan["focus"])),
        ):
            if types not in group:
                continue
            totals = group[types]
            if not isinstance(totals, dict) or not all(map(_amount, totals.values())):
                return "伤害类型明细无效。"
            names = set(totals).union(*(set(row) for row in contributors))
            tolerance = .00051 * (len(contributors)+1)
            for name in names:
                value = fsum(row.get(name, 0) for row in contributors)
                target = totals.get(name, 0)
                if value > target + tolerance or exact and abs(value-target) > tolerance:
                    return "同场伤害类型分项与干员或全队汇总不符。"
        if types in focus_group and types in team_group:
            if any(v > team_group[types].get(name, 0) + .0011
                   for name, v in focus_group[types].items()):
                return "受测伤害类型分项超过同场全队分项。"
    for row in [fight["focus"], fight["team"], *unit_rows.values()]:
        if "damage" in row and "leader_damage" in row:
            if not _amount(row["damage"]) or not _amount(row["leader_damage"]):
                return "伤害总量无效。"
            if row["leader_damage"] > row["damage"] + .0011:
                return "领袖伤害超过全敌伤害。"
        if isinstance(row.get("types"), dict) and isinstance(row.get("leader_types"), dict):
            if any(v > row["types"].get(name, 0) + .0011 for name, v in row["leader_types"].items()):
                return "领袖伤害类型分项超过全敌对应分项。"
    if all(isinstance(u.get("seed_values"), list) and len(u["seed_values"]) == n
           for u in unit_rows.values()):
        tolerance = .00051 * (len(unit_rows) + 1)
        if any(fsum(u["seed_values"][i] for u in unit_rows.values()) > total + tolerance
               for i, total in enumerate(fight["team_seed_values"])):
            return "同场干员伤害之和超过全队伤害。"
    if "window_dps" in fight:
        dps = fight["window_dps"]
        if not _amount(dps) or abs(dps - focus/result["window_s"]) > .00051:
            return "窗口 DPS 与总伤、战斗时长不符。"
    # Some team effects have no operator credit. Only the focus is exactly
    # defined by its contributing slots, including each individual seed.
    sources = [unit_rows[slot].get("seed_values", []) for slot in plan["focus"]]
    if any(not isinstance(row, list) or len(row) != n or not all(map(_amount, row)) for row in sources):
        return "受测干员逐种子伤害缺失。"
    tolerance = .00051 * (len(sources) + 1)
    if any(abs(fsum(values)-s) > tolerance for s, values in zip(fight["seed_values"], zip(*sources))):
        return "受测干员的逐种子伤害之和与同场汇总不符。"
    return ""


def measurement_gap(result):
    """Check the numerical cells of full engine responses, including zero measurements."""
    if not result.get("complete") or not result.get("rules_revision"):
        return ""
    if (result.get("metric") not in ("damage", "leader_damage")
            or not _amount(result.get("window_s")) or not result["window_s"]):
        return "缺少有效的伤害指标或战斗时长。"
    seeds = result.get("seeds", [])
    if not seeds or len(seeds) != len(set(seeds)):
        return "随机种子缺失或重复。"
    points = (result.get("sweep") or {}).get("points") or [None]
    targets = set(result["targets"])
    if not targets or not result["plans"]:
        return "没有可核验的目标或方案。"
    # Count the actual target states as well as the six distinct bosses.
    # A missing phase can otherwise disappear from every row simultaneously.
    if "requested_states" in result:
        states = result["requested_states"]
        if (not isinstance(states, list) or not all(isinstance(s, str) for s in states)
                or len(states) != len(targets) or set(states) != targets):
            return "领袖状态与本次实验指定的范围不一致，不能用缺少状态的结果统计胜负或均值。"
    aggregation = result.get("aggregation")
    weights = None
    if aggregation is not None:
        weights = aggregation.get("weights") if isinstance(aggregation, dict) else None
        if (not isinstance(weights, dict) or set(weights) != targets
                or not all(map(_amount, weights.values())) or abs(fsum(weights.values()) - 1) > 1e-8):
            return "目标汇总权重缺失、无效或未归一化。"
        if "领袖等权" in aggregation.get("method", ""):
            groups = {k: meta.get("boss_id") or k for k, meta in result["targets"].items()}
            sizes = Counter(groups.values())
            if any(abs(weights[k] - 1 / (len(sizes) * sizes[group])) > 1e-8 for k, group in groups.items()):
                return "状态权重与领袖等权的计算方法不符。"
    for plan in result["plans"]:
        if [p.get("x") for p in plan["points"]] != points:
            return "扫描点与实测结果不一致。"
        for point in plan["points"]:
            if not point.get("complete") or set(point.get("target_values", {})) != targets:
                return "缺少部分目标的实测结果。"
            for v in point["target_values"].values():
                if type(v.get("value")) not in (int, float) or not isfinite(v["value"]):
                    return "实测数值无效。"
            fights = point.get("fights", ())
            if not fights or any(len(f.get("seed_values") or ()) != len(seeds) for f in fights):
                return "场次与随机种子数量不一致。"
            if len(fights) != len(targets) or {f.get("target") for f in fights} != targets:
                return "目标状态与实测场次不对应。"
            for fight in fights:
                expected = point["target_values"][fight["target"]]["value"]
                if issue := _fight_gap(fight, plan, result, expected):
                    return issue
                timeline = point["target_values"][fight["target"]].get("timeline")
                if timeline is not None and fight.get("timeline") is not None:
                    source = [row.get(result["metric"]) for row in fight["timeline"]]
                    if (not isinstance(timeline, list) or len(timeline) != len(source)
                            or any(not _amount(a) or not _amount(b) or abs(a-b) > .0011
                                   for a, b in zip(timeline, source))):
                        return "目标伤害曲线与同场记录不符。"
            if weights is not None:
                expected = fsum(weights[k] * point["target_values"][k]["value"] for k in targets)
                if not _amount(point.get("value")) or abs(point["value"] - expected) > .0011:
                    return "目标加权伤害与逐目标结果不符。"
            elif len(targets) == 1 and "value" in point:
                value = point["target_values"][next(iter(targets))]["value"]
                if not _amount(point["value"]) or abs(point["value"] - value) > .0011:
                    return "汇总伤害与目标结果不符。"
            if point.get("timeline") is not None:
                series = [point["target_values"][k].get("timeline") for k in targets]
                if all(isinstance(s, list) for s in series) and (
                    weights is not None or len(targets) == 1
                ):
                    ids = list(targets)
                    if not all(len(s) == len(series[0]) and all(map(_amount, s)) for s in series):
                        return "逐目标伤害曲线无效或长度不一致。"
                    expected = [fsum((weights[k] if weights is not None else 1) *
                                     point["target_values"][k]["timeline"][i] for k in ids)
                                for i in range(len(series[0]))]
                    if (not isinstance(point["timeline"], list) or len(point["timeline"]) != len(expected)
                            or any(not _amount(a) or not _amount(b) or abs(a-b) > .0011
                                   for a, b in zip(point["timeline"], expected))):
                        return "汇总伤害曲线与逐目标结果不符。"
            if result.get("rules", {}).get("damage_goal"):
                for fight in fights:
                    for side in ("focus", "team"):
                        entry = fight.get("goal", {}).get(side, {})
                        times = entry.get("first_s_by_seed", [])
                        if (not isinstance(times, list) or len(times) != len(seeds) or entry.get("trials") != len(seeds)
                                or any(t is not None and (type(t) not in (int, float) or not 0 <= t <= result["window_s"])
                                       for t in times)):
                            return "目标伤害首次达标时刻不完整或超出主时窗。"
                        hits = sorted(t for t in times if t is not None)
                        if entry.get("reached") != len(hits):
                            return "目标伤害达标样本数与实测时刻不符。"
                        for key, index in (("p50_s", (len(times)-1)//2), ("p90_s", (9*len(times)-1)//10)):
                            if key not in entry or entry[key] != (hits[index] if index < len(hits) else None):
                                return "达标时间分位数与逐种子记录不符。"
    return ""
