"""Bind a follow-up to measured conditions, never to the order of tool calls."""

import hashlib
import json
import re

from .mitigation import element_facts


def lock_equipment(question):
    return bool(
        re.search(
            r"(?<!不)(?<!不是)(?<!并非)(?:仅仅?|只)(?:把|将)?(?:换|改|调整|更换|改变|替换|动)[^，。；？！]{0,8}(?:装备|配装|道具)|"
            r"(?:换装|换装备|改配装).{0,10}(?:其他|其余|其它)不变",
            question,
        )
    )


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _units(plan):
    panels = next(
        (
            fight["panels_first_seed"]
            for point in plan.get("points", ())
            for fight in point.get("fights", ())
            if fight.get("panels_first_seed")
        ),
        {},
    )
    units = []
    for raw in plan["roster"]:
        unit = {
            k: raw[k]
            for k in (
                "uid",
                "name",
                "skillIndex",
                "elite",
                "potential",
                "cultivate",
                "moduleId",
                "items",
                "row",
                "col",
                "dir",
                "chessId",
            )
            if k in raw
        }
        panel = panels.get(raw["uid"], {})
        if "elite" in panel:
            unit["elite"] = panel["elite"]
        number = (panel.get("skill") or {}).get("number")
        if type(number) is int and number > 0:
            unit["skillIndex"] = number - 1
        # Record the effective loadout as well as the submitted values. The
        # default module can be selected even when moduleId was omitted.
        if "module" in panel:
            unit["effective_module_id"] = None if panel["module"] in (None, "none") else panel["module"]
        if type(panel.get("potential")) is int:
            unit["effective_potential"] = panel["potential"]
        units.append(unit)
    return units


def measured(result, plan):
    base = {
        k: result.get(k)
        for k in (
            "battle_result_id",
            "model",
            "window_s",
            "target_kind",
            "metric",
            "seeds",
            "rules_revision",
            "engine_commit",
            "round",
            "lock_layers",
            "sweep",
        )
    }
    base.update(
        {k: plan.get(k) for k in ("focus", "label", "layers", "placements", "warmup_s", "output_windows_s",
                                  "effective_output_s")}
    )
    if isinstance(result.get("clock"), dict):
        base["clock"] = {k: result["clock"][k] for k in ("boss_round", "fps", "speed", "battle_s", "real_s")
                         if k in result["clock"]}
    if isinstance(result.get("rules"), dict):
        base["battle_rules"] = {k: result["rules"][k] for k in (
            "manual_cooldown_s", "tocka_respects_cooldown", "element_threshold", "hit_limit",
            "fin_shield_percent", "wave_side", "add_duration_s", "disable_bonds", "support_range") if k in result["rules"]}
    if "aggregation" in result:
        base["aggregation"] = result["aggregation"]
    if events := element_facts([dict(result, plans=[plan])]):
        base["leader_element_events"] = events
    return dict(
        base,
        targets=list(result.get("targets", {})),
        target_hash=_hash(result.get("targets")),
        target_details=result.get("targets"),
        units=_units(plan),
    )


def _team(base, *, effective_module=False, effective_potential=False):
    fields = ("name", "skillIndex", "elite",
              "effective_potential" if effective_potential else "potential",
              "cultivate", "effective_module_id" if effective_module else "moduleId", "chessId")
    units = base["units"]
    return (
        [(tuple(u.get(k) for k in fields), u["uid"] in base["focus"]) for u in units],
        {key: [slots.get(u["uid"]) for u in units] for key, slots in (base.get("placements") or {}).items()},
    )


def mismatch(base, result):
    if not base or not base.get("target_hash"):
        return ""
    for plan in result["plans"]:
        other = measured(result, plan)
        for field, label in (
            ("rules_revision", "规则版本"),
            ("engine_commit", "引擎版本"),
            ("model", "计算层级"),
            ("window_s", "战斗时长"),
            ("metric", "指标"),
            ("target_hash", "目标条件"),
            ("seeds", "种子"),
            ("round", "回合"),
            ("lock_layers", "层数锁定"),
            ("layers", "层数"),
            ("sweep", "扫描条件"),
            ("warmup_s", "预热时长"),
            ("output_windows_s", "输出窗口"),
            ("effective_output_s", "实际计伤时长"),
            ("clock", "仿真时钟"),
            ("battle_rules", "战斗规则"),
            ("aggregation", "目标汇总权重"),
        ):
            # Existing saved baselines predate these fields. Compare only
            # information they actually contain, never invent an old value.
            if field in base and base.get(field) != other.get(field):
                return label
        actual_module = all("effective_module_id" in u for u in base["units"])
        actual_potential = all("effective_potential" in u for u in base["units"])
        if actual_module and not all("effective_module_id" in u for u in other["units"]):
            return "模组"
        if actual_potential and not all("effective_potential" in u for u in other["units"]):
            return "潜能"
        roster, positions = _team(other, effective_module=actual_module, effective_potential=actual_potential)
        original, prior = _team(base, effective_module=actual_module, effective_potential=actual_potential)
        if roster != original:
            return "阵容、顺序、练度、技能或统计对象"
        if positions != prior:
            return "实际站位"
    return ""


def select(experiments, fields, refs=()):
    """An explicit report reference wins. Ambiguous comparisons retain alternatives."""
    ref = fields.get("baseline")
    if ref is not None:
        if not isinstance(ref, dict) or type(ref.get("battle_result_id")) is not int:
            return {}
        ids = [ref["battle_result_id"]]
    else:
        ids = sorted(set(refs)) or list(experiments)
    choices = []
    ranks = {}
    for i in set(ids).union(refs):
        r = experiments.get(i) or {}
        ranks.update(
            {(i, t): rows["rows"] for t, rows in (r.get("matrix") or {}).get("rankings", {}).items()}
        )
    for i in ids:
        result = experiments.get(i)
        if not result:
            continue
        for plan in result["plans"]:
            if ref is None or plan["label"] == ref.get("plan_label"):
                choices.append((result, plan))
    data = {}
    if len(choices) == 1:
        data["baseline"] = measured(*choices[0])
    if not choices:
        return {}
    if ranks:
        # Deduplicate common controls and placements across equipment variants.
        controls, keys, rows, tables = [], {}, {}, []
        for (i, target), ordered in sorted(ranks.items()):
            r = experiments[i]
            by_label = {p["label"]: p for p in r["plans"]}
            ids = []
            for entry in ordered:
                label = entry["label"]
                key = f"{i}:{label}"
                ids.append(key)
                if key in rows or label not in by_label:
                    continue
                base = measured(r, by_label[label])
                gear = [u.pop("items", []) for u in base["units"]]
                base.pop("label")
                digest = _hash(base)
                if digest not in keys:
                    keys[digest] = len(controls)
                    controls.append(base)
                rows[key] = [keys[digest], gear]
            name = r["targets"][target].get("label", target)
            tables.append([name, ids])
        data["baseline_ranks"] = dict(controls=controls, rows=rows, tables=tables)
    if not ref:
        data.update(baseline_options=[measured(r, p) for r, p in choices[:12]], baseline_count=len(choices))
    return data


def resolve(plan, question):
    ranks = plan.get("baseline_ranks")
    row = re.search(r"第\s*(\d{1,3}|[一二三四五六七八九十])\s*(?:行|名|组|套)", question)
    if ranks and row:
        value = row[1]
        n = int(value) if value.isdigit() else "零一二三四五六七八九十".index(value)
        tables = ranks["tables"]
        chosen = [t for t in tables if t[0] and t[0] in question] or tables
        keys = {ids[n - 1] if 1 <= n <= len(ids) else None for _, ids in chosen}
        if len(keys) == 1 and (key := next(iter(keys))) in ranks["rows"]:
            index, gear = ranks["rows"][key]
            base = ranks["controls"][index]
            return dict(
                base,
                label=key.split(":", 1)[1],
                units=[dict(u, items=items) for u, items in zip(base["units"], gear)],
            )
        return {"说明": "该行在多张表中条件不同或未测到。需要指定表格，不能代选其他行。"}
    options = plan.get("baseline_options", [])
    hits = [item for item in options if item["label"] and item["label"] in question]
    if len(hits) == 1 and plan.get("baseline_count") == len(options):
        return hits[0]
    if plan.get("baseline"):
        return plan["baseline"]
    if options:
        return {
            "待选择方案数": plan.get("baseline_count"),
            "已测方案示例": options[:3],
            "说明": "上一题没有指定唯一基准。按用户点名的方案对照，无法确定时分别说明条件，不得擅选第一项。",
        }
    return None
