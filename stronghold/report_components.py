"""Build allowlisted report components directly from local calculation results."""

import hashlib
import json
from .battle_clock import clock_label
from .battle_shares import ShareBasis, named_slots
from .battle_sweeps import peer_lead_observation
from .experiment_matrix import equipment_name, scope_layout
from math import floor, isfinite
from urllib.parse import urlsplit

from .calculator import EROSION_COOLDOWN_S, FPS
from .conversion_analysis import threshold_text
from .probability import display_probability
from . import round_clear, round_clear_pair, round_choice, round_duo, round_funding, round_gift, round_levels, round_merge, round_pairs, round_paid, round_paid_goal, round_sale, round_spares, round_share, round_spend, round_stock, round_timing, round_value, shop_funds
from .round_context import first_draw_note, opening_comparison, opening_guarantees, opening_steps, partner_rows, pending_partner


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
    if 0 < value < 100:
        if value < .001:
            return ">0 点" if partial else "<0.001 点"
        scaled = floor(value * 1000) / 1000 if partial else value
        return ("≥" if partial else "") + f"{scaled:.3f}".rstrip("0").rstrip(".") + " 点"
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
    headers = ["配置", "技能 DPS", *(f"{second:g} 战斗秒累计" for second in seconds), "窗口 DPS" if use_window else "S3 总伤"]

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
            note += f" 窗口长 {duration:g} 战斗秒。"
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
    headers = ["配置", *(f"{second:g} 战斗秒累计" for second in checkpoints), "窗口 DPS", "技能 DPS"]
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
    assumptions.insert(0, f"{duration:g} 战斗秒约合 {duration/1.5:g} 现实秒。仅首轮 S3 及前后普攻，未模拟第二轮开技。")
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
    return "", [
        subject if subject and label.replace(" ", "").casefold() == subject.replace(" ", "").casefold()
        else f"{label}｜{subject or '统计对象未记录'}"
        for label, subject in zip(labels, subjects, strict=True)
    ]


def peer_series(result):
    for spec in result.get("_share_bases", [(False, False)]):
        basis = ShareBasis(*spec)
        for series in battle_peer_sweeps(result, basis):
            yield (*series, basis)


def _share_tables(result):
    """Keep measured numerators and denominators with the archived curves."""
    names = result.get("_share_names")
    if (not names or not result.get("_partial_verified") or not result.get("complete")
            or result.get("warnings") or (result.get("matrix") or {}).get("equipment")):
        return []
    metric, seeds = result["metric"], result["seeds"]
    measure = "领袖伤害" if metric == "leader_damage" else "总伤害"
    sweep = result.get("sweep")
    tables = []
    for plan in result["plans"]:
        slots = named_slots(plan, names)
        if len(slots) < 2:
            continue
        roster = {u["uid"]: _battle_unit_label(u) for u in plan["roster"]}
        axis = sweep["name"] + "层数" if sweep else ""
        one_target = sweep and len(result["targets"]) == 1
        target = next(iter(result["targets"].values()))
        target_name = (target.get("label") or target.get("name")) if one_target else ""
        fixed = "、".join(f"{result['layer_names'][k]} {v:g} 层" for k, v in plan.get("layers", {}).items()
                         if k in result.get("layer_names", {}) and k != (sweep or {}).get("id"))
        for spec in result.get("_share_bases", ()):
            basis = ShareBasis(*spec)
            rows = []
            for point in plan["points"]:
                for fight in point["fights"]:
                    state = result["targets"][fight["target"]]
                    key = state.get("label") or state.get("name") or fight["target"]
                    if sweep:
                        key = ("" if target_name else key + " · ") + f"{_axis_number(point['x'])} 层"
                    units = fight.get("units", {})
                    if (not point.get("complete") or fight.get("warnings")
                            or any(units.get(s, {}).get("first_deploy_s") is None for s in slots)):
                        continue
                    portion = basis.measure(fight, metric, slots, len(seeds))
                    if not portion:
                        zeros = basis.zero_count(fight, metric, slots, len(seeds))
                        reason = (f"{zeros} 场分母为零" if basis.per_fight else "分母为零") if zeros else "无法核对"
                        rows.append([key, reason, *(_number(units[s].get(metric), 3) for s in slots)])
                        continue
                    rows.append([key, f"{portion.total:.3f}", *(
                        f"{units[s][metric]:.3f} （{v:.2%}）"
                        for s, v in zip(slots, portion.ratios))])
            if not rows:
                continue
            descriptor = basis.description(len(slots), measure)
            title = "｜".join(filter(None, (plan["label"], target_name, fixed, axis, measure + "与占比")))
            note = (f"{result['model']}，{clock_label(result)}，每档 {len(seeds)} 个种子。"
                    f"伤害为均值，单位为点。{descriptor}。")
            if plan.get("output_windows_s"):
                note += "只计 " + "、".join(f"{a:g}–{b:g} 秒" for a,b in plan["output_windows_s"]) + "。"
            elif plan.get("effective_output_s", result["window_s"]) < result["window_s"]:
                note += f"只计前 {plan['effective_output_s']:g} 秒。"
            identity = _digest([battle_scenario_id({**result, "plans": [plan]}), slots, spec])
            # Leave room for the entire damage value beside the percentage.
            width = 2 if max(len(cell.split()[0]) for row in rows for cell in row[1:]) > 10 else 3
            for offset in range(0, len(slots), width):
                group = slots[offset:offset+width]
                headers = ["档位" if target_name else "目标与档位" if sweep else "目标状态",
                           f"{len(slots)} 人合计" if basis.selected else "全队合计",
                           *(roster[s] for s in group)]
                cells = [[*r[:2], *r[2+offset:2+offset+width]] for r in rows]
                tables.append(dict(_table(f"battle-shares-{identity}-{offset}", title, headers, cells, note),
                                   appendix=True))
    return tables


def battle_peer_sweeps(result: dict, basis=ShareBasis()):
    """Measured same-party shares, grouped by target state and requested denominator."""
    axis = result.get("sweep")
    if not axis or not result.get("targets") or result.get("aggregation"):
        return
    for plan in result["plans"]:
        names = result.get("_share_names")
        slots = named_slots(plan, names)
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
                units = fight.get("units", {}) if not fight.get("warnings") and point.get("complete", True) else {}
                metric = result["metric"]
                team = fight.get("team")
                if names:
                    measured = (basis.measure(fight, metric, slots, len(result["seeds"]))
                                if all(units.get(s, {}).get("first_deploy_s") is not None for s in slots)
                                else None)
                    shares = dict(zip(slots, measured.ratios)) if measured else dict.fromkeys(slots)
                    if measured and not basis.per_fight:
                        shares["__damage__"] = {s: units[s][metric] for s in slots}
                elif team is None:
                    # Compatibility for old archived summaries that retain only shares.
                    shares = {slot: units.get(slot, {}).get("team_share") for slot in slots}
                else:
                    denominator = team.get(metric)
                    valid = type(denominator) in (int, float) and isfinite(denominator) and denominator > 0
                    shares, raw = {}, {}
                    for slot in slots:
                        value = units.get(slot, {}).get(metric)
                        shares[slot] = (value / denominator if valid and type(value) in (int, float)
                                        and isfinite(value) and 0 <= value <= denominator + .0011 else None)
                        if shares[slot] is not None:
                            raw[slot] = value
                    if raw:
                        # Keep unrounded damage for exact sampled comparisons.
                        shares["__damage__"] = raw
                samples.append((point["x"], shares))
        labels = {slot: _battle_unit_label(roster[slot]) for slot in slots}
        # Per-panel legend and appendix width: retain the first operator as the reference in each group.
        for i in range(1, len(slots), 3):
            group = [slots[0], *slots[i:i + 3]]
            if any(all(shares[slot] is not None for slot in group)
                   for samples in by_state.values() for _, shares in samples):
                yield plan, heading, {key: labels[key] for key in group}, by_state


def _axis_number(value):
    return str(int(value)) if type(value) in (int, float) and value == int(value) else str(value)


def _first_peer_lead(samples, reference, peer):
    result = peer_lead_observation(samples, reference, peer)
    points = result["points"]
    if not points or len(result["missing"]) == len(points):
        return "数据不全"
    initial = result["initial"]
    start = _axis_number(points[0]["x"])
    label = {"leading": f"起点 {start} 已领先", "tied": f"起点 {start} 平局",
             "behind": f"起点 {start} 落后", "missing": "数据不全"}
    parts = [label[initial]]
    words = {"leading":"领先", "behind":"落后", "tied":"平局"}
    for change in result["changes"]:
        a, b = _axis_number(change["from"]), _axis_number(change["to"])
        parts.append(f"{a} → {b} 转为{words[change['after']]}")
    if result["first_lead"] is None:
        parts.append("未观测到领先")
    elif initial != "leading" and not any(c["after"] == "leading" for c in result["changes"]):
        parts.append(f"首次观测到领先 {_axis_number(result['first_lead'])}")
    if result["missing"] and initial != "missing":
        parts.append("数据不全")
    return "；".join(parts)


def _equipment_rankings(result):
    matrix = result["matrix"]
    gear = matrix["equipment"]
    plan = result["plans"][0]
    subject = "＋".join(_battle_unit_label(u) for u in plan["roster"] if u["uid"] in plan["focus"])
    scope = "领袖" if result["metric"] == "leader_damage" else "全敌"
    identity = _digest([result.get("battle_result_id"), result["seeds"], result["window_s"],
                        plan["roster"], plan["layers"], gear])
    groups = {}
    for target, ranking in matrix.get("rankings", {}).items():
        label = result["targets"][target].get("label", target)
        rows = []
        for i, row in enumerate(ranking["rows"], 1):
            alternatives = "、".join(f"{equipment_name(gear, key)}（低{loss:.2f}%）"
                                    for key, loss in row["alternatives"])
            if i == 1 or row["value"] != previous:
                rank = i
            previous = row["value"]
            cells = [str(rank), equipment_name(gear, row["label"]), f'{row["dps"]:,.2f}', f'{row["value"]:,.2f}']
            if gear["equivalent"]:
                cells.append(alternatives or "—")
            rows.append(cells)
        groups.setdefault(_digest([rows, ranking["total"]]), ([], rows, ranking["total"]))[0].append(label)
    tables = []
    for key, (targets, rows, total) in groups.items():
        title = f"{subject}｜{'、'.join(targets)}｜{scope} DPS 前 {len(rows)}"
        note = (f"{result['window_s']:g} 战斗秒，{len(result['seeds'])} 个种子。"
                f"{gear['pool_size']} 件候选装备，实测 {len(result['plans'])} 组。")
        headers = ["名次", "组合", "DPS", "累计伤害"]
        if gear.get("excluded"):
            note += "排除组合数：" + "，".join(f"{k} {v}" for k,v in gear["excluded"].items()) + "。"
        if gear.get("distinct"):
            note += "每种成品限一件。"
        if gear["equivalent"]:
            headers.append("可替换组合及损失")
            note += (f"按同机制假设和相对代表损失 ≤ {gear['tolerance_pct']:g}% 归为 {total} 组。"
                     + "。".join(gear["reasons"]))
        else:
            note += "按原始组合排序，未合并不同装备。"
        tables.append(dict(_table(f"equip-{identity}-{key}", title, headers, rows, note), appendix=True))
    if layout := scope_layout(result):
        directions = {"UP": "上", "DOWN": "下", "LEFT": "左", "RIGHT": "右"}
        rows = []
        for target, pos in layout["positions"].items():
            rows.append([result["targets"][target].get("label", target),
                         f"({pos['dx']:g}, {pos['dy']:g}) 向{directions[pos['dir']]}",
                         f"{pos['distance']:g}",
                         f"{pos['scope_eligible_hits']:g} / {pos['scope_hits']:g}"])
        carrier = next(u["name"] for u in plan["roster"] if u["uid"] == layout["slot"])
        note = (f"以目标逻辑坐标为原点，右为正 X，上为正 Y。各组合共用站位。示例装备为{layout['sample']}。"
                "末列为场均满足距离的携镜命中记录与全部携镜命中记录。固定位置仅作条件对照，实际移动会改变覆盖。")
        tables.append(dict(_table(f"positions-{identity}", f"{carrier}｜狙击镜站位核对",
                                  ["目标状态", "相对位置与朝向", "距离（格）", "满足距离 / 命中"], rows, note), appendix=True))
    return tables


def _axis_tables(result):
    from .skill_axis import view
    slots = result.get("rules", {}).get("skill_axis")
    if not slots or not result.get("complete") or result.get("warnings"):
        return []
    data = view(result, 24)
    def pct(v):
        return "未开" if v is None else f"{v:.2f}%"
    rows = []
    by_label = {plan["label"]: {u["uid"]: u["name"] for u in plan["roster"]} for plan in result["plans"]}
    subjects = {names[slots[0]] for names in by_label.values()}
    actor = next(iter(subjects)) if len(subjects) == 1 else "各方案主力"
    hp_rows, lock_rows = [], []
    observed_deaths = any(r[12] for r in data["rows"])
    for row in data["rows"]:
        label, x, target, first, total, inspired, active, covered, multi, idle = row[:10]
        choice = label + (f" · {x}层" if x is not None else "")
        names = by_label[label]
        if len(subjects) > 1:
            choice = names[slots[0]] + " · " + choice
        if observed_deaths:
            down = "、".join(by_label[label][s] for s in row[12])
            choice += "｜开局" + (down + "倒地" if down else "均存活")
        if len(result["targets"]) > 1:
            choice += "｜" + (result["targets"][target].get("label") or target)
        rows.append([choice, pct(first), pct(total), f"{covered:g} / {active:g}", f"{multi:g} / {idle:g}"])
        if result.get("show_inspiration") and row[16]:
            for source, duration, damage, share, during, *salvo in row[16]["sources"]:
                origin = names.get(source, source)
                prefix = [choice + "｜" + origin] if data["count"] > 1 else [origin]
                hp_rows.append(prefix + [f"{duration:g}", _number(during, 1), _number(damage, 1),
                                         pct(share) if share is not None else "—"])
                if salvo:
                    locks, pulses, hits, hp = salvo
                    lock_rows.append(prefix + [f"{locks:g}", f"{pulses:g}", f"{hits:g}", _number(hp, 1)])
    if not rows:
        return []
    title = f"{actor}｜技能期至少一人开技"
    supports = list(dict.fromkeys(names[s] for names in by_label.values() for s in slots[1:]))
    note = ("辅助 " + "、".join(supports) + f"。{clock_label(result)}。"
            "覆盖率按技能持续时间加权。重叠秒数指至少两名辅助同时开技的时间，计入覆盖一次。各项时长为场均战斗秒。")
    if result["rules"].get("disable_bonds"):
        note += "已禁用所有盟约效果。"
    if varying := result.get("matrix", {}).get("elite_slots"):
        note += "普／精顺序为" + "、".join(varying) + "。"
    if len(rows) < data["count"]:
        note += f"共 {data['count']} 组，按目标节选 {len(rows)} 组，优先保留不同开局。"
    if observed_deaths:
        note += "开局倒地按首个种子、所测技能轴内的干员记录。"
    ref = battle_scenario_id(result)
    tables = [dict(_table("axis-"+ref, title,
                   ["方案", "首轮", "全窗", "覆盖／技能", "重叠／空窗"], rows, note), appendix=True)]
    columns = ["方案与来源" if data["count"] > 1 else "鼓舞来源"]
    samples = len(result["seeds"])
    scope = f"{data['damage_scope']}，{result['window_s']:g} 战斗秒，" + (f"{samples} 场均值。" if samples > 1 else "单场。")
    if len(rows) < data["count"]:
        scope += f"节选 {len(rows)} / {data['count']} 组。"
    if hp_rows:
        tables.append(dict(_table("inspired-"+ref, actor+"｜扣血时的鼓舞状态",
            columns + ["技能内秒数", "技能内扣血", "全窗扣血", "全窗占比"], hp_rows,
            scope + "按主力扣血发生时的状态分组。占比以主力全窗扣血为分母，无法由此直接推出鼓舞净增伤。"),
            appendix=True))
    if lock_rows:
        tables.append(dict(_table("locks-"+ref, actor+"｜按锁定时的鼓舞分组",
            columns + ["锁定发数", "落弹轮数", "扣血轮数", "炮击扣血"], lock_rows,
            scope + "每发最多落弹三轮。只计窗口内各事件。同轮多段合计扣血，产生扣血只记一轮。炮击已计入全窗伤害。"),
            appendix=True))
    return tables


def _goal_tables(result):
    goal = result.get("rules", {}).get("damage_goal")
    if not goal or not result.get("complete") or result.get("warnings") or "equipment" in result.get("matrix", {}):
        return []
    subject, labels = battle_damage_labels(result["plans"])
    rows = []
    for label, plan in zip(labels, result["plans"]):
        for point in plan["points"]:
            suffix = f" · {point['x']}层{result['sweep']['name']}" if result.get("sweep") else ""
            for fight in point["fights"]:
                target = result["targets"][fight["target"]]
                cells = [label + suffix + "｜" + (target.get("label") or target["name"])]
                for side in ("focus", "team"):
                    stats = fight["goal"][side]
                    cells.append(f"{stats['reached']}/{stats['trials']}")
                    cells.append(" / ".join("未达" if t is None else f"{t:g}" for t in
                                            (stats["p50_s"], stats["p90_s"])))
                rows.append(cells)
    if len(rows) > 90:
        return []  # full grid remains available through battle_rows
    title = "｜".join(filter(None, [subject, f"主目标累计扣血达到 {goal:,}"]))
    note = (f"{clock_label(result)}。达标时间按战斗秒，未达标样本计入分母。"
            "全队已包含受测干员。固定目标状态下的达标时间不代表转阶段实战击杀时间。")
    if len(result["seeds"]) == 1:
        note += "仅一次实测，不能判断稳定性。"
    return [dict(_table("goal-"+battle_scenario_id(result), title,
                        ["方案／目标", "受测达标", "P50 / P90", "全队达标", "P50 / P90"], rows, note), appendix=True)]


def _gear_moves(result, allocation):
    rule = allocation["movement"]
    if not result["complete"] or result.get("warnings") or not rule.get("by_target"):
        return []
    actors = {u["uid"]: u["name"] for u in result["plans"][0]["roster"]}
    gear = allocation["names"]
    base = allocation["variants"][rule["baseline"]]
    initial = "，".join(actors[s] + "穿" + "、".join(gear[k] for k in items)
                       for s, items in base.items() if items)
    metric = "主目标" if result["metric"] == "leader_damage" else "所有敌人"
    note = (f"原穿法为{initial}。{result['window_s']:g} 战斗秒，按 {len(result['seeds'])} 个种子对{metric}的"
            f"平均累计伤害比较。最多挪 {rule['max_moves']} 件，互换两件算两件。")
    if rule["keep_pct"]:
        note += "，".join(f"{actors[s]}至少保留原伤害的 {pct:g}%"
                         for s, pct in rule["keep_pct"].items()) + "。"
    if rule["team_min"] is not None:
        note += f"全队目标 {rule['team_min']:,} 点。"
    def describe(key):
        return "，".join(f"{gear[k]}从{actors[a]}给{actors[b]}" for k,a,b in rule["changes"][key]) or "原穿法"
    rows = []
    single = len(rule["by_target"]) == 1
    for target, case in rule["by_target"].items():
        label = result["targets"][target].get("label") or ("固定靶" if target=="fixed" else target)
        if single:
            title = label + " · 每档最多能打多少"
            headers = ["件数", "怎么挪", "全队伤害"]
            for count, key, value in case["best_by_moves"]:
                rows.append([str(count), describe(key), _number(value,1)])
            if rule["team_min"] is not None:
                if passing := case["minimum_to_goal"]:
                    note += f"最少挪 {passing['moves']} 件达标。" if passing["moves"] else "原穿法已达标。"
                else:
                    note += f"最高还差 {_number(case['shortfall'], 1)} 点。"
            if case["best"]["gain"] > 0:
                note += f"最多比原来多打 {_number(case['best']['gain'], 1)} 点。"
            note += f"测了 {case['total']} 种合法穿法，{case['feasible']} 种满足个人要求。只列有解的档位。"
        else:
            goal = rule["team_min"] is not None
            winner = (case.get("minimum_to_goal") or case["best"]) if goal else case["best"]
            title = "达到目标最少挪几件" if goal else "各状态的全队最高伤害"
            headers = ["领袖状态", "件数", "怎么挪", "全队伤害"]
            status = "未达标" if goal and case["minimum_to_goal"] is None else str(winner["moves"])
            rows.append([label, status, describe(winner["plan"]), _number(winner["team"],1)])
    if not single and rule["team_min"] is not None:
        note += "未达标时列出允许范围内伤害最高的穿法。"
    return [_table("gear-moves-" + _digest([rule, note]), title, headers, rows, note)]


def _battle_targets(result: dict) -> list[dict]:
    if result.get("_window_dps_scan"):
        return _scan_dps_tables(result)
    if "equipment" in result.get("matrix", {}):
        return _equipment_rankings(result) if result["complete"] else []
    if (allocation := result.get("matrix", {}).get("allocation")) and allocation.get("movement"):
        return _gear_moves(result, allocation)
    plans = result["plans"]
    targets = result["targets"]
    window = result["window_s"]
    summary = []
    scenario = battle_scenario_id(result)
    compared = set()
    for plan, heading, slots, by_state, basis in peer_series(result):
        primary, *others = slots
        rows = [[targets[key].get("label") or targets[key]["name"],
                 *(_first_peer_lead(samples, primary, peer) for peer in others)] for key, samples in by_state.items()]
        identity = _digest([battle_scenario_id({**result, "plans": [plan]}), list(slots),
                            basis.selected, basis.per_fight, result.get("_share_names")])
        axis = result["sweep"]["name"]
        points = sorted(p["x"] for p in plan["points"])
        title = (f"{heading}｜{slots[primary]} 的{axis}实测领先变化"
                 f"（{_axis_number(points[0])}–{_axis_number(points[-1])} 层，每档 {len(result['seeds'])} 个种子）")
        size = len(result.get("_share_names", slots))
        method = basis.description(size, "领袖伤害" if result["metric"] == "leader_damage" else "总伤害")
        table = _table("battle-peer-states-" + identity, title, ["领袖／状态", *(slots[s] for s in others)], rows,
                       f"{clock_label(result)}，每个测点 {len(result['seeds'])} 个种子。{method}。各列与列名干员比较。"
                       f"箭头连接相邻有效实测档位，不代表精确交点；测试层数为 {'、'.join(_axis_number(x) for x in points)}。")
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
    qualifier = "L2 多目标" if result["model"] == "L2" else ""
    if result.get("rules", {}).get("tocka_respects_cooldown"):
        qualifier = (qualifier + " 冻河受操作冷却限制（对照）").strip()
    has_bypass = any(
        (unit.get("skill_stats") or {}).get("tocka_s2_casts_during_cooldown", 0)
        for plan in plans for point in plan["points"] for fight in point["fights"]
        for slot, unit in fight.get("units", {}).items() if slot in plan.get("focus", ())
    )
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
                if warnings := fight.get("warnings"):
                    missed = any("未观察到命中" in warning for warning in warnings)
                    label = "未命中，需补测" if missed else "未通过校验"
                else:
                    label = _damage(point["target_values"][target_id]["value"])
                values.append(label)
            rows.append([target.get("label") or target["name"], *values])
        note = f"共同观察窗 {clock_label(result)}，按 {len(result['seeds'])} 个种子取均值。"
        if has_bypass:
            note += " 本组假设冻河可在个人操作冷却内触发技能，实战能否这样连续开技仍需核实。"
        if result.get("rules", {}).get("wave_side"):
            note += f" 杂兵与领袖同格，最多停留 {result['rules']['add_duration_s']:g} 战斗秒。"
        for plan in plans:
            if intervals := plan.get("output_windows_s"):
                note += f" {plan['label']}只计 " + "、".join(f"{a:g}–{b:g}" for a,b in intervals) + " 战斗秒。"
            elif plan.get("effective_output_s", window) < window:
                note += f" {plan['label']}只计前 {plan['effective_output_s']:g} 战斗秒。"
        if scope_notes:
            note += " " + " ".join(scope_notes)
        identity = _digest([scenario, layer])
        if result.get("matrix") and len(plans) > 5:
            for offset in range(0, len(plans), 4):
                headers = ["领袖／状态", *plan_labels[offset:offset+4]]
                cells = [[r[0], *r[offset+1:offset+5]] for r in rows]
                page = f"{heading}｜方案 {offset+1}–{min(offset+4, len(plans))}"
                summary.append(dict(_table(f"battle-grid-{identity}-{offset}", page, headers, cells, note),
                                    appendix=True))
            continue
        table = _table("battle-targets-" + identity, heading, ["领袖／状态", *plan_labels], rows, note)
        if len(focus_sizes) > 1 or result.get("complete") is False or result.get("warnings"):
            table["selection_required"] = True
        summary.append(table)
    if len(targets) == 1 and not result.get("rules", {}).get("tocka_respects_cooldown") and not has_bypass:
        summary = []
    # A single roster may measure several outputs. Keep the combined total
    # separate from each person's measured contribution, including real zeros.
    if len(plans) == 1 and not result.get("sweep"):
        plan = plans[0]
        actors = {u["uid"]: _battle_unit_label(u) for u in plan.get("roster", ())}
        slots = [slot for slot in named_slots(plan, result.get("_share_names")) if slot in actors]
        if len(slots) < 2:
            slots = []
        if slots and result.get("_share_names") and len(plan.get("focus", ())) == 1:
            # The personal columns include the lone focus. A second table
            # labelled with the whole plan would repeat just that one actor.
            if plan["focus"][0] in slots:
                summary = []
        fights = {f["target"]: f for f in plan["points"][0]["fights"]}
        for offset in range(0, len(slots), 4):
            group = slots[offset:offset + 4]
            rows = []
            for key, target in targets.items():
                fight = fights.get(key, {})
                units = fight.get("units", {}) if not fight.get("warnings") else {}
                values = []
                for slot in group:
                    unit = units.get(slot, {})
                    values.append(_damage(unit.get(result["metric"]) if unit.get("first_deploy_s") is not None else None))
                rows.append([target.get("label") or target["name"], *values])
            if any(value != _UNAVAILABLE for row in rows for value in row[1:]):
                title = "｜".join(filter(None, ("同场个人伤害", measure, fixed_label, qualifier)))
                summary.insert(0, _table(f"battle-actors-{scenario}-{offset}", title,
                                         ["领袖／状态", *(actors[slot] for slot in group)], rows, note))
    # Compact comparison across LP scenarios without repeating the entire ranking.
    clock = result.get("clock", {})
    if clock.get("checkpoints_s") and not result.get("warnings") and not result.get("sweep") and len(plans) <= 4:
        rows = []
        for plan, label in zip(plans, plan_labels):
            for fight in plan["points"][0]["fights"]:
                if not fight.get("checkpoints") or fight.get("warnings"):
                    continue
                key = fight["target"]
                name = targets[key].get("label") or targets[key]["name"]
                rows.append([label + "｜" + name, *(_damage(c["focus"]) for c in fight["checkpoints"])])
        if rows:
            title = "｜".join(filter(None, (subject, qualifier or "L1 单目标", measure, fixed_label, "加时敏感性")))
            summary.append(dict(_table("battle-times-"+scenario, title,
                ["方案／状态", *(f"{t:g} 战斗秒" for t in clock["checkpoints_s"])], rows,
                "依次对应 120、140、160、180 现实秒，加时生命 0、20、40、60。主结果取 240 战斗秒。"
                "指定计伤区间时只累计区间内的伤害。"), appendix=True))
    return summary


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
            note += f" 窗口长 {duration:g} 战斗秒。"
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
        "engine_commit", "rules_revision", "clock", "rules", "version", "model", "metric", "window_s", "lock_layers", "stage", "targets",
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


def conversion_layers(result, *, multiline=False):
    s = result["scenario"]
    main = result.get("worked_examples", {}).get("primary_layers", s.get("primary_layers"))
    parts = [f"叙拉古 {main} 层（{s['primary_members']}人）" if main is not None
             else f"叙拉古 {s['primary_members']} 人"]
    for key, name in (("kjerag", "谢拉格"), ("victoria", "维多利亚")):
        members = s[key + "_members"]
        active = s[key + "_bonus_active"]
        status = "" if active else "，未激活" if members < 3 else "，主力未获增伤"
        parts.append(f"{name} {s[key + '_layers']} 层（{members}人{status}）")
    return parts[0] + ("\n" if multiline else " · ") + " · ".join(parts[1:])


def _conversion(result: dict) -> list[dict]:
    s = result["scenario"]
    layers = conversion_layers(result, multiline=True)
    roster = result.get("roster_constraints", {})
    fits = roster.get("fits_if_only_carry_overlaps") or {}
    constraints = ""
    for key, label in (("kjerag", "谢拉格"), ("victoria", "维多利亚")):
        if not s[key + "_bonus_active"]:
            constraints += f"主力未获得{label}的副约增伤。"
        if fits.get(key) is False:
            slots = roster["slots_if_only_carry_overlaps"][key]
            constraints += f"若仅主力同时属于两个盟约，转{label}需 {slots} 个部署位，超过上限 {roster['deployment_limit']}。"

    def comparison(title, headers, rows, note):
        table = _table("secondary-conversion", f"{title}｜{layers}", headers, rows, note + constraints)
        table["trial_id"] = "conversion-trial-" + _digest(table)
        return [table, *_sources(result, "secondary-conversion-sources")]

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
        conditions = worked["conditions"]
        if conditions.startswith("叙拉古 ") and "。" in conditions:
            conditions = conditions.split("。", 1)[1]  # Member and layer counts now appear in the title.
        return comparison("单次伤害示例", ["干员", "不转职", f"谢拉格（{coverage * 100:g}%）",
                                         "维多利亚", "持平伤害占比"], rows, conditions)
    cases = result["modeled_cases"]
    hit_profile = result.get("hit_profile")
    rows = []
    has_damage = any("damage_bounds" in case for case in cases)

    def points(value):
        return _number(value, 3).rstrip("0").rstrip(".")

    for case in cases:
        low, high = (case["bounds"][key] for key in ("min", "max"))
        multiplier = case["multiplier"]
        value = f"{multiplier:.6g} 倍" if multiplier is not None else f"{low:.6g}–{high:.6g} 倍"
        row = [case["label"], value]
        if has_damage:
            if case.get("damage") is not None:
                row.append(points(case["damage"]))
            else:
                low, high = (case["damage_bounds"][key] for key in ("min", "max"))
                row.append(points(low) if low == high else f"{points(low)}–{points(high)}")
        rows.append(row)
    note = f"以不转职为基准，可受益伤害占 {s['eligible_damage_share'] * 100:g}%。"
    share = s.get("cold_damage_share")
    note += ("寒冷或冻结期间的可受益基准伤害占比未知，按 0% 到 100% 列范围。" if share is None else
             f"寒冷或冻结期间打出 {share * 100:g}% 的可受益基准伤害。")
    if hit_profile:
        stat = "目标防御" if hit_profile["damage_type"] == "physical" else "目标法抗"
        note += (f"基础攻击 {points(hit_profile['base_attack'])}，攻击加算 {hit_profile.get('attack_bonus_percent', 0):g}%，"
                 f"攻击倍率 {hit_profile.get('attack_multiplier', 1):g}，{stat} {points(hit_profile['mitigation_stat'])}。")
    if hit_profile and hit_profile["victoria_attack_percent_add"]:
        note += f"重锤将攻击面板由 {points(hit_profile['baseline_attack'])} 提至 {points(hit_profile['victoria_attack'])}。"
    loadout = result["equipment"]["equipment_effects_and_opportunity_cost"]
    if loadout["kjerag"] != 1 or (loadout["victoria"] != 1 and not (hit_profile and hit_profile["victoria_attack_percent_add"])):
        note += f"换装后的实伤倍率为谢拉格 {loadout['kjerag']:g} 倍、维多利亚 {loadout['victoria']:g} 倍。"
    if cases[0].get("damage") == 0:
        note += "基准伤害为 0，倍率差异不产生实际伤害差。"
    elif finding := threshold_text(result["crossover"]):
        note += result.get("damage_share_margin", "") + finding + "。"
    damage_header = "单次伤害" if hit_profile else "伤害估算"
    return comparison("转职方案比较", ["方案", "伤害倍率"] + ([damage_header] if has_damage else []), rows, note)


def _probability(result: dict) -> list[dict]:
    if result.get("model") != "等概率无放回抽样":
        return []
    title = f"{result['population']} 个候选中抽 {result['draws']} 次"
    items = [_item(f"命中至少 {result['at_least']} 个目标", _number(result["probability_pct"], 2) + "%"),
             _item("期望命中数", _number(result["expected_hits"], 2), f"{result['targets']} 个目标，等概率无放回抽样")]
    return [_component("probability-" + _digest(result), "metrics", title, items=items)]


def _layer_deadline(r):
    key = _digest(r)
    end, target = r["deadline"], r["target"]
    required = target["required"]
    latest = r["latest_switch"]
    limited = r.get("cast_limited")
    prefix = "给定次数内，" if limited else "按开满算，" if r["upper_bound"] else ""
    forecast = r.get("forecast_only", False)
    if forecast:
        result = f"现在上场有 {r['now']['final']} 层"
    elif r["no_switch_needed"]:
        result = "保持原阵容即可"
    elif latest is None:
        result = "没有达标的换人轮次"
    else:
        result = f"最晚第 {latest} 轮上场"
    title = f"第 {end} 轮开战 · {r['covenant']} · {prefix}{result}"
    rows = []
    compare = "threshold_pct" in target
    for row in r["options"]:
        arrival = "不换" if row["arrival"] is None else f"第{row['arrival']}轮"
        if row["reached"]:
            first = row.get("held_from", row["first_opening"])
            status = f"第{first}轮起达标" if first < end else "达标"
        else:
            status = f"差{row['gap']}层" if row["gap"] is not None else "无法赶上"
        cells = [arrival, str(row["final"])]
        if forecast:
            cells.append(f"{row['final'] - r['unchanged']['final']:+d}层")
        else:
            cells.append(status)
        if compare:
            cells.append(f"{row['percent']:.10g}%")
        if r["upper_bound"] and not forecast:
            n = row.get("min_casts_total" if limited else "min_casts_each")
            if limited:
                cells.append("不可达" if n is None else f"{n}次")
            else:
                cells.append("—" if n is None else f"{n}次到{row['at_minimum']}层")
        rows.append(cells)
    note = f"当前 {r['layers']} 层。"
    if not forecast:
        note += f"达标至少要 {required} 层。" if required is not None else "增加层数也无法达标。"
    if required is not None and required > r["cap"]:
        note += f"已超出 {r['cap']} 层上限。"
    if compare:
        if "opponent" in target:
            note += f"{target['opponent']}到 {target['opponent_final']} 层，寒冷或冻结的伤害权重为 {100 * target['cold_share']:.8g}%。"
            kind = "增伤倍率"
        else:
            note += f"{target['quality']}{target['gear']}每次追加 {target['hits']} 段，每段 {target['each_pct']}%。"
            kind = "拆装后总系数" if target["increment_only"] else "单次附伤系数"
        note += f"{kind}需{'高于' if target['strict'] else '达到'} {target['threshold_pct']:.10g}%。"
    if not r["no_switch_needed"] and not r["now"]["reached"] and (rate := r["now"].get("required_per_fight")):
        note += f"若现在上阵且每战加层相同，新上这组每战合计至少要加 {rate} 层。"
    if limited:
        if r.get("cast_budget") is not None:
            note += f"总共最多开{r['cast_budget']}次。"
        if r.get("cast_limits") is not None:
            note += f"从第{r['round_no']}轮起逐战最多开" + "、".join(map(str,r["cast_limits"])) + "次。"
        if not forecast:
            note += "合计最低按逐战上限反推，可能超出给定总次数。"
    elif r["upper_bound"]:
        note += "每场按上限估算，实战未必开得出。" if forecast else "开战层数按开满算。最低次数假定每场相同，实战未必开得出。"
    if end == 15:
        note += "以进入隐藏战为前提。"
    headers = ["上场", "开战最多" if r["upper_bound"] else "开战层数", "相比不换" if forecast else "结果"]
    if compare:
        headers.append("倍率" if target.get("opponent") else "附伤系数")
    if r["upper_bound"] and not forecast:
        headers.append("合计最低" if limited else "每战最低")
    main = _table("layer-switch-" + key, title, headers, rows, note)
    chosen = None if r["no_switch_needed"] else (latest or r["round_no"])
    path = next(p["rounds"] for p in r["paths"] if p["arrival"] == chosen)
    label = f"第 {chosen} 轮换上" if chosen else "保持原阵容"
    ledger = [[str(p["round_no"]), f"+{p['enter']}", f"+{p['acquire'] + p['prep']}", str(p["opening"]),
               "—" if p["closing"] is None else f"{p['closing']}层"] for p in path]
    subtitle = f"{prefix}{label} · {r['covenant']}逐轮固定层"
    labels = []
    for src in r["sources"]:
        if src["name"] == "题给固定量" or (chosen is None and src["role"] == "上阵"):
            continue
        role = src["role"] if chosen else "留场"
        labels.append(role + " · " + src["name"] + "".join("＋" + n for n in src.get("supports", [])))
    timing = ("，".join(labels) + "。" if labels else "") + "进休整在调阵前。准备期含获得与休整末。截止轮只算到开战。"
    if any(p["lost"] for p in path):
        timing += f"固定层最多 {r['cap']} 层，这条路线有 {sum(p['lost'] for p in path)} 层溢出。"
    columns = ["轮次", "进休整", "准备期", "开战", "战后"]
    if "opponent" in target:
        columns = ["轮次", "我方层数", "对方层数", "本轮需达到", "本轮结果"]
        ledger = [[str(p["round_no"]), str(p["opening"]), str(p["opponent_layers"]),
                   str(p["required"]) if p["required"] is not None else "不可达",
                   "达标" if p["reached"] else "未达标"] for p in path]
        timing = f"逐轮按开战时的{r['covenant']}和{target['opponent']}比较。上表以截止轮为准，提前达标标明连续满足到截止的起点。"
    tables = [main, _table("layer-path-" + key, subtitle, columns, ledger, timing)]
    events = [(p["round_no"], t) for p in path for t in p.get("triggers", ())]
    growing = any("counter" in s for s in r["sources"])
    if events and (growing or any(t["investor"] is not None for _, t in events)):
        detail = []
        for turn, trigger in events:
            tier = trigger["investor"]
            level = tier if isinstance(tier, str) else ("未计" if tier is None else f"{tier}层")
            detail.append([str(turn), trigger["name"], level,
                           "＋".join(map(str, trigger["gains"])), f"+{sum(trigger['gains'])}"])
        note = "投资人按每次事件开始时的层数取档，中途过百从下一次事件起算。列出的是封顶前的触发量。"
        if growing:
            note += "递增特质按社区模型逐笔升级，同名共享进度。"
        tables.append(_table("layer-gains-" + key, label + " · 获得特质逐笔明细",
                             ["轮次", "触发来源", "投资人", "各次新增", "合计"], detail, note))
    elif events:
        tables[1]["note"] += "未计投资人额外触发。"
    option = next(p for p in r["options"] if p["arrival"] == chosen)
    if "cast_allocation" in option and (limited or "min_casts_total" in option):
        fewest = option.get("min_casts_total")
        minimum = fewest is not None and option["reached"]
        counts = option["fewest_schedule"] if minimum else option["cast_allocation"]
        final = option["at_min_total"] if minimum else option["final"]
        who = next(s["name"] for s in r["sources"] if s["event"] == "开技" and s.get("counts") is None)
        note = f"{who}合计开{sum(counts)}次，第{end}轮开战可到{final}层。"
        if minimum and fewest:
            note += f"少开一次最多{option['one_total_fewer']}层。"
        elif fewest is not None and not minimum:
            note += f"达标至少需{fewest}次，超出总次数限制。"
        if minimum and final != option["final"]:
            note += f"上面的逐轮表算的是最多能到{option['final']}层，这里只求达标。"
        note += "从当前轮开始列，未上场填0。实战还要能开出这些次数。"
        part = "最低总次数的分配" if minimum else "给定次数内的分配"
        rows = [[str(r["round_no"] + i), str(n), str(sum(counts[:i+1]))] for i,n in enumerate(counts)]
        tables.append(_table("layer-casts-" + key, f"{label} · {part}", ["战斗轮次","本战开技","累计次数"], rows, note))
    return tables


def _skill_stacks(result: dict) -> list[dict]:
    cases = result.get("cases")
    if not isinstance(cases, list) or not cases:
        return []

    def value(number):
        if type(number) not in (int, float) or not isfinite(number):
            return _UNAVAILABLE
        if isinstance(number, float) and number.is_integer():
            number = int(number)
        return f"{number:,}"

    identity = _digest(cases)
    overview, sources, checkpoints = [], [], []
    for index, case in enumerate(cases, 1):
        label = f"方案 {index}"
        if type(case.get("elite")) is bool:
            rank = "精锐" if case["elite"] else "普通"
        else:
            rank = "档位未记录"
        target = f"{rank}{case.get('target', '干员未记录')}"
        if case.get("conversion"):
            kind = "仅假设获得" if case.get("conversion_available") is False else "转职"
            target += f"（{kind}{case['conversion']}）"
        conditions = (
            f"{case.get('covenant', '盟约未记录')} · 教官 {value(case.get('coach'))} · "
            f"上限加成 {value(case.get('cap_percent'))}% · "
            f"阿米娅每次 +{value(case.get('amiya_per_gain'))}"
        )
        if case.get("front_sources"):
            conditions += " · " + "、".join(case["front_sources"]) + "相邻并面向" + case["target"]
        overview.append([
            label, target, conditions, value(case.get("max_stacks")), value(case.get("casts_to_cap")),
        ])
        for source in case.get("sources", []):
            limits = " → ".join(value(source.get(key)) for key in ("base_cap", "scaled_cap", "cap"))
            limits += " / " + value(source.get("usable"))
            source_casts = f"{value(source.get('casts'))} / {value(source.get('last_gain'))}"
            total = f"{value(source.get('total'))}（额外 {value(source.get('extra'))}）"
            sources.append([
                f"{label} · {source.get('name', '来源未记录')}",
                value(source.get("per_cast")), limits, source_casts, total,
            ])
        for point in case.get("checkpoints", []):
            checkpoints.append([label, value(point.get("casts")), value(point.get("stacks"))])
    scope = "社区模型。开技产生的战斗新增层数，不含休整。"
    components = [
        _table("skill-stacks-summary-" + identity, "开技叠层｜各方案",
               ["方案", "干员", "条件", "总新增层数", "开满次数"], overview, scope),
    ]
    if sources:
        components.append(_table(
            "skill-stacks-sources-" + identity, "开技叠层｜逐条特质",
            ["方案与来源", "每次基础", "基础→加成→教官 / 可用", "次数 / 末次基础", "合计（额外）"],
            sources,
            scope + " 上限依次为基础、上限加成后、教官加成后，以及可用基础层数。"
            " 次数为该来源叠满所需开技数，末次不含阿米娅。额外为该来源叠满时阿米娅提供的层数。",
        ))
    if checkpoints:
        components.append(_table(
            "skill-stacks-checkpoints-" + identity, "开技叠层｜关键次数累计",
            ["方案", "开技次数", "累计新增层数"], checkpoints, scope,
        ))
    return components


def _hammer_rewards(result):
    if not result["immediate"] and not result["delayed"]:
        return []
    rows = []
    for r in result["rows"]:
        rows.append([r["name"][:2], display_probability(r["drawn"]), display_probability(r["new_gold"]),
                     display_probability(r["lost_now"]) if r["worn_base"] else "—",
                     display_probability(r["lost_by_next"]) if r["worn_base"] else "—"])
    immediate, delayed = result["immediate"], result["delayed"]
    title = f"维多利亚 {result['layers']} → {result['final']} 层，领 {immediate + delayed} 把锤"
    note = (f"休整中领 {immediate} 把，点准备时领 {delayed} 把。后两列只看原先佩戴的基础锤，下轮一列含本场前合掉的。"
            f"按社区引擎估算，能发的款式机会均等。按所报占用，电流剩 {result['electric_left']} 份。")
    if result["paid_assumed"] and result["paid"]:
        note += f"假设前 {result['paid']} 档已领。"
    return [_table("hammer-" + _digest(result), title,
                   ["款式", "至少领一把", "合出金锤", "本场前合走", "到下轮合走"], rows, note)]


def _sale_plan(result):
    key = _digest(result)
    rows = []
    def label(name):
        return ("精锐" if name in result["elite"] else "") + name

    for field, title in (("best", "按要求"), ("protect_elite", "不卖精锐"), ("without_reserve", "不留钱")):
        if field not in result:
            continue
        plan = result[field]
        if plan["feasible"]:
            sales = "、".join(map(label, plan["sell"])) or "不用卖"
            rows.append([title, sales, str(plan["gain"]), f"剩 {plan['cash']} 块"])
        elif "short" in plan:
            rows.append([title, "钱不够", str(plan["max_income"]), f"差 {plan['short']} 块"])
        else:
            rows.append([title, "无可行换法", "—", "—"])
    target = "、".join(f"{k}≥{v}" for k,v in result["targets"].items())
    note = f"起手 {result['budget']} 块，买后至少留 {result['reserve']} 块。"
    if target:
        note += f"换好后要满足{target}。"
    if result["excluded"]:
        note += "未考虑卖出" + "、".join(result["excluded"]) + "。"
    if any(not result[k]["feasible"] and "short" in result[k] for k in ("best","protect_elite") if k in result):
        note += "钱不够时列出能卖到的最高金额。"
    heading = f"买{result['offer']}要 {result['price']} 块 · 最少卖几人"
    panels = [_table("sale-" + key, heading, ["条件", "卖谁", "卖得", "买后余额或缺口"], rows, note)]
    p = result["best"]
    if not p["feasible"]:
        panels[0]["note"] += p["reason"]
        return panels
    steps = []
    for s in p["steps"]:
        action = s["action"] + label(s["name"])
        if s["out"]:
            action += "，撤下" + label(s["out"])
        steps.append([action, str(s["cash"]), f"{s['hand_used']} / 10"])
    note = "最终在场有" + "、".join(map(label, p["board"])) + "。"
    if p["tokens"]:
        note += f"新上场的召唤物占 {p['tokens']} 格。"
    if p["next_extra"]:
        note += f"另有 {p['next_extra']} 块下轮到账。"
    panels.append(_table("sale-steps-" + key, "按这个顺序换人", ["操作", "余额", "手牌占用"], steps, note))
    return panels


def _gear_recovery(r):
    def need(plan):
        return f"{plan['cost']} 块，拟态 {plan['used']} 份"

    def extra(option):
        parts = []
        if option["hand_slots"]:
            parts.append(f"干员手牌 {option['hand_slots']} 格")
        if option["gear_slots"]:
            parts.append(f"装备区 {option['gear_slots']} 格")
        return "先腾" + "和".join(parts)

    chosen = r["best"]
    notes = list(r["reasons"])
    if chosen:
        title = "保人换装 · " + need(chosen)
    elif r["over_budget"]:
        chosen = r["over_budget"]
        title = "预算不足 · 需要 " + need(chosen)
    elif r["alternatives"]:
        first = r["alternatives"][0]
        chosen = first["plan"]
        title = "有条件才能换 · " + extra(first)
        notes.append("腾好以后还要" + need(chosen) + "。")
    else:
        title = "现有条件不能完成换装"

    rows = []
    if chosen:
        headers = ["顺序", "怎么做", "这步花费", "操作后暂存"]
        for i,step in enumerate(chosen["steps"],1):
            n,op = step["name"],step["action"]
            action = (f"给{n}穿{step['item']}" if op == "穿上" else f"买入{n}，合成精锐" if op == "买入"
                      else f"{op}里的{n}" if op == "拟态给手牌" else f"拟态给场上的{n}")
            rows.append([str(i),action,f"{step['price']} 块" if step.get("price") else "0",
                         "、".join(step["stash"]) or "无"])
        if not rows:
            rows.append(["0","已经穿好","0","无"])
        if chosen["elite"]:
            notes.append("升精后先把晋升奖励留到稍后选。")
        if chosen["peak_stash"]:
            notes.append("暂存里的装备暂时拿不到，腾出装备格会自动补入。")
    else:
        headers = ["干员", "现在穿着", "目标"]
        rows = [[n,"、".join(have) or "空装","、".join(r["target"][n]) or "空装"]
                for n,have in r["original"].items()]
    if r["save_mimic"]:
        notes.append("优先省拟态可改用" + need(r["save_mimic"]) + "。")
    for opt in r["alternatives"]:
        if opt["plan"] != chosen:
            notes.append(extra(opt) + "，可用" + need(opt["plan"]) + "。")
    notes.append("不卖人，不销毁装备。")
    return [_table("gear-recovery-" + _digest(r),title,headers,rows,"".join(notes))]


def _pair_promotion(result):
    rows = []
    for row in result["options"]:
        action = row["action"].replace("拟态物质", "拟态").replace("博士投影", "投影")
        if row.get("cost"):
            action = f"花{row['cost']}块买牌"
        if not row["allowed"]:
            rows.append([action, "—", "—", row["reason"]])
            continue
        at = (row["elite_now"] + "即升") if row["elite_now"] else ("下轮" + row["elite_next"])
        reward = "无"
        if row["promotion"]:
            reward = f"{row['reward_tier']}阶起" if row["reward_tier"] else "有"
        gear = ("销毁" + row["destroyed"] + "，") if row["destroyed"] else ""
        if row["returned"]:
            gear += "退回" + "、".join(row["returned"])
        else:
            gear += "无退装" if row["promotion"] else "其余留身" if row["destroyed"] else "原装保留"
        rows.append([action, at, reward, gear])
    note = "按社区引擎估算。三合一后记得补穿，奖励缺货可降阶。投影只升一张，手牌里的精锐要自己换上。"
    if result["price_conditional"]:
        note += "没给余额，买第三张以钱够为前提。"
    return [_table("promotion-" + _digest(result), f"{result['operator']}有两张，怎么升精锐",
                   ["做法", "精锐位置", "奖励", "装备或限制"], rows, note)]


def _smith_upgrades(result):
    if not result["plan"]:
        return []
    def gear(items):
        return "、".join(items) or "—"
    rows = []
    for r in result["plan"]:
        when = f"第{r['round_no']}轮" if r["round_no"] else ("下轮" if r["prep"] == 1 else f"{r['prep']}轮后")
        slots = f"暂存{r['overflow']}件" if r["overflow"] else f"{r['slots']}/5"
        rows.append([when, gear(r["equip"]), gear(r["merged"]), gear(r["upgraded"]), slots])
    note = "进入休整时先合并，再由在场的白铁升金。新金件取回后及时分给其他干员。"
    if not result["on_board"]:
        note = "白铁在手牌里，只有装备自动合并会生效。"
    if result["fixed"]:
        note += gear(result["fixed"]) + "继续占格。"
    if any(r["overflow"] for r in result["plan"]):
        note += "点准备前记得把暂存装备穿上或腾出空格，免得损失装备。"
    if result["extra_space_needed"]:
        note += f"还需另腾 {result['extra_space_needed']} 格，之后的排期未算。"
    return [_table("smith-" + _digest(result), "白铁的装备何时能拿回来",
                   ["进入休整", "前一轮新穿", "自动合成", "白铁升装", "装备区"], rows, note)]


def _coupon(r):
    key = "coupon-" + _digest(r)
    def route(plan):
        text = list(plan["take"])
        if plan.get("indices"):
            text = [f"第{i}格拿{item}" for i,item in zip(plan["indices"],text)]
        if early := plan.get("between"):
            text.insert(1, early["name"] + "穿" + early["equip"])
        return " → ".join(text) or "无需取件"
    def finish(plan):
        return "，".join(who + "穿" + "、".join(gear) for who,gear in plan.get("equip_after",{}).items())
    if r["shown"] is not None:
        rows = []
        for plan in r["openings"]:
            lost = "、".join(s["lost_by"]+"的"+s["consumed"] for s in plan.get("steps",[]) if s.get("lost_by"))
            rows.append([route(plan), lost or "无", finish(plan) or "—"])
        if not rows:
            rows.append([r["reason"] or "无需再拿","—",finish(r["plan"] or {}) or "—"])
        note = f"按你列的顺序从 1 数。用券后装备区空 {r['free_after_use']} 格。"
        if r["keep_on"]:
            note += "全程保留" + "、".join(r["keep_on"]) + "身上的装备。"
        if any(s.get("spare_first") for p in r["openings"] for s in p.get("steps",[])):
            note += "按社区引擎，合成优先用闲置件。"
        if r["targets"]:
            note += "只查拿到基础件，未验穿戴和合成。"
            return [_table(key,"促销券已开 · 能拿到哪些组合",["领取顺序"],[[row[0]] for row in rows],note)]
        return [_table(key,"促销券已开 · 先点哪一格",["领取顺序","从身上合掉","最后补穿"],rows,note)]
    rows=[]
    for r0 in r["rows"]:
        label = f"{r0['level']} 本 · {r0['grade']}券"
        path = r0["plan"]
        desc = route(path) if path else r0["reason"]
        if path and r0["routes"]>1:
            desc += f" 等 {r0['routes']} 种"
        rows.append([label,str(r0["pool"]),display_probability(r0["probability"]),desc])
    note = "普通券三选一，金券六选二。按社区引擎在可售基础件中等概率抽不同名，拿空的剔除后不补位。"
    if r["depleted"]:
        note += "已拿空" + "、".join(r["depleted"][:5]) + ("等。" if len(r["depleted"])>5 else "。")
    if r["targets"]:
        note += "任一组拿齐即可，未检查合成后能否穿上。"
    else:
        note += f"用券后装备区空 {r['free_after_use']} 格。按指定品质穿齐，合成优先用闲置件。"
    title = "一次性促销券 · " + ("拿到目标的机会" if r["targets"] else "穿齐装备的机会")
    return [_table(key,title,["开券条件","池内种数","成功率","取件示例或原因"],rows,note)]


def _gear_picks(result):
    rows = []
    for choice in result["choices"]:
        steps = choice.get("steps", [])
        lost = [s["lost_by"] + "的" + s["consumed"] for s in steps if s.get("lost_by")]
        if choice.get("feasible") is None:
            verdict = "取用顺序待核对"
        elif choice["feasible"]:
            verdict = "能穿齐"
        elif choice.get("reason"):
            verdict = "件数或顺序不符"
        else:
            verdict = "、".join((["缺" + "、".join(choice["missing"])] if choice["missing"] else [])
                               + [f"{k}少{v}格" for k, v in choice["short_slots"].items()])
        rows.append([choice["first"], " → ".join(choice.get("take", [])[1:]) or "—",
                     "、".join(lost) if lost else "无" if steps else "—", verdict])
    plan = result.get("plan")
    note = "按普通两格和即时合成估算。"
    if plan and plan["feasible"]:
        if not plan["take"]:
            note += "无需再拿装备。"
        if plan["equip_after"]:
            note += "按推荐顺序拿完后，" + "，".join(k + "穿" + "、".join(v) for k, v in plan["equip_after"].items()) + "。"
    if any(step.get("spare_first") for c in result["choices"] for step in c.get("steps", [])):
        note += "先用闲置搭档是社区引擎假设。"
    return [_table("gear-picks-" + _digest(result), "先拿哪件能保住目标装备",
                   ["先拿", "接着拿", "从身上合掉", "最后能否穿齐"], rows, note)]


def _overtime(result):
    goal, tables = result["goal"], []
    for experiment in result["experiments"]:
        n, cap = experiment["n"], experiment["max_tested_lp"]
        goals = []
        if "slot" in goal:
            goals.append(f"{goal['slot']}第 {goal['casts']} 次开技")
        if "side" in goal:
            side = "全队" if goal["side"] == "team" else "指定输出位"
            goals.append(f"{side}对主目标累计扣血 {experiment['rows'][0]['damage_goal']} 点")
        title = "最低加时生命 · " + "且".join(goals)
        note = f"实测 {n} 场，要求至少 {experiment['required']} 场达标。每点延长 1.5 战斗秒，只测到 {cap} 点。"
        if "slot" in goal:
            note += "开技只看启动时刻。"
        if "side" in goal:
            note += "按固定目标状态算。"
        rows = []
        for item in experiment["rows"]:
            target = item["target_label"] or ("固定靶" if item["target"] == "fixed" else item["target"])
            label = item["plan"] + " · " + target
            if item["x"] is not None:
                label += f" · {item['x']} 层"
            life = item["min_lp"]
            below = item["reached_one_less"]
            count = item["reached_at_min"] if life is not None else item["reached_at_cap"]
            rows.append([label, f"{life} 点" if life is not None else f"测到 {cap} 点仍不足",
                         f"{below}/{n}" if below is not None else "—", f"{count}/{n}"])
        tables.append(_table("overtime-" + _digest([goal, experiment]), title,
                             ["方案与目标", "最低生命", "少一点", "该档达标"], rows, note))
    return tables


def _board_note(result):
    """Describe actual worn items separately from the pre-ready layer inputs."""
    from .normal_defense import SEATS
    plans = result["encounters"][0]["plans"] if result.get("encounters") else result.get("plans", [result])
    gear = []
    for p in plans:
        line = []
        for seat, group in p.get("boards", {"":p.get("board", [])}).items():
            for u in group:
                if u.get("items"):
                    line.append(SEATS.get(seat, "") + u["name"] + "戴" + "和".join(u["items"]))
        gear.append("，".join(line) or "空装")
    if len(set(gear)) == 1:
        text = gear[0]
    else:
        text = "。".join(p["label"] + "用" + s for p,s in zip(plans, gear))
    if len(text) > 86:
        text = "按各方案实际佩戴的装备试打"
    layers = result.get("layers", {})
    if layers:
        people = layers if all(isinstance(v, dict) for v in layers.values()) else {"":layers}
        parts = [SEATS.get(k, "") + "、".join(f"{n}{v}层" for n,v in row.items() if v)
                 for k,row in people.items() if any(row.values())]
        if parts:
            text += "。准备前" + ("，".join(parts) if len("，".join(parts)) <= 64 else "按各队已给层数")
    return text + "。"


def _board_transfer(r):
    key = _digest(r)
    title = f"图 {r['source']:02} → 图 {r['target']:02} · 最少挪 {r['changed']} 人，共 {r['distance']} 格"
    lines = []
    if r["reserve"]:
        lines.append("留空 " + "、".join(r["reserve"]) + "。")
    lines.append(f"横纵偏移相加，共 {r['count']} 种并列摆法。")
    tested = bool(r["simulations"])
    if tested:
        lines.append(f"第 {r['round_no']} 轮，{r['enemy']}。波次种子 {r['wave_seed']}，战斗种子 " +
                     "、".join(map(str,r["seeds"])) + "。只比这些摆法的本路漏怪。总数相同再比最差一场、零漏场次。")
    else:
        lines.append("保留原朝向和装备，未试打。")
        if len(r["rows"]) < r["count"]:
            lines.append(f"仅展示前 {len(r['rows'])} 种。")
    headers = ["摆法", "挪动谁"] + (["每场漏", "共漏"] if tested else [])
    rows = []
    for row in r["rows"]:
        cells = [f"{row['number']}号", "、".join(row["moves"]) or "原位不动"]
        if tested:
            total = str(row["total"]) + ("（最少）" if row["number"] in r["best"] else "")
            cells.extend(["、".join(map(str,row["leaks"])),total])
        rows.append(cells)
    return [_table("board-transfer-"+key, title, headers, rows, "".join(lines))]


def _board_contrast(r):
    key = _digest(r)
    title = f"第 {r['round_no']} 轮 · {r['stage']} · {r['enemy']}"
    target = "每场都不比乙盘多漏" if r["max_leaks"] is None else f"每场最多漏 {r['max_leaks']} 只"
    note = (f"目标是{target}。同一类差异一起改，达标时先看改了几类。"
            f"只比本路漏怪，未算联防。波次种子 {r['wave_seed']}，战斗种子 " + "、".join(map(str,r["seeds"])) + "。")
    out = []
    if "精锐" in r["changes"]:
        note += "转精锐时一起计入默认模组。"
    if r["changes"]:
        changes = [[group, "，".join(diff)] for group,diff in r["changes"].items()]
        out.append(_table("board-diff-"+key, title, ["类别", "甲盘 → 乙盘"], changes, note))
    rows = []
    for i, row in enumerate(r["rows"]):
        label = "甲盘原样" if not i else "乙盘全套" if i == len(r["rows"])-1 else "＋".join(row["take"])
        marks = []
        if i in r["minimum"]:
            marks.append("最少改动")
        if i in r["best"]:
            marks.append("漏得最少")
        rows.append([label, "、".join(map(str,row["leaks"])), str(row["total"]),
                     "达标" if row["meets"] else "未达标", "、".join(marks) or "—"])
    foot = ("两盘实际条件相同。" + note if not r["changes"] else
            "先比总漏数，同分再比最差一场和零漏场数。不推算装备、层数如何取得。")
    out.append(_table("board-cross-"+key, "从乙盘抄哪些改动" if r["changes"] else title,
                      ["改动", "各场漏怪", "总漏数", "目标", "比较"], rows, foot))
    return out


def _lane_summons(r):
    def counts(values):
        return "、".join(map(str,values)) if len(values) <= 3 or len(set(values)) > 1 else f"每场 {values[0]}"

    def place(spots, facing=None):
        if not spots:
            return "不手摆"
        if r["owner"] == "凯瑟琳" and facing:
            return "\n".join(s + (f"（{n}）" if n else "") for s,n in zip(spots,facing))
        return "\n".join(spots)

    best = r["best"]
    title = f"第 {r['round_no']} 轮 · {r['stage']} · {r['owner']} {r['skill']} 技能的{r['summon']}"
    rows = []
    explicit = r["search"] == "指定完整摆法"
    if explicit:
        def rank(spots, leaks):
            return max(leaks), sum(leaks), -leaks.count(0), len(spots)

        winner = rank(best["spots"], best["leaks"])
        ties = sum(rank(p,v) == winner for p,v,_ in r["cases"])
        for spots, leaks, exits in r["cases"]:
            mark = "达标" if max(leaks) <= r["max_leaks"] else "未达标"
            if rank(spots,leaks) == winner:
                mark = "并列最稳" if ties > 1 else "最稳"
            rows.append([place(spots), counts(leaks), counts(exits), mark])
    else:
        for group in r["by_count"]:
            row = group["best"]
            label = place(row["spots"],row["facing"])
            mark = "最稳" if row == best else "达标" if row["passed"] else "未达标"
            if group["tied"] > 1:
                mark += f"\n{group['tied']} 种并列"
            rows.append([label, counts(row["leaks"]), counts(row["exits"]), mark])
    note = f"每场最多漏 {r['max_leaks']} 只。" if r["max_leaks"] else "目标是每场零漏。"
    if r["minimum"]:
        m = r["minimum"]["spots"]
        note += f"至少手摆 {len(m)} 个才达标。" if m else "不手摆就能达标。"
    else:
        note += "所试摆法都未达标。"
    if r["count"] == 1:
        note += "没有符合条件的空格和方向。"
    elif not explicit:
        note += f"范围为{r['search']}，含不手摆共 {r['count']} 种。按摆放数量各列一种最稳摆法。"
    else:
        note += "只比较给出的摆法和不手摆。"
    if best["spots"]:
        note += "先比最差场，再比总漏数和零漏场数。"
    note += f"波次种子 {r['wave_seed']}，战斗种子 {counts(r['seeds'])}。只看本路，保留自动召唤。"
    if any(u["auto"] for u in r["board"]):
        note += "没写格子的干员按名单自动摆放。"
    return [_table("lane-summons-" + _digest(r), title, ["摆法", "漏怪数", "干员离场", "比较"], rows, note)]


def _lane_boards(r):
    key = "lane-boards-" + _digest(r)
    arrows = {"RIGHT":"右","DOWN":"下","LEFT":"左","UP":"上"}
    def edit(t):
        return f"{t['cell']} {t['name']}朝{arrows[t['after']]}" if t else "不转"
    def place(p):
        return p["seat"]+"盘"+(" "+edit(p["turn"]) if p["turn"] else "")
    def leaks(values):
        if len(values)==1:
            return str(values[0])
        if len(set(values))==1:
            return f"每场 {values[0]}"
        return "、".join(map(str,values)) if len(values)<=4 else f"{min(values)} 至 {max(values)}"

    best = r["best"]
    turned = r["count"]>len(r["leaders"])
    title = f"第 {r['round_no']} 轮 · 固定用{place(best)}"
    headers = ["棋盘","照抄最差","固定朝向","最差漏怪","总漏怪"] if turned else ["棋盘","最差漏怪","总漏怪","零漏场次"]
    rows = []
    for p,o in zip(r["leaders"],r["originals"],strict=True):
        counts = [str(p["worst"]),str(p["total"])]
        rows.append([p["seat"],str(o["worst"]),edit(p["turn"]),*counts] if turned else [p["seat"],*counts,str(p["clean"])])
    note = f"每波试 {r['trials']} 场。先比最差一场，再比总漏、零漏场次和转向人数。"
    if len(r["tied"])>1:
        note += "、".join(r["tied"])+"并列。"
    if turned:
        note += "只照抄选"+place(r["original"])+"。"
    tables = [_table(key,title,headers,rows,note)]
    rows = []
    cover = r["cover"]
    for i,w in enumerate(r["waves"]):
        label = w["kind"] or "波次"
        row = [f"{label}（{w['wave_seed']}）",leaks(w["fixed"]),place(w),leaks(w["adaptive"])]
        if cover:
            pick = cover["boards"][cover["use"][i]-1]
            row.append(place(pick)+" · "+leaks(pick["leaks"][i]))
        rows.append(row)
    headers = ["来敌","固定盘漏怪","看怪再选","漏怪"]
    limit = f"每场最多漏 {r['max_leaks']} 只" if r["max_leaks"] else "要每场都不漏"
    if cover:
        headers.append("少存盘的选法 · 漏怪")
        title = f"{limit} · 至少备 {cover['count']} 张盘"
        note = "最后一列优先少存盘，再少转人，同一盘两种朝向算两张。"
    else:
        title = limit+" · 逐波选也不够"
        note = "没有摆法能达标的波次种子为"+"、".join(map(str,r["missed"]))+"。"
    note += "括号内为波次种子。只比本路样本，不计联防和换人代价。"
    tables.append(_table(key+"-waves",title,headers,rows,note))
    return tables


def _lane_waves(r):
    def place(row):
        return f"{row['name']} {row['origin']}→{row['cell']}" if row["name"] else "不动"

    def counts(values):
        return "、".join(map(str, values))

    def leaks(values):
        return f"每场 {values[0]}" if len(values) > 2 and len(set(values)) == 1 else counts(values)

    best = r["best"]
    static = r["count"] == 1
    heading = "只看原位" if static else (place(best) if best["name"] else "保留原位")
    title = f"第 {r['round_no']} 轮 · {r['stage']} · {heading}"
    rows = []
    for w in r["waves"]:
        names = "、".join(f["name"] + "×" + str(f["count"]) for f in w["foes"])
        if static:
            rows.append([f"{w['kind'] or '实际来敌'}（{w['wave_seed']}）", names, leaks(w["original"])])
        else:
            label = w["kind"] + " · " + w["featured"] if w["featured"] else names
            rows.append([f"{label}（{w['wave_seed']}）", leaks(w["original"]), leaks(w["fixed"]),
                         place(w["best"]), leaks(w["best"]["leaks"])])
    note = f"每场最多漏 {r['max_leaks']} 只。"
    if static:
        note += f"原位最差一场漏 {best['worst']} 只。" + ("全部达标。" if best["passed"] else "未全部达标。")
    else:
        note += f"含原位共 {r['count']} 种，共用一套时最差一场漏 {best['worst']} 只。"
        if r["passed"]:
            note += f"有 {r['passed']} 种能全部达标。"
        elif r["adaptive_pass"]:
            note += "没有一套能全部达标。看到来敌再选位置，每波都能达标。"
        else:
            missed = [w["wave_seed"] for w in r["waves"] if not w["best"]["passed"]]
            note += "单独选位置仍超出上限的波次种子为 " + counts(missed) + "。"
        note += "各波都从原盘出发，最多挪一人，不转向。先让最差一场少漏，再比较总数。"
    note += ("括号内为波次种子，漏数按战斗种子 " + counts(r["seeds"]) + " 排列。"
             "只看同轮本路样例，不能据此推算遇敌概率。")
    if r["auto_stage"]:
        note += "地图取自第一波。"
    if any(u["auto"] for u in r["board"]):
        note += "没写格子的干员按名单自动摆放。"
    headers = ["来敌（种子）", "出怪清单", "原位漏数"] if static else ["来敌（种子）", "原盘", "共用", "看怪再选", "另选"]
    return [_table("lane-waves-" + _digest(r), title, headers, rows, note)]


def _lane_purchase(r):
    arrows = {"RIGHT": "→", "DOWN": "↓", "LEFT": "←", "UP": "↑"}
    title = f"第 {r['round_no']} 轮 · {r['stage']} · {r['enemy']}"
    rows, changes = [], []

    def add(row):
        who = f"{row['name']} {row['cell']}{arrows[row['dir']]}" if row["name"] else "原盘不买"
        funds = f"{row['price']} / {row['cash']}"
        good = max(row["leaks"]) <= r["max_leaks"]
        if row["cash"] < r["reserve"]:
            mark = ("达标" if good else "未达标") + f"，少留{r['reserve'] - row['cash']}块"
        elif row == r["minimum"]:
            mark = "达标最省"
        else:
            mark = "达标" if good else "未达标"
        if row == r["best"]:
            mark += "，留够钱时总漏最少"
        rows.append([who, funds, "、".join(map(str,row["leaks"])), mark])

    add(r["original"])
    for offer in r["offers"]:
        best = offer["best"]
        if not best:
            rows.append([offer["name"], str(offer["price"]) + " / —", "—", offer["blocked"]])
            continue
        add(best)
        if offer["minimum"] and offer["minimum"] != best:
            add(offer["minimum"])
        notes = []
        for wearer, item in best["removed"]:
            notes.append(f"{wearer}身上的{item}被合掉")
        if best["gifts"]:
            notes.append("装备区新增" + "、".join(best["gifts"]))
        for bond, value in best["layers"].items():
            old = r["layers"].get(bond, 0)
            if old != value:
                notes.append(f"{bond} {old}→{value} 层")
        if notes:
            changes.append(offer["name"] + "上场后，" + "，".join(notes) + "。")
    note = (f"余额 {r['budget']}，本轮要留 {r['reserve']}。每场最多漏 {r['max_leaks']} 只。"
            f"共试 {r['count']} 种，每人列总漏最少的落点，若它未达标而别处能达标，再列一处。"
            "普通余钱不跨轮。只看本路。新人试" + "、".join(arrows[d] for d in r["directions"]) +
            "。波次种子 " + str(r["wave_seed"]) + "，战斗种子 " + "、".join(map(str,r["seeds"])) + "。")
    if any(u["auto"] for u in r["board"]):
        note += "原盘未指定的位置按名单自动摆放。"
    note += "".join(changes)
    return [_table("lane-purchase-" + _digest(r), title, ["人选与落点", "买价 / 剩钱", "每场漏怪", "结果"], rows, note)]


def _lane_gear_waves(r):
    from .board_codes import cell

    key = _digest(r)
    at = {u["name"]: cell(u) for u in r["board"]}
    limit = r["max_leaks"]
    target = f"每场最多漏 {limit} 只" if limit else "每场零漏"

    def counts(values):
        return "/".join(map(str, values))

    def equip(give):
        worn = {}
        for who, what in give:
            worn.setdefault(who, []).append(what)
        return "，".join(f"{at[who]}{who}戴" + "再戴".join(items) for who, items in worn.items()) or "都留着"

    def label(wave):
        enemy = wave["featured"] or "、".join(f["name"] for f in wave["foes"][:2])
        return f"{enemy}（{wave['wave_seed']}）"

    def compare(when, action, worst):
        return [when, action, str(worst), "达标" if worst <= limit else f"超 {worst-limit} 只"]

    best, minimum, early = r["best"], r["minimum"], r["one_early"]
    head = [compare("原盘", "不加装备", r["original"]["worst"]),
            compare("提前定好", equip(best["give"]), best["worst"])]
    if minimum and minimum != best:
        head.append(compare("固定最省", equip(minimum["give"]), minimum["worst"]))
    if early:
        head.append(compare("先穿一件", equip(early["first"]["give"]), early["worst"]))
    head.append(compare("看怪再穿", "各波分别选", r["adaptive_worst"]))
    note = f"要求{target}。"
    if not minimum:
        note += "没有固定分法能每场达标。"
    elif not minimum["give"]:
        note += "原盘已经达标，可以全留。"
    else:
        note += f"固定穿法有 {r['passed']} 种达标，最少穿 {len(minimum['give'])} 件。"
    if r["count"] == 1:
        note += "指定人选没有可用空位。"
    elif r["gap"]:
        note += f"若能看清来敌再穿，比提前定好最差一场少漏 {r['gap']} 只。"
    note += f"同图试 {r['count']} 种分法，共 {r['simulations']} 场。先比最差场，再比总漏数。"
    if r["auto_stage"]:
        note += "地图取自首波。"
    if any(u["auto"] for u in r["board"]):
        note += "没写格子的人按名单自动摆放。"
    tables = [_table("gear-timing-" + key, f"第 {r['round_no']} 轮 · {r['stage']} · 什么时候穿",
                     ["时机", "先做什么", "最差漏数", "结果"], head, note)]

    if early:
        rows = []
        for wave, step in zip(r["waves"], early["steps"], strict=True):
            extra = equip(step["extra"]) if step["extra"] else "留着不穿"
            rows.append([label(wave), extra, counts(step["result"]["leaks"])])
        tables.append(_table("gear-reserve-" + key, "先让" + equip(early["first"]["give"]),
                             ["来敌（种子）", "第二件怎么用", "各场漏数"], rows,
                             f"先穿的装备不动。若开战前能看到来敌，再决定{early['first']['keep'][0]}给谁。"
                             f"战斗种子按 {counts(r['seeds'])} 排列。"))

    rows = []
    for w in r["waves"]:
        rows.append([label(w), counts(w["original"]), counts(w["fixed"]),
                     equip(w["best"]["give"]) + f"（漏 {counts(w['best']['leaks'])}）"])
    note = ("固定漏数按提前定好的穿法。看怪再穿时，每波从原盘重新选一次。"
            f"漏数按战斗种子 {counts(r['seeds'])} 排列。只看本路同一轮的不同来敌，不推算出现概率和联防扣血。")
    tables.append(_table("gear-enemies-" + key, "提前定好和看怪再穿，各场漏几只",
                         ["来敌（种子）", "原盘漏数", "固定漏数", "看怪再穿（漏数）"], rows, note))
    return tables


def _lane_gear(r):
    if "waves" in r:
        return _lane_gear_waves(r)
    from .board_codes import cell

    at = {u["name"]: cell(u) for u in r["board"]}
    title = f"第 {r['round_no']} 轮 · {r['stage']} · {r['enemy']}"
    rows = []
    minimum = r["minimum"]

    def line(label, row):
        gear = {}
        for name, item in row["give"]:
            gear.setdefault(name, []).append(item)
        action = "，".join(f"{at[n]}{n}戴" + "和".join(items) for n, items in gear.items()) or "都留着"
        if row == r["best"] and row == minimum:
            mark = "最优最省"
        elif row == minimum:
            mark = "达标最省"
        elif row == r["best"]:
            mark = "漏得最少"
        else:
            mark = "达标" if max(row["leaks"]) <= r["max_leaks"] else "未达标"
        rows.append([label + " · " + action, "、".join(map(str, row["leaks"])), str(sum(row["leaks"])), mark])

    labels = {"原盘": "原盘", "给同一人": "集中", "分给两人": "分穿"}
    for g in r["groups"]:
        line(labels.get(g["label"], "单件"), g["best"])
    if minimum and all(g["best"] != minimum for g in r["groups"]):
        line("省装", minimum)
    limit = r["max_leaks"]
    goal = f"每场最多漏 {limit} 只" if limit else "每场零漏"
    note = f"目标是{goal}。"
    if not minimum:
        note += "没有分法能每场达标。"
    if r["count"] == 1:
        note += "指定人选没有能穿这些装备的空位。"
    else:
        note += f"试了 {r['count']} 种分法，各类列一种。总漏相同先比最差一场，再比零漏次数、用掉几件。"
    if r["tied"] > 1:
        note += f"共 {r['tied']} 种并列最优，含不同穿戴顺序。"
    note += ("原装备不换，只看本路。波次种子 " + str(r["wave_seed"]) + "，战斗种子 " +
             "、".join(map(str, r["seeds"])) + "。")
    if any(u["auto"] for u in r["board"]):
        note += "未指定的格子按名单自动摆放。"
    return [_table("lane-gear-" + _digest(r), title, ["分法与新增装备", "每场漏怪", "合计", "结果"], rows, note)]


def _facing(result):
    arrows = {"RIGHT": "→", "DOWN": "↓", "LEFT": "←", "UP": "↑"}
    key = _digest(result)
    minimum, best = result["minimum"], result["best"]
    goal = "零漏" if not result["max_leaks"] else f"最多漏{result['max_leaks']}只"

    def action(case):
        return "、".join(f"{c['cell']}{c['name']}{arrows[c['after']]}" for c in case["changes"]) or "保持原方向"

    def row(label, case):
        return [label, action(case), _number(case["mean_leaks"], 2), str(case["worst"]),
                f"{case['held']}/{result['trials']}"]

    rows = []
    for group in result["by_count"]:
        count, choice = group["turned"], group["best"]
        label = f"转{count}人" if count else "原盘"
        rows.append(row(label, choice))
    if minimum and all(g["best"] != minimum for g in result["by_count"]):
        rows.append(row("最少改动", minimum))
    note = (f"达标指这一路每场{goal}。每档人数展示平均漏怪最少的方案。"
            f"共{result['count']}种朝向，波次种子{result['wave_seed']}，战斗种子从{result['seeds'][0]}开始。"
            "社区引擎试打，未算联防。" + _board_note(result))
    if any(u["auto"] for u in result["board"]):
        note += "未给位置的干员按名单自动摆放。"
    title = f"第{result['round_no']}轮 · {result['stage']} · 本路{goal}"
    picked = minimum or best
    message = ("最少改动" if minimum else "未全达标，平均漏怪最少") + " · " + action(picked)
    return [_table("facing-" + key, title, ["方案", "朝向", "平均漏怪", "最多漏怪", "达标场次"], rows, note),
            _component("turns-" + key, "lane_map", message, board=result["board"], tiles=result["tiles"],
                       turns={c["name"]: c["after"] for c in picked["changes"]})]


def _leak_review(review, key):
    detail = review["detail"]
    if not detail:
        return []
    panels = []
    if len(review["samples"]) > 1:
        rows = [[row["enemy"], str(row["goal"]), str(row["timeout"]), str(len(row["seeds"]))]
                for row in review["by_enemy"].values()]
        panels.append(_table("leak-kinds-" + key, f"原位 · {len(review['samples'])} 场合计",
                             ["漏怪", "到终点", "超时", "漏过几场"], rows,
                             "同一局可能漏多种敌人，场数不能相加。"))
    events = detail["events"]
    note = "时间为战斗秒。按最后一段我方实扣的血量估算还差几段，能否赶上要看出手时机。"
    if len(events) > 12:
        note += f"共漏 {len(events)} 只，表中只列最先和最后记下的各 6 只。"
        events = events[:6] + events[-6:]
    rows = []
    for event in events:
        last = event["last"]
        when = "超时" if event["cause"] == "timeout" else "到终点"
        hp = event["hp"]
        remaining = _number(hp, 1) if hp >= .1 else "<0.1"
        hit = f"{last['name']} {last['at']:.2f} 秒" if last else "未记到"
        gap = f"{last['equivalent']} 段" if last else "—"
        rows.append([event["enemy"], f"{event['at']:.2f} 秒{when}", remaining, hit, gap])
    panels.append(_table("leaks-" + key, f"原位 · 种子 {detail['seed']} · 漏了谁",
                         ["敌人", "漏怪时间", "剩余血量", "最后实扣", "还差"], rows, note))
    return panels


def _lane(result):
    original, best, board = result["original"], result["best"], result["board"]
    lookup = {u["name"]: u for u in board}
    move = best and best["move"]
    key = _digest(result)
    context = f"第 {result['round_no']} 回合 · {result['stage']}"
    def at(u):
        return f"({u['row']},{u['col']})"

    action = f"{move['name']}从 {at(lookup[move['name']])} 移到 {at(move)}" if move else "保留原位"
    runs = result["trials"]
    note = (_board_note(result) + f"社区引擎试打。波次种子 {result['wave_seed']}，战斗种子从 {result['seeds'][0]} 开始。"
            "只计本路漏怪，联防后扣血另算。")
    if any(u["auto"] for u in board):
        note += "未指定的位置按名单自动摆放。"
    if result["considered"]:
        note += f"含原位共 {result['count']} 种站位。"
        if result["tied"] > 1:
            other = "、".join(u["name"] + at(u) for u in result["examples"][1:4])
            note += f"{result['tied']} 种并列最优，{other}也能做到。"
    cases = [original, *([best] if best else [])]
    rows = []
    for p in cases:
        label = action if p["move"] else "原位"
        rows.append([label, f"{p['mean_leaks']:.2f}".rstrip("0").rstrip("."),
                     str(p["worst"]), f"{p['no_leak']} / {runs}"])
    panels = [_table("lane-" + key, context + " · 本路守线",
                     ["站位", "平均漏怪", "最多漏怪", "零漏场次"], rows, note)]
    if result["considered"]:
        panels.append(_component("lane-map-" + key, "lane_map", action, board=board,
                                 move=move, tiles=result["tiles"]))
    if "leak_review" in result:
        panels.extend(_leak_review(result["leak_review"], key))
    for p in cases:
        first = p["first_game"]
        events = first["exits"]
        if not events or (result["considered"] and not any(e["wait_dp"] for e in events)):
            continue
        detail = []
        for e in events:
            label = e["name"] + ("退场" if e["reason"] != "killed" else "")
            returned = f"{e['returned']:.2f}" if e["returned"] is not None else "未回场"
            detail.append([label, f"{e['left']:.2f}", f"{e['ready']:.2f}", f"{e['wait_dp']:.2f}", returned])
        which = "换位后" if p["move"] else "原位"
        title = f"{which} · 种子 {first['seed']} · 回场时间（战斗秒）"
        note = f"本路在 {first['seconds']:.2f} 秒结束。等费只计冷却结束后费用不够的时间。"
        panels.append(_table(f"lane-returns-{which}-{key}", title,
                             ["干员", "离场", "冷却结束", "等费时长", "回场"], detail, note))
    return panels


def _round_progress(r):
    n, bond, key = r["trials"], r["bond"], _digest(r)
    start = r["layers"].get(bond, 0)
    limit = f"最多漏 {r['max_leaks']} 只" if r["max_leaks"] else "零漏怪"
    goal = f"目标为下轮至少 {r['target']} 层。" if r["target"] is not None else ""
    title = f"第 {r['round_no']} 轮 · {bond}起始 {start} 层 · {limit}"
    note = f"{r['stage']}，波次种子 {r['wave_seed']}，无人联防。" + _board_note(r)
    if any(u["auto"] for p in r["plans"] for u in p["board"]):
        note += "未指定的格子按名单顺序自动摆放。"
    rows, phases = [], []
    for p in r["plans"]:
        s = p["samples"][0]
        label = p["label"] + ("" if s["active"] else "（未激活）")
        final = str(s["next"]) if s["life"] else "出局"
        phases.append([label, str(s["ready"]), f"+{s['battle']}", str(s["settled"]), str(s["temporary"]), final])
        if n == 1:
            status = "出局" if not s["life"] else "守住" if s["held"] else "漏怪超标"
            if r["target"] is not None and s["life"]:
                status += "，达标" if s["reached"] else f"，差{s['short']}层"
            rows.append([label, str(s["leaks"]), str(s["life"]), final, status])
        else:
            span = "均出局" if not p["alive"] else (str(p["min_next"]) if p["min_next"] == p["max_next"]
                    else f"{p['min_next']}～{p['max_next']}")
            row = [label, f"{p['mean_leaks']:.2f}", str(p["alive"]), span, str(p["held"])]
            if r["target"] is not None:
                row.append(str(p["both"]))
            rows.append(row)
    if n == 1:
        headers = ["上阵", "漏怪", "剩余生命", "下轮固定", "结果"]
    else:
        headers = ["上阵", "平均漏怪", "存活场数", "下轮固定", "守住场数"]
        if r["target"] is not None:
            headers.append("同时达标")
        note += f"各试 {n} 场，下轮只列未出局的范围。"
    note += goal
    return [_table("round-progress-" + key, title, headers, rows, note),
            _table("round-phases-" + key, f"{bond} · 战斗种子 {r['seed']} 的层数变化",
                   ["上阵", "开打前", "战中固定", "结算固定", "临时余额", "下轮固定"], phases,
                   "战中列为增量，结算已含战中和战后收益。临时层不直接计入下轮，以下次休整开始时的固定层数为准。")]


def _hidden_swaps(r):
    from .normal_defense import SEATS
    base, gate = r["baseline"], r["required"]
    by_person = {}
    for choice in r["choices"]:
        m = choice["move"]
        by_person.setdefault((m["side"], m["enter"]), choice)
    rows = [["原阵容", "不换", str(base["total"]), "—", str(base["missing"])]]
    for choice in list(by_person.values())[:7]:
        m = choice["move"]
        sub = (SEATS[m["side"]] + "队" if len(r["boards"]) > 1 else "") + m["enter"]
        rows.append([sub, m["cell"] + " " + m["out"], str(choice["total"]),
                     _number(choice["delta"], signed=True), str(choice["missing"])])
    extra = r.get("other_layers")
    note = f"联合终极至少 {gate['layers']} 层，还要打赢领袖且结算至少剩 {gate['life']} 血。"
    if extra is not None:
        note += f"已加上其他队友的 {extra} 层。"
    elif r["needs_other_total"]:
        note += "只算这一路，还差的层数要靠队友补。"
    note += f"共 {r['legal']} 种合法换法，"
    if by_person:
        note += "各替补只列层数最高的一种" + ("，表中列前七人。" if len(by_person)>7 else "。")
    else:
        note += "没有可用的替补位置。"
    if r["blocked"]:
        note += f"另有 {len(r['blocked'])} 种受地形限制。"
    if r["auto_stage"] or any(u["auto"] for board in r["boards"].values() for u in board):
        note += f"{r['stage']}，未指定的格子按自动摆位。"
    key = _digest(r)
    out = [_table("hidden-" + key, "第 14 轮 · 点准备时能计入多少层",
                  ["换上", "换下", "计入", "净增", "还差"], rows, note)]
    choice = next((v for v in r["choices"] if v["move"] == r["recommended"]), None)
    if choice:
        m = choice["move"]
        detail = []
        for k, change in choice["changes"].items():
            prior = base["after"][k]["active"]
            for name, diff in change["delta"].items():
                label = (SEATS[k] + "队" if len(r["boards"]) > 1 else "") + name
                detail.append([label, str(prior.get(name, 0)), str(change["active"].get(name, 0)),
                               _number(diff, signed=True), _number(change["ready_gain"].get(name, 0), signed=True)])
        if detail:
            out.append(_table("hidden-delta-" + key, f"{m['enter']}换下{m['out']} · 哪些层数变了",
                              ["盟约", "原计入", "改后", "净增", "其中准备时"], detail[:8],
                              "准备时增加的层数已计入改后数值。装备随原干员回手。这张表只算开战层数。" +
                              ("这里只列前八条变化。" if len(detail)>8 else "")))
    return out


def _assault_chain(r):
    from .normal_defense import SEATS
    first, key = r["encounters"][0], _digest(r)
    gate = first["required"]
    seed = r["trials"] > 1
    columns = ["方案和种子" if seed else "方案"]
    start, end = [], []

    def pairs(scene):
        return " / ".join("".join(SEATS[k] for k in p) for p in scene["pairs"])

    for p in first["plans"]:
        for g in p["samples"]:
            head = [f"{p['label']} #{g['seed']}" if seed else p["label"]]
            if not g["won"]:
                outcome = "未击杀"
            elif p["missing_layers"]:
                outcome = f"差{p['missing_layers']}层" + ("且血少" if g["life"] < gate["life"] else "")
            elif not g["hidden"]:
                outcome = "余血不足"
            else:
                outcome = "进隐藏"
            start.append([*head, str(p["eligible_layers"]), outcome, str(g["life"]), _number(g["hp"])])
            for follow in g["followups"]:
                sample = follow["sample"]
                remaining = "打穿" if follow["cleared"] else "<1" if sample["hp"] < 1 else _number(sample["hp"])
                end.append([*head, follow["boss"].removeprefix("假想敌："), pairs(follow),
                            f"{follow['team_lp']}→{sample['life']}", remaining])
    note = (f"{first['stage']}，{'抽配样例' if r['auto_pairs'] else '已知分场'} {pairs(first)}。"
            f"开战{'假设' if r['default_lp'] else ''}共 {r['team_lp']} 血。进隐藏要开战激活至少 {gate['layers']} 层，"
            f"打赢后至少剩 {gate['life']} 血。未进隐藏的场次停在第 14 轮。")
    if any(u["auto"] for p in first["plans"] for team in p["boards"].values() for u in team):
        note += "未写位置的干员自动摆放。"
    note += _board_note(r) + f"社区引擎试打，波次种子 {r['wave_seed']}，战斗从种子 {r['seed']} 开始。"
    tables = [_table("chain-start-"+key, f"第 14 轮 · {first['boss']}",
                     [*columns, "激活层数", "结果", "队伍余血", "领袖余血"], start, note)]
    if end:
        tables.append(_table("chain-finish-"+key, "第 15 轮 · 从上轮余血接着打",
                             [*columns, "核心", "分场", "队伍生命", "核心余血"], end,
                             "每种核心都接在同一首战条件后，分场重新抽取，先左后右。"
                             "沿用战后层数和休整效果，不换人、不改技能和装备，不再买牌或选奖励。"))
    return tables


def _pairing_review(r):
    from .normal_defense import SEATS
    summary, first = r["pair_review"], r["encounters"][0]
    key = _digest(r)
    size, gate = summary["size"], first.get("required")
    group_title = {2:"左、右", 3:"落单", 4:"甲的搭档"}[size]
    title = f"第 {r['round_no']} 轮 · {first['boss']} · {summary['orders']} 种排法"
    note = f"{first['stage']}，开战{'假设' if r['default_lp'] else ''}共 {r['team_lp']} 血。"
    note += f"每种排法试 {r['trials']} 次。分数是打过的场数占比，不能当成官服胜率。"
    if gate:
        note += f"进隐藏要开战激活至少 {gate['layers']} 层，打赢后至少剩 {gate['life']} 血。"
    else:
        note += "第 15 轮重新抽配。"
    if any(u["auto"] for p in first["plans"] for team in p["boards"].values() for u in team):
        note += "未写位置的干员自动摆放。"
    def names(pair):
        return "".join(SEATS[k] for k in pair)

    headings = ["方案", group_title, "击杀"] + (["进隐藏"] if gate else []) + ["队伍余血", "领袖最多剩血"]
    rows, details = [], []
    for plan, original in zip(summary["plans"], first["plans"], strict=True):
        label = plan["label"]
        for group, part in plan["groups"].items():
            total = part["total"]
            life = "–".join(dict.fromkeys(map(str, part["life"])))
            hidden = [f"{part['unlocks']}/{total}"] if gate else []
            rows.append([label, names(group), f"{part['wins']}/{total}", *hidden, life, _number(part["max_hp_left"])])
        if gate:
            note += f"{label}开战激活 {original['eligible_layers']} 层。"
        games = []
        for g in plan["games"]:
            order = " / ".join(map(names, g["pairs"]))
            outcome = "未击杀" if not g["won"] else "进隐藏" if g.get("hidden") else "击杀"
            seed = [str(g["seed"])] if r["trials"] > 1 else []
            games.append([order, *seed, outcome, " / ".join(map(str, g["loss"])), str(g["overtime"]),
                          str(g["life"]), _number(g["hp"])])
        columns = ["分场"] + (["种子"] if r["trials"] > 1 else []) + ["结果", "场内扣血", "加时扣血", "队伍余血", "领袖余血"]
        for start in range(0, len(games), 12):
            suffix = f" · {start+1}–{start+12}" if len(games) > 12 else ""
            details.append(_table(f"pair-games-{key}-{len(details)}", f"{label} · 分场结果{suffix}",
                                  columns, games[start:start+12],
                                  "每场先左后右，斜杠分场。场内扣血按分场顺序列，加时全队只扣一次。"))
    note += _board_note(r)
    note += f"社区引擎试打，波次种子 {r['wave_seed']}，战斗从种子 {r['seed']} 开始。"
    return [_table("pair-review-" + key, title, headings, rows, note), *details]


def _coop_assault(r):
    if "chain" in r:
        return _assault_chain(r)
    if "pair_review" in r:
        return _pairing_review(r)
    from .normal_defense import SEATS
    scenes = r["encounters"]
    first = scenes[0]
    key = _digest(r)
    n = r["trials"]
    pairs = ["".join(SEATS[k] for k in pair) for pair in first["pairs"]]
    title = f"第 {r['round_no']} 轮 · " + ("六种隐秘核心" if len(scenes) > 1 else first["boss"])
    note = f"{first['stage']}，" + ("抽配样例" if r["auto_pairs"] else "按给定配对") + "、".join(pairs)
    note += f"，先左后右。开战{'假设' if r['default_lp'] else ''}共 {r['team_lp']} 血。"
    if any(u["auto"] for p in first["plans"] for group in p["boards"].values() for u in group):
        note += "没写位置的干员自动摆放。"
    note += _board_note(r)
    if any(any(p.get("hands", {}).values()) for p in first["plans"]):
        note += "手牌已按各方案计入相关盟约。"
    note += f"社区引擎试打，波次种子 {r['wave_seed']}，战斗从种子 {r['seed']} 开始。"
    rows, ledger, gates, damage = [], [], [], []
    for scene in scenes:
        for plan in scene["plans"]:
            label = plan["label"]
            if len(scenes) > 1:
                label = scene["boss"].removeprefix("假想敌：") + (" · " + label if len(scene["plans"]) > 1 else "")
            games = plan["samples"]
            if n == 1:
                g = games[0]
                outcome = "未击杀" if not g["won"] else "进隐藏" if g.get("hidden") else "击杀"
                rows.append([label, outcome, _number(g["real_s"], 2), _number(g["hp"]), str(g["life"])])
            else:
                rows.append([label, f"{plan['wins']}/{n}", _number(sum(g["hp"] for g in games) / n),
                             _number(sum(g["life"] for g in games) / n, 1),
                             _number(sum(g["overtime"] for g in games) / n, 1)])
            if len(scenes) == 1:
                def average(values):
                    return _number(sum(values) / n, int(n > 1))
                ledger.append([label, *[average(g["fields"][i]["loss"] for g in games) for i in range(len(pairs))],
                               average(g["overtime"] for g in games), average(g["life"] for g in games)])
                if len(pairs) == 2:
                    damage.append([label, *[average(g["fields"][i]["damage"] for g in games) for i in range(2)],
                                   average(g["damage"] for g in games), average(g["unassigned"] for g in games)])
                if "required" in scene:
                    gates.append([label, str(plan["eligible_layers"]), str(plan["missing_layers"]),
                                  str(sum(g["won"] and g["life"] >= scene["required"]["life"] for g in games)),
                                  f"{plan['unlocks']}/{n}"])
    headers = (["方案", "结果", "结算现实秒", "领袖余血", "队伍余血"] if n == 1 else
               ["方案", "击杀场次", "平均领袖余血", "平均队伍余血", "平均加时扣血"])
    if len(scenes) > 1:
        headers[0] = "领袖" if len(first["plans"]) == 1 else "领袖和方案"
    else:
        note += f"领袖起始血量 {_number(first['max_hp'])}。"
    out = [_table("assault-" + key, title, headers, rows, note)]
    if ledger:
        out.append(_table("assault-life-" + key, ("平均" if n > 1 else "") + "队伍扣血",
                          ["方案", *[pair + "场" for pair in pairs], "加时", "剩余"], ledger,
                          "各场含漏怪和领袖效果。倒计时 120 现实秒，之后每满一秒再扣 1 血。"))
    if damage:
        out.append(_table("assault-damage-" + key, ("平均" if n > 1 else "") + "领袖实际掉血",
                          ["方案", *[pair + "场" for pair in pairs], "合计", "其中未归属"], damage,
                          "两场共用一条血。未归属部分已计入合计，无法分到某位队友名下。各列分别取整显示。" if n == 1 else
                          "两场共用一条血。未归属部分已计入合计，无法分到某位队友名下。"))
    if gates:
        gate = first["required"]
        out.append(_table("assault-gate-" + key, "能否进入隐秘核心",
                          ["方案", "计入层数", "还差几层", "胜且够血", "进隐藏"], gates,
                          f"准备结束时已激活的盟约合计至少 {gate['layers']} 层，击杀后至少剩 {gate['life']} 血。后两列按场数算。"))
    return out


def _party_defense(result):
    from .normal_defense import SEATS
    n = result["trials"]
    seats = [k for k in SEATS if k in result["life"]]
    title = f"第 {result['round_no']} 轮 · {result['stage']} · {len(seats)} 人联防"
    note = "社区引擎样例。" + _board_note(result)
    if any(u["auto"] for p in result["plans"] for group in p["boards"].values() for u in group):
        note += "未指定位置的干员自动摆放。"
    note += f"波次种子 {result['wave_seed']}，战斗起始种子 {result['seed']}。每人最多扣 {result['cap']} 血。"
    key = _digest(result)
    rows, details = [], []
    many = len(result["plans"]) > 1
    for plan in result["plans"]:
        games = plan["samples"]
        if n > 1:
            rows.append([plan["label"], str(sum(bool(g["helpers"]) for g in games)), str(plan["rescued_all"]),
                         str(plan["no_loss"]), str(plan["all_alive"])])
            for k in seats:
                details.append([plan["label"], SEATS[k], str(result["life"][k]), str(plan["helped"][k]),
                                f"{plan['mean_loss'][k]:.2f}", str(plan["survived"][k])])
            continue
        g = games[0]
        helpers = g["helpers"]
        for k in seats:
            unit = g[k]
            if k in helpers:
                role = "独守" if len(helpers) == 1 else ("右侧先接" if k == helpers[0] else "左侧接应")
            elif k in g["candidates"]:
                role = "未入选" if helpers else "完美"
            else:
                role = "队友帮守" if helpers and unit["leaks"] else "未联防"
            origin = str(g["by_source"][k]) if k in (g["by_source"] or {}) else "—"
            lp = f"{result['life'][k]} → {unit['remaining']}" if unit["remaining"] else f"{result['life'][k]} → 出局"
            prefix = ([plan["label"]] if many else []) + [SEATS[k]]
            rows.append([*prefix, str(unit["leaks"]), role, origin, str(unit["loss"]), lp])
            if len(g["candidates"]) > 1 and helpers and k in g["candidates"]:
                c = g["candidates"][k]
                details.append([*prefix, str(c["units"]), "有" if c["active"] else "无", str(c["standing"]),
                                str(c["layers"]), role])
    if n > 1:
        return [_table("party-defense-" + key, title, ["方案", "触发联防", "联防全拦", "全员无损", "全员存活"],
                       rows, f"每组试 {n} 场，表中均为场数。联防全拦只计触发联防的场次。" + note),
                _table("party-sides-" + key, "各路存活和扣血", ["方案", "队", "开局生命", "帮守场次", "平均扣血", "存活场次"],
                       details, "存活按结算后还有生命计算。本路漏怪即使被队友全拦，也会断完美连胜。")]
    heads = (["方案"] if many else []) + ["队"]
    out = [_table("party-defense-" + key, title, [*heads, "本路漏怪", "联防", "仍漏", "扣血", "生命变化"], rows,
                  "仍漏按敌人原来来自哪一路计数。横线表示本路没有漏怪要联防，或没有触发联防。" + note)]
    if details:
        out.append(_table("party-helpers-" + key, "完美的队伍里，谁去帮守？",
                          [*heads, "上场", "开约", "站立", "层数", "联防"], details,
                          "先比上场人数、是否开约、站立人数、座次，选前两队。再排谁先接怪，这时才在站立人数前比已开盟约的总层数。开约和层数的优先级沿用社区引擎假设。"))
    return out


def _defense(result):
    tables = _guard_results(result)
    if "continue_to" not in result:
        return tables
    from .normal_defense import SEATS

    rows, gate = [], None
    title = result["continue_to"]
    for p in result["plans"]:
        for s in p["samples"]:
            label = p["label"] + (f" #{s['seed']}" if result["trials"] > 1 else "")
            g = s["assault"]
            if g is None:
                rows.append([label, "全员出局", "0", "—", "未开战"])
                continue
            title = g["boss"].removeprefix("假想敌：")
            gate = g["required"]
            order = " / ".join("".join(SEATS[k] for k in pair) for pair in g["pairs"])
            last = g["sample"]
            remaining = "<1" if last["hp"] < 1 else _number(last["hp"])
            outcome = "进隐藏" if last["hidden"] else "击杀" if last["won"] else "剩" + remaining
            rows.append([label, order, f"{g['team_lp']}→{last['life']}", str(g["eligible_layers"]), outcome])
    note = "第 13 轮出局的队伍不再上场。存活队伍合并余血，保留站位、装备和技能。"
    if gate:
        note += ("按指定分场，出局后保留完整搭档。" if result["pairs"] else "按每局种子抽配。")
        note += f"分场先左后右。进隐藏要开战激活至少 {gate['layers']} 层，击杀后至少剩 {gate['life']} 血。"
    cols = ["方案和种子" if result["trials"] > 1 else "方案", "分场", "队伍生命", "激活层数", "领袖战结果"]
    return tables + [_table("defense-boss-" + _digest(result), f"第 14 轮 · 接着打{title}", cols, rows, note)]


def _guard_results(result):
    if len(result["life"]) > 2:
        return _party_defense(result)
    rows = []
    trials, life = result["trials"], result["life"]
    for plan in result["plans"]:
        games = plan["samples"]
        if trials == 1:
            g = games[0]
            a, b = g["a"], g["b"]
            helper = {"a": "甲", "b": "乙"}.get(g["helper"])
            rescue = f"{helper}救，过{g['through']}只" if helper else "未触发"
            rows.append([plan["label"], f"{a['leaks']} / {b['leaks']}", rescue,
                         f"{a['loss']} / {b['loss']}", f"{a['remaining']} / {b['remaining']}"])
        else:
            loss = plan["mean_loss"]
            rows.append([plan["label"], str(sum(g["helper"] is not None for g in games)),
                         f"{loss['a']:.2f} / {loss['b']:.2f}", str(plan["no_loss"]), str(plan["both_alive"])])
    headers = (["方案", "本路漏怪", "联防", "结算扣血", "剩余生命"] if trials == 1 else
               ["方案", "触发联防", "平均扣血", "都不扣血", "都存活"])
    note = (f"两路按甲 / 乙排列。本轮开始时生命 {life['a']} / {life['b']}，每人本轮最多扣 {result['cap']} 点。"
            "本路漏怪，即使联防全拦也会断完美连胜。")
    if trials > 1:
        note += f"每组试打 {trials} 场，除平均扣血外均为场数。"
    auto = any(u["auto"] for p in result["plans"] for group in p["boards"].values() for u in group)
    note += _board_note(result)
    note += ("按名单自动摆位。" if auto else "") + f"社区引擎样例，波次种子 {result['wave_seed']}，战斗起始种子 {result['seed']}。"
    title = f"第 {result['round_no']} 回合 · {result['stage']} · 双人联防"
    return [_table("normal-defense-" + _digest(result), title, headers, rows, note)]


def _pair_lineups(r):
    rows = []
    def add(label, option):
        if not option["feasible"]:
            rows.append([label, "—", "—", "无法同开"])
            return
        def recruits(k):
            team = option[k]
            return ("、".join(team["buy"]) + f"（{team['cost']}）") if team["buy"] else "不用补"
        rows.append([label, recruits("a"), recruits("b"), str(option["cost"])])
    if not r["compare"] or len(r["compare"]) > 1 and r["best"]["feasible"]:
        add("推荐分法" if r["best"]["feasible"] else "现有条件", r["best"])
    for case in r["compare"]:
        for k, who in (("a","甲拿"), ("b","乙拿"), ("neither","都不拿")):
            add(who + case["name"], case[k])
    note = r.get("reason", "") + "各行独立比较，括号内为各自买价。只限约定的名字不能同时新买。先少占空位，再比总买价。未计刷新。"
    return [_table("pair-lineups-" + _digest(r), r["ban_code"] + " · 两队如何分配补员",
                   ["分法", "甲队补谁", "乙队补谁", "总买价"], rows, note)]


def _roster_coverage(result):
    r, pct = result, display_probability
    best = pct(r["best"]["probability"])
    note = f"开局前按联合终极 {r['total']:,} 种等权禁用，{r['level']} 本常驻商店。只看入池，未计刷新和实战。"
    if r["mode"] == "整队":
        selected = r["chosen"]
        exclusive = {row["index"]:row["draws"] for row in r["unique_coverage"]}
        rows = [[f"第 {i} 队",str(len(r["rosters"][i-1])),pct(r["individual"][i-1]["probability"]),
                 f"{exclusive[i]:,}" if i in selected else "—"]
                for i in sorted(range(1,len(r["rosters"])+1),key=lambda i:i not in selected)]
        title = f"备队 · 至少一队全员留池 {best}"
        headers = ["顺序","人数","单队全留","仅此队能齐的局数"]
        note += "最后一列只比较入选的队伍，破折号表示未入选。"
    else:
        title = f"替补 · 全员留池从 {pct(r['base']['probability'])} 到 {best}"
        headers = ["补谁","谁缺席","能挽回的局数","示例局"]
        rows = [[row["add"], row["drop"], f"{row['draws']:,}", row["example"]] for row in r["swaps"]]
        if not rows:
            return []
        note += f"一局最多换一人，合计多 {r['extra']['draws']:,} 局，已扣除重叠。"
        if r["thresholds"]:
            note += "保留" + "、".join(f"{k}{v}人档" for k,v in r["thresholds"].items()) + "。"
    return [_table("coverage-" + _digest(r), title, headers, rows, note)]


def _beacon_gift(result):
    if result.get("reason"):
        return []
    bonds = result["covenants"]
    title = "信标 · " + ("精锐" if result["elite"] else "") + result["carrier"] + "送给谁"
    rows = [[t["name"], *(str(t["counts"][k]) for k in bonds), str(t["score"]),
             display_probability(t["probability"])] for t in result["teams"]]
    note = "按装备时的人数相加，同分均分。选定的队友仍在场时，换回原阵容也会照常送达。"
    if set(bonds) & {"远见","奇迹","投资人"}:
        note += "远见、奇迹和投资人还计手牌，同名只算一次。"
    if result.get("after_elimination"):
        later = result["after_elimination"]
        note += "按社区引擎假设，" + "、".join(later["eliminated"]) + "淘汰后"
        note += ("无人接收。" if later["missed"] else "，" + "、".join(
            k + "收件 " + display_probability(v) for k,v in later["probability"].items() if v) + "。")
    out = [_table("beacon-" + _digest(result), title, ["队友", *bonds, "合计", "被选中"], rows, note)]
    change = result.get("adjust")
    if change and change["moves"]:
        choices = [[m["team"], m["drop"] or "—", m["add"] or "—", str(m["score"])] for m in change["moves"][:5]]
        total = change["count"]
        summary = f"装备前让{result['want']}被选中的机会从 {display_probability(change['before'])} 提到 {display_probability(change['best'])}。"
        if total > len(choices):
            summary += f"共 {total} 种，列出 {len(choices)} 种。"
        summary += "每行单独选一种，须有合法落点。按社区引擎原生盟约估算。"
        out.append(_table("beacon-move-" + _digest(result), "装备前怎么换", ["队友","撤回","上场","调整后合计"], choices, summary))
    return out


def _reward_buys(r):
    key = "reward-buys-" + _digest(r)
    best = r["best"]
    notes = list(r["reasons"])
    rows = []
    def condition(alt):
        parts = []
        if alt["extra_slots"]:
            parts.append(f"多腾 {alt['extra_slots']} 格手牌")
        if alt["extra_money"]:
            parts.append(f"补 {alt['extra_money']} 块")
        return "、".join(parts)

    if not best and r["alternatives"]:
        alt = r["alternatives"][0]
        best = alt["plan"]
        title = "还不能拿齐 · 先" + condition(alt)
        notes.append(f"满足条件后还要花 {best['cost']} 块。")
    elif best:
        title = f"拿齐共花 {best['cost']} 块"
        if best["balance"] is not None:
            title += f" · 剩 {best['balance']} 块"
    else:
        title = "只靠眼前两排拿不齐"
    if best:
        headers = ["顺序", "操作", "这步花费", "手牌还空"]
        for i,s in enumerate(best["steps"],1):
            action = ("免费领" if s["action"]=="领取" else "买") + s["name"]
            if r["shop"].count(s["name"])>1 and s["action"]=="买入":
                action += f"（第{s['slot']}张）"
            if s["merge"]:
                action += "，升精"
            rows.append([str(i),action,f"{s['price']} 块",f"{s['free']} 格"])
        if best["pending"]:
            reminder = "手牌已满，想领要先腾格。" if not best["free"] else ""
            notes.append(f"还有 {best['pending']} 轮奖励待领，本次休整结束会过期。"+reminder)
        if best["gifts"]:
            notes.append("、".join(best["gifts"])+"还会发物品，请留装备格。")
    else:
        headers = ["目标", "还要拿", "商店可买", "奖励可选"]
        rows = [[n,str(count),str(r["shop"].count(n)),"有" if n in r["reward"] else "无"]
                for n,count in r["need"].items()]
    for alt in r["alternatives"]:
        if alt["plan"] != best:
            notes.append(condition(alt)+f"，可以花 {alt['plan']['cost']} 块拿齐。")
    if r["keep_slots"]:
        notes.append(f"拿完要留至少 {r['keep_slots']} 格手牌。")
    tables = [_table(key,title,headers,rows,"".join(notes))]
    if r["best"]:
        def amount(row):
            return f"{row['cost']} 块" if row["possible"] else "行不通"
        options = [[p["name"],amount(a),amount(p),p["first"] if p["possible"] else "—"]
                   for p,a in zip(r["picks"],r["first"])]
        tables.append(_table(key+"-pick","选谁免费领 · 拿齐的总花费",["奖励","立刻领","顺序不限","最省首步"],options,
                             "只用眼前的牌。可以先点稍后，再买商店的牌。新奖励排在后面，未计入目标。"))
    return tables


def _reward_chain(result):
    rows = []
    for plan in result["options"]:
        cost = str(plan["pay_now"])
        if plan["max_cost"] is None:
            cost = (str(result["buy_price"]) + "＋" if result["buy_price"] else "") + "升本费"
        elif plan["pay_now"] != plan["max_cost"]:
            cost += f" 或 {plan['max_cost']}"
        tier = f"{plan['reward_tier']} 阶" if plan["reward_tier"] else "无"
        rows.append([plan["choice"], plan["action"], cost, tier, display_probability(plan["probability"])])
    note = f"{result['level']} 本。"
    if result["offer"]:
        note += "升本不换掉眼前三张。"
    note += "奖励按剩余份数抽，同一排不重名。拿到任一目标就停。"
    note += result.get("limit", "") + "按社区引擎估算，不计额外奖励。"
    goals = list(result["targets"])
    title = "晋升连锁 · 追" + ("或".join(goals) if len(goals) <= 3 else f"{goals[0]}等{len(goals)}人中的一位")
    return [_table("reward-chain-" + _digest(result), title,
                   ["点谁", "操作顺序", "总花费", "下次奖励", "拿到目标"], rows, note)]


def _cash_items(r):
    def pct(value):
        return display_probability(value["probability"])

    key = _digest(r)
    if r.get("payout_only"):
        rows = [[str(row["amount"]), *(pct(row[k]["at_least"]) for k in ("split", "merged"))]
                for row in r["rows"] if row["amount"] > 2]
        return [_table("cash-payout-" + key, "开罐总额达到门槛的概率",
                       ["至少几块", "先开再拿", "合金再开"], rows,
                       "两种都至少出 2 块。分开须在拿第二只前先开第一只。按社区引擎估算，普通罐独立均匀出 1 至 6 块，金罐均匀出 2 至 12 块。"
                       "只算开出的金额，未扣拿罐成本。")]
    best = r["best"]
    two = r["next_spend"] is not None

    def cells(row):
        return [pct(row["now"])] + ([pct(row["both"])] if two else [])

    headers = ["本轮付得起"] + (["两轮都够"] if two else [])
    note = f"当前有 {r['budget']} 块，本轮还要付 {r['spend']} 块。"
    if two:
        note += f"下轮另领 {r['next_income']} 块，未计手中道具，需付 {r['next_spend']} 块。"
        note += "余钱清零。" if r["economy"] == "普通" else "按利滚利一直生效。"
        if r["round_no"] == 14:
            note += "下轮以进入隐藏为前提。"
    if r["compare"]:
        table = [["看结果再决定", *cells(best)]]
        for route, label in zip(r["compare"], ("不拿第二只","先开再拿","合金再开")):
            table.append([label, *(["拿不到"]*len(headers) if "unavailable" in route else cells(route))])
        cost = f"要 {r['second_price']} 块" if r["second_price"] else "免费"
        note += f"第二只{cost}。后两行都要拿第二只，中途付不起也算失败。"
        if r["occupied"] + len(r["items"]) + len(r["passbooks"]) == 5:
            note += "装备区已满，得先腾一格才能拿第二只。"
        title = "第二只储蓄罐要不要拿"
    else:
        table = [[best["first"], *cells(best)]]
        table.extend([c["first"], *cells(c)] for c in r["first_options"] if c["first"] != best["first"])
        title = "先用哪件经济道具"
    note += "假设干员有空装备位。"
    out = [_table("cash-" + key, f"第 {r['round_no']} 轮 · " + title, ["安排",*headers],table,note)]
    if "outcomes" in best:
        rows = []
        for p in best["outcomes"]:
            amount = str(p["min"]) if p["min"] == p["max"] else f"{p['min']}至{p['max']}"
            rows.append([amount, " → ".join(p["steps"]), pct(p["both"])])
        out.append(_table("cash-roll-" + key, " → ".join(best["steps"]),
                          ["开出几块","接下来怎么做",headers[-1]], rows,
                          "按开出的金额看对应一行。后面还要开罐时，成功率已计入下一次随机结果。"))
    elif len(best["steps"]) > 1:
        out[0]["note"] += "顺序为" + " → ".join(best["steps"]) + "。"
    return out


def _refresh_income(result):
    key, plans = _digest(result), result["plans"]
    def fmt(x):
        return f"{x:.2f}".rstrip("0").rstrip(".")

    title = f"第 {result['start']} 至 {result['end']} 轮 · 每轮平均"
    if result["start"] == result["end"]:
        title = f"第 {result['start']} 轮 · 刷店预算"
    heads = ["安排", "现金", "手刷次数", "省下的钱", "等价经济"]
    rows = [[p["label"], *[fmt(p["mean"][k]) for k in ("cash","rolls","saved","equivalent")]] for p in plans]
    note = "按社区引擎估算。等价经济为基础现金加本轮用掉的免费刷新，每次省 1 块。只有现金能买人。"
    if any(row["limit"] is None for p in plans for row in p["rows"]):
        note += "刷完指忽略时间，刷到免费次数和可用的钱都用完。"
    panels = [_table("income-" + key, title, heads, rows, note)]
    for i,p in enumerate(plans):
        detail = [[str(r["round_no"]), str(r["grant"]), fmt(r["paid"]), fmt(r["saved"]), fmt(r["carried"])]
                  for r in p["rows"]]
        if len(detail) > 1 and "total" in p:
            detail.append(["合计", str(sum(r["grant"] for r in p["rows"])), fmt(p["total"]["paid"]),
                           fmt(p["total"]["saved"]), fmt(p["remaining"])])
        panels.append(_table(f"income-{key}-{i}", p["label"] + " · 预期刷新次数",
                             ["轮次","开局新领","付费刷","免费刷","留到下轮"], detail,
                             "新领不含上轮结余和手刷时触发的奇迹。先用免费次数，再花钱。合计行最后一列只列期末余次。"))
    if result["start"] != result["end"] and all("total" in p and "remaining" in p for p in plans):
        title = f"第 {result['start']} 至 {result['end']} 轮 · 刷新收支"
        heads = ["安排", "平均每轮省", "合计省", "期末余次", "合计付费刷"]
        rows = [[p["label"], fmt(p["mean"]["saved"]), fmt(p["total"]["saved"]),
                 fmt(p["remaining"]), fmt(p["total"]["paid"])] for p in plans]
        note = (f"按社区引擎估算，区间基础收入共 {fmt(plans[0]['total']['cash'])} 块。"
                "用掉一次免费刷新省 1 块，期末余次不计入节省额。免费次数不能抵买价。")
        panels.append(_table("income-" + key + "-total", title, heads, rows, note))
    return panels


def _manual_rolls(n, cost):
    return f"刷{n}次付{cost}块" if cost else f"免费刷{n}次"


def _round_rewards(result):
    key = _digest(result)
    panels = []
    if result["settlements"]:
        rows = [[str(x["battle"]), x["enemy"], x["payee"], str(x["credit"]),
                 f'0至{x["possible"]}' if x["possible"] else str(x["mine"])]
                for x in result["settlements"]]
        first = result["settlements"][0]
        subject = first["enemy"] if len({s["picked"] for s in result["settlements"]}) == 1 else "悬赏"
        panels.append(_table("bounty-" + _digest(rows), subject + " · 击倒后下一轮领", ["战斗轮", "悬赏", "击倒者", "结算轮", "自己领"], rows,
                             "每次轮选只拿一张。队友击倒归队友，未击倒没有赏金。"))
    if len(result["timeline"]) > 3 or result["deferred"] or not result["events"]:
        rows = [[str(t["round_no"]), str(t["base"]), str(t["cumulative_base"]),
                 {3: "两场悬赏", 9: "单场悬赏", 11: "机变轮选", 14: "领袖战", 15: "隐藏轮"}.get(t["round_no"], "—")]
                for t in result["timeline"]]
        title = "老鲤 · 得闲饮茶" if result["deferred"] else "联合终极 · 基础收入"
        headers = ["轮次", "本轮到账", "累计发放", "节点"]
        if result["settlements"]:
            def span(lo, hi):
                return str(lo) if lo == hi else f"{lo}至{hi}"
            title = "逐轮到账 · 含本人悬赏"
            headers = ["轮次", "基础", "本轮到账", "累计发放"]
            rows = [[str(t["round_no"]), str(t["base"]), span(t["minimum"], t["maximum"]),
                     span(t["cumulative_min"], t["cumulative_max"])] for t in result["timeline"]]
        panels.append(_table("income-by-round-" + _digest([title,rows]), title, headers, rows,
                             "累计从第1轮算起，未扣花费。普通余钱离开休整就清空。第15轮须已进入隐藏。"))
    if not result["settlements"]:
        for event in result["events"]:
            if event.get("shop_tier_screens"):
                screens, slots = event["observed"]["shop"], event["shop_total_slots"]
                rows = [[tier, str(n), str(event["shop_tier_slots"][tier])]
                        for tier, n in event["shop_tier_screens"].items()]
                panels.append(_table("draft-tiers-" + key, "机密商店 · 不同阶的展示记录",
                                     ["装备阶数", "出现局数", "展示件数"], rows,
                                     f"{result['sample_size']}局见到{screens}次商店，共{slots}格。同一局可见多个阶。展示不等于拿到。"))
            if event["round_no"] == 3 and event.get("tiers"):
                rows = [[str(n) for n in d["counts"]] + [str(d["times"])] for d in event["screens"]]
                panels.append(_table("bounty-mix-" + key, "第三轮 · 每屏六选的面额分布",
                                     ["1块几张", "2块几张", "3块几张", "实见局数"], rows,
                                     "规程初版联合终极15局记录。每人轮选一张，局数不能当成抽取权重。"))
                rows = [[c, str(t["card_types"]), str(t["observed_types"]), str(t["slots"])]
                        for c, t in event["tiers"].items()]
                panels.append(_table("bounty-cards-" + key, "两场悬赏 · 不同敌人和展示次数",
                                     ["每次击倒", "同类卡面", "实见种数", "合计展示"], rows,
                                     "卡面数含未在这15局出现的同类悬赏。合计展示按15屏共90张计。"))
    # Several conditional probes can share a payment round. Include only the
    # tables chosen for this answer and retain the others in the appendix.
    return [dict(item, plan_group=item["id"]) for item in panels]


def _round_budget(result):
    key = _digest(result)
    if result.get("alternatives"):
        rows = []
        for branch in result["alternatives"]:
            g = branch["option"]
            label = g["label"] + (" " + display_probability(g["probability"]) if g.get("probability") is not None else "")
            if branch["feasible"]:
                rows.append([label, str(branch["spend_now"]), str(branch["extra_rolls"]), "可行"])
            else:
                error = branch["failure"]
                gap = f"差{error['gap']}" if "gap" in error else "受限"
                rows.append([label, "—", "—", f"{error['round_no']}轮{gap}"])
        safe = result.get("guarantee")
        if safe:
            rows.append(["不赌结果", str(safe["spend_now"]) if safe["feasible"] else "—",
                         str(safe["extra_rolls"]) if safe["feasible"] else "—", "可行" if safe["feasible"] else "无保底"])
        note = "各行按已知该项计算。手刷上限已含付费和免费。先扣免费，留免时不能花钱刷。"
        if fixed := result.get("required_rolls_now"):
            note = f"本轮已按手刷{fixed}次计算，表里是还能加刷的次数。" + note
        if safe:
            note += "结果揭晓前看最后一行。"
        return [_table("round-options-" + key, f"第{result['reward_round']}轮{result['kind']}奖励",
                       ["结果", "现在另花", "另刷排数", "必付"], rows, note)]
    if not result.get("plan"):
        return []

    def ledger(route, title, tag):
        rows = []
        for s in route:
            actions = []
            if s["due"]:
                actions.append(f"先付{s['due']}")
            if s["late"]:
                actions.append(f"领{s['late']}")
            if s.get("before") != s.get("after"):
                actions.append(f"升{s['after']}本花{s['upgrade']}")
            if s["rolls"]:
                actions.append(_manual_rolls(s["rolls"], s["refresh_cost"]))
            if s["spend"]:
                actions.append(f"另付{s['spend']}块")
            if s["optional"]:
                actions.append(f"另花{s['optional']}块")
            if s.get("reserve"):
                actions.append(f"至少留{s['reserve']}块")
            rows.append([str(s["round_no"]), str(s["opening"]), "、".join(actions) or "不花钱",
                         str(s["closing"]), str(s["free_left"])])
        note = {"普通": "余钱过轮清零。", "利滚利": "余钱过轮保留，满五多一。", "只结转": "题设余钱保留，无利息。"}
        return _table("round-" + tag + "-" + key, title, ["轮次", "起手", "动作", "余钱", "剩余免费刷"], rows,
                      note[result["economy"]] + "免费次数可以留到下轮。")
    out = [ledger(result["plan"], "只做已定的操作", "base")]
    has_rolls = any(step["rolls"] or step["free_start"] for step in result["plan"])
    if "roll_plan" in result and has_rolls:
        out.append(ledger(result["roll_plan"], f"本轮另外手刷{result['extra_rolls']}次", "roll"))
    if "spend_plan" in result and (not has_rolls or result["extra_rolls"] != result["spend_now"]):
        out.append(ledger(result["spend_plan"], f"本轮另外花{result['spend_now']}块，不加刷", "spend"))
    return out


def _round_finish(result):
    comparison = "对照 · " if result.get("_condition_comparison") else ""
    difference = "".join(result.get(k,"") for k in ("_payment_difference","_level_difference","_price_difference",
                                                      "_stock_difference","_pair_difference","_duo_difference","_funding_difference"))
    if label := result.get("_funding_label"):
        difference += label + "。"
    if result.get("resume"):
        if remaining := round_funding.remaining_table(result):
            title,columns,rows,note = remaining
            return [_table("finish-remaining-"+_digest(result),comparison+title,columns,rows,difference+note)]
        panels = [_table(f"finish-played-{i}-"+_digest(result),comparison+title,
                         ["首步","接下来","本轮余钱","成功率" if round_pairs.either_goal(result) else "买齐率"],rows,difference+note)
                  for i,(title,rows,note) in enumerate(round_pairs.played_tables(result))]
        if slot := round_funding.last_slot(result):
            panels.insert(0,_table("finish-slot-"+_digest(result),
                                   comparison+f"已买{slot['anchor']}，最后一格能补谁 · 可花{slot['funds']}块",
                                   ["买价","搭档任选一人","池中合计","钱够吗"],slot["rows"],difference+slot["note"]))
        return panels
    if result.get("feasible") is False:
        step = round_levels.describe(result.get("level_requirements",{}))
        note = difference + (step + "。" if step else "") + result["reason"]
        minimum = f"{result['minimum_budget']}块" if "minimum_budget" in result else "无法满足"
        gap = f"差{result['shortfall']}块" if "shortfall" in result else "本轮加钱无解"
        return [_table("finish-gap-" + _digest(result), comparison + "先核对必付开销和本数",
                       ["起点", "现有", "不买人至少要", "缺口"],
                       [[f"第{result['round_no']}轮{result['level']}本", f"{result['budget']}块", minimum, gap]], note)]
    if failures := round_stock.no_routes(result):
        if result.get("targets"):
            return [_table("finish-missing-" + _digest(result),
                           comparison + f"第{result['deadline']}轮末无法补足目标人数",
                           ["人数目标", "原因", "概率"],failures,
                           difference + "保留现有阵容，只需用空位补足表中的人数。")]
        note = difference + "目标组内的干员都要买到。"
        if len(result.get("requested_routes",())) > len(failures):
            note += "表中列出前几组，全部组合均无法达成。"
        return [_table("finish-missing-" + _digest(result),
                       comparison + f"第{result['deadline']}轮末没有能买齐的组合",
                       ["目标", "未能达成的原因", "买齐率"],failures,note)]
    if not result.get("first"):
        return []
    key = _digest(result)
    deadline = result["deadline"]
    alternatives = [("可锁" if result["allow_freeze"] else "不锁", result)]
    if "without_freeze" in result:
        alternatives.append(("不锁", result["without_freeze"]))
    if "if_third_allowed" in result:
        alternatives.append(("可买三张", result["if_third_allowed"]))
    scores = [{r["action"]:display_probability(r["probability"]) for r in v["first"]} for _, v in alternatives]
    columns = ["首步"] + [name for name, _ in alternatives]
    order = list(dict.fromkeys(a for score in scores for a in score))
    rows = [[action, *(score.get(action, "—") for score in scores)] for action in order]
    note = f"第{result['round_no']}轮手上{result['budget']}块，最多买{result['purchase_limit']}张不同名干员。各行只固定第一步，之后看牌决定。"
    if goals := result.get("level_requirements"):
        note += round_levels.describe(goals) + "。"
    if (credits := result.get("credits")) and not (result.get("_funding_label") and len(credits) == 1):
        note += "新到账（不含结转和后领）" + "、".join(f"第{n}轮{m}块" for n,m in credits.items()) + "。"
    if grants := result.get("free_grants"):
        note += "、".join(f"第{n}轮新领{m}次免费手刷" for n,m in grants.items()) + "。"
    if result.get("purchase_prices") and not result.get("_price_difference"):
        note += "题设买价" + "、".join(f"{n}{m}块" for n,m in result["purchase_prices"].items()) + "，其余按常规价。"
    purchases = [a for a in result["first"] if a.get("stock_after_buy") and a.get("buy") and len(a["buy"]) == 1]
    if purchases and len(purchases) <= 3:
        summary = []
        for decision in purchases:
            left = "、".join(f"{level}本{count}份" for level,count in decision["stock_after_buy"].items())
            summary.append(f"{decision['action']}后剩{left}")
        note += "按首步扣库存，" + "，".join(summary) + "。"
    note += round_stock.note(result) + pending_partner(result) + round_pairs.summary(result)
    if result.get("initial_free"):
        note += f"起手有{result['initial_free']}次免费手刷。"
    reserves = [f"第{s['round_no']}轮至少留{s['reserve']}块" for s in result.get("dry_route", ()) if s.get("reserve")]
    if reserves and not result.get("payment_gap"):
        note += "，".join(reserves) + "。"
    if "if_third_allowed" in result:
        note += "末列单独放宽到三张，可改追另一组。"
    if "ordinary_only" in result:
        note += "若不计获得时刷新效果，" + alternatives[0][0] + "最高" + display_probability(result["ordinary_only"])
        if "ordinary_only" in result.get("without_freeze", {}):
            note += "，不锁最高" + display_probability(result["without_freeze"]["ordinary_only"])
        note += "。"
    if isinstance(result.get("caps"), list):
        note += "逐轮手刷上限（含免费）为" + "、".join(f"{v}次" for v in result["caps"]) + "。"
    elif result.get("caps") is not None:
        note += f"每轮手刷最多{result['caps']}次，含免费次数。" if result["caps"] else "全程不手刷。"
    if gap := result.get("payment_gap"):
        note += gap
    bonus = opening_guarantees(result)
    show_openings = opening_comparison(result)
    on_hit = first_draw_note(result)
    goal = round_duo.label(result.get("requested_routes",result["routes"]))
    if goal:
        if not result.get("payment_gap"):
            note += round_duo.payment(result)
        note += round_duo.first_gap(result) + round_duo.buy_lock_note(result)
    title = f"第{deadline}轮末{goal or '买齐一组'}的概率"
    if result.get("_arrival"):
        title = f"第{result['round_no']}轮开店后 · 第{deadline}轮末补齐最后一格的概率"
    if result.get("_funding_label") and str(deadline) in result.get("credits",{}):
        title += f" · 到账{result['credits'][str(deadline)]}块"
    panels = [_table("finish-first-" + key, comparison + title, columns, rows,
                     note + bonus)]
    if current := round_stock.opening_partners(result):
        choices, explanation = current
        panels.append(_table("finish-arrival-" + key,"最后一格 · 这排能直接买谁",
                             ["合法搭档","买价","池中合计","开店见到","现在能买"],choices,explanation))
    if detail := round_funding.partners(result):
        panels.append(_table("finish-partner-" + key,comparison + f"第{deadline}轮能买的搭档",
                             ["首步","能和"+detail["anchor"]+"搭配的人","买齐率"],detail["rows"],detail["note"]))
    if selected := round_stock.lineup_rows(result):
        choices, explanation = selected
        panels.append(_table("finish-lineup-" + key,comparison + "第一次换排只来一人，要不要买",
                             ["只来谁","买后余钱","立刻买","先不买","建议"],choices,explanation))
    if together := round_stock.together_rows(result):
        choices, explanation = together
        panel = _table("finish-together-" + key,comparison + "第一次换排两种目标同排，先买谁",
                       ["同排目标","先买左","先买右","先不买","可选走法"],choices,explanation)
        panels.insert(1 if result.get("_show_together") else len(panels), panel)
    if payments := round_duo.payment_breakdown(result):
        payments_rows, payments_note, _ = payments
        panels.append(_table("finish-payment-" + key, comparison + f"两张都在店里 · 第{deadline}轮末能否买齐",
                             ["本轮打算", "买后余钱", "本轮须留", "下轮收支", "结果"], payments_rows, payments_note))
    chances = partner_rows(result)
    same_draw = len({(start, when, targets, ratio) for start, when, _, targets, ratio in chances}) == 1
    if chances and not same_draw:
        panels.append(_table("finish-draws-" + key, comparison + f"第{deadline}轮 · 没中还能看几格",
                             ["首步","抽取时点","新牌","能买齐的搭档","每格命中"], chances,
                             "同一首步往下看，没中才继续。只计当时还买得起的牌。"))
    elif chances and (len(chances)>1 or not round_funding.partners(result)):
        start, when, _, targets, ratio = chances[0]
        path = "，没中再看".join(r[2] for r in chances)
        timing = f"本轮{start}，第{deadline}轮" if start != "锁店" else f"先锁店，第{deadline}轮{when}"
        panels[0]["note"] += f"{timing}看{path}找{targets}，每格命中率为{ratio}。"
    if show_openings:
        paths, ties = opening_steps(result)
        rule = "可锁" if result["allow_freeze"] else "禁锁"
        explanation = ties + "余钱按表中这串操作扣完算。"
        if any("锁店" in row[0] for row in paths):
            explanation += "锁店保留全部未售牌，只补空格。"
        panels.append(_table("finish-opening-" + key, comparison + f"{rule} · 最多买{result['purchase_limit']}张时的操作顺序",
                             ["操作顺序", "余钱", "接下来", "买齐率"], paths, explanation + on_hit))
    route = []
    for s in result["dry_route"]:
        steps = []
        for field, text in (("due", "先付"), ("late", "领"), ("spend", "另付")):
            if s[field]:
                steps.append(text + str(s[field]))
        for a in s["actions"]:
            if "rolls" in a:
                steps.append(f"{a['level']}本" + _manual_rolls(a["rolls"], a["paid"]))
            elif "to" in a:
                steps.append(f"升{a['to']}本花{a['cost']}块")
            elif "buy" in a:
                steps.append("买" + "和".join(a["buy"]) + f"花{a['cost']}块")
            elif a["action"] == "锁店":
                steps.append(f"锁店，下轮补{a['refill']}格")
            else:
                steps.append("过轮")
        route.append([str(s["round_no"]), str(s["opening"]), "、".join(steps) or "收手",
                      str(s["closing"]), str(s["free_left"])])
    if result["probability"]:
        cash = {"普通":"余钱过轮清零，买下的牌保留。", "只结转":"余钱全保留，不加利息。",
                "利滚利":"余钱全保留，满5块再加1块。"}
        note = cash.get(result["economy"], "")
        if not show_openings:
            note += on_hit or "来新目标后按当时的余额重新选。"
        heading = comparison + ("可锁" if result["allow_freeze"] else "禁锁") + " · 没来新目标时的走法"
        if len(result["dry_route"]) == 2:
            step = result["dry_route"][1]
            heading += f" · 第{step['round_no']}轮起手{step['opening']}块"
        if grants := result.get("free_grants"):
            note = "、".join(f"第{n}轮另送{m}次免费手刷" for n,m in grants.items()) + "。" + note
        panels.append(_table("finish-dry-" + key, heading,
                             ["轮次", "起手", "操作", "余钱", "剩余免费刷"], route, note))
    if windows := round_duo.windows(result):
        panels.append(_table("finish-hit-" + key, comparison + "第一次见到目标时怎么办",
                             ["手头和留款","来牌","接着怎么做","成功率"],windows,
                             "前面都没出目标。看见牌时已扣本次刷新费，留款还在余钱里。每行只算这排出现指定目标之后的机会。"))
    for option in (result,result.get("if_third_allowed",{})):
        if joint := round_pairs.joint_rows(option):
            title, rows, note = joint
            if option is not result:
                note += first_draw_note(option)
            panels.append(_table(f"finish-reveal-{key}-{option['purchase_limit']}",comparison + title,
                                 ["新目标","接着怎么做","此后买齐率"],rows,note))
    if difference:
        # A comparison's ledger can appear by itself on a later page.
        for table in panels:
            table["note"] = difference + table.get("note", "")
    return panels


def _purchase_windows(result, key):
    stop = result["buy_by"]
    if not result["feasible"]:
        short = result.get("shortfall")
        reason = (f"不买人也差{short}块" if short is not None else "只增加本轮现金也不够")
        return [_table("round-conflict-" + key, "先处理后续开销", ["现有", "买人期限", "核算到", "困难"],
                       [[f"{result['budget']}块", f"第{stop}轮", f"第{result['deadline']}轮", reason]],
                       "先核对各轮收入、必付金额、升本时点和留款要求。暂不计算买到率。")]

    rows = []
    for row in result["windows"]:
        end = row["buy_by"]
        when = "按期" if end == stop else "提前" if end < stop else "放宽"
        first = row["first"] if row["probability"] else "赶不上"
        rows.append([when, f"第{end}轮", display_probability(row["probability"]), first])
    note = f"每种期限分别选最优操作，开销都算到第{result['deadline']}轮。锁住还得按时付清。"
    if result.get("without_freeze"):
        note += f"不能锁店时，按期买到的机会是{display_probability(result['without_freeze']['probability'])}。"
    return [_table("round-deadline-" + key, f"第{stop}轮休整结束前要买下",
                   ["条件", "最晚付款", "买到率", "第一步"], rows, note)]


def _round_bills(s):
    actions = []
    if s["due"]:
        actions.append(f"先付{s['due']}")
    if s["late"]:
        actions.append(f"领{s['late']}")
    if s["spend"]:
        actions.append(f"付{s['spend']}")
    return actions


def _peer_shop(result):
    rows = []
    for r in result["rows"]:
        status = "触发晋升奖励" if r["reward"] else "下一排未知" if r["action"] == "刷新" else "、".join(r["hand"]) or "空"
        rows.append([r["action"], _number(r["funds"]), str(r["level"]), status])
    title = f"第{result['round_no']}轮 · {result['funds']}块 · 同局操作"
    headers = ["操作","余额","本数","手牌或结果"]
    if result.get("free_refreshes") or any(r.get("free_refreshes") for r in result["rows"]):
        title += f" · 免费刷{result.get('free_refreshes',0)}次"
        headers.insert(2,"剩余免费刷")
        for row, action in zip(rows,result["rows"]):
            row.insert(2,str(action["free_refreshes"]))
    return [_table("rust-shop-" + _digest(result), title, headers, rows,
                   result["source"] + "。" + result["scope"])]


def _peer_dps(result):
    rows, operators = [], {}
    for r in result["rows"]:
        c = r["case"]
        name = c["operator"] + " S" + str(c["skill"]) + (" 精锐" if c.get("elite",True) else " 普通")
        conditions = [f"{b['members']}{b['name']}{b['layers']}层" for b in c.get("bonds",[])]
        conditions.extend(c.get("items",[]))
        scene = "、".join([f"{c['boss']} · {c['seconds']}秒 · {c.get('players',1)}人 · 潜{c.get('potential',6)}",*conditions])
        rows.append([name, scene, r["metric"], _number(r["dps"],2)])
        operators[name] = c["operator"]
    return [dict(_table("terminal-" + _digest(result), result["source"] + " · 独立验算",
                        ["干员","预设","指标","DPS"],rows,result["scope"]), operators=operators)]


def _collection(result):
    schedule = result["schedule"]
    levels = "、".join(str(s["round_no"]) for s in schedule if s["level"] != s["opening"])
    fighters = "、".join(f"第{s['round_no']}轮{s['fighters']}块" for s in schedule if s["fighters"])
    strategy = "复奏" if result.get("strategy") == "复奏" else result["economy"]
    title = strategy + (" · 第" + levels + "轮升本" if levels else " · 不升本")
    cases = result["cases"]
    rows = []
    for i, s in enumerate(schedule):
        values = [c["complete"][i] for c in cases]
        if any(values) or i == len(schedule)-1:
            rows.append([str(i+1), *(f"{v:.1%}" for v in values)])
    heads = [("领赏" if c["credits"] else "无赏") + ("顺碰" if c["pursue"] else "不追") for c in cases]
    income = "、".join(f"第{r}轮+{v}" for r, v in cases[-1]["credits"].items())
    note = ("、".join(result["targets"]) + f"各一张。过渡预算为{fighters or '零'}。"
            + (f"条件到账为{income}，不保证击倒。" if income else "")
            + f"每组{result['trials']}局。顺碰会另买最后一张，不追也可自然晋升。")
    if result.get("strategy") == "复奏":
        note += "复奏每轮首晋多一次三选一。各列局均额外奖励次数依次为" + "、".join(f"{c['mean_bonus_offers']:.2f}" for c in cases) + "。"
    if result.get("conditional_only"):
        note += "无赏金时此日程不可行。"
    tables = [_table("collection-" + _digest(result), title + " · 累计集齐率", ["轮次", *heads], rows, note)]
    for group in result.get("search", {}).get("groups", ()):
        if not group["verified"]:
            continue
        rows = []
        for case in group["verified"]:
            dates = "/".join(map(str, case["upgrades"])) or "不升"
            rows.append([dates, "主动找" if case["farm"] else "自然排", f"{case['free_target']:.1%}",
                         f"{case['mean_turn']:.2f}", f"{case['complete'][-1]:.1%}"])
        rule = group.get("on_offer")
        if rule:
            rows.append([f"第{rule['round']}轮看牌", "主动找" if rule["farm"] else "自然排", "—",
                         f"{rule['mean_turn']:.2f}", f"{rule['complete'][-1]:.1%}"])
        cash = "、".join(f"第{r}轮+{v}" for r, v in group["credits"].items()) or "无赏金"
        limit = len(schedule)
        summary = ("、".join(result["targets"]) + "各一张。过渡预算为" + (fighters or "零")
                   + f"。逐行独立于初筛复验{result['trials']}局，未齐按第{limit+1}轮记。免费补人指至少补到一名目标。")
        if rule:
            summary += f"自然排见持牌同名时第{rule['late'][0]}轮升，否则第{rule['early'][0]}轮升。"
            for branch in rule.get("branches", ()):
                seen = "有同名" if branch["seen"] else "无同名"
                early, late = branch["early"], branch["late"]
                summary += (f"{seen}的{branch['n']}局里，早升和晚升的平均轮数分别为"
                            f"{early['mean_turn']:.2f}和{late['mean_turn']:.2f}。")
        tables.append(_table("collection-search-" + _digest([result["targets"], schedule, group]),
                             f"升本对照 · {strategy} · {cash}",
                             ["升本轮", "对子", "免费补人", "均轮", f"{limit}轮齐"], rows, summary))
    if policy := result.get("search", {}).get("policy"):
        tables.append(_component("collection-policy-" + _digest(result), "decision_tree",
                                 policy["title"] + " · " + strategy, nodes=policy["nodes"], spotlight=True))
    return tables


def _round_hunt(result):
    if result.get("next_choice"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-choice-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_choice.tables(result))]
    if result.get("paid_requirement"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-paid-goal-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_paid_goal.tables(result))]
    if result.get("paid_strategy"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-paid-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_paid.tables(result))]
    if result.get("timing"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-timing-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_timing.tables(result))]
    if result.get("clear_choices"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-clear-pair-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_clear_pair.tables(result))]
    if result.get("clear_decision"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-clear-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_clear.tables(result))]
    if result.get("sale_options"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-spares-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_spares.tables(result))]
    if result.get("sale_strategy"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-sale-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_sale.tables(result))]
    if result.get("merge_decision"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-merge-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_merge.tables(result))]
    if result.get("promotion"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        return [_table("hunt-gift-"+_digest([result,i]),prefix+title,columns,rows,note)
                for i,(title,columns,rows,note) in enumerate(round_gift.tables(result))]
    panels = _hunt_options(result)
    if result.get("route_strategy"):
        prefix = "对照 · " if result.get("_condition_comparison") else ""
        for panel in panels:
            panel["title"] = "只看买齐率 · " + panel["title"]
        choices = [_table("hunt-value-"+_digest([result,i]),prefix+title,columns,rows,note)
                   for i,(title,columns,rows,note) in enumerate(round_value.tables(result))]
        panels = choices+panels
    if item := round_share.table(result):
        title,columns,rows,note = item
        if result.get("_condition_comparison"):
            title = "对照 · " + title
        for panel in panels:
            panel["title"] = "当前占用 · " + panel["title"]
        panels.insert(0,_table("hunt-stock-"+_digest(result),title,columns,rows,note))
    if item := round_spend.table(result):
        title,columns,rows,note = item
        if result.get("_condition_comparison"):
            title = "对照 · " + title
        for panel in panels:
            panel["title"] = "不另花 · " + panel["title"]
        panels.insert(0,_table("hunt-spend-"+_digest(result),title,columns,rows,note))
    return panels


def _hunt_options(result):
    if "routes" in result:
        panels = _round_finish(result)
        if search := round_duo.search_table(result):
            title,columns,rows,note = search
            prefix = "对照 · " if result.get("_condition_comparison") else ""
            panels.insert(0 if result.get("_focus_pass") or result.get("_focus_no_lock") or result.get("_focus_miss") else 1,
                          _table("finish-search-"+_digest(result),prefix+title,columns,rows,note))
        if funding := round_duo.funding_table(result):
            rows, note, _ = funding
            prefix = "对照 · " if result.get("_condition_comparison") else ""
            if panels:
                panels[0]["title"] = "未补钱 · " + panels[0]["title"]
            panels.insert(0, _table("finish-funding-"+_digest(result), prefix + "两张都要，在哪一步补钱最少",
                                    ["本轮怎么买","本轮起手","下轮起手","下轮后领"],rows,note))
        if option := round_funding.option_table(result):
            rows, note = option
            note = result.get("_funding_difference","") + note
            prefix = "对照 · " if result.get("_condition_comparison") else ""
            if panels:
                panels[0]["title"] = "原条件 · " + panels[0]["title"]
            timing = "现在改动" if result.get("missed_rows") else "下轮改动"
            panels.insert(0, _table("finish-next-"+_digest(result), prefix + f"第{result['round_no']+1}轮增加资源，买齐率怎么变",
                                    [timing,"推荐首步","格数","买齐率","百分点"],rows,note))
        return panels
    key = _digest(result)
    tables = _purchase_windows(result, key) if "buy_by" in result else []
    example = result.get("purchase_example")
    if example:
        rows = []
        for s in example["moves"]:
            actions = _round_bills(s)
            actions.append(f"余{s['before_action']}块")
            actions.append(f"买下花{result['buy_price']}块" if s["action"] == "买" else "锁店")
            if s["upgraded"]:
                actions.append(f"升{s['after']}本花{s['upgrade']}块")
            rows.append([str(s["round_no"]), "、".join(actions), str(s["closing"])])
        paid = example["moves"][-1]
        for s in example["later"]:
            actions = _round_bills(s)
            if s["upgraded"]:
                actions.append(f"升{s['after']}本花{s['upgrade']}块")
            if s["reserve"]:
                actions.append(f"至少留{s['reserve']}块")
            rows.append([str(s["round_no"]), f"起手{s['opening']}块" + ("，" + "、".join(actions) if actions else ""),
                         str(s["closing"])])
        title = f"第{example['round_no']}轮{example['source']}见到目标后"
        note = f"第{paid['round_no']}轮买下，当轮操作后至少留{paid['keep']}块。"
        if example["source"].endswith("手刷"):
            note += "见到目标时已扣去此前的刷牌费和升本费。"
        tables.append(_table("round-purchase-" + key, title, ["轮次", "操作", "余钱"], rows, note))
    if not result.get("miss_route"):
        return tables
    rows = []
    actual_shop = result.get("operator") or result.get("max_level") != result.get("target") or any(
        turn.get("upgrade") for turn in result["miss_route"])
    for s in result["miss_route"] + result.get("after_miss", []):
        actions = _round_bills(s)
        if s.get("natural_usable"):
            natural = s.get("on_natural") or []
            if natural and natural[0]["action"] == "锁店":
                actions.append(f"自然排若中，锁到第{natural[-1]['round_no']}轮买")
            else:
                actions.append("看自然排")
        if "actions" not in s:
            if s["upgraded"]:
                actions.append(f"升{s['after']}本花{s['upgrade']}块")
            if s["reserve"]:
                actions.append(f"至少留{s['reserve']}块")
        for move in s.get("actions", []):
            if "rolls" in move:
                level = f"{move['level']}本" if move["level"] and actual_shop else ""
                actions.append(level + _manual_rolls(move["rolls"], move["paid"]))
                if len(hit := move.get("on_last_hit", ())) > 2:
                    first = move.get("buy_now_first", 0)
                    which = f"第{first+1}刷起" if first else ""
                    actions.append(f"{which}若中，锁到第{hit[-1]['round_no']}轮买")
            else:
                actions.append(f"升{move['to']}本花{move['cost']}块")
        rows.append([str(s["round_no"]), str(s["opening"]), "、".join(actions) or "不操作",
                     str(s["closing"]), str(s.get("free_left", "—"))])
    note = f"买价{result['buy_price']}块。按一直没买到计算，免费次数优先用。"
    if result["allow_freeze"]:
        note += "需要锁店时就停刷，不再算下轮新排。"
    if result.get("after_miss"):
        note += f"第{result['buy_by']}轮后停止追牌。"
    first = result.get("first", [])
    if len(first) > 1:
        note += "不同起手的买到率（后续可调整）" + "、".join(
            "先" + option["action"] + display_probability(option["probability"]) for option in first) + "。"
    control = result.get("without_freeze", {})
    if control.get("feasible") and control["probability"] != result["probability"]:
        note += f"可锁时{display_probability(result['probability'])}，不能锁时{display_probability(control['probability'])}。"
    tables.append(_table("round-search-" + key, "未买到时，逐轮这样走",
                         ["轮次", "起手", "操作", "余钱", "剩余免费刷"], rows, note))
    return tables


def _level_route(result):
    key = _digest(result)
    target = f"第{result['deadline']}轮" + ("开店时" if result["by_opening"] else "休整结束前")
    if "prices" in result:
        rows = [[str(r["price"]), str(r["spend_now"]) if r["feasible"] else "赶不上",
                 f"第{r['earliest']}轮" if r["feasible"] else "—"] for r in result["prices"]]
        return [_table("level-price-" + key, f"{target}到{result['target']}本",
                       ["当前升本价", "本轮另可花", "最快到本"], rows,
                       "按面板价找对应一行。最快到本可能需要把这轮的钱多留一些。")]
    if not result.get("plan"):
        return []

    def lines(plan):
        # Keep commitments after reaching the target, but skip uneventful
        # later rounds whose balances assume no further purchases.
        last = max(i for i, step in enumerate(plan) if not i or step["committed"]
                   or step["extra"] or step["before"] != step["after"])
        return [[str(r["round_no"]), str(r["opening"]),
                 f"{r['before']}→{r['after']}" if r["after"] != r["before"] else str(r["before"]),
                 str(r["upgrade_cost"]) + (f" + {r['committed']}" if r["committed"] else ""),
                 str(r["closing"])] for r in plan[:last + 1]]

    note = ("普通余钱过轮清零。" if result["economy"] == "普通" else "利滚利全程生效，过轮至少留5块再得1块。")
    note += "开店后升本不重刷已有牌。表内本轮余额已扣掉标题中的额外开销，后续只花升本和必付的钱。"
    headers = ["轮次", "起手", "本数", "升本费 + 必付", "余额"]
    tables = [_table("level-route-" + key, f"本轮另花{result['spend_now']}块，第{result['reach']}轮到{result['target']}本",
                     headers, lines(result["plan"]), note)]
    if result.get("rush"):
        tables.append(_table("level-rush-" + key, f"本轮另花{result['rush_spend_now']}块，最快第{result['earliest']}轮到",
                             headers, lines(result["rush"]), note))
    return tables


def _shop_freeze(result):
    rows = []
    for choice in result["options"]:
        count = choice["buy"]
        action = choice["action"]
        label = action
        if count:
            label = f"买 {count} 张"
            if action != "买齐":
                label += "，" + action
        rows.append([label, str(choice["left"]), display_probability(choice["this_round"]),
                     display_probability(choice["by_next"])])
    note = (f"第 {result['round_no']} 回合，{result['level']} 本，现有 {result['budget']} 块。"
            f"还缺 {result['need']} 张{result['operator']}，眼前有 {result['shown']} 张，已空 {result['empty_slots']} 格。"
            f"下轮基础收入 {result['next_income']}。")
    note += result.get("carry_rule", "普通经济，余钱清零。")
    if result["reserve"]:
        note += f"本轮至少留 {result['reserve']} 块。"
    note += "余额按第一步扣款后算。以后每排优先争取下轮结束前买齐。锁店只补空格，未锁则整排换新。按社区引擎估算。"
    return [_table("shop-freeze-" + _digest(result), "现在怎么做 · 两轮内买齐的机会",
                   ["第一步", "余额", "本轮买齐", "最迟下轮买齐"], rows, note)]


def _sale_timing(r):
    key = _digest(r)
    labels = {"a":"甲", "b":"乙"}
    people = []
    for seat, label in labels.items():
        who = r[seat]
        text = f"{label} {who['level']} 本 {who['budget']} 块，找" + "或".join(who["alternatives"])
        if who["free_refreshes"]:
            text += f"，免费刷 {who['free_refreshes']} 次"
        if seat in r["spare"]:
            card = r["spare"][seat]
            text += "，可卖" + ("精锐" if card["elite"] else "") + card["name"] + f"得 {card['gain']} 块"
        people.append(text)
    note = "。".join(people) + "。按社区引擎共池估算，先手买完才轮到后手。"
    if r["spare"]:
        note += "中途卖指先手买完、后手还没刷时全卖。看牌决定可以等见到目标再卖来补钱。"
    heads = ["顺序", "都不卖", "先全卖", "中途卖", "看牌决定"] if r["spare"] else ["顺序","都买到"]
    fields = ["hold","upfront","between","both_buy"] if r["spare"] else ["both_buy"]
    def chance(p):
        return f"{p:.4%}" if .000001 <= p < .001 else display_probability(p)

    table = [[labels[k]+"先刷", *[chance(v[f]) for f in fields]] for k,v in r["first"].items()]
    out = [_table("joint-sale-"+key, f"{r['ban_code']} · 两人都买到的机会", heads, table, note)]
    first = "b" if r["prefer_first"] == "b" else "a"
    order = r["first"][first]
    if not order["both_buy"] or not r["spare"]:
        return out
    def actions(step):
        begin,end = step["first"],step["last"]
        when = str(begin) if begin == end else f"{begin}–{end}"
        sale = "、".join(labels[k]+"卖"+r["spare"][k]["name"] for k in step["sell_before"])
        take = "、".join(choice["name"] + ("*" if choice["sell_to_buy"] else "") for choice in step["take"])
        return [when, sale or "—", take or "跳过"]

    rows = [actions(step) for step in order["steps"]]
    note = "每段只在首刷前按表卖一次。按顺序买同排出现的第一人，其余跳过。"
    if any("*" in row[-1] for row in rows):
        note += "带 * 的人出现时，先卖自己的手牌补钱再买。"
    if r["prefer_first"] == "tie":
        note += "两种顺序机会相同，这里举甲先刷。"
    out.append(_table("joint-opening-"+key, f"{labels[first]}先刷时怎么操作",
                      ["第几次刷新","刷新前","见到就买"],rows,note))
    second = "b" if first == "a" else "a"
    groups = {}
    for step, opening in zip(order["steps"], rows):
        for choice in step["take"]:
            follow = order["following"][choice["next"]-1]
            moves = tuple(tuple(actions(s)) for s in follow["steps"])
            groups.setdefault(moves, []).append(opening[0]+" "+choice["name"])
    rows = []
    for moves, origins in groups.items():
        bought = "任一情况" if len(groups) == 1 else "、".join(origins)
        rows.extend([[bought,*move] for move in moves])
    note = f"首列是{labels[first]}第几次刷到并买了谁。{labels[second]}从第 1 次重新计数。"
    note += "每段只在开头卖一次。带 * 的人出现时，卖自己的手牌补钱再买。"
    out.append(_table("joint-next-"+key, f"{labels[second]}接着刷时怎么操作",
                      [labels[first]+"买入",labels[second]+"第几刷","刷新前","见到就买"],rows,note))
    return out


def _display_timing(r):
    key = _digest(r)
    labels = {"a":"甲", "b":"乙"}
    choices, plans, notes = [], [], []

    def percent(value):
        text = display_probability(value)
        if 0 < value < 1 and text == f"{value:.2%}":
            return f"{value:.4%}".rstrip("%").rstrip("0").rstrip(".") + "%"
        return text

    for who,label in labels.items():
        buyer, order = r[who],r["first"][who]
        for name in dict.fromkeys(buyer["offers"]):
            card = buyer["alternatives"].get(name)
            if not card:
                continue
            entry = order["by_purchase"].get(name)
            offer = f"{label} · {name}（{card['price']} 块）"
            if not entry:
                choices.append([offer, "—", "—", "钱不够", "—"])
                continue
            wait = entry["wait_rows"]
            when = f"等 {wait} 刷" if wait else "现在买"
            if not entry["best"]:
                when = "无法都买到"
            choices.append([offer, percent(entry["now"]),
                            percent(entry["wait"]),when,percent(entry["best"])])
        pick = order["pick"]
        if not order["both_buy"]:
            action = "无法都买到"
        elif pick:
            wait = order["by_purchase"][pick]["wait_rows"]
            action = f"留{pick}，等 {wait} 刷" if wait else "买" + pick
        else:
            action = "刷新"
        plans.append([label+"先选",action,percent(order["both_buy"]),percent(order["refresh"])])
        notes.append(f"{label} {buyer['level']} 本 {buyer['budget']} 块，免费 {buyer['free_refreshes']} 刷，目标" +
                     "或".join(buyer["alternatives"]))
    out = []
    if choices:
        note = ("概率都按两人各买到一张计算。末列按建议时机付款。等队友时要留住这排和买价，"
                "只数队友新刷出的整排。队友提前买到就各自付款，最迟在本次休整结束前买。")
        out.append(_table("joint-display-"+key, "这一排现在买还是等队友",
                          ["手里这排", "现在买", "等到底", "何时付款", "都买到"], choices, note))
    note = "。".join(notes) + "。先选的人可以留住一张再让队友刷。末列只改为先选者丢掉当前排重刷。展示不扣库存，买走才影响新牌。"
    if r.get("reported_remaining"):
        note += "当前可刷份数按" + "、".join(f"{n} {v} 份" for n,v in r["reported_remaining"].items()) + "计算。"
    out.append(_table("joint-display-order-"+key, f"{r['ban_code']} · 两人各买一张的机会",
                      ["顺序","第一步","都买到","放弃本排重刷"],plans,note))
    return out


def _joint_shops(result):
    if "shared" in result:
        from .joint_relay import tables
        prefix = "joint-shared-"+_digest(result)
        return [_table(f"{prefix}-{i}", *t) for i, t in enumerate(tables(result))]
    if "offers" in result["a"]:
        return _display_timing(result)
    if "spare" in result:
        return _sale_timing(result)
    rows = []
    for key, name in (("a", "甲"), ("b", "乙")):
        case = result["first"][key]
        a, b = case["first_buys"], case["second_buys"]
        if key == "b":
            a, b = b, a
        rows.append([name + "先刷", display_probability(a), display_probability(b),
                     display_probability(case["both_buy"])])
    note = "。".join(f"{name} {result[key]['level']} 本，预算 {result[key]['budget']}，可买"
                    + "、".join(result[key]["alternatives"]) for key, name in (("a", "甲"), ("b", "乙")))
    note += "。双方各买一张即停，先手结束后另一人才开始刷新。按社区引擎估算。"
    return [_table("joint-shops-" + _digest(result), "同一局先后刷牌 · 同排优先选对双方有利的牌",
                   ["顺序", "甲买到", "乙买到", "都买到"], rows, note)]


def _shop_climb(r):
    key = "shop-climb-" + _digest(r)

    def label(row):
        if not row["probability"]:
            return "买不齐"
        if row["buy"]:
            return "买" + "、".join(row["buy"])
        if row["action"] == "升本" and row.get("next_buy"):
            return "升本后买" + "、".join(row["next_buy"])
        return row["action"]

    def first(row):
        if row["buy"]:
            return "买" + "、".join(row["buy"])
        return row["action"]

    title = f"{r['ban_code']} · {r['level']} 本 · 下一步怎么选"
    money = f"手上 {r['budget']} 块，"
    if r["reserve"]:
        money += f"留 {r['reserve']} 块不动，"
    money += f"升一本花 {r['upgrade_price']} 块。"
    if r["free_refreshes"]:
        money += f"有 {r['free_refreshes']} 次免费刷新。"
    note = money + "每行只固定第一步，之后看牌再选。升本保留眼前这排，不会补牌。按社区引擎估算，最多买两人。"
    rows = [[first(row), str(row["pay"]), str(row["left"]), display_probability(row["probability"])]
            for row in r["options"]]
    parts = [_table(key, title, ["第一步", "花费", "还能花", "买齐概率"], rows, note)]
    fixed = [[f"{v['level']} 本", str(v["cost"]), str(v["slots"]), str(v["copies"]), display_probability(v["probability"])]
             for v in r["fixed"]]
    parts.append(_table(key+"-fixed", "现在定好本数，之后一直刷", ["本数", "升本费", "每排格数", "池中份数", "买齐概率"],
                        fixed, "只列现在升得起的档位。池中份数按买牌前算，刷出来还得付得起买价。"))
    later = r["after_roll"]
    if later and later["singles"] and len(later["singles"]) <= 12:
        blank = later["blank"]
        miss = ("没来目标时，" + label(blank) + "，买齐概率 " + display_probability(blank["probability"]) + "。"
                if blank["probability"] else "没来目标时，这轮就买不齐了。")
        note = f"这次刷新后还能花 {later['balance']} 块。" + miss + "多位候选一起出现时另算。"
        rows = [[v["only"], str(v["price"]), label(v["best"]), display_probability(v["best"]["probability"])]
                for v in later["singles"]]
        parts.append(_table(key+"-next", f"如果先在 {r['level']} 本刷一排", ["只来谁", "买价", "接下来", "买齐概率"], rows, note))
    return parts


def _shop_finish(result):
    tables = _shop_finish_tables(result)
    if prices := result.get("purchase_prices"):
        note = "按题设买价，" + "、".join(f"{n} {v} 块" for n, v in prices.items()) + "。"
        for table in tables:
            table["note"] = note + table.get("note", "")
    return tables


def _shop_finish_tables(result):
    if "fixed" in result:
        return _shop_climb(result)
    if "best" not in result:
        return []
    current = result["offers"]
    def label(row):
        if not row["buy"]:
            return "跳过这排" if current else "从下一排刷"
        return ("买齐 " if row["complete"] else "只买 ") + "、".join(row["buy"])

    def line(cash, action):
        return [str(cash), label(action), str(action["left"]), display_probability(action["probability"])]

    money = result["spendable"]
    rows = [line(money, action) for action in result["options"]]
    if result["one_less"]:
        rows.append(line(money-1, result["one_less"]))
    rows.append(line(money+1, result["one_more"]))
    title = f"{result['ban_code']} · {result['level']} 本 · 本轮买齐一组的机会"
    note = f"手上 {result['budget']} 块"
    if result["reserve"]:
        note += f"，先留 {result['reserve']} 块"
    if result["free_refreshes"]:
        note += f"，还可免费刷 {result['free_refreshes']} 次"
    note += "。"
    if current:
        note += "余钱按买完这排、还没刷新算。多花或少花一块时只列最优选择。"
    else:
        note += "每排看全再决定买谁，刷新和买牌一起扣。"
    if needs := result["best"]["needs"]:
        note += "买" + result["best"]["buy"][0] + "后再找" + "、".join(needs) + ("中任一人" if len(needs)>1 else "") + "。"
    if result.get("reason"):
        note += result["reason"]
    note += "按社区引擎估算。"
    key = "shop-finish-" + _digest(result)
    if not current:
        rows = [[cash, probability] for cash, _, _, probability in rows]
        rows.sort(key=lambda r: int(r[0]))
        tables = [_table(key, title, ["可花的钱", "买齐概率"], rows, note)]
        future = result.get("next_alone")
        if future and future["buy"] and len(future["buy"]) <= 10:
            skip = future["skip_probability"]
            rows = [[n, str(result["details"][n]["price"]), display_probability(p),
                     "先买" if p > skip else "跳过" if p < skip else "相同"]
                    for n,p in sorted(future["buy"].items(), key=lambda x: -x[1])]
            note = f"本排刷新后还能花 {future['spendable']} 块。跳过这排，之后买齐的机会为 {display_probability(skip)}。"
            tables.append(_table(key+"-first", "下一排只见一位候选时", ["只见谁", "买价", "买后成型率", "怎么选"], rows, note))
        return tables
    return [_table(key, title, ["可花的钱", "眼前的选择", "余钱", "买齐概率"], rows, note)]


def _shop_shortlist(result):
    s = result["shortlist"]
    goal = display_probability(result["confidence"])
    count = s["minimum"]
    if count is None:
        title = f"跳过本排，全收也到不了{goal}"
    elif not count:
        title = f"只追首选就能达到{goal}"
    else:
        title = f"要保{goal}，至少再接受{count}位替补"
    rows = []
    def add(label,row):
        odds = display_probability(row["probability"],miss=not row["certain"])
        rows.append([label,"、".join(row["backups"]) or "无",odds,"是" if row["meets_goal"] else "否"])
    if count is None:
        add("只追首选",s["preferred_only"])
        rows.append(["全收","全部替补",display_probability(s["maximum"],miss=True),"否"])
    else:
        for i,row in enumerate(s["choices"],1):
            add(f"选法{i}" if count else "只追首选",row)
        if count:
            add("少一位最高" if count>1 else "只追首选",s["one_fewer"])
    note = shop_funds.receipt_note(result.get("_shop_receipt"))+shop_funds.shortlist_note(result)
    return _table("shop-shortlist-"+_digest(result),title,["范围","另收的替补","补齐率","达标"],rows,note)


def _shop_priority(result):
    p = result["priority"]
    pick, limit = p["recommended"], p["limit"]
    goal = display_probability(result["confidence"])
    target = "、".join(p["preferred"])
    main, backup = p["preferred_now"], p["backup_now"]
    if main:
        note = "这排直接买" + "、".join(main) + "中的一位。" if len(main) > 1 else f"这排直接买{main[0]}。"
    elif backup:
        note = "这排能拿" + "、".join(backup) + "。"
        if p["action"] == "买替补":
            note += "建议现在拿，确定补齐。"
        else:
            note += "想追首选可以跳过这排。"
    elif p["offers"]:
        note = "这排的目标买不起。"
    else:
        note = ""
    if p["offers"]:
        note += ("表中概率按跳过本排计算。" if "max_refreshes" in result else "下表只算放弃这排的情况。")
    if "max_refreshes" in result:
        if result["max_refreshes"]:
            odds = display_probability(p["immediate"]["bought"],miss=not p["immediate"]["certain"])
            note += f"限刷{result['max_refreshes']}次，不挑人能补齐的概率为{odds}。"
        else:
            note += "不能再手刷。"
    if not pick:
        if "max_refreshes" not in result:
            note += f"从下一排就收替补，也到不了 {goal}。"
        elif result["max_refreshes"]:
            note += f"达不到{goal}。"
    elif not p["last_preferred"]:
        note += "后面没有能买到的首选，有合适的替补就拿。"
    else:
        if pick["only_first"]:
            note += f"前 {pick['only_first']} 排只追首选，第 {pick['accept_from']} 排起也收替补。"
        else:
            note += "下一排起就收替补。"
        if limit["only_first"] > pick["only_first"]:
            note += "最后一次买得起首选时，没见到就收替补。"
    if result.get("max_refreshes")!=0:
        note += "同排优先首选。先扣刷新费，买到一人就停。"
    rows = []
    seen = set()
    for row in (p["immediate"], pick, limit, p["one_more"], p["exclusive"]):
        if not row or row["only_first"] in seen:
            continue
        k = row["only_first"]
        seen.add(k)
        when = f"前 {k} 排" if k else "不等"
        if k and k == p["last_useful"]:
            when = "只拿首选"

        def pct(name):
            alternatives = row["possible"]
            if name == "bought":
                return display_probability(row[name], miss=not row["certain"])
            if not row[name] and name in alternatives:
                return "<0.01%"
            return display_probability(row[name], miss=len(alternatives) > 1)

        rows.append([when, pct("preferred"), pct("backup"), pct("miss"), pct("bought")])
    title = f"先追{target} · 补齐目标 {goal}"
    if "max_refreshes" in result:
        if p["action"] in ("买首选","买替补"):
            live = main or backup
            title = "现在拿"+(live[0] if len(live)==1 else p["action"][1:])+" · 本排能补齐"
        elif not pick:
            title = f"当前无法达到{goal} · 首选{target}"
        else:
            title = f"可继续找{target} · 补齐目标{goal}"
        note = f"首选{target}。"+note if main or backup else note
    note = shop_funds.receipt_note(result.get("_shop_receipt"))+note
    return _table("shop-priority-" + _digest(result), title, ["只追首选", "拿首选", "拿替补", "空手", "补齐"], rows, note)

def _shop_purchase(result):
    """One target, a fixed wallet and no requested confidence threshold."""
    current = result["current"]
    wallet = result["wallet"]
    name, = result["alternatives"]
    item = result["alternatives"][name]
    total,good = result["eligible_copies"],result["target_copies"]
    cells = current["useful_rows"]*result["slots"]
    rate = display_probability(current["buy_probability"],miss=good<total)
    title = f"{result['ban_code']} · {result['level']} 本 · 买到{name}的机会"
    note = (f"手上{wallet['cash']}块，留{wallet['reserve']}块，可花{wallet['available']}块。"
            f"{name}按{item['price']}块买。")
    note += shop_funds.limit_note(result)
    if item["reason"]:
        note += item["reason"]+"。"
    elif cells:
        note += shop_funds.breakdown(result)
        note += f"每排{result['slots']}格，逐格有放回。"
    elif result.get("max_refreshes")!=0:
        note += "刷新后买不起这张牌。"
    note += "按社区引擎估算，从下一排起算。"
    return [_table("shop-budget-" + _digest(result),title,
                   ["目标剩余/全池","可买排数","可买格数","买到概率"],
                   [[f"{good}/{total}" if total else "空池",str(current["useful_rows"]),str(cells),rate]],note)]


def _equipment_slots(result):
    check = result.get("slot_check")
    if not check:
        return []
    wearer = check["wearer"] or "普通干员"
    capacity = result["slot_capacity"]
    rank = (" · 精锐" if check["elite"] else " · 普通档") if capacity > 2 else ""
    need = check["needed"]
    space = (f"缺 {check['short_by']} 格" if not check["fits"] else
             f"剩 {check['spare_slots']} 格" if check["spare_slots"] else "刚好放满")
    title = f"{wearer}{rank}｜需 {need} 格，共 {capacity} 格，{space}"
    rows = []
    for i, piece in enumerate(check["items"]):
        role = piece["partner_for"] or ("共用转职球" if piece["name"] == "变形同构体" else "其他装备")
        row = [str(i + 1), piece["quality"] + piece["name"], role]
        if check["fits"]:
            stats = result["item_effects"][i]["verified_terms"]
            row.append(f"攻击力 +{stats['attack_percent_add']}%" if "attack_percent_add" in stats else "—")
        rows.append(row)
    headers = ["序号", "拟穿装备", "转职用途"]
    if check["fits"]:
        headers.append("自身加攻")
        note = "只列装备自身已核实的攻击力加成，不含盟约增益。其他效果另计。"
    else:
        note = "整套放不下。表中只核对格数，未结算任何转职或装备效果。"
    return [dict(_table("gear-slots-" + _digest(check), title, headers, rows, note),
                 title_operator=check["wearer"] or "")]


def _limited_budget(result):
    cap = result["max_refreshes"]
    current, threshold = result.get("current"),result["threshold"]
    bounds = result["refresh_bounds"]
    goal = display_probability(result["confidence"])
    target = "任一候选" if len(result["alternatives"])>1 else next(iter(result["alternatives"]))
    title = f"从下一排起买{target} · 目标{goal}"
    wallet = result.get("wallet")
    note = shop_funds.limit_note(result)
    if wallet and wallet["reserve"]:
        if current:
            note += f"手上{wallet['cash']}块，留{wallet['reserve']}块。"
        if threshold:
            note += f"含留款至少要有{threshold['cash_required']}块。"
    if not result["target_copies"]:
        note += result["reason"]
    else:
        note += f"每排{result['slots']}格，池中共{result['eligible_copies']}份，目标占{result['target_copies']}份。"
        if len(result["alternatives"])>1:
            note += "候选为"+"、".join(n for n,v in result["alternatives"].items() if v["copies"])+"。"
    if prices := result.get("purchase_prices"):
        note += "题设买价为"+"、".join(f"{n} {v} 块" for n,v in prices.items())+"。"
    def chance(p):
        return display_probability(p,miss=result["target_copies"]<result["eligible_copies"])
    if current:
        cash = current["budget"]
        free = result["free_refreshes"]
        rows = [[label,str(cash+money),str(cap+more),str(min(cap+more,free+gift)),chance(value)]
                for label,money,more,gift,value in (
                    ("原条件",0,0,0,current["buy_probability"]),
                    ("多1块",1,0,0,bounds["one_more_cash"]),
                    ("送1次免刷",0,0,1,bounds["one_more_free"]),
                    ("上限加1次",0,1,0,bounds["one_more_roll"]))]
        columns = ["条件","可花","手刷上限","其中免费","买到率"]
        note += "免刷也占次数，每行只改一项。"
        if phases := current["phases"]:
            last = phases[-1]
            note += f"原条件有{last['last']}排能刷完再买。"
            eligible = [n for n,v in result["alternatives"].items()
                        if v["copies"] and v["price"]<=last["highest_price"]]
            if len(eligible)<sum(bool(v["copies"]) for v in result["alternatives"].values()):
                note += f"第{last['first']}排起只买得起"+"、".join(eligible)+"。"
    elif threshold:
        columns = ["条件","可花预算","买到率"]
        rows = [["刚好过线",str(threshold["budget"]),chance(threshold["probability"])]]
        if threshold["budget"]:
            rows.insert(0,["少1块",str(threshold["budget"]-1),chance(threshold["previous_probability"])])
    else:
        columns = ["最多手刷","目标份数","买到率上限"]
        rows = [[str(cap),str(result["target_copies"]),chance(bounds["ceiling"])]]
    note += "按社区引擎估算。"
    if result.get("_condition_comparison"):
        title = "对照 · "+title
    return _table("shop-budget-"+_digest(result),title,columns,rows,note)


def _shop_budget(result):
    if result.get("_current_purchase"):
        return _shop_purchase(result)
    current, threshold = result.get("current"), result["threshold"]
    rows = {}
    certain = result["target_copies"] == result["eligible_copies"] > 0
    def chance(value):
        return display_probability(value, miss=not certain)

    if threshold:
        minimum = threshold["budget"]
        if minimum:
            rows[minimum-1] = ["少一块", chance(threshold["previous_probability"])]
        rows[minimum] = ["刚好过线", chance(threshold["probability"])]
    if current:
        budget = current["budget"]
        label = "当前" if budget not in rows else "当前 · " + rows[budget][0]
        rows[budget] = [label, chance(current["buy_probability"])]
    tables = ([_shop_shortlist(result)] if "shortlist" in result else
              [_shop_priority(result)] if "priority" in result else [])
    if "max_refreshes" in result:
        if tables and result.get("_condition_comparison"):
            tables[0]["title"] = "对照 · " + tables[0]["title"]
        return tables + [_limited_budget(result)]
    if not rows:
        return tables
    target = display_probability(result["confidence"])
    title = f"{result['ban_code']} · {result['level']} 本 · 买到任一张的目标为 {target}"
    detail = result["alternatives"]
    eligible = [name for name, data in detail.items() if data["copies"]]
    note = "、".join(eligible) + "任一张即可。" if eligible else ""
    if prices := result.get("purchase_prices"):
        note += "题设买价为" + "、".join(f"{n} {v} 块" for n, v in prices.items()) + "。"
    if result.get("reason"):
        note += result["reason"]
    if current and current["phases"]:
        final = current["phases"][-1]
        final_names = [name for name in eligible if detail[name]["price"] <= final["highest_price"]]
        free = result["free_refreshes"]
        note += f"当前最多刷 {final['last']} 排" + (f"，含免费 {free} 排。" if free else "。")
        if len(final_names) < len(eligible):
            note += f"第 {final['first']} 排起只买得起" + "、".join(final_names) + "。"
    elif current and eligible:
        note += "当前预算不够刷新后买牌。"
    note += f"目标剩 {result['target_copies']} 份，当前可抽共 {result['eligible_copies']} 份。"
    if (wallet := result.get("wallet")) and wallet["reserve"]:
        if current:
            note += f"手上{wallet['cash']}块，留{wallet['reserve']}块，可花{wallet['available']}块。"
        if threshold:
            note += f"要过线并留{wallet['reserve']}块，手上至少要有{threshold['budget']+wallet['reserve']}块。"
    note += "按社区引擎估算，未列占用按满库存。"
    if result.get("_condition_comparison"):
        title = "对照 · " + title
        for table in tables:
            table["title"] = "对照 · " + table["title"]
    budget_label = "可花预算" if wallet and wallet["reserve"] else "总预算"
    return tables + [_table("shop-budget-" + _digest(result), title, [budget_label, "对照", "买到概率"],
                   [[str(b), *row] for b, row in sorted(rows.items())], note)]


def _lineups(result):
    rows = []
    shopping = bool(result.get("offers"))
    switching = "keep" in result
    cases = result.get("offers") or result.get("combinations") or [result]
    has_transfer = any(p.get("wearer") for case in cases for p in case.get("plans", []))
    headers = ["先买", "还要补谁"] if shopping else ["凑到的人数", "补谁"]
    if switching:
        headers.append("换下")
    if has_transfer:
        headers.append("转职")
    headers.extend(["最低买价" if shopping else "总买价", "余位"])
    for case in cases:
        if shopping and not case["feasible"]:
            reason = f"还少 {case['short_by']} 格" if case.get("short_by") else case["reason"]
            rows.append([case["first"], reason] + ["—"] * (len(headers)-2))
        for plan in case.get("plans", []):
            if shopping:
                more = case["example_remaining"]
                count = len(case.get("last_card_choices", []))
                who = f"{more[0]}等 {count} 人任选一" if count > 1 and not (switching or has_transfer) else "、".join(more)
                row = [case["first"], who or "已凑齐"]
            else:
                count = "、".join(f"{k} {n}" for k, n in plan["counts"].items())
                row = [count, "、".join(plan["buy"]) or "无需补人"]
            if switching:
                row.append("、".join(plan.get("remove", [])) or "无")
            if has_transfer:
                gear = "无"
                if plan.get("wearer"):
                    item = result["transfer"]["equipment"][1]
                    gear = plan["wearer"] + "带" + ("进阶" if item["quality"] == "进阶" else "") + item["name"]
                row.append(gear)
            rows.append([*row, str(plan["cost"]), str(case["seats_left"])])
    if not rows:
        return []
    title = f"{result['ban_code']} · {result['level']} 本补位 · {result['slots']} 个空位"
    if result.get("targets"):
        title += " · " + "、".join(f"{k} {n}" for k, n in result["targets"].items())
    note = "原阵容为" + ("、".join(result["owned"]) or "空") + "。只计新增干员买价，未计刷新和卖出。"
    if not shopping and result.get("targets"):
        note += f"表中列出{len(rows)}组补位示例。"
    if result["excluded"]:
        note += "已排除" + "、".join(result["excluded"]) + "。"
    if has_transfer:
        note += "转职还要同穿变形同构体，共用两格。"
    return [_table("lineup-" + _digest(result), title, headers, rows, note)]


_BUILDERS = {
    "measured_overtime": _overtime,
    "plan_lineup": _lineups,
    "plan_shop_budget": _shop_budget,
    "plan_shop_finish": _shop_finish,
    "plan_joint_shops": _joint_shops,
    "plan_pair_lineups": _pair_lineups,
    "plan_roster_coverage": _roster_coverage,
    "plan_beacon_gift": _beacon_gift,
    "plan_reward_buys": _reward_buys,
    "plan_reward_chain": _reward_chain,
    "plan_shop_freeze": _shop_freeze,
    "lookup_round_rewards": _round_rewards,
    "plan_round_budget": _round_budget,
    "plan_collection": _collection,
    "project_shop_actions": _peer_shop,
    "check_terminal_dps": _peer_dps,
    "plan_round_hunt": _round_hunt,
    "plan_level_route": _level_route,
    "plan_cash_items": _cash_items,
    "plan_refresh_income": _refresh_income,
    "run_round_progress": _round_progress,
    "run_normal_defense": _defense,
    "plan_hidden_swaps": _hidden_swaps,
    "run_coop_assault": _coop_assault,
    "run_lane_defense": _lane,
    "plan_board_transfer": _board_transfer,
    "compare_defense_boards": _board_contrast,
    "run_facing_defense": _facing,
    "plan_lane_gear": _lane_gear,
    "plan_lane_purchase": _lane_purchase,
    "plan_lane_summons": _lane_summons,
    "compare_lane_boards": _lane_boards,
    "plan_lane_waves": _lane_waves,
    "plan_coupon": _coupon,
    "plan_equipment_picks": _gear_picks,
    "plan_hammer_rewards": _hammer_rewards,
    "evaluate_equipment": _equipment_slots,
    "plan_gear_recovery": _gear_recovery,
    "plan_pair_promotion": _pair_promotion,
    "plan_sale": _sale_plan,
    "plan_smith_upgrades": _smith_upgrades,
    "measured_skill_axis": _axis_tables,
    "run_battle_experiment": lambda r: _axis_tables(r) + _battle_targets(r) + _share_tables(r) + _goal_tables(r),
    "clementia_agility_examples": _clementia,
    "compare_round15_clementia_bosses": _round15,
    "prepared_round15_tradeoff": _round15,
    "prepared_swallow_sensitivity": _swallow,
    "calculate_swallow_sensitivity": _swallow,
    "simulate_clementia_s3": _single_simulation,
    "compare_damage_windows": _window_comparison,
    "compare_secondary_conversion": _conversion,
    "calculate_draw_probability": _probability,
    "plan_layer_deadline": _layer_deadline,
    "calculate_skill_stacks": _skill_stacks,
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


def scan_dps(result):
    """One measured DPS series per focus slot and target. Keep simultaneous units separate."""
    axis = result.get("sweep")
    metric = result.get("metric")
    window = result.get("window_s")
    if (not axis or not result.get("_partial_verified") or result.get("warnings")
            or metric not in ("damage","leader_damage") or not window or window<=0):
        return
    for plan in result["plans"]:
        roster = {u["uid"]:u for u in plan["roster"]}
        slots = plan.get("focus") or []
        if not slots or any(s not in roster for s in slots):
            continue
        labels = [_battle_unit_label(roster[s]) for s in slots]
        if len(set(labels)) != len(labels):
            labels = [f"{i} {v}" for i,v in enumerate(labels,1)]
        samples = sorted(plan["points"],key=lambda p:p["x"])
        if len(samples)<2 or any(not p.get("complete") for p in samples):
            continue
        by_target = [{f["target"]:f for f in p["fights"]} for p in samples]
        for key,meta in result["targets"].items():
            rows = []
            for p,lookup in zip(samples,by_target):
                fight = lookup.get(key,{})
                values = [fight.get("units",{}).get(s,{}).get(metric) for s in slots]
                if fight.get("warnings") or not all(type(v) in (float,int) and isfinite(v) for v in values):
                    break
                rows.append([p["x"],*(v/window for v in values)])
            else:
                yield plan["label"], meta.get("label") or meta.get("name") or key, labels, rows


def _scan_dps_tables(result):
    scenario = battle_scenario_id(result)
    axis = result["sweep"]["name"]
    measure = "主目标" if result["metric"]=="leader_damage" else "全部目标"
    tables = []
    # Each row is one state at one measured point. Slice operator columns for mobile.
    for index,(label,target,subjects,rows) in enumerate(scan_dps(result)):
        for start in range(0,len(subjects),4):
            table = _table(f"scan-dps-{scenario}-{index}-{start}", f"{label}｜{target}",
                           [axis+"层",*subjects[start:start+4]],
                           [[str(x),*(_number(v,2) for v in values[start:start+4])] for x,*values in rows],
                           f"{result['model']} · {measure}窗口 DPS（点/战斗秒），按 {result['window_s']} 战斗秒计算，"
                           f"每档 {len(result['seeds'])} 个种子，表内仅列实测层数。")
            tables.append(dict(table,appendix=True))
    return tables
