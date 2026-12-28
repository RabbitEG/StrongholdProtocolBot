"""Bounded, structured shop-pool evidence for subsequent local calculations."""

import json
from math import fsum, isclose, isfinite

from .shop_history import checked_misses, checked_rows


_INPUT_KEYS = {
    "operator", "banned_covenants", "not_banned_covenants", "level", "tier_draws", "tier_size",
    "taken_copies", "other_same_tier_taken", "target_retained", "promotion_level", "rows",
    "offers", "observed_level", "missed_rows", "missed_offers", "seen_rows", "first_hit_row",
}
_NUMBER_KEYS = {
    "tier", "states", "prior_retained", "stock_feasible_mass_fraction", "retained_given_stock",
    "retained_given_misses", "retained_given_observations", "target_copies", "remaining_copies",
}
_SCOPE = (
    "tier_size_weights_if_retained 的键为字符串形式的同阶留池干员种数，值为对应留池状态的相对权重。"
    "权重已按 inputs 中的禁用、库存及已观察条件计算，须除以权重总和才是条件分布。"
    "prior_retained 是观察前先验，retained_given_observations 是已有观察条件下的留池率。"
    "若 inputs.target_retained 为 true，按目标已留池解释，不能再乘以 prior_retained。"
    "取自终极模拟社区模型，官服抽样权重未经确认。"
)


def _number(value):
    return type(value) in (int, float) and isfinite(value) and abs(value) <= 1e100


def _input_value(value):
    if value is None or type(value) is bool:
        return value
    if _number(value) and abs(value) <= 100000:
        return value
    if isinstance(value, str) and len(value) <= 80:
        return value
    if isinstance(value, list) and len(value) <= 16 and all(
        isinstance(item, str) and len(item) <= 80 for item in value
    ):
        return list(value)
    raise ValueError("unsupported evidence input")


def _row_distribution(result):
    rows = result.get("row_distribution")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 256:
        return None
    if not all(isinstance(row, list) and len(row) == 2 and all(
            _number(v) and 0 <= v <= 1 for v in row) for row in rows):
        return None
    if not isclose(fsum(w for _, w in rows), 1, abs_tol=1e-12):
        return None
    mean = result.get("next_row")
    if not _number(mean) or not isclose(fsum(p*w for p, w in rows), mean, abs_tol=1e-12):
        return None
    return [row.copy() for row in rows]


def _joint_rows(result, plan):
    """Keep complete aligned groups only, checking the two published probabilities."""
    joint = result.get("joint_rows")
    if not isinstance(joint, dict) or len(plan) != 2:
        return None
    levels = list(map(int, plan))
    rates, weights = joint.get("rates"), joint.get("weights")
    if (joint.get("levels") != levels or not isinstance(rates, list) or len(rates) != 2
            or not all(isinstance(axis, list) and 1 <= len(axis) <= 256
                       and all(_number(v) and 0 <= v <= 1 for v in axis) for axis in rates)
            or not isinstance(weights, list) or not 1 <= len(weights) <= 4096):
        return None
    left, right = rates
    for row in weights:
        if not isinstance(row, list) or len(row) != 3:
            return None
        i, j, w = row
        if (type(i) is not int or not 0 <= i < len(left) or type(j) is not int or not 0 <= j < len(right)
                or not _number(w) or not 0 < w <= 1):
            return None
    a, b = plan.values()
    checks = [(1, fsum(w for i, j, w in weights)),
              (result.get("next_row"), fsum(left[i]*w for i, j, w in weights)),
              (result.get("rows_miss"), fsum((1-left[i])**a * (1-right[j])**b * w for i, j, w in weights))]
    if not all(_number(v) and isclose(v, actual, rel_tol=1e-10, abs_tol=1e-14) for v, actual in checks):
        return None
    return dict(levels=levels, rates=[left.copy(), right.copy()], weights=[row.copy() for row in weights])


def _one(result):
    if not isinstance(result, dict) or result.get("error"):
        return None
    inputs = result.get("inputs")
    weights = result.get("tier_size_weights_if_retained")
    if not isinstance(inputs, dict) or not isinstance(weights, dict) or not 1 <= len(weights) <= 256:
        return None
    try:
        clean_inputs = {k: _input_value(v) for k, v in inputs.items() if k in _INPUT_KEYS}
        if "rows_by_level" in inputs:
            plan = checked_rows(inputs["rows_by_level"], "rows_by_level")
            if (sum(plan.values()) != clean_inputs.get("rows")
                    or str(clean_inputs.get("level")) != next(iter(plan))):
                return None
            clean_inputs["rows_by_level"] = plan
        if "missed_by_level" in inputs:
            history = checked_misses(inputs["missed_by_level"])
            if sum(history.values()) != clean_inputs.get("missed_rows"):
                return None
            clean_inputs["missed_by_level"] = history
        clean_weights = {}
        for key, value in weights.items():
            if not str(key).isdigit() or not 1 <= int(key) <= 10000 or not _number(value) or value < 0:
                return None
            clean_weights[str(int(key))] = value
        if not sum(clean_weights.values()):
            return None
        if not isinstance(clean_inputs.get("operator"), str):
            return None
        out = {"inputs": clean_inputs, "tier_size_weights_if_retained": clean_weights, "scope": _SCOPE}
        if "rows_by_level" in clean_inputs:
            if joint := _joint_rows(result, clean_inputs["rows_by_level"]):
                out["joint_rows"] = joint
        elif distribution := _row_distribution(result):
            out["row_distribution"] = distribution
            out["scope"] += ("row_distribution 为普通商店各组的 [本局单排命中率, 观察后权重]，含零命中组，"
                             "权重之和为 1。同局各排共用一个命中率。不同本数的分组不能按行配对。")
        for key in _NUMBER_KEYS:
            value = result.get(key)
            if value is not None:
                if not _number(value) or value < 0:
                    return None
                out[key] = value
        if "tier" not in out or "states" not in out or "retained_given_observations" not in out:
            return None
        return out
    except (ValueError, OverflowError):
        return None


def pool_inputs(results):
    """Return at most four recent successful pool summaries, oldest first."""
    found = []
    for tool, result in reversed(results):
        if tool == "calculate_shop_odds" and (row := _one(result)) is not None:
            found.append(row)
            if len(found) == 4:
                break
    # Preserve positions and all smaller summaries. Prefer complete recent
    # tables over broken prefixes, leaving space for code and other inputs.
    budget = 124_000
    for row in found:
        if joint := row.get("joint_rows"):
            size = len(json.dumps(joint, separators=(",", ":")))
            if size > budget:
                del row["joint_rows"]
                row["scope"] += "本次输入没有携带这张联合分布，请单独重查该方案。"
            else:
                budget -= size
    return list(reversed(found))
