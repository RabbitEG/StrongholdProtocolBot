"""Select from the same immutable report snapshot for the brief and the appendix."""


def report_sections(sections, details):
    if details:
        rows = [s for s in sections if s["kind"] in {"table","chart","metrics","derivation"} or s.get("appendix")]
        if not rows:
            return []
        return [s for s in sections if s["kind"] == "conditions" and not s.get("appendix")] + rows
    result = []
    charts = tables = 0
    for item in sections:
        kind = item["kind"]
        if item.get("appendix") and kind == "paragraph":
            # A model may attach the main explanation to a large measured table.
            # Keep its prose in the brief, even when hiding the rows.
            item = dict(item, appendix=False)
        elif item.get("appendix") and kind not in ("references","sources"):
            continue
        if kind == "table":
            if tables >= 2:
                continue
            # The complete co-op income schedule is at most 15 short lines.
            limit = 15 if str(item.get("id", "")).startswith("income-by-round-") else 10
            if len(item.get("rows",[])) > limit:
                if tables or any(s["kind"] == "chart" and not s.get("appendix") for s in sections):
                    continue
                item = dict(item,rows=item["rows"][:4],
                            note="仅列前 4 行，完整数据见实验明细。" + (item.get("note") or ""))
            tables += 1
        if kind == "chart":
            charts += 1
            if charts > 3:
                continue
        result.append(item)
    return result


def rate_tables(batch):
    """Read the adapter's per-operator statistics, never infer active time from SP cost."""
    if not batch.get("_partial_verified") or batch.get("matrix") or batch.get("sweep"):
        return
    metric = batch.get("metric")
    if metric not in ("damage","leader_damage"):
        return
    from .report_components import battle_scenario_id
    batch_id = battle_scenario_id(batch)
    count = len(batch.get("seeds") or ())
    window = batch.get("window_s")
    by_subject = {}

    def number(value):
        return f"{value:,.2f}" if type(value) in (int,float) else "—"

    for index, plan in enumerate(batch.get("plans",())):
        if len(plan.get("points",())) != 1:
            continue
        point = plan["points"][0]
        restricted = plan.get("effective_output_s", window) != window or plan.get("output_windows_s")
        for slotindex, slot in enumerate(plan.get("focus",())):
            rows = []
            actor = next((u for u in plan.get("roster", []) if u.get("uid") == slot), {})
            name = actor.get("name") or slot
            skill = actor.get("skillIndex")
            if type(skill) is int and skill >= 0:
                name = f"{name} S{skill+1}"
            for fight in point.get("fights",()):
                if fight.get("warnings"):
                    continue
                unit = fight.get("units",{}).get(slot,{})
                if unit.get("rate_metric") != metric or not any(
                        type(unit.get(k)) in (int, float) for k in (metric, "skill_dps", "cycle_dps")):
                    continue
                target = batch["targets"][fight["target"]]
                start = number(unit.get("first_start_s"))
                if (start == "—" and unit.get("starts_seen") == 0 and count
                        and unit.get("first_deploy_s") is not None):
                    start = "未开技"
                elif start != "—" and type(unit.get("starts_seen")) is int and 0 < unit["starts_seen"] < count:
                    start += f"（{unit['starts_seen']}/{count}）"
                rows.append([target.get("label") or target.get("name") or fight["target"],
                             start, number(unit.get("skill_dps")), number(unit.get("cycle_dps")), number(unit.get(metric))])
            if rows:
                label = "主目标" if metric=="leader_damage" else "全部目标"
                layers = "、".join(f"{batch['layer_names'][k]} {v}层" for k,v in plan.get("layers",{}).items()
                                  if k in batch.get("layer_names",{}))
                conditions = " · ".join(filter(None, (layers, f"{window} 战斗秒，{count} 个种子")))
                if restricted:
                    if plan.get("effective_output_s", window) != window:
                        conditions += f"，只统计前 {plan['effective_output_s']:g} 秒"
                    if plan.get("output_windows_s"):
                        conditions += "，限时段 " + "、".join(f"{a:g}–{b:g} 秒" for a,b in plan["output_windows_s"])
                    accounting = "只计有效输出时段内的扣血，开技期与周期的分母仍用各自的完整时长。"
                else:
                    accounting = "开技期按扣血时刻统计，技能结束后才命中的伤害仍计入全窗。"
                table = dict(
                    id=f"rates-{batch_id}-{index}-{slotindex}", kind="table", appendix=True,
                    title=f"{name}｜{plan['label']} · {label}",
                    headers=["目标状态","首开（秒）","开技期 DPS","周期 DPS","计入伤害（点）" if restricted else "全窗伤害（点）"],
                    rows=rows, note=(f"{conditions}。{accounting}周期从首次开技算到末次开技前。"
                                     "首开和 DPS 只取有效样本的均值，— 表示无可用数据。"))
                if (len(batch["targets"]) == len(rows) == 1 and actor and type(skill) is int and skill >= 0
                        and not (restricted or plan.get("warmup_s") or batch.get("warnings"))
                        and batch.get("complete") and point.get("complete")):
                    key = (name, rows[0][0], label, tuple(sorted(plan.get("layers", {}).items())))
                else:
                    key = (name, None, label, table["id"])
                by_subject.setdefault(key, []).append((plan["label"], table))
    for (name, target, label, _), group in by_subject.items():
        if len(group) == 1 or len({p for p, _ in group}) != len(group):
            for _, table in group:
                yield table
            continue
        first = group[0][1]
        yield dict(first, id=first["id"]+"-plans", title=f"{name}｜{target} · {label}",
                   headers=["方案", *first["headers"][1:]],
                   rows=[[plan, *table["rows"][0][1:]] for plan, table in group])


def weight_checks(batch):
    """Compare two descriptive means of identical samples. Neither assumes encounter probabilities."""
    from collections import Counter
    from statistics import fmean
    targets = batch.get("targets") or {}
    axis = batch.get("sweep") or {}
    if (not batch.get("_partial_verified") or not batch.get("complete") or not axis
            or batch.get("aggregation") or batch.get("metric") != "leader_damage"):
        return []
    counts = Counter(t.split(":")[0] for t in targets)
    if len(counts) < 2 or len(set(counts.values())) < 2:
        return []
    from .report_components import battle_scenario_id
    result = []
    for index, plan in enumerate(batch["plans"]):
        slots = plan["focus"]
        if not 2 <= len(slots) <= 4:
            continue
        roster = {u["uid"]:u for u in plan["roster"]}
        labels = []
        for slot in slots:
            unit = roster[slot]
            skill = unit.get("skillIndex")
            labels.append(unit["name"] + (f"S{skill+1}" if isinstance(skill,int) else ""))
        if len(set(labels)) != len(labels):
            labels = [f"{i+1} {name}" for i,name in enumerate(labels)]
        rows = []
        for pt in plan["points"]:
            fights = {f["target"]:f for f in pt["fights"]}
            if not pt.get("complete") or fights.keys()!=targets.keys() or len(fights)!=len(pt["fights"]):
                break
            states, leaders = [], []
            for slot in slots:
                values = {k:f["units"][slot]["leader_damage"] for k,f in fights.items()}
                if any(type(v) not in (int,float) for v in values.values()):
                    return []
                states.append(round(fmean(values.values())))
                leaders.append(round(sum(v/counts[t.split(":")[0]] for t,v in values.items())/len(counts)))
            rows.extend([[str(pt["x"]),"按状态",*map(str,states)], [str(pt["x"]),"按领袖",*map(str,leaders)]])
        else:
            if not rows:
                continue
            result.append(dict(id=f"weights-{battle_scenario_id(batch)}-{index}",kind="table",appendix=True,
                               title=f"{plan['label']}｜主目标累计伤害（点）",
                               headers=[axis["name"]+"层","等权单位",*labels], rows=rows,
                               note=f"{batch['window_s']} 战斗秒，{len(batch['seeds'])} 个种子。按状态取 {len(targets)} 个状态的平均，"
                                    f"按领袖先在各领袖内部平均，再取 {len(counts)} 名领袖的平均。均非实际遭遇概率。"))
    return result
