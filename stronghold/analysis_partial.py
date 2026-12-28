"""Summarize what local tools established when a question cannot be fully resolved."""

from collections.abc import Sequence
from .battle_clock import clock_label
from .case_details import case_details, initial_comparison
from .packet_evidence import limit_label
from .probability import display_probability
from .shop_history import describe_misses
from math import isfinite


_COVENANT_EFFECTS = {
    "attack_speed_bonus": ("攻速增加", ""),
    "attack_speed_duration_s": ("持续", " 秒"),
    "attack_increase_percent": ("攻击力增加", "%"),
    "health_increase_percent": ("生命上限增加", "%"),
    "true_damage_per_proc": ("每次触发造成真实伤害", ""),
    "additional_arts_damage_attack_percent": ("单次附加法术伤害为攻击力的", "%"),
    "enemy_resistance_reduction_cap": ("法术抗性最多降低", " 点"),
}


def _number(value) -> bool:
    return type(value) in (int, float) and isfinite(value)


def _excerpt(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "……"


def _eligible_covenant_values(result: dict) -> dict:
    values = dict(result.get("base", {}))
    if values.get("target_eligible") is False:
        values.clear()
    threshold = result.get("threshold", {})
    if threshold.get("met") is True:
        values.update(threshold)
    return values


def covenant_finding(result: dict) -> str:
    if result.get("error") or not isinstance(result.get("covenant"), str) or not _number(result.get("layers")):
        return ""
    members = result.get("member_count")
    setup = f"{result['covenant']} {result['layers']} 层" + (f"、{members} 人" if _number(members) else "")
    if result.get("analysis_input", {}).get("assumed_members"):
        setup += "（示例人数）"
    if result.get("activation_met") is False:
        minimum = result.get("minimum_members")
        return f"{setup}时未激活，至少需要 {minimum} 人。" if _number(minimum) else f"{setup}时未激活。"
    values = _eligible_covenant_values(result)
    effects = [f"{label} {values[key]:g}{unit}" for key, (label, unit) in _COVENANT_EFFECTS.items()
               if _number(values.get(key))]
    if not effects:
        return ""
    condition = "（以基础效果已激活为前提）" if result.get("activation_met") is None else ""
    return setup + condition + "时，" + "，".join(effects) + "。"


def _covenant_sweep(results: list[dict]) -> str:
    ordered = sorted(results, key=lambda result: result["layers"])
    first = ordered[0]
    values = [_eligible_covenant_values(result) for result in ordered]
    effects = []
    for key, (label, unit) in _COVENANT_EFFECTS.items():
        if all(_number(row.get(key)) for row in values):
            levels = "／".join(f"{row[key]:g}{unit}" for row in values)
            effects.append(f"{label} {levels}")
    if not effects:
        return ""
    layers = "／".join(str(result["layers"]) for result in ordered)
    return f"{first['covenant']} {first['member_count']} 人，取 {layers} 层，" + "，".join(effects) + "。"


def _operators(result: dict) -> list[str]:
    findings = []
    for row in result.get("roster", []):
        names = row.get("names", [])
        covenants = "、".join(row.get("covenants", []))
        if names and covenants and _number(row.get("tier")):
            findings.append(f"{names[0]}为 {row['tier']} 阶干员，盟约为{covenants}。")
    for row in result.get("skills", []):
        if not row.get("operator") or not row.get("title") or not _number(row.get("skill_number")):
            continue
        for rank, group in (("rank_4", "初始"), ("rank_7", "精锐")):
            details = row.get(rank) or {}
            values = [f"{label} {details[key]:g}{unit}" for key, label, unit in (
                ("initial_sp", "初始技力", ""),
                ("sp_cost", "所需技力", ""),
                ("listed_duration_s", "资料表所列时长", " 秒"),
            ) if _number(details.get(key))]
            description = details.get("description")
            if description:
                values.append(str(description))
            if values:
                findings.append(
                    f"{row['operator']}技能 {row['skill_number']}「{row['title']}」（{group}），"
                    + "，".join(values).rstrip("。") + "。"
                )
    return findings


def _bosses(result: dict) -> list[str]:
    if not _number(result.get("round")) or not result.get("mode"):
        return []
    findings = []
    for boss in result.get("bosses", [])[:2]:
        defense = boss.get("hidden_core_base_defense")
        resistance = boss.get("hidden_core_base_arts_resistance")
        if boss.get("name") and _number(defense) and _number(resistance):
            findings.append(f"{result['mode']}第 {result['round']} 回合的{boss['name']}，隐秘核心基础防御 "
                            f"{defense:,.0f}，法术抗性 {resistance:g}。")
    return findings


def _reference_excerpts(rows: Sequence[dict]) -> list[str]:
    findings = []
    for row in rows:
        title, text = row.get("subject") or row.get("title"), row.get("text")
        if not isinstance(title, str) or not isinstance(text, str) or not text.strip():
            continue
        findings.append(f"「{_excerpt(title, 42)}」资料摘录　{_excerpt(text, 115)}")
    return findings


def _round15_damage(result: dict) -> list[str]:
    duration = result["battle_duration_s"]
    layers = [result["plans"][side].get("aegir_layers") for side in ("A", "B")]
    scenario = f"，阿戈尔层数按方案 A／B 为 {layers[0]}／{layers[1]}" if all(_number(value) for value in layers) else ""
    lines = [f"{duration:g} 战斗秒（约 {duration / 1.5:g} 现实秒），仅首轮 S3 及前后普攻，方案 A／B{scenario}。"]
    for row in result["bosses"]:
        windows = [row[f"plan_{side}"]["battle_window"] for side in ("a", "b")]
        values = [("≥" if window["incomplete_trials"] else "") + f"{window['mean_damage'] / 1e4:.2f}" for window in windows]
        lines.append(f"{row['boss']['alias']}  {'／'.join(values)} 万")
    if summary := result.get("equal_mean"):
        values = [summary[f"plan_{side}"]["battle_window"]["mean_damage"] / 1e4 for side in ("a", "b")]
        lines.append(f"各领袖权重 1/6，汇总 {values[0]:.2f}／{values[1]:.2f} 万。")
    return lines


def _first_s3_damage(result: dict) -> str:
    inputs = result["inputs"]
    rank = "精锐" if inputs.get("elite") else "普通"
    agility = inputs.get("agility_layers")
    coverage = f"{agility} 层灵巧" if agility is not None else "无灵巧覆盖"
    layers = f"、阿戈尔 {inputs['aegir_layers']} 层" if "aegir_layers" in inputs else ""
    return f"{rank}克莱门莎，{coverage}{layers}，首轮 S3 平均伤害 {result['mean_damage'] / 1e4:.2f} 万。"


def _event_damage(result: dict) -> list[str]:
    if "equipment" in result.get("matrix", {}):
        from .experiment_matrix import equipment_name
        matrix = result["matrix"]
        lines = [f"实测 {len(result['plans'])} 组装备，以下只列各状态第一名。"]
        for target, ranking in matrix.get("rankings", {}).items():
            row = ranking["rows"][0]
            name = equipment_name(matrix["equipment"], row["label"])
            lines.append(f"{result['targets'][target].get('label', target)}  {name}  DPS {row['dps']:,.2f}")
        return lines
    kind = {
        "round15_profile": "固定状态下的累计施加伤害",
        "round15": "实扣领袖生命" if result["metric"] == "leader_damage" else "实扣目标生命",
    }.get(result["target_kind"], "实扣目标生命")
    lines = [f"{clock_label(result)}，{len(result['targets'])} 个目标、{result['simulations']} 场。{kind}如下。"]
    sweep = result.get("sweep")
    points = [-1] if not sweep else [0, -1]
    for index in points:
        plans = result["plans"]
        layer = plans[0]["points"][index].get("x")
        if layer is not None and sweep:
            lines.append(f"{layer} 层{sweep['name']}")
        lines.append("／".join(plan["label"] for plan in plans))
        for target_id, target in result["targets"].items():
            name = target.get("label") or target["name"]
            if result["target_kind"] == "fixed":
                stats = target.get("stats") or {}
                name += "".join(f" {label} {stats[key]}" for key,label in (("def","防御"),("res","法抗")) if key in stats)
            amounts = [plan["points"][index]["target_values"][target_id]["value"] / 1e4 for plan in plans]
            lines.append(f"{name}  {'／'.join(f'{amount:.2f}' for amount in amounts)} 万")
    lines.extend(result["warnings"][:2])
    return lines


def _isolated_results(result: dict) -> list[str]:
    body = result.get("result")
    rows = body.get("cases", []) if isinstance(body, dict) else []
    if not isinstance(rows, list):
        return []
    values = []
    for row in rows[:4]:
        if not isinstance(row, dict) or type(row.get("value")) not in (int, float):
            continue
        value = row["value"]
        if abs(value) <= 1e100 and isfinite(value) and isinstance(row.get("metric"), str) and isinstance(row.get("unit"), str):
            values.append(f"{row['metric'][:32]}  {value:g} {row['unit'][:12]}（按该算例的输入）")
    return values


def _packet_results(result: dict) -> list[str]:
    # Give each case a place before additional target states consume the display limit.
    def number(value):
        rounded = f"{value:,.2f}".rstrip("0").rstrip(".")
        if value < result["cap"] <= round(value, 2):
            return f"<{result['cap']:,}"
        return rounded

    lines = []
    for case in result.get("cases", []):
        label = _excerpt(case["label"], 60)
        rows = case.get("rows")
        if not rows:
            lines.append((0, f"{label} · 面板 {number(case['panel'])}"))
            continue
        if type(result.get("hit_limit")) is bool:
            label += f"（{limit_label(result['hit_limit'])}）"
        for index, (target, x, before, at) in enumerate(rows):
            if result.get("max_x") and case.get("varies", True):
                if x is None:
                    detail = f"至 x={result['max_x']} 未取消，末档 {number(before)}"
                else:
                    prev = f"前一档 {number(before)}，" if x else ""
                    detail = f"{prev}x={x} 首次取消（判定值 {number(at)}）"
            else:
                detail = f"判定值 {number(at)}，整段取消，实伤 0" if at is not None else f"实伤 {number(before)}"
            lines.append((index, f"{label} · {target} · 单段{detail}"))
    return [text for _, text in sorted(lines, key=lambda pair: pair[0])]


def partial_analysis_text(gap: str, tool_results: Sequence[tuple[str, dict]], *,
                          include_damage_values: bool = True, include_references: bool = True,
                          shop_context=None, initial_preview="") -> str:
    """Report source facts and supported calculations without treating them as a full answer."""
    calculations: dict[str, None] = {}
    shop_values: dict[str, None] = {}
    shop_warning = ""
    sweeps: dict[tuple[str, int], list[dict]] = {}
    facts: dict[str, None] = {}
    references: dict[str, None] = {}
    packets: dict[str, None] = {}
    damage: dict[str, None] = {}
    other: dict[str, None] = {}
    warnings: dict[str, None] = {}
    # A Python expression can repeat numbers from a rejected experiment. Its
    # result does not carry a verifiable link to a particular battle or plan.
    rejected_battle = any(
        name == "run_battle_experiment" and (not row.get("complete") or row.get("_partial_verified") is not True)
        for name, row in tool_results
    )
    has_battle = any(name == "run_battle_experiment" for name, _ in tool_results)
    damage_limit = 9
    for tool, result in tool_results:
        if result.get("error"):
            continue
        if tool == "calculate_shop_odds" and result.get("stock"):
            from .shop_probability import matches_shop_conditions, window_probability
            target = result["inputs"]["operator"]
            inputs = result["inputs"]
            if shop_context and not result.get("sale") and not matches_shop_conditions(shop_context, inputs):
                shop_warning = "已略去与题目条件不符的商店试算。"
                continue
            facts[f"联合终极模拟社区模型中，{target}为{result['tier']}阶，共享初始库存{result['target_copies']}张。"] = None
            past = inputs.get("observed_level", inputs["level"])
            observation = []
            if inputs.get("missed_by_level"):
                observation.append(f"此前{describe_misses(inputs['missed_by_level'])}未中")
            elif inputs.get("missed_rows"):
                observation.append(f"此前{past}本{inputs['missed_rows']}排未中")
            if inputs.get("seen_rows"):
                observation.append(f"此前{past}本{inputs['seen_rows']}排至少见过一次，未购买")
            if inputs.get("first_hit_row"):
                observation.append(f"此前{past}本第{inputs['first_hit_row']}排首次见到，未购买")
            other_taken = inputs.get("other_same_tier_taken", 0)
            other_stock = f"同阶其他卡已占用{other_taken}张" if other_taken else "其余卡满库存"
            active = inputs.get("not_banned_covenants")
            if active:
                observation.append("明确未禁用" + "、".join(active))
            if inputs.get("rows") and "rows_only" in result and not result.get("sale"):
                future = ("后续同局依次看" + describe_misses(inputs["rows_by_level"])
                          if inputs.get("rows_by_level") else f"后续{inputs['level']}本")
                situation = [*observation, future, f"目标已占用{inputs.get('taken_copies', 0)}张",
                             other_stock]
                if inputs.get("missed_offers"):
                    situation.append(f"此前{inputs['missed_offers']}次晋升奖励未中")
                retained = inputs.get("target_retained") or shop_context and shop_context.get("target_retained")
                if retained:
                    situation.append("已知留池")
                chance = result.get("rows_only_if_retained") if retained else result["rows_only"]
                if chance is not None:
                    shop_values[f"{target}（{'，'.join(situation)}），普通商店{inputs['rows']}排至少出现一次的概率"
                                f"为{window_probability(result, retained=retained)}。{result.get('ban_condition','')}"] = None
            if taken := result["inputs"].get("taken_copies"):
                conditions = [f"目标已占用{taken}张，剩{result['remaining_copies']}张", other_stock]
                if inputs["banned_covenants"]:
                    conditions.append("已禁" + "、".join(inputs["banned_covenants"]))
                conditions.extend(observation)
                mean = result["mean_rows_if_obtainable"]
                summary = f"平均{mean:.2f}面见到" if mean is not None else "当前条件下刷不到"
                shop_values[f"{target}（{'，'.join(conditions)}），{inputs['level']}本下一排命中率"
                            f"{display_probability(result['next_row'])}，{summary}。"] = None
            if sale := result.get("sale"):
                size = result["inputs"]["tier_size"]
                scope = f"同阶{size}种" if size else "按可行禁用组合加权"
                if sale.get("layers"):
                    values = "，".join(f"{name} {pair['sell_single']:.2f} 对 {pair['sell_elite']:.2f} 层"
                                      f"（{pair['lead_pct']:+.2f}%）" for name, pair in sale["layers"].items())
                    calculations[f"{target}已留池，{scope}，同阶保底格{sale['draws']}抽，出售回池、无其他占牌。"
                                 f"盟约激活时，单卖与精锐后卖的叠层期望分别为{values}。"] = None
                    continue
                calculations[f"{target}已留池，{scope}，仅计同阶保底格{sale['draws']}抽。按出售回池、"
                             f"第三张双倍、其余无人占牌，单卖与精锐后卖分别相当于普通叠层"
                             f"{sale['sell_single']:.3f}次和{sale['sell_elite']:.3f}次，"
                             f"精锐后卖相对变化{sale['lead_pct']:+.2f}%。"] = None
        elif tool == "calculate_skill_stacks":
            for case in result.get("cases", []):
                label = "精锐" if case["elite"] else "普通"
                calculations[f"{label}{case['target']}（{case['covenant']}，正直教官 +{case['coach']}）"
                             f"按社区模型开技 {case['casts_to_cap']} 次，战斗中最多新增 {case['max_stacks']} 层，"
                             "以盟约激活且辅助生效为条件，不含休整。"] = None
        elif tool == "evaluate_covenant":
            if result.get("analysis_input", {}).get("sampled_layers") and result.get("activation_met") is not False:
                key = (result["covenant"], result["member_count"])
                sweeps.setdefault(key, []).append(result)
            elif finding := covenant_finding(result):
                calculations[finding] = None
        elif tool == "lookup_operator":
            facts.update(dict.fromkeys(_operators(result)))
        elif tool == "lookup_round15_bosses":
            facts.update(dict.fromkeys(_bosses(result)))
        elif tool == "search_reference":
            references.update(dict.fromkeys(_reference_excerpts(result.get("matches", [])[:1])))
        elif tool == "evaluate_equipment":
            rows = [row for row in result.get("equipment_references", {}).values() if row]
            references.update(dict.fromkeys(_reference_excerpts(rows[:2])))
        elif tool == "calculate_sp_readiness" and _number(result.get("qualified_events_needed")):
            other[f"还差 {result['missing_sp']:g} 点技力，需要 {result['qualified_events_needed']:g} 次有效事件。"] = None
        elif not include_damage_values:
            continue
        elif tool == "calculate_hit_scan":
            packets.update(dict.fromkeys(_packet_results(result)))
        elif tool == "compare_round15_clementia_bosses":
            damage.update(dict.fromkeys(_round15_damage(result)))
        elif tool == "simulate_clementia_s3":
            damage[_first_s3_damage(result)] = None
        elif tool == "run_battle_experiment":
            # A finished subprocess is not necessarily valid evidence. The
            # orchestration layer marks results only after checking the model,
            # target conditions and completed fights.
            if not result.get("complete") or result.get("_partial_verified") is not True:
                for warning in result.get("warnings", ()):
                    if isinstance(warning, str) and warning.strip():
                        warnings[_excerpt(warning, 240)] = None
                if not result.get("warnings"):
                    warnings["有仿真未通过完成状态或题设条件检查。"] = None
                continue
            lines = _event_damage(result)
            if not damage and result.get("complete") and not result.get("sweep") and len(result["plans"]) <= 4:
                damage_limit = max(damage_limit, min(len(lines), 18))
            damage.update(dict.fromkeys(lines))
        elif (tool == "calculate_python" and not rejected_battle
              and (has_battle or result.get("execution") != "isolated_python")):
            other.update(dict.fromkeys(_isolated_results(result)))

    for rows in sweeps.values():
        if finding := _covenant_sweep(rows):
            calculations[finding] = None
    sections = [gap]
    if shop_warning:
        sections.append(shop_warning)
    if shop_values:
        sections.append("已算出的商店结果\n" + "\n".join(list(shop_values)[:6]))
    details = case_details(tool_results) if include_damage_values and not rejected_battle else None
    if details:
        comparison = initial_comparison(tool_results, details, initial_preview)
        if summary := details.summary(comparison=comparison):
            sections.append(summary)
    if other:
        sections.append("已算出的数值\n" + "\n".join(list(other)[:8]))
    if packets:
        rows = list(packets)
        if len(rows) > damage_limit:
            # Sample across scenarios so a long first build cannot crowd out the second.
            # Keep adjacent unmodified/triggered hits together when possible.
            rows = rows[:2] + [rows[i * (len(rows) - 1) // (damage_limit - 2)] for i in range(1, damage_limit - 1)]
            rows.append(f"仅列出 {damage_limit}/{len(packets)} 条。")
        sections.append("已算出的面板或单段数值（不代表整场输出）\n" + "\n".join(rows))
    if calculations:
        sections.append("已算出的盟约效果\n" + "\n".join(list(calculations)[:4]))
    if damage:
        displayed = list(damage)[:damage_limit]
        if len(damage) > damage_limit:
            displayed.append(f"还有 {len(damage) - damage_limit} 条已算结果未在此列出。")
        sections.append("已完成的伤害计算\n" + "\n".join(displayed))
    if warnings:
        sections.append("未计入已完成结果的仿真提示\n" + "\n".join(list(warnings)[:4]))
    if include_references and (facts or references):
        local_findings = list(facts)[:4]
        if len(local_findings) < 2 and not (details and details.rows) and not (shop_values or shop_warning):
            local_findings.extend(list(references)[:2 - len(local_findings)])
        if local_findings:
            sections.append("本地查到的资料\n" + "\n".join(local_findings))
    return "\n\n".join(sections)


def recover_partial_answer(
    reason: str, tool_results: Sequence[tuple[str, dict]], *, include_damage_values: bool = True,
    complete: bool = False,
) -> str | None:
    """Recover local measurements without claiming a calculation that failed.

    A complete two-plan, fixed-window experiment can be presented directly even
    when the model failed to write prose. Other experiments retain the explicit
    partial-result label because rankings and scans may need additional work.
    """
    verified = [result for tool, result in tool_results if tool == "run_battle_experiment"
                and result.get("complete") and result.get("_partial_verified") is True]
    if (complete and include_damage_values and len(verified) == 1 and not verified[0].get("sweep")
            and len(verified[0].get("plans", ())) == 2):
        result = verified[0]
        try:
            if not result.get("seeds") or not result.get("targets"):
                return None
            setups = []
            for plan in result["plans"]:
                if not plan.get("roster") or not plan.get("focus") or len(plan.get("points", ())) != 1:
                    return None
                point = plan["points"][0]
                if not all(_number(point.get("target_values", {}).get(target, {}).get("value"))
                           for target in result["targets"]):
                    return None
                units = []
                for unit in plan["roster"]:
                    skill = unit.get("skillIndex")
                    item_text = "、".join(unit.get("items") or ()) or "无装备"
                    units.append(f"{unit['name']}" + (f" S{skill + 1}" if type(skill) is int else "") + f"（{item_text}）")
                setups.append(f"{plan['label']}：" + "、".join(units) + f"。层数 {plan.get('layers', {})}。")
            rows = _event_damage(result)
        except (KeyError, TypeError, IndexError):
            rows = []
        if rows:
            return (reason + "\n\n已完成的同条件实测\n" + "\n".join(setups)
                    + f"\n随机种子 {', '.join(map(str, result['seeds']))}。\n" + "\n".join(rows))
    if complete:
        return None
    answer = partial_analysis_text(reason, tool_results, include_damage_values=include_damage_values)
    return answer if answer != reason else None
