"""Store reproducible QQ battle calculations on the deployment machine."""

import gzip
import json
import os
from pathlib import Path
from uuid import uuid4

from .experiment_matrix import matrix_view
from .battle_sweeps import sweep_observations


def _unit_values(fight, slot, unit, metric):
    panel = fight.get("panels_first_seed", {}).get(slot, {})
    fields = ("damage", "leader_damage", "hits", "scope_hits", "scope_eligible_hits", "types", "leader_types",
              "skill_times_by_seed", "mitigation", "rate_metric", "skill_dps", "cycle_dps", "warmed_dps",
              "leader_bursts", "leader_elemental_sources", "first_leader_burst_s_first_seed",
              "mote_contacts_first_seed", "mote_counts_by_seed")
    return dict(value=unit[metric], seed_values=unit.get("seed_values", []),
                first_start_s=next(iter(unit.get("times_first_seed", {}).get("start", ())), None),
                agility_covered=panel.get("agility_covered"), devour_atk=(panel.get("devour") or {}).get("atkFinal"),
                **{k: unit[k] for k in fields if k in unit})


def recovery_plan(result):
    """Find states measured for every plan and point, never just the winning plans."""
    if (result.get("complete") is not False or not result.get("plans") or "battle_result_id" not in result
            or result.get("target_kind") != "round15_profile" or result.get("error")):
        return None
    targets = result["targets"]
    progress = result.get("batch_progress") or {}
    if (progress.get("failed") or progress.get("completed_simulations") != progress.get("planned_simulations")
            or set(result.get("requested_states", targets)) != set(targets)):
        return None
    bad, warnings = set(), set()
    seeds = len(result.get("seeds", []))
    points = (result.get("sweep") or {}).get("points") or [None]
    size = len(result["plans"]) * len(points) * seeds
    if not size or size * len(targets) != result.get("simulations"):
        return None
    for plan in result["plans"]:
        if [p["x"] for p in plan["points"]] != points:
            return None
        for point in plan["points"]:
            fights = point["fights"]
            if (len(fights) != len(targets) or {f["target"] for f in fights} != set(targets)
                    or set(point.get("target_values", {})) != set(targets)):
                return None
            for fight in fights:
                if fight.get("warnings"):
                    bad.add(fight["target"])
                    warnings.update(fight["warnings"])
                elif result.get("rules_revision") and len(fight.get("seed_values", ())) != seeds:
                    return None
    if not bad or len(bad) == len(targets) or set(result.get("warnings", [])) - warnings:
        return None
    missing = [k for k in targets if k in bad]
    retry = dict(kind="round15_profile", state_ids=missing)
    if all(targets[k].get("boss_id") for k in missing):
        retry["boss_ids"] = list(dict.fromkeys(targets[k]["boss_id"] for k in missing))
    return dict(battle_result_id=result["battle_result_id"], usable=[k for k in targets if k not in bad],
                retry_target=retry, retry_simulations=size * len(bad),
                hint="先保留可用状态。只补测 retry_target，保持原方案名、配装、时窗、种子和其他条件。"
                     "若未命中，按目标先小样核对站位、队友命中、光环和装备距离。"
                     "calculate_python 用 code、valid_targets_only=true 和原 battle_result_ids，"
                     "可加 include_current_wave=true 合并补测。核对方案与状态无重漏后再汇总，缺项须明示。")


def statistics_rows(results, *, valid_targets_only):
    """Require explicit opt-in before changing a Python program's input domain."""
    notes = []
    for result in results:
        if result.get("complete"):
            continue
        repair = recovery_plan(result)
        if not repair:
            raise ValueError("实验未完整执行或没有共同可用的目标，请核对失败项。")
        if not valid_targets_only:
            raise ValueError("部分目标需补测，已跳过整批统计。" + json.dumps(repair, ensure_ascii=False))
        notes.append(repair)
    excluded = {n["battle_result_id"]: set(n["retry_target"]["state_ids"]) for n in notes}
    return battle_rows(results, excluded=excluded), notes


def battle_rows(results, *, excluded=None):
    """Supply measured values to numerical postprocessing without copying them through a model."""
    for result in results:
        metric = result["metric"]
        skip = (excluded or {}).get(result["battle_result_id"], ())
        gear = result.get("matrix", {}).get("equipment")
        for plan in result["plans"]:
            names = [gear["names"][key] for key in gear["variants"][plan["label"]]] if gear else []
            if gear:
                parts = [gear.get("shop_parts", {}).get(key) for key in gear["variants"][plan["label"]]]
                price = sum(cost for recipe in parts for _, cost in recipe) if all(parts) else None
                unknown = sorted({name for name, recipe in zip(names, parts) if not recipe})
            for point in plan["points"]:
                for fight in point["fights"]:
                    if fight["target"] in skip:
                        continue
                    if fight.get("warnings"):
                        raise ValueError(
                            f"实验 {result['battle_result_id']} 的 {plan['label']} / {fight['target']} 未通过校验。"
                            "请补测后再进行整批统计，可用 read_battle_result 单独核对其他有效样本。"
                        )
                    key = fight["target"]
                    meta = result.get("targets", {}).get(key, {})
                    grouping = {"boss_id": meta["boss_id"]} if meta.get("boss_id") else {}
                    if "hit_cap_cancellations" in fight:
                        grouping["hit_cap_cancellations"] = fight["hit_cap_cancellations"]
                    # Keep the target and observation interval beside each
                    # result row. Two plans can share a nominal battle time
                    # while recording damage over different subwindows.
                    grouping["comparison_scope"] = {
                        "target": meta,
                        "engine_commit": result.get("engine_commit"),
                        "rules_revision": result.get("rules_revision"),
                        "rules": result.get("rules"), "clock": result.get("clock"),
                        "effective_output_s": plan.get("effective_output_s"),
                        "warmup_s": plan.get("warmup_s"),
                        "output_windows_s": plan.get("output_windows_s"),
                    }
                    if result.get("sweep") or result.get("matrix",{}).get("layers"):
                        # A sweep stores its coordinate on the point, a matrix on the plan.
                        # Offer one uniform mapping sourced from the actual active bonds.
                        grouping["active_layers"] = {
                            name:point["bonds"][key]["layers"] for key,name in result.get("layer_names",{}).items()
                            if point.get("bonds",{}).get(key,{}).get("active")
                        }
                    if result.get("aggregation") and result.get("complete") and not result.get("warnings"):
                        grouping["target_weight"] = result["aggregation"]["weights"][key]
                    if gear:
                        yield dict(id=result["battle_result_id"], plan=plan["label"], equipment=names,
                                   **grouping,
                                   shop_cost=price, unpriced_items=unknown,
                                   **({"skill_axis": fight["skill_axis"]} if "skill_axis" in fight else {}),
                                   **({"goal": fight["goal"], "damage_goal": result["rules"]["damage_goal"]}
                                                       if "goal" in fight else {}),
                                   layers=plan["layers"], x=point["x"], target=fight["target"], seeds=result["seeds"],
                                   metric=metric, model=result["model"], window_s=result["window_s"],
                                   focus_value=fight["focus"][metric], focus_seeds=fight["seed_values"],
                                   team=fight["team"][metric], team_seed_values=fight.get("team_seed_values", []),
                                   units={s: dict(value=u[metric], seed_values=u.get("seed_values", []),
                                                  **({"skill_times_by_seed":u["skill_times_by_seed"]}
                                                     if "skill_times_by_seed" in u else {}))
                                          for s,u in fight["units"].items()})
                        continue
                    yield {
                        **grouping,
                        **({"focus_value": fight["focus"][metric], "focus_seeds": fight.get("seed_values", [])}
                           if metric in fight.get("focus", {}) else {}),
                        **{key: result[key] for key in ("rules_revision", "rules", "clock") if key in result},
                        "id": result["battle_result_id"], "plan": plan["label"], "layers": plan["layers"],
                        "x": point["x"], "target": fight["target"], "seeds": result["seeds"], "metric": metric,
                        "model": result["model"], "window_s": result["window_s"],
                        **{k: fight[k] for k in ("checkpoints", "add_counts", "wave_template", "goal", "skill_axis") if k in fight},
                        "team": fight["team"][metric], "team_seed_values": fight.get("team_seed_values", []),
                        "units": {slot: _unit_values(fight, slot, unit, metric) for slot, unit in fight["units"].items()},
                    }


def indexed_view(result, view):
    if repair := recovery_plan(result):
        view["partial_recovery"] = repair
        if result.get("matrix") and "rows" in view:
            # Keep the matrix's row limit and ordering, masking a failed state
            # across all alternatives instead of hiding every column.
            usable = set(repair["usable"])
            points = (p for plan in result["plans"] for p in plan["points"])
            for row, point in zip(view["rows"], points):
                row[2] = [round(point["target_values"][t]["value"], 2) if t in usable else None
                          for t in view["targets"]]
            view["columns"] += " null 表示该状态尚不能跨方案比较。"
            view["detail"] = repair["hint"]
    return view


def battle_index(result):
    """Keep the earlier experiment discoverable after its full grid leaves model context."""
    if result.get("matrix"):
        return indexed_view(result, matrix_view(result, brief=True))
    view = {
        "battle_result_id": result["battle_result_id"], "model": result["model"],
        **{key: result[key] for key in ("rules_revision", "rules", "clock") if key in result},
        "window_s": result["window_s"], "metric": result["metric"], "seeds": result["seeds"],
        "targets": {key: value.get("label", key) for key, value in result["targets"].items()},
        "plans": [{"label": plan["label"], "layers": plan["layers"], "points": [p["x"] for p in plan["points"]]}
                  for plan in result["plans"]],
        "detail": "按方案、目标、扫描点用 read_battle_result 取回实测数值及同场分母。",
    }
    if (result.get("aggregation") and result.get("complete") and not result.get("warnings")
            and all(p.get("complete", True) and p.get("value") is not None
                    for plan in result["plans"] for p in plan["points"])):
        view["aggregation"] = result["aggregation"]
        for entry, plan in zip(view["plans"], result["plans"], strict=True):
            entry["weighted_focus"] = [p["value"] for p in plan["points"]]
        view["detail"] += "weighted_focus 是各点按 aggregation 权重汇总的焦点伤害。"
    if result.get("complete") is False:
        view.update(complete=False, warnings=result.get("warnings", [])[:4],
                    retry_hint="未通过校验的场景为 null，不能按零伤害计入均值、排名或交点。"
                               "核对站位、朝向、部署和技能窗口。L1/L2 若无站位约束，"
                               "省略全部方案的 row、col、dir，保留光环和其他条件，按目标自动站位重测。"
                               "题设固定站位时保留原位并说明限制。")
    return indexed_view(result, view)


def comparison_grid(result, names):
    """One measured row per point, columns aligned to the same ordered target list."""
    view = battle_index(result)
    view.update(sweep_observations(result))
    view["complete"] = result["complete"]
    view["sweep"] = result.get("sweep")
    view["warnings"] = result.get("warnings", [])[:12]
    view["simulations"] = result["simulations"]
    view["detail"] += ("各行按 targets 顺序列出每个目标的数据。每个数组依次为 focus、同场全队、"
                      "unit_slots 中各干员的伤害。个人占比用个人伤害除同场全队，分母为零时占比未定义。配对种子用 "
                      "calculate_python 的 battle_result_ids 读取；单场面板用 read_battle_result。")
    show_goal = bool(result.get("rules", {}).get("damage_goal"))
    if show_goal:
        view["detail"] += ("goal_rows 与 rows 同序，每格依次为主力和全队的"
                           "[主目标达标数,总数,P50战斗秒,P90战斗秒]，时间为空表示窗内达标比例不足。")
    for entry, plan in zip(view["plans"], result["plans"]):
        slots = [u["uid"] for u in plan["roster"] if u["name"] in names]
        entry.update(unit_slots=slots, focus=plan["focus"], rows=[], units={
            u["uid"]: [u["name"], u["skillIndex"] + 1 if u["skillIndex"] is not None else None, u.get("items", [])]
            for u in plan["roster"]})
        for point in plan["points"]:
            by_target = {fight["target"]: fight for fight in point["fights"]}
            values = []
            for target in view["targets"]:
                fight = by_target[target]
                if fight.get("warnings"):
                    values.append(None)
                    continue
                metric = result["metric"]
                values.append([fight["focus"][metric], fight["team"][metric],
                               *(fight["units"][slot][metric] for slot in slots)])
            entry["rows"].append(values)
            if show_goal:
                goal_row = []
                for target in view["targets"]:
                    fight = by_target[target]
                    stats = fight.get("goal")
                    goal_row.append(None if not stats or fight.get("warnings") else [
                        [stats[side][k] for k in ("reached", "trials", "p50_s", "p90_s")]
                        for side in ("focus", "team")])
                entry.setdefault("goal_rows", []).append(goal_row)
    if missing := result.get("skills_missing_for_comparison"):
        view["skills_missing_for_comparison"] = missing
    return view


def _archive_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf8")


def _archive_blocks(arguments, result, preferences, skills):
    # A single call to json.dump on a full wave writes millions of tiny tokens.
    # Encode a plan at a time in C. This also avoids a second full-size JSON tree.
    meta = dict(arguments=arguments, skill_preferences=preferences, player_skills=skills)
    yield _archive_bytes(meta)[:-1] + b',"result":'
    if isinstance(result.get("plans"), list):
        yield b"{"
        for key, value in result.items():
            if key != "plans":
                yield _archive_bytes({key: value})[1:-1] + b","
        yield b'"plans":['
        for index, plan in enumerate(result["plans"]):
            if index:
                yield b","
            yield _archive_bytes(plan)
        yield b"]}"
    else:
        yield _archive_bytes(result)
    yield b"}"


def save_battle_run(directory: Path, arguments: str, result: dict, preferences, skills) -> str:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.json.gz"
    path = directory / filename
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as raw:
            with gzip.open(raw, "wb", compresslevel=1) as out:
                for block in _archive_blocks(arguments, result, preferences, skills):
                    out.write(block)
    except (OSError, ValueError, TypeError, RecursionError):
        path.unlink(missing_ok=True)
        raise
    return filename
