"""Store reproducible QQ battle calculations on the deployment machine."""

import gzip
import json
import os
from pathlib import Path
from uuid import uuid4


def battle_rows(results):
    """Supply measured values to numerical postprocessing without copying them through a model."""
    for result in results:
        metric = result["metric"]
        for plan in result["plans"]:
            for point in plan["points"]:
                for fight in point["fights"]:
                    yield {
                        "id": result["battle_result_id"], "plan": plan["label"], "layers": plan["layers"],
                        "x": point["x"], "target": fight["target"], "seeds": result["seeds"], "metric": metric,
                        "team": fight["team"][metric], "team_seed_values": fight.get("team_seed_values", []),
                        "units": {slot: {"value": unit[metric], "seed_values": unit.get("seed_values", [])}
                                  for slot, unit in fight["units"].items()},
                    }


def battle_index(result):
    """Keep the earlier experiment discoverable after its full grid leaves model context."""
    return {
        "battle_result_id": result["battle_result_id"], "model": result["model"],
        "window_s": result["window_s"], "metric": result["metric"], "seeds": result["seeds"],
        "targets": {key: value.get("label", key) for key, value in result["targets"].items()},
        "plans": [{"label": plan["label"], "layers": plan["layers"], "points": [p["x"] for p in plan["points"]]}
                  for plan in result["plans"]],
        "detail": "按方案、目标、扫描点用 read_battle_result 取回实测数值及同场分母。",
    }


def comparison_grid(result, names):
    """One measured row per point, columns aligned to the same ordered target list."""
    view = battle_index(result)
    view["complete"] = result["complete"]
    view["sweep"] = result.get("sweep")
    view["warnings"] = result.get("warnings", [])[:12]
    view["simulations"] = result["simulations"]
    view["detail"] = ("各行按 targets 顺序列出每个目标的数据。每个数组依次为 focus、同场全队、"
                      "unit_slots 中各干员的伤害，显示至整数。精确值、占比与配对种子用 "
                      "calculate_python 的 battle_result_ids 读取；单场面板用 read_battle_result。")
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
                metric = result["metric"]
                values.append([round(fight["focus"][metric]), round(fight["team"][metric]),
                               *(round(fight["units"][slot][metric]) for slot in slots)])
            entry["rows"].append(values)
    if missing := result.get("skills_missing_for_comparison"):
        view["skills_missing_for_comparison"] = missing
    return view


def save_battle_run(directory: Path, arguments: str, result: dict, preferences, skills) -> str:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.json.gz"
    path = directory / filename
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as raw:
            with gzip.open(raw, "wt", encoding="utf-8", compresslevel=1) as out:
                json.dump({"arguments": arguments, "skill_preferences": preferences, "player_skills": skills,
                           "result": result}, out, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (OSError, ValueError):
        path.unlink(missing_ok=True)
        raise
    return filename
