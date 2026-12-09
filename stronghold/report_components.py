"""Build allowlisted report components directly from local calculation results."""

import hashlib
import json
from math import floor, isfinite
from urllib.parse import urlsplit

from .calculator import EROSION_COOLDOWN_S, FPS


_SIDES = {"A": "普通克", "B": "精锐克"}
_UNAVAILABLE = "未计算"


def _number(value, places=0, *, signed=False) -> str:
    if type(value) not in (int, float) or not isfinite(value):
        return _UNAVAILABLE
    sign = "+" if signed and value else ""
    return f"{value:{sign},.{places}f}"


def _damage(value, *, partial=False) -> str:
    if type(value) not in (int, float) or not isfinite(value):
        return _UNAVAILABLE
    return f"≥{floor(value / 100) / 100:,.2f} 万" if partial else f"{value / 10_000:,.2f} 万"


def _window_dps(window: dict) -> str:
    value = window.get("mean_dps")
    formatted = _number(value)
    return f"≥{floor(value):,}" if window.get("incomplete_trials") and formatted != _UNAVAILABLE else formatted


def _item(label, value, detail=None) -> dict:
    return {"label": label, "value": value, **({"detail": detail} if detail else {})}


def _component(id_: str, kind: str, title: str, **content) -> dict:
    return {"id": id_, "kind": kind, "title": title, **content}


def _table(id_, title, headers, rows, note=None) -> dict:
    return _component(id_, "table", title, headers=headers, rows=rows, **({"note": note} if note else {}))


def _coverage(layers) -> str:
    return "未覆盖" if layers is None else f"{layers} 层灵巧"


def _sources(result, id_="sources") -> list[dict]:
    items = []
    for entry in result.get("sources", []):
        label = entry.get("title")
        url = entry.get("revision_url") or entry.get("url")
        if not isinstance(label, str) or not isinstance(url, str):
            continue
        link = urlsplit(url)
        if link.scheme == "https" and link.hostname and link.username is None:
            items.append({"label": label, "url": url})
    return [_component(id_, "sources", "数值资料", items=items[:6])] if items else []


def _time_value(timeline, second):
    return next((row.get("mean_cumulative_damage") for row in timeline if row.get("battle_time_s") == second), None)


def _comparison_row(name, choice, case, points, seconds, use_window, total_trials):
    skill = case.get(choice, {})
    skill_incomplete = skill.get("completed_trials", total_trials) < total_trials
    dps = _number(skill.get("mean_dps"))
    if skill_incomplete and dps != _UNAVAILABLE:
        dps += "（截断）"
    row = [name, dps]
    if use_window:
        window = case.get("battle_window", {}).get(choice, {})
        partial = bool(window.get("incomplete_trials"))
        for second in seconds:
            value = window.get("mean_damage") if second == window.get("duration_s") else _time_value(window.get("timeline", []), second)
            row.append(_damage(value, partial=partial))
        row.append(_window_dps(window))
        return row, partial or skill_incomplete

    values = case.get("first_s3_cumulative_damage", {}).get(choice, [])
    cumulative = dict(zip(points, values))
    row.extend(_damage(cumulative.get(second), partial=skill_incomplete) for second in seconds)
    row.append(_damage(skill.get("mean_damage"), partial=skill_incomplete))
    return row, skill_incomplete


def _clementia_tables(result: dict) -> list[dict]:
    cases = result["cases"]
    points = result["checkpoints_s"]
    use_window = any(case.get("battle_window") for case in cases)
    duration = result.get("battle_duration_s")
    seconds = [value for value in (60, 120) if value in points]
    if use_window and duration is not None:
        seconds = sorted({value for value in seconds if value < duration} | {duration})[-2:]
    headers = ["配置", "技能 DPS", *(f"{second:g} 秒累计" for second in seconds), "窗口 DPS" if use_window else "S3 总伤"]

    groups = {}
    for case in cases:
        groups.setdefault(case["aegir_layers"], []).append(case)
    components = []
    for layers, group in groups.items():
        coverage_rows = [("普通 · 40 灵", "A", group[0])]
        coverage_rows.extend((f"精锐 · {_coverage(case['elite_agility_layers'])}", "B", case) for case in group)
        data = [_comparison_row(name, choice, case, points, seconds, use_window, result["trials"])
                for name, choice, case in coverage_rows]
        note = "技能 DPS 从开技算到末段炮击命中。"
        note += " 窗口统计首轮 S3 与前后普攻。" if use_window else " 累计伤害只统计首轮 S3。"
        if use_window and duration is not None:
            note += f" 窗口长 {duration:g} 秒。"
        if any(partial for _, partial in data):
            note += " ≥ 为未完成试次的下界。标有截断的技能 DPS 按已知时段计算。"
        components.append(_table(f"comparison-{layers}", f"{layers} 层阿戈尔", headers,
                                 [row for row, _ in data], note))
    return components


def _clementia_crossings(result: dict) -> dict:
    use_window = any(case.get("battle_window") for case in result["cases"])
    scope = "作战窗口" if use_window else "仅首轮 S3"
    both_ready = max(result["skill_start_s"].values())
    rows = []
    for case in result["cases"]:
        data = case.get("battle_window", {}) if use_window else case
        intervals = data.get("crossover_intervals")
        if intervals is None:
            value = "采样不完整" if data else _UNAVAILABLE
        else:
            latest = next((row for row in reversed(intervals) if row["to_s"] >= both_ready), None)
            value = (f"{latest['from_s']:g}～{latest['to_s']:g} 秒 {_SIDES[latest['new_leader']]}居先"
                     if latest else "两边开技后未观察到")
        rows.append([f"{case['aegir_layers']} 层", _coverage(case["elite_agility_layers"]), value])
    return _table("crossings", f"领先方变化｜{scope}", ["阿戈尔", "精锐灵巧", "采样反超区间"], rows,
                  "列出两边首开后的最后一次领先方变化。区间由相邻采样点的仿真均值确定。")


def _clementia_conditions(result: dict) -> dict:
    inputs = result.get("scenario_inputs", {})
    if inputs:
        a, b = inputs["A"], inputs["B"]
        lines = [
            "固定单体，零秒部署，无额外回技。",
            f"目标防御 {_number(a.get('defense'))} · 侵蚀阈值 {_number(a.get('erosion_threshold'))} · 吞噬加攻 {_number(a.get('swallowed_attack'))}",
            f"满练示例基础攻击 · 普通 {_number(a.get('base_attack'))} · 精锐 {_number(b.get('base_attack'))}",
        ]
    else:
        lines = result.get("assumptions", [])[:3]
    return _component("assumptions", "conditions", "仿真条件", lines=[
        *lines, f"每个配置 {_number(result.get('trials'))} 次仿真 · 随机种子 {_number(result.get('seed'))}",
    ])


def _clementia_formula(result: dict) -> dict:
    lines = []
    for choice, name in _SIDES.items():
        values = result.get("damage_multipliers", {}).get(choice, {})
        if values:
            lines.append(f"{name} · 攻击倍率 ×{values['attack_multiplier']:g} · 炮击物伤 ×{values['shell_physical_multiplier']:g} · 炮击元素伤害 ×{values['shell_elemental_multiplier']:g}")
    lines.extend([
        f"侵蚀冷却帧数 = ⌈({EROSION_COOLDOWN_S} × {FPS}) ÷ (1 + 0.01 × ⌊阿戈尔层数 ÷ 档位步长⌋)⌉",
        f"档位步长为普通 20 层、精锐 10 层。仿真每秒推进 {FPS} 帧时间轴。",
    ])
    return _component("formulas", "formula", "伤害倍率与侵蚀冷却", lines=lines)


def _clementia(result: dict) -> list[dict]:
    if not result.get("cases"):
        return []
    timing = result["skill_start_s"]
    items = [_item(name + "首开", f"{timing[choice]:g} 秒") for choice, name in _SIDES.items()]
    if timing["A"] != timing["B"]:
        leader = "B" if timing["B"] < timing["A"] else "A"
        items.append(_item(_SIDES[leader] + "提前", f"{abs(timing['A'] - timing['B']):g} 秒", "零秒部署，无额外回技"))
    return [
        _component("first-open", "metrics", "首轮 S3 开技", items=items),
        *_clementia_tables(result),
        _clementia_crossings(result),
        _clementia_formula(result),
        _clementia_conditions(result),
        *_sources(result),
    ]


def round15_report_groups(result: dict) -> dict:
    """Group verified A/B rows by layer, sharing the unchanged A plan within each layer."""
    if "cases" not in result:
        return {None: [("方案 A", result, "plan_a"), ("方案 B", result, "plan_b")]}

    groups = {}
    for case in result["cases"]:
        rows = groups.setdefault(case["aegir_layers"], [])
        comparison = case["comparison"]
        if not rows:
            rows.append(("普通克 · 40 灵", comparison, "plan_a"))
        rows.append((f"精锐克 · {_coverage(case['elite_agility_layers'])}", comparison, "plan_b"))
    return groups


def _round15_totals(summary: dict, checkpoints: tuple, skill_trials: int) -> list[str]:
    window = summary["battle_window"]
    partial = bool(window["incomplete_trials"])
    values = [
        _damage(window["mean_damage"] if second == window["duration_s"] else _time_value(window["timeline"], second),
                partial=partial)
        for second in checkpoints
    ]
    skill_dps = _number(summary["mean_dps"])
    if skill_dps != _UNAVAILABLE and summary["completed_trials"] < skill_trials:
        skill_dps += "（截断）"
    return [*values, _window_dps(window), skill_dps]


def _round15_boss_table(layers, plans, duration) -> dict:
    totals_by_plan = [
        {
            item["boss"]["name"]: _damage(item[side]["battle_window"]["mean_damage"],
                                          partial=bool(item[side]["battle_window"]["incomplete_trials"]))
            for item in comparison["bosses"]
        }
        for _, comparison, side in plans
    ]
    prefix = f"{layers} 层阿戈尔｜" if layers is not None else ""
    table = _table(f"round15-bosses-{layers if layers is not None else 'pair'}", f"附录｜{prefix}逐头累计伤害",
                   ["领袖", *(label for label, _, _ in plans)],
                   [[name, *(totals.get(name, _UNAVAILABLE) for totals in totals_by_plan)] for name in totals_by_plan[0]],
                   f"作战窗口 {duration:g} 秒。≥ 表示该场结果为已知下界。")
    return {**table, "appendix": True}


def _round15(result: dict) -> list[dict]:
    groups = round15_report_groups(result)
    if not groups:
        return []
    first = next(iter(groups.values()))[0][1]
    duration = first["battle_duration_s"]
    checkpoints = (60, duration) if duration > 60 else (duration,)
    headers = ["配置", *(f"{second:g} 秒累计" for second in checkpoints), "窗口 DPS", "技能 DPS"]
    rows, appendix = [], []
    for layers, plans in groups.items():
        for label, comparison, side in plans:
            total = len(comparison["bosses"]) * comparison["trials_per_plan_per_boss"]
            values = _round15_totals(comparison["equal_mean"][side], checkpoints, total)
            rows.append([label if layers is None else f"{layers} 阿 · {label}", *values])
        appendix.append(_round15_boss_table(layers, plans, duration))

    assumptions = list(result.get("assumptions") or first.get("scope", []))
    if "cases" not in result:
        for side in ("A", "B"):
            active = [row["boss"]["alias"] for row in first["bosses"] if row["scope_applied_multipliers"][side] > 1]
            if active:
                multiplier = first["plans"][side]["scope_damage_multiplier"]
                assumptions.append(f"方案 {side} 的精准狙击镜全程生效于{'、'.join(active)}，倍率 {multiplier:g}。")
    sample = f"每个配置每头 {_number(first['trials_per_plan_per_boss'])} 次仿真 · 随机种子 {_number(first['seed'])}"
    scope = "各领袖等权。统计首轮 S3 及前后普攻。≥ 为未完成作战窗口的已知下界。技能 DPS 采用技能段。"
    return [
        _table("round15-mean", "六头领袖等权均值", headers, rows, scope),
        _component("round15-conditions", "conditions", "仿真条件", lines=[*assumptions, sample]),
        *_sources(first, "round15-sources"),
        *appendix,
    ]


def _swallow_thresholds(scans: list[dict], grouped: bool) -> list[dict]:
    rows = []
    for scan in scans:
        for choice, thresholds in scan.get("noncrit_single_hit_thresholds", {}).items():
            for row in thresholds.get("cases", []):
                buff = "乌尔比安覆盖" if row.get("buff") == "with_ulpi_an" else "无乌尔比安覆盖"
                needed = _number(row.get("required_whole_swallowed_attack")) if thresholds.get("may_hit") else "无法命中"
                if needed == _UNAVAILABLE:
                    needed = "无法达成"
                name = _SIDES[choice] if grouped else f"方案 {choice}"
                values = [name, buff, _number(row.get("defense")), needed]
                if values not in rows:
                    rows.append(values)
    if not rows:
        return []
    return [_table("swallow-thresholds", "单击爆条的吞噬加攻门槛", ["方案", "增攻条件", "目标防御", "吞噬加攻"], rows,
                   "从空侵蚀条起算，要求单次普攻命中、无暴击，且侵蚀冷却已经结束。")]


def _swallow(result: dict) -> list[dict]:
    scans = result.get("scans", [result])
    use_window = any(scan.get("battle_duration_s") is not None for scan in scans)
    grouped = "scans" in result
    rows = []
    for scan in scans:
        for row in scan.get("samples", []):
            values = [f"{scan['aegir_layers']} 层"] if grouped else []
            values += [_number(row.get("swallowed_attack")), _number(row.get("dps_delta_a_minus_b"), 1, signed=True)]
            if use_window:
                values += [_number(row.get("battle_dps_delta_a_minus_b"), 1, signed=True),
                           _number(row.get("battle_dps_difference_se_upper_bound"), 1)]
            rows.append(values)
    if not rows:
        return []
    headers = (["阿戈尔"] if grouped else []) + ["吞噬加攻", "技能 DPS 差"]
    if use_window:
        headers += ["窗口 DPS 差", "标准误上界"]
    note = "伤害速率差按 A 减 B 计算。"
    if grouped:
        note += " 普通克固定 40 层灵巧，精锐克保留 20 层灵巧。"
    if use_window:
        duration = scans[0].get("battle_duration_s")
        if duration is not None and all(scan.get("battle_duration_s") == duration for scan in scans):
            note += f" 窗口长 {duration:g} 秒。"
        note += " 标准误上界为两组窗口 DPS 标准误之和。"
    return [
        _table("swallow-sensitivity", "吞噬加攻的敏感性", headers, rows, note),
        *_swallow_thresholds(scans, grouped),
        *_sources(result, "swallow-sources"),
    ]


def _digest(values) -> str:
    data = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()[:10]


def _single_simulation(result: dict) -> list[dict]:
    inputs = result["inputs"]
    rank = "精锐" if inputs["elite"] else "普通"
    title = f"{rank}克 · {inputs['aegir_layers']} 层阿戈尔 · {_coverage(inputs.get('agility_layers'))}"
    items = [
        _item("技能期 DPS", _number(result.get("mean_dps"))),
        _item("首轮 S3 总伤", _damage(result.get("mean_damage"), partial=result["completed_trials"] < result["trials"])),
    ]
    if (window := result.get("battle_window")) and window.get("duration_s"):
        items.append(_item(f"{window['duration_s']:g} 秒窗口 DPS", _window_dps(window), "首轮 S3 和技能前后普攻"))
    return [_component("simulation-" + _digest(inputs), "metrics", title, items=items)]


def _window_comparison(result: dict) -> list[dict]:
    rows = [[row["name"], _number(row.get("active_seconds"), 2), _damage(row.get("damage"))]
            for row in result.get("comparison", [])]
    return [_table("damage-windows-" + _digest(rows), "有效输出区间", ["干员", "时长（秒）", "累计伤害"], rows,
                   result.get("assumption"))] if rows else []


def _probability(result: dict) -> list[dict]:
    if result.get("model") != "等概率无放回抽样":
        return []
    title = f"{result['population']} 个候选中抽 {result['draws']} 次"
    items = [_item(f"命中至少 {result['at_least']} 个目标", _number(result["probability_pct"], 2) + "%"),
             _item("期望命中数", _number(result["expected_hits"], 2), f"{result['targets']} 个目标，等概率无放回抽样")]
    return [_component("probability-" + _digest(result), "metrics", title, items=items)]


_BUILDERS = {
    "clementia_agility_examples": _clementia,
    "compare_round15_clementia_bosses": _round15,
    "prepared_round15_tradeoff": _round15,
    "prepared_swallow_sensitivity": _swallow,
    "calculate_swallow_sensitivity": _swallow,
    "simulate_clementia_s3": _single_simulation,
    "compare_damage_windows": _window_comparison,
    "calculate_draw_probability": _probability,
}


def build_components(name: str, result: dict) -> list[dict]:
    """Provide text and measured values from supported results, never markup."""
    builder = _BUILDERS.get(name)
    if builder is None or not isinstance(result, dict) or result.get("error"):
        return []
    try:
        return builder(result)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
        return []
