"""Build readable working from tool evidence. No model-supplied formula markup."""
from dataclasses import replace
from decimal import Decimal as D
from math import isclose

from .hit_math import CAP, damage, inspire, mitigation, number as fmt, panel, step
from .report_image import Chart, Series


_TYPES = {"physical": "物理", "arts": "法术", "elemental": "元素", "true": "真实", "panel": "面板"}


def working(key, title, steps):
    return dict(kind="derivation", id="working-" + key, title=title, steps=steps)


def _panel_steps(case, p, x, support):
    steps = []
    if support:
        if inspire(support, steps=steps) != p["final_flat"]:
            raise ValueError("鼓舞与面板不符")
    base = p["attack"] + p["attack_step"] * x
    if p["attack_step"]:
        step(steps, "基础攻击力", f'{fmt(p["attack"])} ＋ {fmt(p["attack_step"])} × {x}', base)
    total = p["bonus_pct"] + p["bonus_step_pct"] * x
    gear = case.get("转职装备合计加攻百分比", 0)
    parts = case.get("bonus_parts")
    if parts and len(parts) > 1:
        steps.append(["、".join(i["name"] for i in parts),
                      " ＋ ".join(fmt(i["pct"]) + "%" for i in parts) + " = " + fmt(p["bonus_pct"] - gear) + "%", False])
    if "六维件数" in case and "六维加攻档位" in case:
        elite, ordinary = case["六维件数"]
        high, low = case["六维加攻档位"]
        steps.append(["六人维多利亚 · 进阶装备与基础装备",
                      f'{elite} × {high}% ＋ {ordinary} × {low}% = {case["六维逐件加攻百分比"]}%', False])
    items = case.get("装备加攻明细", [])
    if items:
        extra = case["六维逐件加攻百分比"]
        steps.append(["、".join(name for name, _ in items) + ("与六人加成合计" if extra else "加攻"),
                      " ＋ ".join(f"{i}%" for i in ([extra] if extra else []) + [i for _, i in items])
                      + f" = {gear}%", False])
    if gear or p["bonus_step_pct"]:
        terms = [fmt(p["bonus_pct"] - gear) + "%"]
        if gear:
            terms.append(f"{gear}%")
        if p["bonus_step_pct"]:
            terms.append(f'{fmt(p["bonus_step_pct"])}% × {x}')
        steps.append(["攻击力加成合计", " ＋ ".join(terms) + " = " + fmt(total) + "%", False])
    expr = fmt(base) + (f" × (1 ＋ {fmt(total)}%)" if total else "")
    if p["final_flat"]:
        expr += " ＋ " + fmt(p["final_flat"])
    if total or p["final_flat"]:
        step(steps, "攻击面板", expr, panel(p, x), highlight=True)
    if p["scale"] != 1 or p.get("pre_mitigation_flat"):
        expr = fmt(panel(p, x)) + " × " + fmt(p["scale"])
        if p.get("pre_mitigation_flat"):
            expr += " ＋ " + fmt(p["pre_mitigation_flat"])
        step(steps, "结算防抗前的数值", expr, panel(p, x)*p["scale"] + p.get("pre_mitigation_flat", 0))
    return steps


def _hit(case, row, support):
    from .static_hits import _targets
    src = case["calculation_inputs"]
    kind = src["kind"]
    p = {key: D(v) for key, v in src["parameters"].items()}
    x = row[1] if row and row[1] is not None else src.get("max_x") or 0
    title = case["label"] + (f" · x = {x}" if src.get("max_x") else "")
    steps = _panel_steps(case, p, x, support)
    if kind == "panel":
        return title, steps
    target = row[0].split("/")[0]
    if src["custom_target"]:
        stat, ratio = D(src.get("target_stat") or 0), D(1)
    else:
        _, stat, ratio = next(t for t in _targets(kind, None, None) if t[0] == target)
        stat, ratio = D(str(stat)), D(ratio)
        title += " · " + target
    modified, effective = mitigation(p, stat)
    attr = {"physical":"防御", "arts":"法抗", "elemental":"元素抗性"}.get(kind)
    for label, start, flat, pct, value in (
        ("削减后", stat, "target_flat_reduction", "target_pct_reduction", modified),
        ("穿透后", modified, "ignore_flat", "ignore_pct", effective),
    ):
        if attr and (p.get(flat) or p.get(pct) or value != start):
            expr = f"max(0, {fmt(start)} − {fmt(p.get(flat, 0))})"
            if p.get(pct):
                expr += f" × (1 − {fmt(p[pct])}%)"
            step(steps, label + attr, expr, value)
    raw = panel(p, x)*p["scale"] + p.get("pre_mitigation_flat", 0)
    reduced = raw
    if attr and effective:
        regular = raw - effective if kind == "physical" else raw*(1-effective/100)
        reduced = max(raw/20, regular)
        expr = (f"{fmt(raw)} − {fmt(effective)}" if kind == "physical"
                else f"{fmt(raw)} × (1 − {fmt(effective)}%)")
        if regular < raw/20:
            expr = f"{fmt(raw)} × 5%"
        step(steps, attr + "结算" + (" · 触发保底" if regular < raw/20 else ""), expr, reduced)
    kj = D(src["kjerag_multiplier"])
    factor = p["factor"] + p["factor_step"] * x
    if p["factor_step"]:
        step(steps, "当前倍率", f'{fmt(p["factor"])} ＋ {fmt(p["factor_step"])} × {x}', factor)
    factors = [v for v in (kj, p["amp"], factor, ratio) if v != 1]
    mult = kj * p["amp"] * factor * ratio
    if len(factors) > 1:
        desc = "各项倍率相乘"
        if "kjerag_layers" in case:
            desc = f'谢拉格 {case["kjerag_layers"]} 层 · ' + ("寒冷或冻结" if case["cold"] else "无寒冷或冻结") + " · 合计倍率"
        step(steps, desc, " × ".join(map(fmt, factors)), mult)
    value = damage(p, x, kind, effective, kj, ratio)
    enabled = src.get("hit_limit", True)
    cancelled = enabled and value >= CAP
    if cancelled != (row[1] is not None) or float(value) != (row[3] if cancelled else row[2]):
        raise ValueError("计算过程与原始伤害判定不一致")
    if mult != 1 or not steps:
        step(steps, _TYPES[kind] + "段" + (" · 限伤判定前" if enabled else " · 未开启限伤"),
             f"{fmt(reduced)} × {fmt(mult)}", value, highlight=not enabled)
    if enabled:
        diff = abs(value - CAP)
        if cancelled and diff:
            if diff < D("0.01"):
                step(steps, "超过单段阈值", f"{fmt(value)} − {fmt(CAP)}", diff)
            else:
                steps.append(["超过单段阈值", f"{value:,.2f} − {fmt(CAP)} ≈ {diff:,.2f}", False])
        left = f"{value:,.2f}" if diff >= D("0.01") else fmt(value)
        steps.append(["本段达到阈值，整段取消" if cancelled else "本段未触发限伤",
                      f"{left} {'≥' if cancelled else '<'} {fmt(CAP)}  →  实伤 " + ("0" if cancelled else left), True])
    return title, steps


def _series(result, group):
    samples = group["samples"]
    cases = [c for c in result["cases"] if c.get("strike") == group["label"]]
    if len(cases) != len(group["indexes"]) or len(cases) > 3 or len(samples) < 2:
        return [], None
    names = [_TYPES[c["calculation_inputs"]["kind"]] + "段" for c in cases]
    lines = []
    for i, name in enumerate(names):
        label = name if names.count(name) == 1 else f"{name} {i+1}"
        lines.append(Series(label, tuple((n, values[i]/10000) for n, _, values, _ in samples)))
    if len(lines) > 1:
        lines.append(Series("合计", tuple((r[0], r[3]/10000) for r in samples)))
    label = group["label"]
    chart = Chart(label + "｜有效部署与实伤", "有效部署次数", "单次实伤（万）", tuple(lines),
                  note="每个点只改变鼓舞来源的部署加成。连线方便比较相邻整数次。",
                  connect_points=True)
    # Highlight an actual loss of a segment. Do not label a smooth change a breakpoint.
    for before, after in zip(samples, samples[1:]):
        if not any(a > 0 and b == 0 for a, b in zip(before[2], after[2])):
            continue
        cards = [dict(label=f"{n} 次部署", value=f"{total/1e4:.2f} 万", detail="鼓舞 ＋" + fmt(bonus))
                 for n, bonus, _, total in (before, after)]
        cards.append(dict(label="单次实伤变化", value=f"{after[3]/before[3]-1:+.2%}",
                          detail=f"{(after[3]-before[3])/1e4:+.2f} 万"))
        return [dict(kind="metrics", id="working-change", title=label, items=cards, spotlight=True)], chart
    return [], chart


def _fixed_comparison(results, tiers):
    """Compare actual submitted strikes. Never promote a deployment sweep over a build change."""
    from .hit_tiers import actual
    entries = {}
    for result in results:
        if result.get("max_x") or result.get("error"):
            continue
        groups = {}
        for case in result.get("cases", ()):
            src = case.get("calculation_inputs", {})
            if tiers and tiers.side(case) is None:
                continue
            if not src.get("custom_target") or len(case.get("rows", ())) != 1:
                continue
            label = case.get("strike") or case["label"]
            groups.setdefault(label, []).append(case)
        for label, segments in groups.items():
            # The model explicitly groups simultaneous hits via strike. Different
            # submissions are never summed, nor are alternative attack panels.
            if len(segments) > 1 and not all(c.get("strike") for c in segments):
                continue
            if len({c["panel"] for c in segments}) != 1:
                continue
            if any(c.get("cold") != segments[0].get("cold") or actual(c) != actual(segments[0])
                   for c in segments[1:]):
                continue
            values = {}
            for case in segments:
                _, first, before, _ = case["rows"][0]
                kind = case["calculation_inputs"]["kind"]
                values[kind] = values.get(kind, 0) + (0 if first == 0 else before)
            entries[label] = (result, segments, values, sum(values.values()))
    if len(entries) < 2:
        return None
    kinds = [kind for kind in _TYPES if any(kind in e[2] for e in entries.values())]
    if not 1 <= len(kinds) <= 3:
        return None
    rows = [[label, f'{segments[0]["panel"]:,.2f}',
             *(f"{values[k]:,.2f}" if k in values else "—" for k in kinds), f"{total:,.2f}"]
            for label, (_, segments, values, total) in entries.items()]
    components = [dict(kind="table", id="working-change", title="同一次命中的实际扣血",
                       headers=["方案", "攻击面板", *(_TYPES[k] for k in kinds), "合计"],
                       rows=rows, spotlight=True,
                       note="逐段判定后加总。0 表示本段未扣血，— 表示未列此类伤害。")]
    pairs = {}
    for label, entry in entries.items():
        result, segments, values, total = entry
        src = segments[0]
        side = tiers.side(src) if tiers else None
        # Without an explicit direction, show the alternative first but do
        # not assume the submission order determines the change in percent.
        if side is None:
            continue
        target = tuple(sorted((c["calculation_inputs"]["kind"], c["calculation_inputs"]["target_stat"] or "")
                              for c in segments))
        key = (src.get("cold"), result.get("hit_limit", True), target)
        pairs.setdefault(key, [[], []])[side].append(label)
    changes = []
    focus = None
    for a, b in pairs.values():
        if len(a) != 1 or len(b) != 1:
            continue
        base, target = entries[a[0]], entries[b[0]]
        focus = focus or (base, target)
        if base[-1]:
            changes.append([a[0] + " → " + b[0],
                            f"({target[-1]:,.2f} ÷ {base[-1]:,.2f} − 1) ≈ {target[-1]/base[-1]-1:+.2%}", True])
    if changes:
        components.append(working("totals", "相对基准的单次伤害变化", changes))
    if focus:
        control, selected = focus
    else:
        candidates = list(entries.values())
        control = candidates[0]
        selected = next((entry for entry in candidates
                         if tiers and tiers.side(entry[1][0]) == 1), None)
        if not selected:
            selected = next((entry for entry in candidates if entry[1][0]["panel"] != control[1][0]["panel"]),
                            candidates[-1])
    # Explain the new build using the same damage type that changed at the cap.
    affected = {c["calculation_inputs"]["kind"] for c in control[1] if c["rows"][0][1] == 0}
    case = max(selected[1], key=lambda c: (c["rows"][0][1] == 0, c["calculation_inputs"]["kind"] in affected))
    title, steps = _hit(case, case["rows"][0], selected[0].get("inspiration"))
    if steps:
        components.append(working("hit", title, steps))
    return components


def packet_working(results, *, tiers=None):
    if tiers and tiers.gap(results):
        return [], None
    if tiers or (results and len({c["strike"] for c in results[-1].get("cases", ()) if c.get("strike")}) > 1):
        if compared := _fixed_comparison(results if tiers else [results[-1]], tiers):
            return compared, None
    # Use the most recent verified batch. Within it, prefer the first cancelled
    # segment closest to the boundary. Do not combine unrelated trial batches.
    result = next((r for r in reversed(results) if r.get("cases") and not r.get("error")), None)
    if not result:
        return [], None
    if result.get("limit_pair") and not tiers:
        # For a verified switch comparison, illustrate the threshold even if
        # the uncapped scan happened to be submitted last.
        result = next((r for r in reversed(results) if r.get("limit_pair") and r.get("hit_limit", True)
                       and r.get("cases") and not r.get("error")), result)
    cases = result["cases"]
    if tiers:
        # For panels, scans and the default six bosses, still explain the
        # changed build even when the reference is closer to the limit.
        matches = [(r, [c for c in r["cases"] if tiers.side(c) == 1])
                   for r in reversed(results) if r.get("cases") and not r.get("error")]
        result, cases = next((r, selected) for r, selected in matches if selected)
    candidates = [(case, row) for case in cases for row in case.get("rows", ())]
    case, row = min(candidates, key=lambda pair: (pair[1][1] is None,
                    abs((pair[1][3] if pair[1][1] is not None else pair[1][2]) - CAP)), default=(cases[0], None))
    title, steps = _hit(case, row, result.get("inspiration"))
    group = None if tiers else next((g for g in result.get("deployment_series", ()) if g["label"] == case.get("strike")), None)
    components, chart = _series(result, group) if group else ([], None)
    if steps:
        components.append(working("hit", title, steps))
    if group and chart and len(group["indexes"]) > 1:
        samples = group["samples"]
        for before, after in zip(samples, samples[1:]):
            if any(a > 0 and b == 0 for a,b in zip(before[2], after[2])):
                steps = []
                parts = "、".join(_TYPES[c["calculation_inputs"]["kind"]] for c in cases
                                 if c.get("strike") == group["label"])
                for n, _, values, total in (before, after):
                    terms = " ＋ ".join(f"{v:,.2f}" for v in values)
                    steps.append([f"{n} 次部署 · {parts}", f"{terms} ≈ {total:,.2f}", False])
                components.append(working("totals", "同一次命中的实际扣血", steps))
                break
    if not group and row:
        chart = _scan_chart(case, row)
        if chart and result.get("limit_pair") and result.get("hit_limit", True):
            chart = replace(chart, note="本图按开启限伤计算。" + chart.note)
    return components, chart


def calculator_working(name, result, args):
    """One short, labelled derivation per kind of calculation, from actual output."""
    from .probability import display_probability
    r = result
    steps = []
    if name == "calculate_draw_probability" and r.get("model") == "等概率无放回抽样":
        n, k, d, m = (r[key] for key in ("population", "targets", "draws", "at_least"))
        title = f"从 {n} 项中抽 {d} 项 · {k} 项是目标"
        if m == 1:
            expr = f"1 − C({n-k}, {d}) ÷ C({n}, {d})"
        elif m > min(k, d):
            expr = "0"
        else:
            expr = f"Σ C({k}, i) × C({n-k}, {d} − i) ÷ C({n}, {d})"
        desc = f"等概率无放回 · 至少命中 {m} 项 · C 表示组合数"
        if expr.startswith("Σ"):
            desc += f" · i 从 {m} 到 {min(k,d)} 求和"
        steps.append([desc, f'{expr} → {display_probability(r["probability"])}', True])
        steps.append(["平均命中个数", f'{d} × {k} ÷ {n} ≈ {r["expected_hits"]:.5g}', False])
    elif name == "compare_skill_timing":
        a, b = r["clementia_windows_s"][0]
        title = f"克莱门莎首轮弹药 · 第 {a:g} 至 {b:g} 秒"
        for actor, timing in r["support"].items():
            hits = [(max(a, u), min(b, v if v is not None else b)) for u,v in timing["windows_s"]]
            overlaps = [(u,v) for u,v in hits if v > u]
            span = timing["coverage_seconds_by_round"][0]
            if 0 < len(overlaps) <= 3 and isclose(sum(v-u for u,v in overlaps), span, abs_tol=.0002):
                expr = " ＋ ".join(f"({fmt(v)} − {fmt(u)})" for u,v in overlaps)
                steps.append([actor + " · 与首轮重合", f"{expr} ≈ {fmt(span)} 秒", False])
            elif not span:
                steps.append([actor + " · 首轮无重合", "覆盖时间 = 0 秒", False])
    elif name == "calculate_shop_odds":
        draw = r.get("offer_draw")
        inputs = r.get("inputs", {})
        count = inputs.get("offers")
        if not draw or not count or inputs.get("rows") or inputs.get("rows_by_level"):
            return None
        n, k = draw["names"], draw["shown"]
        title = f'{inputs["operator"]} · {inputs["promotion_level"]} 本晋升奖励'
        steps.append([f'{n} 名里展示 {k} 名 · 目标没出现的组合',
                      f'C({n-1}, {k}) ÷ C({n}, {k}) = {draw["missed_sets"]} ÷ {draw["all_sets"]}', False])
        steps.append([f'各次独立 · {count} 次都没出现',
                      f'({n-k} ÷ {n})^{count} → {display_probability(r["offers_miss"])}', True])
        steps.append([f'{count} 次中至少出现一次',
                      f'1 − ({n-k} ÷ {n})^{count} → {display_probability(r["offers_only"])}', False])
    elif name == "lookup_ban_pool":
        shop = r.get("equipment_shop") or {}
        single = r.get("individual") or {}
        if shop and shop.get("distribution") in ("几何分布", "负二项分布") and shop.get("expected_refreshes"):
            title = f'{shop["level"]} 本 · 还需 {shop["copies"]} 件{shop["target"]}'
            p, mean = shop["per_refresh"], shop["expected_refreshes"]
            steps.append(["每刷出现率固定 · 平均还需刷几次",
                          f'{shop["copies"]} ÷ {p:.6g} ≈ {mean:.2f} 次', True])
            if shop["copies"] == 1 and shop.get("rows"):
                row = shop["rows"][-1]
                steps.append([f'{row["n"]} 刷内至少出现一次',
                              f'1 − (1 − {p:.6g})^{row["n"]} → {display_probability(row["cdf"])}', False])
        elif single and not shop and not r.get("shop"):
            title = single["name"] + "的留池概率"
            odds = single["retained"]
            if odds["probability"] is not None:
                steps.append(["按已知条件筛选 · 留池权重除以全部权重",
                              f'{odds["mass_numerator"]:,} ÷ {odds["mass_denominator"]:,} → '
                              + display_probability(odds["probability"]), True])
        else:
            return None
    elif name == "calculate_combat_attribute" and args:
        title = {"attack":"攻击力", "defense":"防御力", "max_hp":"生命上限"}.get(r["attribute"],"属性") + "的计算过程"
        for label, start, op, term, end in (
            ("固定加成", "original_attribute", "＋", sum(args.get("direct_flat", [])), "after_direct_add"),
            ("百分比加成", "after_direct_add", "×", r["direct_factor"], "after_direct_multiply"),
            ("最终加算", "after_direct_multiply", "＋", sum(args.get("final_flat", [])), "after_final_add"),
            ("最终乘算", "after_final_add", "×", r["final_factor"], "before_bounds"),
        ):
            if r[start] != r[end]:
                steps.append([label, f"{r[start]:,.8g} {op} {term:,.8g} ≈ {r[end]:,.8g}", False])
        if r["before_bounds"] != r["value"]:
            steps.append(["应用属性上下限", f'{r["before_bounds"]:,.8g} → {r["value"]:,.8g}', True])
    elif name == "calculate_attack_interval":
        title = "名义攻击间隔"
        speed = r["cooldown_attack_speed"]
        steps.append([f'面板攻速 {r["panel_attack_speed"]:g} · 计算取 {speed:g}',
                      f'{args["base_interval_seconds"]:g} × 100 ÷ {speed:g} ≈ {r["cooldown_seconds"]:.6g} 秒', True])
        if "estimated_frames_at_1x" in r:
            steps.append(["按指定方式取整", f'{r["cooldown_seconds"]:.6g} × {r["fps"]} → {r["estimated_frames_at_1x"]} 帧', False])
    elif name == "calculate_damage_packet":
        title = _TYPES.get(r["damage_type"], "单段") + "结算"
        raw, stat, after = r["raw"], r["effective_mitigation_stat"], r["after_mitigation"]
        steps.append(["初始数值", f'{args["attack"]:.8g} × {r["attack_multiplier"]:.8g} ＋ {args.get("added_attack",0):.8g} ≈ {raw:.8g}', False])
        if stat and after != raw:
            expr = f"{raw:.8g} − {stat:.8g}" if r["damage_type"] == "physical" else f"{raw:.8g} × (1 − {stat:.8g}%)"
            steps.append(["结算防抗与保底", f'max({r["floor_at_mitigation"]:.8g}, {expr}) ≈ {after:.8g}', False])
        if args.get("outgoing_multipliers"):
            terms = " × ".join(f"{v:.8g}" for v in args["outgoing_multipliers"])
            steps.append(["来源倍率", f'{after:.8g} × {terms} ≈ {r["after_outgoing_multipliers"]:.8g}', False])
        for effect in r["incoming_trace"]:
            label = {"multiplier":"目标倍率", "barrier":"屏障吸收"}.get(effect["kind"], "护盾抵消")
            steps.append([label, f'{effect["before"]:.8g} → {effect["after"]:.8g}', False])
    else:
        return None
    if steps and all(len(s[1]) <= 160 for s in steps):
        block = working(name, title, steps)
        if name == "calculate_shop_odds":
            block["promotion_target"] = inputs["operator"]
        elif name == "lookup_ban_pool" and not shop and single:
            block["retention_target"] = single["name"]
        return block


def _scan_chart(case, row):
    """Always include both sides of the first cancelled integer, even on a wide scan."""
    from .static_hits import _targets
    src = case["calculation_inputs"]
    end = src.get("max_x")
    if not end or not row or end < 2:
        return None
    kind = src["kind"]
    target = row[0].split("/")[0]
    if src["custom_target"]:
        stat, ratio = D(src["target_stat"] or 0), 1
    else:
        _, stat, ratio = next(t for t in _targets(kind, None, None) if t[0] == target)
    p = {key:D(v) for key,v in src["parameters"].items()}
    effective = mitigation(p, stat)[1]
    xs = {0, end, *range(0, end, (end+59)//60)}
    if row[1] is not None:
        xs.update((row[1], max(0, row[1]-1)))
    xs.update(pt[0] for group in case.get("samples_by_target", ()) for pt in group["x_before_cap_actual"])
    amounts = [(x, damage(p, x, kind, effective, D(src["kjerag_multiplier"]), ratio)) for x in sorted(xs)]
    if amounts[0][1] == amounts[-1][1]:
        return None
    limited = row[1] is not None
    lines = [Series("判定值" if limited else "实际扣血", tuple((x,float(y)/1e4) for x,y in amounts))]
    if limited:
        lines.append(Series("实际扣血", tuple((x,0 if y >= CAP else float(y)/1e4) for x,y in amounts)))
    note = f"扫描整数 0 至 {end}。连线仅示趋势。"
    if limited:
        note += f"从 {row[1]} 起本段被取消。"
    return Chart(case["label"] + "｜" + target, "输入值 x", "单段伤害（万）", tuple(lines),
                 connect_points=True, note=note)


def experiment_summary(result):
    """Use a completed batch only. Keep each target's own denominator."""
    if not result.get("complete") or result.get("warnings"):
        return None
    if result.get("rules", {}).get("skill_axis"):
        from .skill_axis import view
        data = view(result, 6)
        if data["count"] > 6:
            return None
        steps = []
        for row in data["rows"]:
            plan, x, target, _, pct, _, active, covered = row[:8]
            if not active or pct is None or not isclose(100*covered/active, pct, abs_tol=.01):
                continue
            name = result["targets"][target].get("label") or target
            label = " · ".join(filter(None, (plan, f"{x} 层" if x is not None else "", name)))
            steps.append([label, f"{covered:g} 秒 ÷ {active:g} 秒 ≈ {pct:.2f}%", False])
        if steps:
            return working("axis", "全窗技能覆盖率｜重合时长 ÷ 主力开技时长", steps)
    matrix = result.get("matrix", {})
    if not matrix.get("equipment") or not matrix.get("rankings"):
        return None
    from .report_components import equipment_name, _battle_unit_label
    plan = result["plans"][0]
    subject = "＋".join(_battle_unit_label(u) for u in plan["roster"] if u["uid"] in plan["focus"])
    rows = []
    for target, ranking in matrix["rankings"].items():
        if not ranking["rows"]:
            continue
        first, *others = ranking["rows"]
        delta = "—"
        if others:
            second = others[0]["value"]
            delta = ("并列" if second == first["value"] else
                     f'{(first["value"]/second-1):+.2%}' if second else "次项为零")
        label = result["targets"][target].get("label") or target
        rows.append([label, equipment_name(matrix["equipment"], first["label"]), f'{first["dps"]:,.2f}', delta])
    if rows and len(rows) <= 10:
        scope = "领袖" if result["metric"] == "leader_damage" else "全敌"
        return dict(id="working-rank", kind="table", title=f"{subject}｜各目标最高{scope}秒伤",
                    headers=["目标", "首位组合", "每秒伤害", "领先次项"], rows=rows,
                    note=f'{result["window_s"]:g} 战斗秒。按排名表中前两项的累计伤害计算差距。并列时仅列一项，详见完整排名。')
