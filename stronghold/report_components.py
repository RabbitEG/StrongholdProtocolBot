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
            item["boss"]["name"]: _round15_totals(item[side], (duration,), comparison["trials_per_plan_per_boss"])
            for item in comparison["bosses"]
        }
        for _, comparison, side in plans
    ]
    prefix = f"{layers} 层阿戈尔｜" if layers is not None else ""
    table = _table(f"round15-bosses-{layers if layers is not None else 'pair'}", f"{prefix}逐领袖输出",
                   ["领袖", *(label for label, _, _ in plans)],
                   [[name, *(" / ".join(totals[name]) if name in totals else _UNAVAILABLE for totals in totals_by_plan)]
                    for name in totals_by_plan[0]],
                   f"{duration:g} 秒累计伤害／窗口 DPS／技能 DPS。≥ 表示已知下界。")
    return table


def _round15(result: dict) -> list[dict]:
    groups = round15_report_groups(result)
    if not groups:
        return []
    first = next(iter(groups.values()))[0][1]
    duration = first["battle_duration_s"]
    checkpoints = (60, duration) if duration > 60 else (duration,)
    headers = ["配置", *(f"{second:g} 秒累计" for second in checkpoints), "窗口 DPS", "技能 DPS"]
    rows, tables = [], []
    for layers, plans in groups.items():
        for label, comparison, side in plans:
            if "equal_mean" not in comparison:
                continue
            total = len(comparison["bosses"]) * comparison["trials_per_plan_per_boss"]
            values = _round15_totals(comparison["equal_mean"][side], checkpoints, total)
            rows.append([label if layers is None else f"{layers} 阿 · {label}", *values])
        tables.append(_round15_boss_table(layers, plans, duration))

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
        *tables,
        *([_table("round15-mean", "六头领袖等权均值", headers, rows, scope)] if rows else []),
        _component("round15-conditions", "conditions", "仿真条件", lines=[*assumptions, sample]),
        *_sources(first, "round15-sources"),
    ]


def _battle_unit_label(unit: dict) -> str:
    name = unit.get("name") or unit["uid"]
    skill = unit.get("skillIndex")
    return f"{name} S{skill + 1}" if isinstance(skill, int) and skill >= 0 else name


def battle_damage_labels(plans: list[dict]) -> tuple[str, list[str]]:
    subjects = []
    for plan in plans:
        roster = {unit["uid"]: unit for unit in plan.get("roster", [])}
        focus = plan.get("focus", [])
        if not focus or not all(slot in roster for slot in focus):
            subjects.append("")
        elif len(focus) > 1 and set(focus) == roster.keys():
            subjects.append("全队")
        else:
            names = "＋".join(_battle_unit_label(roster[slot]) for slot in focus)
            subjects.append(f"{names} 合计" if len(focus) > 1 else names)
    labels = [plan["label"] for plan in plans]
    if subjects and len(set(subjects)) == 1:
        return subjects[0], labels
    return "", [f"{label}｜{subject or '统计对象未记录'}" for label, subject in zip(labels, subjects, strict=True)]


def battle_peer_sweeps(result: dict):
    """Measured same-party shares, grouped by target state. Each column is one focus slot."""
    axis = result.get("sweep")
    if not axis or len(result["targets"]) <= 1 or result.get("aggregation"):
        return
    for plan in result["plans"]:
        slots = plan.get("focus", [])
        if len(slots) < 2 or len(plan["points"]) < 2:
            continue
        roster = {unit["uid"]: unit for unit in plan.get("roster", [])}
        if not all(slot in roster for slot in slots):
            continue
        points = sorted(plan["points"], key=lambda p: p["x"])
        conditions = []
        for key, value in sorted(plan.get("layers", {}).items()):
            if key != axis["id"]:
                name = result.get("layer_names", {}).get(key, key)
                conditions.append(f"{value:g} 层{name}")
        counts = {p.get("bonds", {}).get(axis["id"], {}).get("count") for p in points}
        if len(counts) == 1 and None not in counts:
            conditions.append(f"{counts.pop()} 人{axis['name']}")
        heading = " · ".join(conditions) or plan["label"]
        by_state = {key: [] for key in result["targets"]}
        for point in points:
            fights = {f["target"]: f for f in point["fights"]}
            for target_id, samples in by_state.items():
                fight = fights.get(target_id, {})
                units = fight.get("units", {}) if not fight.get("warnings") else {}
                samples.append((point["x"], {slot: units.get(slot, {}).get("team_share") for slot in slots}))
        labels = {slot: _battle_unit_label(roster[slot]) for slot in slots}
        # Per-panel legend and appendix width: retain the first operator as the reference in each group.
        for i in range(1, len(slots), 3):
            group = [slots[0], *slots[i:i + 3]]
            if any(all(shares[slot] is not None for slot in group)
                   for samples in by_state.values() for _, shares in samples):
                yield plan, heading, {key: labels[key] for key in group}, by_state


def _first_peer_lead(samples, reference, peer):
    pairs = [(x, shares[reference], shares[peer]) for x, shares in samples]
    if any(a is None or b is None for x, a, b in pairs):
        return "数据不全"
    for i, (x, a, b) in enumerate(pairs):
        if a > b:
            return f"起点 {x:g}" if not i else f"{pairs[i - 1][0]:g} → {x:g}"
    gap = 100 * max(a - b for x, a, b in pairs)
    return f"未超过（最接近 {gap:+.1f} 个百分点）"


def _battle_targets(result: dict) -> list[dict]:
    plans = result["plans"]
    targets = result["targets"]
    window = result["window_s"]
    summary = []
    scenario = battle_scenario_id(result)
    compared = set()
    for plan, heading, slots, by_state in battle_peer_sweeps(result):
        primary, *others = slots
        rows = [[targets[key].get("label") or targets[key]["name"],
                 *(_first_peer_lead(samples, primary, peer) for peer in others)] for key, samples in by_state.items()]
        identity = _digest([battle_scenario_id({**result, "plans": [plan]}), list(slots)])
        axis = result["sweep"]["name"]
        points = sorted(p["x"] for p in plan["points"])
        title = (f"{heading}｜{slots[primary]} 首次测得领先的{axis}层数"
                 f"（{points[0]:g}–{points[-1]:g} 层，每档 {len(result['seeds'])} 个种子）")
        table = _table("battle-peer-states-" + identity, title, ["领袖／状态", *(slots[s] for s in others)], rows,
                       f"{window:g} 秒，每个测点 {len(result['seeds'])} 个种子。各列与列名干员比较同队伤害占比。"
                       f"箭头连接相邻实测档位，测试层数为 {'、'.join(f'{x:g}' for x in points)}。")
        summary.append(dict(table, appendix=True))
        compared.add(id(plan))
    if len(compared) == len(plans):
        return summary
    names = result.get("layer_names", {})
    fixed = [tuple(sorted((names.get(key, key), value) for key, value in plan.get("layers", {}).items()
                          if key != (result.get("sweep") or {}).get("id"))) for plan in plans]
    common = set(fixed[0]).intersection(*fixed[1:])
    fixed_label = "、".join(f"{layers} 层{name}" for name, layers in sorted(common))
    subject, plan_labels = battle_damage_labels(plans)
    focus_sizes = {len(plan["focus"]) for plan in plans if plan.get("focus")}
    scope_notes = []
    for i, plan in enumerate(plans):
        label = plan_labels[i]
        if label.endswith(" 合计") and len(plan.get("focus", ())) >= 3:
            plan_labels[i] = f"{plan['label']}｜{len(plan['focus'])} 人合计"
            scope_notes.append(f"{plan['label']}统计{label.removeprefix(plan['label'] + '｜')}。")
    measure = "各领袖累计伤害" if result.get("metric") == "leader_damage" else "各目标累计伤害"
    qualifier = "L2 条件对照" if result["model"] == "L2" else ""
    selected = (0, -1) if result["sweep"] else (0,)
    for index in selected:
        layer = plans[0]["points"][index]["x"]
        sweep_label = f"{layer} 层{result['sweep']['name']}" if layer is not None else ""
        heading = "｜".join(filter(None, (subject, measure, fixed_label, sweep_label, qualifier)))
        rows = []
        for target_id, target in targets.items():
            values = []
            for plan in plans:
                point = plan["points"][index]
                fight = next(row for row in point["fights"] if row["target"] == target_id)
                label = _damage(point["target_values"][target_id]["value"])
                if fight["warnings"]:
                    label += "（待核对）"
                values.append(label)
            rows.append([target.get("label") or target["name"], *values])
        note = f"共同观察窗 {window:g} 秒，按 {len(result['seeds'])} 个种子取均值。"
        if result["model"] == "L2":
            times = [f"{plan['label']} {plan['effective_output_s']:g} 秒" for plan in plans]
            note += " 各方案的有效输出截止时点为 " + "、".join(times) + "。"
        if scope_notes:
            note += " " + " ".join(scope_notes)
        identity = _digest([scenario, layer])
        table = _table("battle-targets-" + identity, heading, ["领袖／状态", *plan_labels], rows, note)
        if len(focus_sizes) > 1:
            table["selection_required"] = True
        summary.append(table)
    return summary if len(targets) > 1 else []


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


def battle_scenario_id(result: dict) -> str:
    conditions = {field: result.get(field) for field in (
        "engine_commit", "version", "model", "metric", "window_s", "lock_layers", "stage", "targets",
        "target_kind", "seeds", "times", "sweep", "aggregation",
    )}
    conditions["plans"] = [{key: value for key, value in plan.items() if key != "points"} for plan in result["plans"]]
    return _digest(conditions)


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


def _conversion(result: dict) -> list[dict]:
    if (worked := result.get("worked_examples")) and worked["rows"]:
        status_text = {
            "tie_all": "伤害相同", "kjerag_always_higher": "谢拉格始终更高", "victoria_always_higher": "维多利亚始终更高",
        }
        rows = []
        for example in worked["rows"]:
            damage = example["damage"]
            crossing = example["crossover"]
            share = crossing["cold_damage_share"]
            crossing_text = f"{share:.2%}" if share is not None else status_text[crossing["status"]]
            rows.append([example["label"], _number(damage["no_conversion"], 1), _number(damage["kjerag"], 1),
                         _number(damage["victoria"], 1), crossing_text])
        coverage = worked["cold_damage_share"]
        return [
            _table("secondary-conversion", "转职单次伤害比较",
                   ["干员", "不转职", f"谢拉格（{coverage:.0%}）", "维多利亚", "持平所需覆盖率"],
                   rows),
            _component("secondary-conversion-conditions", "conditions", "转职比较口径", lines=[worked["conditions"]]),
            *_sources(result, "secondary-conversion-sources"),
        ]
    cases = result["modeled_cases"]
    hit_profile = result.get("hit_profile")
    roster = result.get("roster_constraints", {})
    fits = roster.get("fits_if_only_carry_overlaps") or {}
    rows = []
    has_damage = any("damage_bounds" in case for case in cases)
    def format_damage(value):
        return _number(value, 1) if hit_profile else _damage(value)

    for case in cases:
        low, high = (case["bounds"][key] for key in ("min", "max"))
        multiplier = case["multiplier"]
        value = f"{multiplier:.3g} 倍" if multiplier is not None else f"{low:.3g}–{high:.3g} 倍"
        row = [case["label"], value]
        if has_damage:
            bounds = case.get("damage_bounds", {})
            low, high = bounds.get("min"), bounds.get("max")
            row.append(format_damage(low) if low == high else f"{format_damage(low)}–{format_damage(high)}")
        rows.append(row)
    crossover = result["crossover"].get("cold_damage_share")
    note = "倍率以不转职为基准。寒冷覆盖按发生在目标受寒冷影响期间的基准伤害占比计算。"
    if hit_profile and hit_profile["victoria_attack_percent_add"]:
        note += f"重锤将攻击面板由 {_number(hit_profile['baseline_attack'])} 提至 {_number(hit_profile['victoria_attack'])}。"
    if crossover is not None:
        note += f"寒冷覆盖达到 {crossover:.2%} 时，转为谢拉格或维多利亚的伤害相同。"
    if any(fit is False for fit in fits.values()):
        blocked = "、".join(case["label"] for case in cases if fits.get(case["id"]) is False)
        note += f"只有主要输出干员同时属于两个盟约时，{blocked}需要超过 {roster['deployment_limit']} 个部署位。"
    damage_header = "单次伤害" if hit_profile else "伤害估算"
    return [
        _table("secondary-conversion", "转职方案解析比较", ["方案", "伤害倍率"] + ([damage_header] if has_damage else []), rows, note),
        *_sources(result, "secondary-conversion-sources"),
    ]


def _probability(result: dict) -> list[dict]:
    if result.get("model") != "等概率无放回抽样":
        return []
    title = f"{result['population']} 个候选中抽 {result['draws']} 次"
    items = [_item(f"命中至少 {result['at_least']} 个目标", _number(result["probability_pct"], 2) + "%"),
             _item("期望命中数", _number(result["expected_hits"], 2), f"{result['targets']} 个目标，等概率无放回抽样")]
    return [_component("probability-" + _digest(result), "metrics", title, items=items)]


_BUILDERS = {
    "run_battle_experiment": _battle_targets,
    "clementia_agility_examples": _clementia,
    "compare_round15_clementia_bosses": _round15,
    "prepared_round15_tradeoff": _round15,
    "prepared_swallow_sensitivity": _swallow,
    "calculate_swallow_sensitivity": _swallow,
    "simulate_clementia_s3": _single_simulation,
    "compare_damage_windows": _window_comparison,
    "compare_secondary_conversion": _conversion,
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
