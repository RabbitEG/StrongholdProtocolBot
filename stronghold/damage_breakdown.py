"""Show measured damage components without asking the model to transcribe them."""

from dataclasses import dataclass
from math import fsum, isclose, isfinite
import re

from .battle_standings import MeasuredTables, _table, team_total_requested
from .loadout_evidence import _module_family, _module_name
from .mitigation import describe, single_target_inputs, element_facts, element_description
from .module_evidence import _code
from .report_layout import parse_report_fields

_TYPES = {"phys": "物理", "arts": "法术", "true": "真实", "elemental": "元素"}
_TYPE_NAMES = {"phys": r"(?:物理(?:伤害|输出|伤)?|物伤)",
               "arts": r"(?:法术(?:伤害|输出|伤)?|法伤)",
               "true": r"(?:真实(?:伤害|输出|伤)?|真伤)",
               "elemental": r"(?:元素(?:伤害|输出|伤)?)"}
_REQUEST = re.compile(
    r"分解|拆分|构成|分项|分别占|伤害组成|伤害来源|伤害类型|各类伤害|物伤.{0,6}法伤|真伤.{0,4}占比|"
    r"有效(?:防御|法抗)|穿透|无视(?:防御|法抗)|保底伤害"
)
_VALUE = re.compile(
    r"(?:约为?|共|合计|为|是|造成|有|[:：])?\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万|亿)?(?![.\d%％倍秒次层])"
)


def resistance_explanation_gap(text):
    """A resistance ratio explicitly offered as the explanation must match the stated change."""
    for clause in re.split(r"[。！？；;\n]|\\n", text):
        if "法抗" not in clause or re.search(
            r"假设|理论|仅按|只按|若|如果|未计|忽略|另有|还受|但|差异|不符|还需", clause
        ):
            continue
        change = re.search(
            r"(?:法术|法伤)[^，。；%]{0,22}?(?:[，,]\s*)?(降|减少|下降|降低|增加|提高|提升|上升)"
            r"(?:了|约|幅为)?\s*(\d{1,3}(?:\.\d+)?)\s*[%％]",
            clause,
        )
        if not change:
            continue
        ratio = re.search(
            r"(?:因为|由于|来自|对应|原因是|即|因此).{0,20}?法抗.{0,18}?"
            r"[（(]1[-−](?:0?\.\d+|\d+%)[)）][÷/／][(（]1[-−](?:0?\.\d+|\d+%)[）)]"
            r"[≈=＝](\d{1,2}\.\d{2,})(?![\d%％])",
            re.sub(r"\s+", "", clause[change.end() :]),
        )
        if not ratio:
            continue
        sign = -1 if change[1] in ("降", "减少", "下降", "降低") else 1
        implied = (float(ratio[1]) - 1) * 100
        if abs(implied - sign * float(change[2])) > 1.01:
            return (
                f"该法抗公式对应法术伤害变化 {implied:+.2f}%，与所写的{change[1]}{change[2]}%不一致。"
                "请查减抗、无视法抗与实际命中，无法验证原因时只报告实测变化。"
            )
    return ""


def _matches(value, m):
    raw = m[1].replace(",", "")
    scale = {"万": 1e4, "亿": 1e8}.get(m[2], 1)
    tolerance = 0.5 * scale * 10 ** (-len(raw.partition(".")[2])) + 0.001
    return abs(value - float(raw) * scale) <= tolerance


@dataclass
class Breakdown:
    measured: MeasuredTables
    rows: dict

    def conflict(self, text):
        """Guard direct attributions. Don't infer missing subjects or compare unrelated subtotals."""
        if not isinstance(text, str):
            return ""
        fields = parse_report_fields(text)
        if isinstance(fields.get("blocks"), list) and isinstance(fields.get("conclusion"), str):
            prose = [fields["conclusion"], fields.get("title", ""), fields.get("condition_review", "")]
            prose.extend(block.get("note", "") for block in fields["blocks"] if isinstance(block, dict))
            prose.extend(fields.get("conditions", ()) if isinstance(fields.get("conditions"), list) else ())
            text = "。".join(part for part in prose if isinstance(part, str))
        for part in re.split(r"[。！？；;\n]|\\n", text.replace("**", "")):
            if re.search(
                r"假设|假如|若|如果|理论|举例|示例|推测|可能|\d+(?:\.\d+)?(?:战斗|现实)?秒|按比例|每秒|每次|首轮|单次|每击|每段|每发|差值|差额|"
                r"阶段|高血|低血|状态|场景|情况|另一个|另一种|其他|不同|技能期|普攻期|小兵|杂兵|"
                r"不是|并非|不对|错误|不成立|不正确|不可能|不等于|"
                r"(?<![A-Za-z])S[123](?!\d)|技能[一二三123]|(?:领袖|首领|boss|目标|固定靶|木桩).{0,8}(?:时|阶段|下)|(?:面对|对阵|敌人)", part, re.I
            ):
                continue
            # A part introduced by 其中 can refer to a sub-window or a
            # subset of hits. Only a directly stated type subtotal is safe.
            if "其中" in part and re.search(r"普攻|技能|攻击|命中|暴击|炮击|弹药|技能前|技能后", part):
                continue
            # A quoted amount needs an explicit damage type and an unambiguous scenario.
            matches = [r for k, r in self.rows.items() if k in part]
            if len(self.rows) == 1:
                matches = list(self.rows.values())
            if len(matches) != 1:
                continue
            row = matches[0]
            for key, name in _TYPES.items():
                label = _TYPE_NAMES[key]
                for m in re.finditer(label + r"\s*" + _VALUE.pattern, part):
                    if not _matches(row.get(key, 0), m):
                        return f"请核对实测分项。该方案的{name}伤害为 {row.get(key, 0):,.3f}，占比和伤害量需分开写。"
                for m in re.finditer(label + r"(?:占(?:总伤(?:害)?|总输出)?(?:的)?|(?:的)?占比(?:为|是|约)?)"
                                     r"\s*(\d+(?:\.\d+)?)\s*[%％]", part):
                    total = fsum(row.values())
                    if total > 0:
                        digits = m[1]
                        tolerance = .5 * 10 ** -len(digits.partition('.')[2]) + .001
                        if abs(float(digits) - row.get(key, 0) / total * 100) > tolerance:
                            return f"请核对实测分项。该方案的{name}伤害占总伤 {row.get(key, 0) / total:.2%}。"
        return ""


def breakdown(results, question):
    checked = [
        r for r in results if r.get("_partial_verified") and r.get("complete") and not r.get("warnings")
    ]
    if len(checked) != 1 or not (_REQUEST.search(question) or "模组" in question):
        return None
    r = checked[0]
    if (
        not r.get("rules_revision")
        or len(r.get("targets", {})) != 1
        or r.get("matrix")
        or r.get("sweep")
        or not 1 <= len(r.get("plans", ())) <= 12
        or team_total_requested(question)
    ):
        return None
    try:
        return _build(r, question)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, ValueError):
        return None


def _build(r, q):
    metric = r["metric"]
    field = "leader_types" if metric == "leader_damage" else "types"
    rows = []
    observations = []
    for plan in r["plans"]:
        (slot,) = plan["focus"]
        (point,) = plan["points"]
        (fight,) = point["fights"]
        person = fight["units"][slot]
        total = person[metric]
        types = person[field]
        if (
            not set(types) <= _TYPES.keys()
            or not all(isfinite(v) and v >= 0 for v in types.values())
            or not isclose(fsum(types.values()), total, abs_tol=0.003)
            or not isclose(fight["focus"][metric], total, abs_tol=0.0011)
        ):
            return None
        panel = fight["panels_first_seed"][slot]
        actor = panel["name"] + f" S{panel['skill']['number']}"
        info = panel.get("module_info") or {}
        module = ""
        if panel.get("module") in (None, "none") and "module" in panel:
            module = "无模组"
        elif info.get("type") and info.get("id") == panel.get("module"):
            module = _module_name(_code(info["type"]))
        rows.append((actor, plan["label"], total, types, module, _module_family(plan, slot)))
        start = (person.get("times_first_seed") or {}).get("start")
        atk = (panel.get("opening") or {}).get("attack")
        if (
            len(r["seeds"]) == 1
            and isinstance(atk, (int, float))
            and isinstance(start, list)
            and all(isinstance(v, (int, float)) for v in start)
        ):
            times = "、".join(f"{t:g}" for t in start[:5]) + ("…" if len(start) > 5 else "")
            observations.append(
                f"开场攻击 {atk:g}，共开技 {len(start)} 次" + (f"（战斗秒 {times}）" if times else "")
            )
    actors = {row[0] for row in rows}
    modules = {row[4] for row in rows}
    by_module = (
        len(rows) > 1
        and len({row[5] for row in rows}) == 1
        and len(modules) == len(rows)
        and "" not in modules
    )
    if not (by_module or _REQUEST.search(q)):
        return None
    labels = [row[4] if by_module else row[1] for row in rows]
    if len(set(labels)) != len(labels):
        return None
    fields = [k for k in _TYPES if any(row[3].get(k, 0) for row in rows)]
    if not fields:
        return None
    base = next((row[2] for row in rows if by_module and row[4] == "无模组"), None)
    heading = next(iter(actors)) if len(actors) == 1 else "各方案主力"
    note = f"{r['window_s']:g} 战斗秒，{len(r['seeds'])} 个种子的平均实扣生命。" + (
        "只计领袖。" if metric == "leader_damage" and r["target_kind"] != "fixed" else ""
    )
    parts = [[label, *[f"{row[3].get(k, 0):,.2f}" for k in fields]] for label, row in zip(labels, rows)]
    amounts = []
    for label, row in zip(labels, rows):
        cells = [label, f"{row[2]:,.2f}", f"{row[2] / r['window_s']:,.2f}"]
        if base:
            cells.append("基准" if row[4] == "无模组" else f"{row[2] / base - 1:+.2%}")
        amounts.append(cells)
    tables = [
        _table(
            "amounts",
            heading + "｜累计伤害",
            ["方案", "总伤", "DPS"] + (["比无模组"] if base else []),
            amounts,
            note,
        ),
        _table(
            "types",
            heading + "｜伤害构成",
            ["方案", *(_TYPES[k] for k in fields)],
            parts,
            "未列出的伤害类型为零。损伤积累值不计入扣血。" if len(fields) < 4 else "损伤积累值不计入扣血。",
        ),
    ]
    lead = "各伤害分项已与实际总伤核对。"
    if events := element_facts([r]):
        tables[1]["note"] += element_description(events)
    for kind, evidence in single_target_inputs([r]).items():
        stat = "防御" if kind == "phys" else "法抗"
        if buckets := evidence.get("by_effective"):
            tables.append(_table(
                "mitigation-" + kind, heading + "｜" + _TYPES[kind] + "扣血",
                ["有效" + stat, "扣血次数", "累计伤害"],
                [[f"{level:g}", f"{hits:g}", f"{hp:,.2f}"] for level, hits, hp in buckets],
                "按每次实际扣血时的有效" + stat + "分组，取每场均值。次数不代表触发概率。",
            ))
        elif (evidence.get("floor_hits") or evidence.get("ignore_flat") or evidence.get("ignore_pct")
              or evidence.get("arts_addition") or stat in q):
            tables[1]["note"] += "每场平均" + describe(evidence, kind) + "。"
    if base is not None:
        baseline = next(row[3] for row in rows if row[4] == "无模组")
        for label, row in zip(labels, rows):
            if row[4] == "无模组":
                continue
            delta = "，".join(f"{_TYPES[k]} {row[3].get(k, 0) - baseline.get(k, 0):+,.2f}" for k in fields)
            lead += f"\n{label}比无模组总伤 {row[2] - base:+,.2f}，分项变化为{delta}。"
    if len(observations) == len(labels):
        lead += "\n" + "\n".join(f"{label}，{detail}" for label, detail in zip(labels, observations))
    evidence = MeasuredTables(tables, {r["battle_result_id"]}, lead)
    return Breakdown(evidence, {label: row[3] for label, row in zip(labels, rows)})
