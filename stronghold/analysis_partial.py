"""Summarize what local tools established when a question cannot be fully resolved."""

from collections.abc import Sequence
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
            if values:
                findings.append(
                    f"{row['operator']}技能 {row['skill_number']}「{row['title']}」（{group}），"
                    + "，".join(values) + "。"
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
    lines = [f"{duration:g} 秒累计伤害，方案 A／B{scenario}。"]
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
    kind = "实扣领袖生命" if result["target_kind"] == "round15" and result["metric"] == "leader_damage" else "实扣目标生命"
    lines = [f"{result['window_s']:g} 秒窗口，{len(result['targets'])} 个目标、{result['simulations']} 场。{kind}如下。"]
    points = [-1] if not result["sweep"] else [0, -1]
    for index in points:
        plans = result["plans"]
        layer = plans[0]["points"][index]["x"]
        if layer is not None:
            lines.append(f"{layer} 层{result['sweep']['name']}")
        lines.append("／".join(plan["label"] for plan in plans))
        for target_id, target in result["targets"].items():
            name = target.get("label") or target["name"]
            amounts = [plan["points"][index]["target_values"][target_id]["value"] / 1e4 for plan in plans]
            lines.append(f"{name}  {'／'.join(f'{amount:.2f}' for amount in amounts)} 万")
    lines.extend(result["warnings"][:2])
    return lines


def _isolated_results(result: dict) -> list[str]:
    rows = result.get("result", {}).get("cases", [])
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


def partial_analysis_text(gap: str, tool_results: Sequence[tuple[str, dict]]) -> str:
    """Report source facts and supported calculations without treating them as a full answer."""
    calculations: dict[str, None] = {}
    sweeps: dict[tuple[str, int], list[dict]] = {}
    facts: dict[str, None] = {}
    references: dict[str, None] = {}
    damage: dict[str, None] = {}
    damage_limit = 9
    for tool, result in tool_results:
        if result.get("error"):
            continue
        if tool == "evaluate_covenant":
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
        elif tool == "compare_round15_clementia_bosses":
            damage.update(dict.fromkeys(_round15_damage(result)))
        elif tool == "simulate_clementia_s3":
            damage[_first_s3_damage(result)] = None
        elif tool == "run_battle_experiment":
            lines = _event_damage(result)
            if not damage and result.get("complete") and not result.get("sweep") and len(result["plans"]) <= 4:
                damage_limit = max(damage_limit, min(len(lines), 18))
            damage.update(dict.fromkeys(lines))
        elif tool == "calculate_python":
            damage.update(dict.fromkeys(_isolated_results(result)))

    for rows in sweeps.values():
        if finding := _covenant_sweep(rows):
            calculations[finding] = None
    sections = [gap]
    if calculations:
        sections.append("已算出的盟约效果\n" + "\n".join(list(calculations)[:4]))
    if damage:
        sections.append("已完成的伤害计算\n" + "\n".join(list(damage)[:damage_limit]))
    if facts or references:
        local_findings = list(facts)[:4]
        if len(local_findings) < 2:
            local_findings.extend(list(references)[:2 - len(local_findings)])
        sections.append("本地查到的资料\n" + "\n".join(local_findings))
    return "\n\n".join(sections)
