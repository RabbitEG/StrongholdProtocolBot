"""Compact model-facing evidence without changing recorded calculator results."""

import hashlib
import json


_REFERENCE_LIMITS = {"matches": 4, "supplemental_matches": 3, "cached_matches": 3}
_REFERENCE_TOOLS = {"search_reference", "search_web_reference"}
_TIMELINE_COLUMNS = ("battle_time_s", "mean_cumulative_damage")
_EXCERPT_SEPARATOR = "\n……（省略中段）……\n"


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _excerpt(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    tail = limit // 5
    head = limit - tail - len(_EXCERPT_SEPARATOR)
    return value[:head].rstrip() + _EXCERPT_SEPARATOR + value[-tail:].lstrip()


def _reference(
    row: dict, *, limit: int, seen_references: dict[str, str] | None = None,
) -> dict:
    if not isinstance(row.get("text"), str):
        return row
    preview = dict(row, text=_excerpt(row["text"], limit))
    if seen_references is None:
        return preview

    # Parts of a long article may share an anchor. Include the complete snippet
    # in the identity so a different excerpt is never treated as a repeat.
    identity = [row.get(field) for field in ("title", "section", "subject", "url", "revision", "text")]
    digest = _digest(identity)
    if digest in seen_references:
        del preview["text"]
        return dict(preview, reference_id=seen_references[digest], excerpt_already_in_history=True)
    reference = f"R{len(seen_references) + 1}"
    seen_references[digest] = reference
    return dict(preview, reference_id=reference)


def _lookup_view(result: dict, seen_references: dict[str, str] | None, *, focused: bool) -> dict:
    view = dict(result)
    omitted = {}
    for key, count in _REFERENCE_LIMITS.items():
        rows = result.get(key)
        if not isinstance(rows, list):
            continue
        if focused:
            count = min(count, 2)
        excerpt_limit = 560 if focused else 1100
        view[key] = [_reference(row, limit=excerpt_limit, seen_references=seen_references) for row in rows[:count]]
        if len(rows) > count:
            omitted[key] = len(rows) - count
    if omitted:
        view["omitted_reference_counts"] = omitted
    return view


def _initial_view(result: dict, seen_references: dict[str, str] | None, *, focused: bool) -> dict:
    view = _lookup_view(result, seen_references, focused=focused)
    for group, limit in (("当前群最近问答", 720), ("当前群相关旧问答", 480)):
        if group in result:
            entries = result[group]
            if focused:
                entries = entries[-2:] if group == "当前群最近问答" else entries[:2]
            view[group] = [dict(entry, 当时回复=_excerpt(entry["当时回复"], min(limit, 360) if focused else limit))
                           for entry in entries]
    anchor = result.get("本轮承接的问答")
    if anchor:
        view["本轮承接的问答"] = dict(anchor, 当时回复=_excerpt(anchor["当时回复"], 360 if focused else 720))
    notes_key = "相关群友投稿（待核验）"
    if notes_key in result:
        view[notes_key] = [dict(entry, 内容=_excerpt(entry["内容"], 640)) for entry in result[notes_key]]
    return view


def _operator_view(result: dict) -> dict:
    view = dict(result)
    if "roster" in result:
        view["roster"] = [
            {
                key: _excerpt(text, 850) if key in {"initial_trait", "elite_trait"} and isinstance(text, str) else text
                for key, text in row.items()
            }
            for row in result["roster"]
        ]
    if "skills" in result:
        view["skills"] = []
        for skill in result["skills"]:
            row = dict(skill)
            for rank in ("rank_4", "rank_7"):
                value = skill.get(rank)
                if isinstance(value, dict) and isinstance(value.get("description"), str):
                    row[rank] = dict(value, description=_excerpt(value["description"], 1000))
            view["skills"].append(row)
    return view


def _timeline_view(value):
    if not isinstance(value, list) or len(value) < 4:
        return value
    if not all(isinstance(point, dict) and point.keys() == set(_TIMELINE_COLUMNS) for point in value):
        return value
    return {"columns": list(_TIMELINE_COLUMNS), "rows": [[point[key] for key in _TIMELINE_COLUMNS] for point in value]}


def _simulation_view(result: dict) -> dict:
    view = dict(result)
    if "first_s3_timeline" in result:
        view["first_s3_timeline"] = _timeline_view(result["first_s3_timeline"])
    if isinstance(window := result.get("battle_window"), dict) and "timeline" in window:
        view["battle_window"] = dict(window, timeline=_timeline_view(window["timeline"]))
    return view


def _paired_view(result: dict) -> dict:
    return {key: _simulation_view(data) if key in {"plan_a", "plan_b"} else data for key, data in result.items()}


def _battle_view(result: dict) -> dict:
    view = {key: value for key, value in result.items() if key != "plans"}
    if any("bombardment_counts_by_seed" in unit
           for plan in result["plans"] for point in plan["points"] for fight in point["fights"][:1]
           for unit in fight["units"].values()):
        view["bombardment_model"] = (
            "锁定版引擎取消领袖自身受到的侵蚀积累。独立固定领袖场没有杂兵，无法测到杂兵爆条引发的炮击。"
            "地图实战可用 read_battle_result 查看实际锁定时的鼓舞和造成领袖扣血的炮击段数。"
            "此规则来自上游引擎，跨规程适用性待独立核验。"
        )
    view["targets"] = {
        key: {field: value for field, value in target.items() if field not in {"template", "unscaled"}}
        for key, target in result["targets"].items()
    }
    view["plans"] = []
    metric = result["metric"]
    types = "leader_types" if metric == "leader_damage" else "types"
    on_map = result["model"] == "L3"
    scenes = sum(len(point["fights"]) for plan in result["plans"] for point in plan["points"])
    if scenes > 8:
        view["comparisons"] = [_crossing_summary(pair) for pair in result.get("comparisons", [])]
        view["plans"] = [_battle_grid(plan, metric, types) for plan in result["plans"]]
        view["detail_scope"] = (
            "每个 by_target 行依次为统计焦点伤害、同场全队伤害、焦点种子范围、各干员结果。"
            "各干员按 unit_slots 的顺序列出 [伤害, 占同场全队比例]，全队为零时占比为空。"
            "sample 为首个目标在扫描端点的技能和伤害分项。其余目标与层数的累计值均列入表中。"
        )
        return view
    for plan in result["plans"]:
        rows = []
        for index, point in enumerate(plan["points"]):
            detail = not result["sweep"] or index in {0, len(plan["points"]) - 1}
            if not point["fights"]:
                continue
            fights = {}
            for fight in point["fights"]:
                row = {"focus": fight["focus"][metric], "team": fight["team"][metric], "range": fight["range"]}
                if fight["hit_cap_cancellations"]:
                    row["hit_cap_cancellations"] = fight["hit_cap_cancellations"]
                if detail:
                    row.update(
                        focus_by_type=fight["focus"][types], window_dps=fight["window_dps"],
                        effective_dps=fight["effective_dps"], focus_share=fight["focus_share"],
                        units={slot: dict(_unit_damage_view(unit, metric, types, on_map),
                                          team_share=_team_share(unit, fight["team"][metric], metric))
                               for slot, unit in fight["units"].items()},
                    )
                    if tags := fight["focus"]["triggers"]:
                        row["bond_damage_tags"] = tags
                    if on_map:
                        row.update(targets=fight["targets_first_seed"], actual_span_s=fight["actual_span_s"],
                                   end_reasons=fight["end_reasons"])
                if fight["warnings"]:
                    row["warnings"] = fight["warnings"]
                fights[fight["target"]] = row
            row = {"x": point["x"], "complete": point["complete"], "fights": fights}
            if "value" in point:
                row["value"] = point["value"]
            if detail:
                row["bonds"] = {key: value for key, value in point["bonds"].items() if value["active"]}
                panels = point["fights"][0]["panels_first_seed"]
                row["panels_first_boss_seed"] = {slot: panels[slot] for slot in plan["focus"] if slot in panels}
                if "timeline" in point:
                    row["timeline"] = point["timeline"]
                if not result["sweep"]:
                    row["target_timelines"] = {key: values["timeline"] for key, values in point["target_values"].items()}
            rows.append(row)
        view["plans"].append({**plan, "points": rows})
    view["detail_scope"] = "扫描的中间点保留每头均值及种子范围，两端附面板、分伤害和技能时点。"
    return view


def _team_share(unit: dict, team: float, metric: str) -> float | None:
    if not team:
        return None
    return unit["team_share"] if "team_share" in unit else unit[metric] / team


def _crossing_summary(pair: dict) -> dict:
    def brackets(row):
        return {key: row[key] for key in ("brackets", "time_brackets_s", "largest_gap") if row.get(key)}

    return {"left": pair["left"], "right": pair["right"], **brackets(pair),
            "targets": {target: brackets(row) for target, row in pair["targets"].items()}}


def _battle_grid(plan: dict, metric: str, types: str) -> dict:
    slots = [unit["uid"] for unit in plan["roster"]]
    view = {key: value for key, value in plan.items() if key not in {"points", "placements"}}
    view.update(unit_slots=slots, points=[])
    for index, point in enumerate(plan["points"]):
        row = {key: point[key] for key in ("x", "complete", "value", "timeline") if key in point}
        row["by_target"] = {}
        for fight in point["fights"]:
            team = fight["team"][metric]
            units = [[unit[metric], _team_share(unit, team, metric)] if (unit := fight["units"].get(slot)) else None
                     for slot in slots]
            row["by_target"][fight["target"]] = [fight["focus"][metric], team, fight["range"], units]
        if point["fights"] and index in (0, len(plan["points"]) - 1):
            fight = point["fights"][0]
            row["sample"] = {
                "target": fight["target"], "bonds": {k: v for k, v in point["bonds"].items() if v["active"]},
                "panels_first_seed": {slot: panel for slot, panel in fight["panels_first_seed"].items() if slot in plan["focus"]},
                "units": {slot: _unit_damage_view(fight["units"][slot], metric, types, True) for slot in plan["focus"]},
                "focus_triggers": fight["focus"]["triggers"],
                "positions": plan.get("placements", {}).get(fight["target"]),
            }
        view["points"].append(row)
    return view


def _unit_damage_view(unit: dict, metric: str, types: str, on_map: bool) -> dict:
    view = {metric: unit[metric], types: unit[types], "attempts": unit["attempts"]}
    for field in ("skill_dps", "cycle_dps", "warmed_dps", "cold_damage"):
        if unit[field] is not None and (field != "cold_damage" or unit[field]):
            view[field] = unit[field]
    times = unit["times_first_seed"]
    if times["start"] or times["end"]:
        view["skill_times_in_first_seed"] = {kind: values[:3] for kind, values in times.items()}
        view["skill_starts_in_first_seed"] = len(times["start"])
    if unit["scope_hits"]:
        view["scope_hits"] = unit["scope_hits"]
        view["scope_eligible_hits"] = unit["scope_eligible_hits"]
    if on_map:
        view.update(first_deploy_s=unit["first_deploy_s"], total_damage=unit["damage"])
    if revive_samples := unit.get("egir_revives_s_by_seed"):
        view["egir_revives_observed"] = sum(len(times) for times in revive_samples)
        view["egir_revives_s_first_seed"] = revive_samples[0]
    if counts := unit.get("bombardment_counts_by_seed"):
        view["bombardment_mean_per_seed"] = {
            key: sum(row[key] for row in counts) / len(counts) for key in counts[0]
        }
        view["bombardment_scope"] = "锁定时采样攻击鼓舞；命中计为输出窗口内实际扣血的炮击脉冲，每段多包伤害只计一次。"
    return view


def battle_detail(result: dict, plan_label: str, target: str, point_index: int = 0) -> dict:
    """Read one previously measured scene, including the paired samples and their denominator."""
    plan = next((row for row in result.get("plans", ()) if row["label"] == plan_label), None)
    if plan is None:
        raise ValueError("找不到该方案，请使用仿真结果中的方案名")
    if type(point_index) is not int or not 0 <= point_index < len(plan["points"]):
        raise ValueError("扫描点编号从 0 开始，需在该方案的扫描范围内")
    point = plan["points"][point_index]
    fight = next((row for row in point["fights"] if row["target"] == target), None)
    if fight is None:
        raise ValueError("该扫描点没有这个目标状态，请使用结果中的目标 ID")
    metric = result["metric"]
    types = "leader_types" if metric == "leader_damage" else "types"
    team = fight["team"][metric]
    units = {}
    for slot, unit in fight["units"].items():
        units[slot] = dict(_unit_damage_view(unit, metric, types, True), team_share=_team_share(unit, team, metric),
                           skill_times_in_first_seed=unit["times_first_seed"], starts_seen=unit.get("starts_seen"))
        if "seed_values" in unit:
            units[slot]["seed_values"] = unit["seed_values"]
        for key in ("deployments_first_seed", "egir_revives_s_by_seed",
                    "bombardments_first_seed", "bombardment_counts_by_seed"):
            if key in unit:
                units[slot][key] = unit[key]
    return {
        "model": result["model"], "metric": metric, "plan": plan_label, "focus": plan["focus"],
        "point_index": point_index, "x": point["x"], "layers": plan["layers"], "bonds": point["bonds"],
        "target": target, "target_profile": {key: val for key, val in result["targets"][target].items()
                                             if key not in {"template", "unscaled"}},
        "seeds": result["seeds"], "range": fight["range"], "window_s": result["window_s"],
        "effective_output_s": plan["effective_output_s"], "warmup_s": plan.get("warmup_s"),
        "output_windows_s": plan.get("output_windows_s"), "actual_span_s": fight["actual_span_s"],
        "end_reasons": fight["end_reasons"],
        "focus_value": fight["focus"][metric], "team": team, "units": units,
        "focus_seed_values": fight["seed_values"], "team_seed_values": fight.get("team_seed_values"),
        "panels_first_seed": fight["panels_first_seed"], "positions": plan.get("placements", {}).get(target),
        "times": result["times"], "focus_timeline": point["target_values"][target]["timeline"],
        "warnings": fight["warnings"], "complete": point["complete"],
        "hit_cap_cancellations": fight.get("hit_cap_cancellations", 0),
    }


def battle_detail_index(detail: dict) -> dict:
    """Keep the exact scene address and measured totals after the full detail has been read."""
    metric = detail["metric"]
    return {
        "read_battle_result": {
            "battle_result_id": detail["battle_result_id"], "plan_label": detail["plan"],
            "target": detail["target"], "point_index": detail["point_index"],
        },
        **{key: detail[key] for key in (
            "model", "metric", "x", "layers", "focus", "window_s", "effective_output_s",
            "focus_value", "range", "team", "complete", "warnings",
        )},
        "seed_count": len(detail["seeds"]),
        "units": {slot: {metric: unit[metric], "team_share": unit["team_share"]}
                  for slot, unit in detail["units"].items()},
        "detail": "按上面的参数重新调用 read_battle_result，传 view=full 可取回面板、技能时点和逐种子明细。",
    }


def compact_tool_result(
    name: str, result: dict, *, seen_references: dict[str, str] | None = None, focused: bool = False,
) -> dict:
    """Build a short model view with explicit excerpt markers and identical sample values.

    A new seen_references table may be shared by a single request's initial
    evidence and tool results. Earlier excerpts remain in that request's history.
    """
    if result.get("error"):
        return result
    if name == "initial_evidence":
        return _initial_view(result, seen_references, focused=focused)
    if name in _REFERENCE_TOOLS:
        return _lookup_view(result, seen_references, focused=focused)
    if name == "lookup_operator":
        return _operator_view(result)
    if name == "lookup_battle_catalog":
        view = dict(result)
        for field in ("operators", "candidates", "bonds", "items", "round15"):
            if field not in result:
                continue
            rows = []
            for entry in result[field]:
                row = {k: v for k, v in entry.items() if k != "template"}
                if seen_references is not None:
                    digest = "catalog:" + _digest(row)
                    if digest in seen_references:
                        row = {k: row[k] for k in ("id", "name", "elite") if k in row}
                        row["unchanged_catalog_row"] = seen_references[digest]
                    else:
                        reference = f"C{1 + sum(k.startswith('catalog:') for k in seen_references)}"
                        seen_references[digest] = reference
                        row["catalog_row_id"] = reference
                rows.append(row)
            view[field] = rows
        return view
    if name == "run_battle_experiment":
        view = _battle_view(result)
        if seen_references is None or "battle_result_id" not in view:
            return view
        reference = view["battle_result_id"]
        comparable = {key: value for key, value in view.items() if key != "battle_result_id"}
        digest = "battle:" + _digest(comparable)
        if digest in seen_references:
            return {"battle_result_id": reference, "previous_battle_result": int(seen_references[digest]), "complete": result["complete"],
                    "warnings": result["warnings"]}
        seen_references[digest] = str(reference)
        for key, profile in view["targets"].items():
            target_digest = "target:" + _digest([key, profile])
            if target_digest in seen_references:
                view["targets"][key] = {field: profile[field] for field in ("name", "label", "boss_id", "state") if field in profile}
                view["targets"][key]["same_parameters_as_battle_result"] = int(seen_references[target_digest])
            else:
                seen_references[target_digest] = str(reference)
        return view
    if name == "compare_secondary_conversion" and "worked_examples" in result:
        # The covenant-only comparison omits the hammer's attack bonus. The named
        # examples already provide the usable results and thresholds for this case.
        view = {key: value for key, value in result.items() if key not in {"modeled_cases", "crossover", "sensitivity"}}
        view["ice_hit_window"] = result["sensitivity"]["ice_hit_window"]
        return view
    if name == "evaluate_equipment" and isinstance(references := result.get("equipment_references"), dict):
        return dict(result, equipment_references={
            key: _reference(row, limit=900, seen_references=seen_references) if isinstance(row, dict) else row
            for key, row in references.items()
        })
    if name == "simulate_clementia_s3":
        return _simulation_view(result)
    if name == "compare_round15_clementia_bosses" and "bosses" in result:
        view = dict(result, bosses=[_paired_view(row) for row in result["bosses"]])
        if "equal_mean" in result:
            view["equal_mean"] = _paired_view(result["equal_mean"])
        return view
    if name == "calculate_swallow_sensitivity" and "samples" in result:
        return dict(result, samples=[_paired_view(row) for row in result["samples"]])
    return result
