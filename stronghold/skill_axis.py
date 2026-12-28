"""Skill uptime and simultaneous activation, measured in the same battle."""
from collections import defaultdict
from itertools import combinations
import json
from math import fsum, isfinite
import re
from . import inspiration


def requested(text):
    return bool(re.search(r"技能轴|对轴|技能.{0,8}(?:重叠|覆盖|空窗)|(?:覆盖|重叠).{0,12}技能", text)
                and re.search(r"覆盖|重叠|至少一个|错开|空窗|衔接|同时开", text)
                and not re.search(r"覆盖范围|范围覆盖|覆盖几格|灵巧覆盖|寒冷覆盖|挂冷|攻击范围|覆盖多少人", text))


GUIDE = """
若使用 run_battle_experiment，顶层 skill_axis=[主力slot,辅助slot,...]，各方案均用相同的 slot。
focus 只填主力。按需并列多个站位模板，matrix.elite_slots=[槽位,...] 一次交叉普通和精锐。
默认连续可攻击固定靶 target.kind=fixed，240战斗秒。明确指定的目标、波次、时长优先。
核对每组真实开技、击倒、复活和回技，不能把所有人的初始技力同时调高来代替。阿戈尔按真实朝向吞噬，
命中不等于击倒。归鲨被击倒或发生替身切换时才给周围八格阿戈尔回技，复活可能重置技力。
归鲨档位与各人是否在范围内是不同因素，不能让同一只归鲨同时给不同人5点和10点。
五精锐可能改变技能消耗，记得核对 effective_sp_cost。用不同方向/位置控制被吞者、触发及邻接。
主力技能窗口记作 S，各辅助技能窗口记作 A、B 等。单辅助的覆盖秒数是 S 与 A 的交集，称为“主辅技能重叠”或“主力技能中辅助开技”，不能称为主力与辅助的并集。
多辅助覆盖秒数是 S 与辅助窗口并集 (A∪B∪…) 的交集，即主力开技期间至少一名辅助开技的时长，重叠时段不重复计入。它不是 S 与 A、B 的全时段并集。覆盖率是该时长除以 S 的时长。
多辅助重叠秒数是 S 内至少两名辅助同时开技的时长。实际攻击鼓舞生效秒数单独统计，可能因为范围、生存、其他机制或炮击锁定时点而不同于技能重叠。
分列首轮和全窗，说明未开技、提前中断、截止时未结束和样本数。对要求的组合核对各档，未测不能称全局最优。
看实测开局击倒和全程回技列，不能根据方案名推断触发。对比是否被吞时并列提交各人分别倒地、同时倒地、均存活。
先按实测分组核对每种情况最佳的方案。需检查逐轮空窗才并列读取少数关键组，批量统计用 Python 读 battle_rows。
首轮与全窗的主力技能覆盖、实际鼓舞已给出，足以回答时直接整理。不要用单辅助的算例代替多人的同场时间轴。
按来源问鼓舞和扣血时，把被辅助的输出者放在 skill_axis 首位。inspired_s 是技能中指定辅助的鼓舞实际生效秒数。
sources 中扣血当时的状态与锁定当时的快照分开。炮击按锁定来源汇总，注意最后一发可能只落下部分炮弹。
人数达到门槛即使零层也可能触发盟约。只在明确排除盟约时用 disable_bonds=true，省略 layers 和 require_bonds。
"""


def default_focus(request, *, use_fixed=False):
    """Only for pure timing requests. Support actions need not cause damage."""
    slots = request.get("skill_axis")
    plans = request.get("plans")
    if isinstance(slots, list) and slots and isinstance(plans, list):
        if use_fixed and request.get("model") != "L2":
            request.setdefault("target", {"kind": "fixed"})
        for plan in plans:
            if isinstance(plan, dict):
                plan.setdefault("focus", slots[:1])


class OpeningContrast:
    """Compare observed opening deaths under one set of conditions, across tool calls."""
    def __init__(self, question, aliases):
        self.names = set()
        self.groups = defaultdict(set)
        for clause in re.split(r"[，,。；;！？?]", question):
            if (re.search(r"是否|是不是|会不会|有没有|与不|和不|吃不吃|吞不吞", clause)
                    and re.search(r"吃死|吞死|被吞|被吃|开局.{0,12}(?:倒地|击倒)", clause)):
                self.names.update(name for name in aliases.mentioned(clause)
                                  if aliases.kind(name) == "operator")
        # Larger roster enumerations need a separate design, not an implied power set.
        if len(self.names) > 3:
            self.names.clear()

    def observe(self, result):
        if not self.names or not result.get("rules", {}).get("skill_axis"):
            return
        for plan in result["plans"]:
            names = {u["uid"]: u["name"] for u in plan["roster"]}
            subjects = {s: names[s] for s in result["rules"]["skill_axis"]}
            if not self.names <= set(subjects.values()):
                continue
            # Opening positions are the controlled variable. Other loadout
            # and experiment conditions must match before deaths are pooled.
            roster = [{k: u.get(k) for k in ("uid", "name", "chessId", "skillIndex",
                       "moduleId", "potential", "cultivate", "items")}
                      for u in sorted(plan["roster"], key=lambda u: u["uid"])]
            for point in plan["points"]:
                for fight in point["fights"]:
                    axis = fight.get("skill_axis")
                    if not axis or fight.get("warnings") or not axis["all"]["observed"]:
                        continue
                    key = json.dumps([result["model"], result["window_s"], result.get("clock"),
                                      result.get("rules"), result.get("rules_revision"), result.get("seeds"),
                                      result.get("lock_layers"), result.get("stage"), fight["target"],
                                      result.get("targets", {}).get(fight["target"]), list(subjects.values()),
                                      roster, plan.get("layers"), point.get("bonds"), point.get("x"),
                                      plan.get("effective_output_s"), plan.get("warmup_s"),
                                      plan.get("output_windows_s")], sort_keys=True)
                    observed = {subjects[s] for s, t in axis["first_seed"]["deaths"] if t == 0 and s in subjects}
                    self.groups[key].add(tuple(sorted(self.names & observed)))

    def missing(self):
        if not self.names:
            return ""
        need = [g for n in range(len(self.names)+1) for g in combinations(sorted(self.names), n)]
        measured = max(self.groups.values(), key=len, default=set())
        missing = ["、".join(g) or "均未倒地" for g in need if g not in measured]
        return ("同一目标、时窗和练度下还缺开局倒地对照（按首个种子的事件记录）：" +
                " / ".join(missing) + "。") if missing else ""


def gap(result, question=""):
    slots = result.get("rules", {}).get("skill_axis")
    if (not isinstance(slots, list) or len(slots)<2 or
            any(not isinstance(s,str) or not s for s in slots) or len(set(slots))!=len(slots)):
        return "缺少同场技能轴。请在战斗工具顶层填 skill_axis=[主力slot,辅助slot,...]。"
    if len(slots) < 3 and re.search(r"至少一[个名人位]|两[个名位]?辅助|双辅助|三人.{0,4}技能轴", question):
        return "要求多辅助并集，skill_axis 需同时列出主力和至少两位辅助。"
    seen = False
    for plan in result["plans"]:
        for point in plan["points"]:
            for fight in point["fights"]:
                stats = fight.get("skill_axis", {})
                if problem := _first_seed_gap(stats, slots, result.get("seeds", ()), result["window_s"]):
                    return problem
                for key in ("first", "all"):
                    row = stats.get(key, {})
                    if (row.get("trials") != len(result["seeds"]) or
                            not all(k in row for k in ("observed", "active_s", "covered_s", "multi_s"))):
                        return "技能轴样本数不完整。"
                    if not (0 <= row["multi_s"] <= row["covered_s"] <= row["active_s"] <= result["window_s"] + .001):
                        return "技能覆盖时长超出观测范围。"
                    if not 0 <= row["observed"] <= row["trials"]:
                        return "有技能窗的样本数超过实测数量。"
                    # The engine prints mean durations to 0.001 s. Compare with
                    # the corresponding interval, not an exact rounded quotient.
                    active, covered, pct = row["active_s"], row["covered_s"], row.get("coverage_pct")
                    if abs(active - covered - row.get("gap_s", -1)) > .0011:
                        return "覆盖秒数与空窗之和不等于主力技能时间。"
                    if row["observed"]:
                        if (not isinstance(pct, (int, float)) or not 0 <= pct <= 100 or
                                abs(active * pct / 100 - covered) > .0011 + active * .000005):
                            return "技能覆盖率和实测时长不一致。"
                        inspired = row.get("inspired_pct")
                        if type(inspired) not in (int, float) or not isfinite(inspired) or not 0 <= inspired <= 100:
                            return "实际鼓舞覆盖率无效。"
                        if active * row["trials"] > row["observed"] * result["window_s"] + .002 * row["trials"]:
                            return "有技能窗的样本数不足以产生汇总技能时间。"
                    elif pct is not None or active:
                        return "没有技能窗时覆盖率应为空。"
                    seen |= bool(row["observed"])
                if problem := inspiration.gap(fight, slots, result["seeds"], question):
                    return problem
    return "" if seen else "主力没有观测到持续技能窗口，请核对技能、目标距离、朝向和时长。"


def _first_seed_gap(stats, slots, seeds, window):
    """Cross-check first-seed intervals without pretending other seeds are known."""
    def number(value):
        return type(value) in (int, float) and isfinite(value) and value >= 0
    sample = stats.get("first_seed")
    if not isinstance(sample, dict) or not isinstance(sample.get("rounds"), list):
        return "缺少首种子的技能时间轴。"
    rounds = sample["rounds"]
    sources = len(slots)-1
    previous_end = 0
    for row in rounds:
        if not isinstance(row, dict) or any(not number(row.get(k)) for k in ("active_s","covered_s","multi_s")):
            return "首种子技能窗口数据无效。"
        active, covered, multi = (row[k] for k in ("active_s","covered_s","multi_s"))
        if not 0 <= multi <= covered <= active <= window + .0011:
            return "首种子覆盖或重叠时长超出主力技能窗口。"
        start, end = row.get("start_s"), row.get("end_s")
        if start is not None or end is not None:
            if (not number(start) or not number(end) or start < previous_end-.0011
                    or end < start or end > window+.0011 or abs(end-start-active) > .0011):
                return "首种子技能窗口时点与持续时间不一致。"
            previous_end = end
        counts = row.get("by_support_s")
        if counts is not None:
            if (not isinstance(counts,list) or len(counts)!=sources or
                    any(not number(n) or n > covered+.0011 for n in counts)):
                return "首种子各辅助覆盖与并集不一致。"
            excess = fsum(counts)-covered
            tolerance = .00051*(sources+3)+.001
            # Each covered instant contributes once to the union, and each
            # multi-covered instant contributes 1..(sources-1) extra counts.
            if excess < multi-tolerance or excess > (sources-1)*multi+tolerance:
                return "首种子辅助覆盖之和与多人重叠不一致。"
        gaps = row.get("gaps_s")
        if gaps is not None:
            if not isinstance(gaps,list):
                return "首种子空窗记录无效。"
            ends = []
            for interval in gaps:
                if (not isinstance(interval,(list,tuple)) or len(interval)!=2 or
                        not all(map(number,interval)) or interval[0]>=interval[1] or
                        ends and interval[0]<ends[-1][1]-.0011 or
                        start is not None and (interval[0]<start-.0011 or interval[1]>end+.0011)):
                    return "首种子空窗时段无效或重叠。"
                ends.append(interval)
            if abs(fsum(b-a for a,b in ends)-(active-covered)) > .0011+.00051*len(ends):
                return "首种子空窗之和与覆盖时长不一致。"
        if "inspired_s" in row and (not number(row["inspired_s"]) or row["inspired_s"]>active+.0011):
            return "首种子实际鼓舞时长无效。"
    n = len(seeds)
    if not n:
        return "技能轴缺少种子。"
    for key, selected in (("first",rounds[:1]),("all",rounds)):
        aggregate = stats.get(key, {})
        if not isinstance(aggregate,dict):
            return "技能轴汇总缺失。"
        observed = aggregate.get("observed")
        if type(observed) is not int or observed < int(bool(selected)) or observed > n-int(not selected):
            return "首种子是否开技与技能轴样本数不一致。"
        tolerance = .0011 + .00051*(len(selected)+n)
        for field in ("active_s","covered_s","multi_s"):
            value = aggregate.get(field)
            measured = fsum(row[field] for row in selected)
            if not number(value) or measured > n*value+tolerance or (n==1 and abs(measured-value)>tolerance):
                return "首种子技能覆盖或重叠与汇总不一致。"
        # Disjoint coverage categories must each fit the total. Comparing only
        # the individual fields misses impossible uncovered or singly-covered
        # time when the remaining seeds are aggregated.
        for upper, lower in (("active_s", "covered_s"), ("covered_s", "multi_s")):
            measured = fsum(row[upper] - row[lower] for row in selected)
            total = n * (aggregate[upper] - aggregate[lower])
            if measured > total + 2 * tolerance:
                return "首种子技能覆盖或重叠与汇总不一致。"
        if selected and all("inspired_s" in row for row in selected):
            pct = aggregate.get("inspired_pct")
            active = aggregate.get("active_s")
            if number(pct) and pct <= 100 and number(active):
                measured = fsum(row["inspired_s"] for row in selected)
                unmeasured = fsum(row["active_s"] - row["inspired_s"] for row in selected)
                total = n * active * pct / 100
                pct_tolerance = 2 * tolerance + n * active * .000005
                if measured > total + pct_tolerance or unmeasured > n * active - total + pct_tolerance:
                    return "首种子实际鼓舞时长与汇总不一致。"
        if n==1 and selected and all("inspired_s" in row for row in selected):
            active=fsum(row["active_s"] for row in selected)
            inspired=fsum(row["inspired_s"] for row in selected)
            pct=aggregate.get("inspired_pct")
            if active and (not number(pct) or abs(active*pct/100-inspired) > tolerance+active*.000005):
                return "首种子实际鼓舞时长与汇总不一致。"
    first, full = stats["first"], stats["all"]
    if first.get("observed") != full.get("observed"):
        return "首轮与全窗有技能窗的样本数不一致。"
    for field in ("active_s", "covered_s", "multi_s", "gap_s"):
        if number(first.get(field)) and number(full.get(field)) and first[field] > full[field] + .0011:
            return "首轮技能时间或覆盖超过全窗汇总。"
    return ""


def _representatives(rows, limit):
    """Preserve at least one observed example per target and opening when possible."""
    if limit is None or len(rows) <= limit:
        return rows
    best = {}
    for index, row in enumerate(rows):
        best.setdefault((row[2], tuple(sorted(row[12]))), index)
    keep = set(list(best.values())[:limit])
    for index in range(len(rows)):
        if len(keep) >= limit:
            break
        keep.add(index)
    return [rows[i] for i in sorted(keep)]


def view(result, limit=80):
    slots = result["rules"]["skill_axis"]
    rows = []
    for plan in result["plans"]:
        for point in plan["points"]:
            for fight in point["fights"]:
                axis = fight.get("skill_axis")
                if not axis or fight.get("warnings"):
                    continue
                first, total = axis["first"], axis["all"]
                sample = axis["first_seed"]
                units = fight["units"]
                panels = fight.get("panels_first_seed", {})
                setup = [[s, p.get("elite"), (p.get("skill") or {}).get("number")]
                         for s, p in panels.items()]
                gains = defaultdict(list)
                for slot, _, _, received in sample["garrison_sp"]:
                    gains[slot].append(received)
                rows.append([plan["label"], point["x"], fight["target"], first["coverage_pct"],
                             total["coverage_pct"], total["inspired_pct"], total["active_s"], total["covered_s"],
                             total["multi_s"], total["gap_s"], total["observed"],
                             [units[s].get("first_start_s") for s in slots],
                             [slot for slot, t in sample["deaths"] if t == 0],
                             [e for e in sample["garrison_sp"] if e[1] < 1],
                             [[s, len(v), round(sum(v), 3)] for s, v in sorted(gains.items())], setup,
                             inspiration.measurements(fight, slots, result.get("metric", "leader_damage"))])
    rows.sort(key=lambda r: (r[2], -(r[4] if r[4] is not None else -1)))
    single = len(slots) == 2
    return dict(slots=slots, count=len(rows), rows=_representatives(rows, limit),
                columns=["方案","扫描点","目标", "首轮主辅技能重叠%" if single else "首轮主力技能期辅助覆盖%",
                         "全窗主辅技能重叠%" if single else "全窗主力技能期辅助覆盖%", "实际攻击鼓舞%", "主力技能秒",
                         "主辅技能重叠秒" if single else "主力技能期至少一名辅助开技秒",
                         "主力技能期至少两名辅助同时开技秒","主力技能期无辅助开技秒","有技能窗的样本数","各人平均首开秒","首种子开局击倒",
                         "首种子首秒特质回技[对象,时间,请求,到账]","首种子全程特质回技[对象,请求次数,实际到账合计]",
                         "首种子面板[对象,精锐,技能编号]", "鼓舞与扣血"],
                damage_scope="所有敌人" if result.get("metric") == "damage" else "仅主目标",
                source_note=inspiration.NOTE,
                note="单辅助时重叠是主力技能窗口与辅助技能窗口的交集。多辅助时，先将辅助窗口取并集，再与主力技能窗口求交，所得覆盖不是主力和辅助的并集。"
                     "实际攻击鼓舞按其生效状态独立统计，不能把辅助开技时间直接当作实际增益时间。"
                     "按主力技能秒数加权，秒数为每场均值，未开技覆盖率为空。含截止时截断的技能。"
                     "按目标及全窗主力技能覆盖降序，截取时优先保留不同开局倒地情况。超出行数用 battle_rows 的 skill_axis 统计。")


def detail_view(detail):
    """Keep actual event times for timing-only questions. Full view remains retrievable."""
    result = {k: detail[k] for k in ("battle_result_id", "plan", "point_index", "x", "target", "seeds",
              "window_s", "positions", "skill_axis", "warnings", "complete") if k in detail}
    result["units"] = {}
    for slot, unit in detail["units"].items():
        panel = detail.get("panels_first_seed", {}).get(slot, {})
        result["units"][slot] = {**{k: unit[k] for k in ("skill_times_in_first_seed", "deployments_first_seed",
                                 "egir_revives_s_by_seed", "first_start_s", "bombardments_first_seed",
                                 "bombardment_counts_by_seed") if k in unit},
                                 **{k: panel[k] for k in ("effective_sp_cost", "initially_deployed") if k in panel}}
    result["detail"] = ("首种子实测开技、部署、击倒和回技。skill_axis 的 covered_s 是主力开技期间至少一名辅助开技的交集时长，"
                        "multi_s 是主力开技期间至少两名辅助同时开技的时长。inspired_s 是攻击鼓舞实际生效时长，可能与技能重叠不同。"
                        "完整面板、伤害、弹药锁定可指定 view=full。")
    return result


def summary(results, limit=6):
    """Show actual measurements, without inferring effects from free-form plan labels."""
    best = {}
    for result in results:
        slots = result["rules"]["skill_axis"]
        plans = {p["label"]: p for p in result["plans"]}
        for row in view(result, limit=None)["rows"]:
            label, x, target, first, pct, inspired, active, covered, overlap, idle = row[:10]
            if pct is None:
                continue
            units = {u["uid"]:u for u in plans[label]["roster"]}
            names = [units[s]["name"] for s in slots]
            down = tuple(sorted(units[s]["name"] for s in row[12] if s in units))
            plan = plans[label]
            point_data = next((p for p in plan["points"] if p.get("x") == x), {})
            # Rank and placement are the alternatives being compared. Preserve
            # the remaining roster loadout, target, and environment conditions.
            roster = []
            for unit in sorted(plan["roster"], key=lambda u: u["uid"]):
                roster.append({k: unit.get(k) for k in
                               ("uid", "name", "skillIndex", "moduleId", "potential", "cultivate", "items")})
                if unit["uid"] not in slots:
                    roster[-1]["chessId"] = unit.get("chessId")
            key = json.dumps([names, result["window_s"], result["model"], result.get("clock"),
                              result.get("rules"), result.get("rules_revision"), result.get("seeds"),
                              result.get("lock_layers"), result.get("stage"), target,
                              result.get("targets", {}).get(target), list(down), roster,
                              plan.get("layers"), point_data.get("bonds"), x,
                              plan.get("effective_output_s"), plan.get("warmup_s"),
                              plan.get("output_windows_s")], sort_keys=True, ensure_ascii=False)
            if key in best and pct <= best[key][0]:
                continue
            target_name = result.get("targets", {}).get(target, {}).get("label") or target
            opening = "、".join(down) + "倒地" if down else "所测干员均未倒地"
            first_text = f"，首轮 {first:g}%" if first is not None else ""
            point = "" if x is None else f"，扫描点 {x}"
            setup = "、".join(f"{'精锐' if elite else '普通'}{units[s]['name']} S{number}"
                             for s, elite, number in row[15]
                             if s in units and isinstance(elite, bool) and number in (1, 2, 3))
            setup_text = f"{setup}。" if setup else ""
            layers = plan.get("layers") or {}
            layers_text = "，固定层数 " + "、".join(f"{k} {v}" for k, v in sorted(layers.items())) if layers else ""
            coverage = (f"与{names[1]}技能重叠 {covered:g} 秒" if len(names) == 2 else
                        f"其中{'、'.join(names[1:])}至少一人覆盖主力技能 {covered:g} 秒")
            best[key] = (pct, f"{label}，{target_name}，{result['model']}，{result['window_s']:g} 战斗秒{point}{layers_text}，首个种子开局{opening}。"
                         f"{setup_text}{names[0]} 开技 {active:g} 秒，{coverage}"
                         f"（{pct:g}%），空窗 {idle:g} 秒{first_text}。")
    lines = [line for _, line in sorted(best.values(), reverse=True)[:limit]]
    return ("\n已测技能轴，按目标和开局情况节选各组最高覆盖，秒数为场均值\n" + "\n".join(lines)) if lines else ""


def partial(result):
    return summary([result])
