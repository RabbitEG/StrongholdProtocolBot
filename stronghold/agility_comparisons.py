"""Compare measured elite and agility scenarios on compatible battle conditions."""
from dataclasses import dataclass
import json
from math import isclose, isfinite
import re

from .battle_delivery import measurement_gap
from .battle_standings import MeasuredTables, _table
from .covenants import evaluate_covenant
from .equipment_rules import _MERGEABLE, _NONMERGEABLE, _FUSIONS


@dataclass
class AgilityComparison:
    tables: MeasuredTables | None
    reason: str
    victims: tuple | None = None
    damage: dict | None = None
    target_labels: dict | None = None

    @property
    def gap(self):
        return self.reason

    @property
    def summary(self):
        return self.tables.summary if self.tables else self.reason

    def conflict(self, text):
        if not self.tables or not isinstance(text, str):
            return ""
        for sentence in re.split(r"[。；;\n]", text):
            if re.search(r"如果|假如|假设|可能|大概|通常|例如|不一定|并非|不是|不等于", sentence):
                continue
            if self.victims is not None:
                count = len(self.victims)
                for match in re.finditer(r"(?:吞噬|吞掉|吞下|吃掉|吃了|吞)(?:了)?\s*(\d+|[一二两三四五六七八九十])\s*(?:个|名|位)?(?:人|干员)", sentence):
                    value = int(match[1]) if match[1].isdigit() else "零一二三四五六七八九十".index(match[1].replace("两", "二"))
                    if value != count:
                        return f"实测吞噬名单为 {count} 人，与文字中的人数不符。"
            if not self.damage or not self.target_labels:
                continue
            normalized = re.sub(r"[\s＋+（）()·]", "", sentence)
            chosen = [key for key, label in self.target_labels.items() if label and label in normalized]
            if not chosen and (len(self.target_labels) == 1 or re.search(r"所有|全部|每个|各个|均|都", normalized)):
                chosen = list(self.target_labels)
            if not chosen:
                continue
            for left, a in self.damage.items():
                for right, b in self.damage.items():
                    if left == right:
                        continue
                    x = re.escape(re.sub(r"[\s＋+（）()·]", "", left))
                    y = re.escape(re.sub(r"[\s＋+（）()·]", "", right))
                    m = re.search(x + r"(?:比|较|相较)" + y + r"(?:更)?(高|低|多|少|强|弱)", normalized)
                    if m:
                        sign = 1 if m[1] in ("高", "多", "强") else -1
                        if any((a[key] - b[key]) * sign <= 0 for key in chosen):
                            return "文字中的方案领先方向与对应目标状态的实测累计伤害不符。"
        return ""


def _num(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _failed(reason):
    return AgilityComparison(None, reason)


def _requested(question):
    if not isinstance(question, str) or not re.search(r"灵巧|\d+层?灵", question):
        return False
    items = set(_MERGEABLE) | set(_NONMERGEABLE) | set(_FUSIONS.values())
    for recipe in _FUSIONS:
        items.update(recipe)
    equipment = "|".join(re.escape(name) for name in sorted(items, key=len, reverse=True))
    # Equipment quality is not an operator promotion.
    q = re.sub(r"(?:精锐|进阶|普通|基础|金色?|白色?)(?:的)?(?:" + equipment + ")", "", question)
    if not re.search(r"灵巧|\d+层?灵", q):
        return False
    if re.search(r"(?:精锐不变|保持精锐|同为精锐|均为精锐|全员精锐|全精锐)", q):
        return False
    compared = r"还是|或者|对比|比较|优先|哪个好|哪个|更好|分别|还是|先"
    upgrade = r"(?:升|升级|升到|升为|追|晋升|晋级|进阶|升精|升到精锐|进阶为)"
    if re.search(upgrade, q) and re.search(compared, q):
        return True
    if not re.search(r"普通|白板|未精锐|不进阶", q):
        if re.search(r"精锐.{0,5}(?:\d+层?灵|灵巧).{0,8}(?:和|与|还是|或).{0,8}(?:\d+层?灵|灵巧)", q):
            return False
        return bool(re.search(r"精锐\s*(?:还是|或者|或)\s*(?:补|加|追|叠)?\s*(?:\d+层?灵|灵巧)", q)
                    or re.search(r"(?:\d+层?灵|灵巧)\s*(?:还是|或者|或)\s*精锐", q))
    return bool(re.search(r"普通|白板|未精锐|不进阶", q) and re.search(r"精锐|进阶", q)
                and re.search(compared, q))


def agility_comparison(results, question):
    """Read scenario labels from observed panels; never infer from their names."""
    if not _requested(question):
        return None
    valid = [r for r in results if isinstance(r, dict) and r.get("_partial_verified")
             and r.get("complete") and not r.get("warnings")]
    if not valid:
        return _failed("缺少通过校验的灵巧与精锐对照实验。")
    try:
        return _measure(valid, question)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
        return _failed("对照缺少可验证的面板、层数或伤害明细。")


def _record(r, p, context, question):
    if len(p.get("focus", [])) != 1 or len(p.get("points", [])) != 1:
        raise ValueError("每套灵巧对照需单独指定同一名输出干员，并核对固定层数。")
    focus = p["focus"][0]
    roster = {u["uid"]: u for u in p["roster"]}
    if focus not in roster or len(roster) != len(p["roster"]):
        raise ValueError("输出干员或阵容记录不完整。")
    main = roster[focus]
    actor = main["name"]
    if actor not in question:
        return None
    normalized = []
    for u in sorted(p["roster"], key=lambda u:u["uid"]):
        ignore = set()
        if u["uid"] == focus:
            ignore.add("chessId")  # Rank is the independent variable.
        if "skillfulShip" in u.get("bonds", ()) and u["uid"] != focus:
            ignore.update(("row", "col", "dir"))  # Aura-provider placement may vary.
        normalized.append({k:v for k,v in u.items() if k not in ignore})
    point = p["points"][0]
    bond = point.get("bonds", {}).get("skillfulShip", {})
    if not isinstance(bond, dict) or not _num(bond.get("layers")) or type(bond.get("active")) is not bool:
        raise ValueError("缺少灵巧实际层数及激活状态。")
    layer = bond["layers"]
    fixed = json.dumps([context, normalized,
        {k:v for k,v in p.get("layers",{}).items() if k != "skillfulShip"},
        {k:({field:value for field,value in v.items() if field != "count"}
            if k == "suntShip" else v)
         for k,v in point.get("bonds",{}).items() if k != "skillfulShip"},
        {k:v for k,v in bond.items() if k != "layers"},
        p.get("effective_output_s"), p.get("output_windows_s"), p.get("warmup_s")],
        sort_keys=True, ensure_ascii=False)
    by_target = {}
    for f in point["fights"]:
        if f.get("warnings") or not point.get("complete"):
            raise ValueError("存在未通过校验的场景，不能比较。")
        panel = f.get("panels_first_seed", {}).get(focus, {})
        elite, covered = panel.get("elite"), panel.get("agility_covered")
        opening = panel.get("opening") or {}
        if (type(elite) is not bool or type(covered) is not bool
                or not _num(opening.get("attack_speed"))):
            raise ValueError("缺少精锐、开场灵巧覆盖或攻速面板。")
        if covered and not bond["active"]:
            raise ValueError("灵巧覆盖与盟约未激活的状态矛盾。")
        amount = f["units"][focus][r["metric"]]
        devour = panel.get("devour")
        victims = panel.get("devour_targets")
        if devour is None and victims is None:
            devour_key = None
        elif (not isinstance(devour, dict) or not isinstance(victims, list)
              or not _num(devour.get("atkFinal"))
              or any(not isinstance(v, dict) or not v.get("name") or not _num(v.get("attack")) for v in victims)
              or not isclose(sum(v["attack"] for v in victims), devour["atkFinal"], abs_tol=.001)):
            raise ValueError("吞噬名单或加攻记录缺失、不一致，无法核对控制变量。")
        else:
            devour_key = (tuple(sorted((v.get("slot", v["name"]), v["name"], v["attack"]) for v in victims)),
                          devour["atkFinal"], devour.get("blockCnt"))
        positions = p.get("placements", {}).get(f["target"], {})
        # A changed non-aura-provider position could affect hits or
        # buffs independently from agility coverage.
        fixed_positions = {uid:positions.get(uid) for uid,u in roster.items()
                           if uid == focus or "skillfulShip" not in u.get("bonds", ())}
        by_target[f["target"]] = dict(elite=elite, covered=covered, layer=layer,
            speed=opening["attack_speed"], attack=opening.get("attack"), damage=amount,
            devour=devour_key, positions=fixed_positions)
    if set(by_target) != set(r["targets"]):
        raise ValueError("缺少某些目标状态的灵巧面板。")
    return actor, p["label"], by_target, fixed


def _measure(results, question):
    groups = {}
    for r in results:
        try:
            if (not r.get("rules_revision") or not r.get("engine_commit") or measurement_gap(r)
                    or r.get("metric") not in ("leader_damage", "damage") or r.get("sweep")
                    or r.get("matrix", {}).get("equipment") or r.get("matrix", {}).get("allocation")):
                continue
            context = json.dumps({k:r.get(k) for k in ("engine_commit", "rules_revision", "model", "clock",
                        "window_s", "seeds", "rules", "targets", "target_kind", "lock_layers", "stage", "metric")},
                        sort_keys=True, ensure_ascii=False)
            for p in r["plans"]:
                try:
                    item = _record(r, p, context, question)
                except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
                    continue
                if item is None:
                    continue
                actor, label, by_target, fixed = item
                signatures = [(target, by_target[target]["positions"], by_target[target]["devour"])
                              for target in sorted(by_target)]
                key = json.dumps([actor, fixed, signatures], sort_keys=True, ensure_ascii=False)
                groups.setdefault(key, []).append((label, by_target, r, actor))
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
            continue
    needed_layers = {int(value) for value in re.findall(r"(?<!\d)(\d{1,3})层?灵(?:巧)?", question)}
    needs_uncovered = bool(re.search(r"无覆盖|没覆盖|吃不到|没有覆盖", question))
    rank_layers = {
        (rank in ("精锐", "进阶"), int(value))
        for rank, value in re.findall(
            r"(普通|白板|未精锐|精锐|进阶)[^，,、。；;还或选]{0,10}?(\d{1,3})层?灵(?:巧)?", question)
    }
    # "先升精锐还是补40灵" means the 40-layer option precedes
    # promotion. Explicit rank/level pairs take precedence.
    if not rank_layers:
        for value in needed_layers:
            if (re.search(r"精锐\s*(?:还是|或者|或)\s*(?:补|加|追|叠)?\s*" + str(value) + r"层?灵", question)
                    or re.search(str(value) + r"层?灵(?:巧)?\s*(?:还是|或者|或)\s*(?:升|追)?精锐", question)):
                rank_layers.add((False, value))
    uncovered_elite = bool(re.search(r"(?:精锐|进阶)[^，,、。；;]{0,10}(?:无覆盖|没覆盖|吃不到|没有覆盖)", question))
    eligible = []
    for group in groups.values():
        unique = {}
        ambiguous = False
        for row in group:
            label, cells, _, _ = row
            if label in unique and unique[label][1] != cells:
                ambiguous = True
                break
            unique.setdefault(label, row)
        if ambiguous:
            continue
        group = list(unique.values())
        configs = {(v["elite"], v["covered"], v["layer"])
                   for _, rows, _, _ in group for v in rows.values()}
        if len(group) < 2 or len(configs) < 2:
            continue
        complete = True
        for target in group[0][1]:
            state_configs = {(rows[target]["elite"], rows[target]["covered"], rows[target]["layer"])
                             for _, rows, _, _ in group}
            if (not any(elite for elite, _, _ in state_configs)
                    or not any(not elite for elite, _, _ in state_configs)
                    or any(not any(covered and layer == value for _, covered, layer in state_configs)
                    for value in needed_layers)
                    or any((elite, True, value) not in state_configs for elite, value in rank_layers)
                    or needs_uncovered and not any(not covered for _, covered, _ in state_configs)
                    or uncovered_elite and not any(elite and not covered for elite, covered, _ in state_configs)):
                complete = False
                break
        if not complete:
            continue
        if re.search(r"吞噬|吞掉|吞人|吃人", question) and any(
                row["devour"] is None for _, rows, _, _ in group for row in rows.values()):
            continue
        victim_counts = [len(row["devour"][0]) for _, rows, _, _ in group
                         for row in rows.values() if row["devour"] is not None]
        eligible.append((min(victim_counts) if victim_counts else -1, len(group), group))
    if not eligible:
        return _failed("缺少控制了吞噬、阵容与非灵巧站位的完整精锐及灵巧覆盖对照。")
    # Prefer the most complete real devour lineup when several otherwise
    # compatible scenario groups are present, retaining the measured count.
    records = max(eligible, key=lambda entry: (entry[0], entry[1]))[2]
    actor = records[0][3]
    targets = records[0][2]["targets"]
    experiments = {r.get("battle_result_id") for _, _, r, _ in records}
    for target in targets:
        group = [row[target] for _, row, _, _ in records]
        if any(item["positions"] != group[0]["positions"] for item in group[1:]):
            return _failed("非灵巧队友或输出干员站位不一致，不能视作同条件对照。")
        if any(item["devour"] != group[0]["devour"] for item in group[1:]):
            return _failed("吞噬目标、加攻或阻挡增益不同，尚不能认定吞噬条件相同。")
        if group[0]["devour"] is None and re.search(r"吞噬|吞掉|吞人|吃人", question):
            return _failed("缺少吞噬目标和加攻明细，无法核对吞噬是否相同。")
    configs = {(v["elite"], v["covered"], v["layer"])
               for _, rows, _, _ in records for v in rows.values()}
    if len(configs) < 2:
        return _failed("尚未取得不同精锐或灵巧覆盖的对照。")
    for value in re.findall(r"(?<!\d)(\d{1,3})层?灵(?:巧)?", question):
        if not any(row["covered"] and row["layer"] == int(value) for _, rows, _, _ in records for row in rows.values()):
            return _failed(f"缺少题设 {value} 层灵巧实际覆盖的方案。")
    if re.search(r"无覆盖|没覆盖|吃不到|没有覆盖", question) and not any(
            not row["covered"] for _, rows, _, _ in records for row in rows.values()):
        return _failed("缺少题设中的开场无灵巧覆盖方案。")
    condition_rows = []
    for label, rows, _, _ in records:
        for target, row in rows.items():
            rule = evaluate_covenant(covenant="灵巧", layers=int(row["layer"]), member_count=2)["base"]
            victims = row["devour"]
            condition_rows.append([targets[target].get("label", target), label, "精锐" if row["elite"] else "普通",
                str(row["layer"]), "有" if row["covered"] else "无",
                f'{rule["attack_speed_bonus"] if row["covered"] else 0:g}', f'{row["speed"]:g}',
                "无记录" if victims is None else "、".join(v[1] for v in victims[0]) or "无",
                "无记录" if victims is None else f"{victims[1]:g}"])
    labels = [label for label, _, _, _ in records]
    if len(set(labels)) != len(labels):
        return _failed("不同实验使用了相同方案名，无法安全对应数值。")
    damage_rows = [[targets[t].get("label", t), *[f'{rows[t]["damage"]:,.3f}' for _, rows, _, _ in records]]
                   for t in targets]
    r = records[0][2]
    note = (f'{r["model"]}，{r["window_s"]:g}战斗秒，{len(r["seeds"])}个种子均值。'
            "方案记录均为模拟条件，开场面板和吞噬取首种子，无法证明全程覆盖和其他增益完全相同。"
            "灵巧干员的位置可能变化，实战站位和触发需另核对。")
    headers = ["目标状态", "方案", "档位", "灵巧层数", "开场覆盖", "灵巧攻速加成", "开场攻速",
               "吞噬目标", "吞噬加攻"]
    opening_note = note
    if len(targets) > 1:
        # Each state was checked above. Collapse only identical observations,
        # retaining the full target name whenever there is a real difference.
        common = {tuple(row[7:]) for row in condition_rows}
        if len(common) == 1:
            victims, bonus = common.pop()
            if victims != "无记录":
                opening_note += f"各方案吞噬目标均为{victims}，加攻 {bonus}。"
            by_label = {}
            for row in condition_rows:
                by_label.setdefault(tuple(row[1:7]), []).append(row[0])
            conditions = []
            for (label, rank, layers, covered, extra, speed), states in by_label.items():
                if len(states) == len(targets):
                    scope = ""
                elif len(states) > len(targets) / 2:
                    scope = f"｜其余 {len(states)} 状态"
                else:
                    scope = "｜" + "、".join(s.removeprefix("假想敌：") for s in states)
                conditions.append([label + scope, rank, layers, covered, f"{speed}（+{extra}）"])
            headers = ["方案和适用状态", "档位", "层数", "开场覆盖", "开场攻速（灵巧加成）"]
            condition_rows = conditions
            opening_note += f"已逐一核对 {len(targets)} 个状态，开场条件相同的状态合并显示。"
    tables = [
        _table("agility-conditions", actor + "｜开场条件核对", headers, condition_rows, opening_note),
        _table("agility-damage", actor + "｜同状态累计伤害",
               ["目标状态", *labels], damage_rows, note),
    ]
    lead = f"{actor}的实测对照已按目标状态列出。"
    victims = [row["devour"][0] if row["devour"] else None for _, rows, _, _ in records for row in rows.values()]
    common_victims = victims[0] if victims and all(v == victims[0] for v in victims) else None
    damage = {label: {target: row["damage"] for target, row in rows.items()}
              for label, rows, _, _ in records}
    target_labels = {target: re.sub(r"[\s＋+（）()·]", "", meta.get("label", target))
                     for target, meta in targets.items()}
    return AgilityComparison(MeasuredTables(tables, experiments, lead), "", common_victims, damage, target_labels)
