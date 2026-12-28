"""Count measured target states separately from events inside a battle."""
from dataclasses import dataclass
import json
from math import isfinite
import re

from .battle_shares import SHARE_QUERY, ShareBasis, named_slots


_STATES = re.compile(r"(?:多少|几)(?:个|种|档|项)?(?:目标|领袖|敌人|固定|不同|boss)*状态|"
                     r"(?:各|每|目标|领袖|敌人|固定|不同|boss)?状态(?:下)?(?:胜场数|数目|数量)|"
                     r"(?:有几|多少)(?:种|个)(?:领袖|目标|boss)状态", re.I)
_COMPARISON = re.compile(r"超过|高于|低于|赢|胜过|领先|落后|反超|更高|更低|打平|持平|追平|相等|压过|胜负")
_EVENTS = re.compile(r"几次|几发|几下|几刀|多少(?:次|发|下|刀)|次数|触发数|发数|攻击数|开技数|命中数|打了几")


def asks_state_counts(question):
    return bool(_STATES.search(question) and _COMPARISON.search(question))


def states_only(question):
    return asks_state_counts(question) and not _EVENTS.search(question)


@dataclass(frozen=True)
class Outcome:
    label: str
    left_wins: int
    right_wins: int
    ties: int
    example: tuple


@dataclass(frozen=True)
class StateCounts:
    left: str
    right: str
    rows: tuple
    metric: str
    sample: str
    seconds: float
    seeds: int
    model: str

    @property
    def summary(self):
        # Report both sides even when the submitted slot order is reversed.
        lines = [f"{self.left} 与 {self.right} 按各状态的{self.metric}比较。"]
        for r in self.rows:
            lines.append(f"{r.label}，前者领先 {r.left_wins} 个状态，后者领先 {r.right_wins} 个，持平 {r.ties} 个。")
        lines.append(f"{self.sample}，按上述顺序列出两人的伤害。")
        for r in self.rows:
            left, right = r.example
            lines.append(f"{r.label}，{left:,.3f} 对 {right:,.3f}。")
        lines.append(f"{self.model}，{self.seconds:g} 战斗秒，各状态按 {self.seeds} 个种子取均值。")
        return "\n".join(lines)

    def conflict(self, text):
        # Only attribute an unqualified count when every tested point agrees.
        for name, attr in ((self.left, "left_wins"), (self.right, "right_wins")):
            counts = {getattr(row, attr) for row in self.rows}
            if len(counts) != 1:
                continue
            pattern = (re.escape(name.split(" S")[0]) +
                       r"(?:S[123])?(?:每档|各档|都|均|只|共|仅|在|有|各)*"
                       r"(?:赢下|赢了|赢|领先|胜出)?(\d+)(?:个|种)?状态(领先|胜出|能超过|超过|赢)?")
            for m in re.finditer(pattern, re.sub(r"\s+", "", text), re.I):
                if not m[2] and not re.search(r"赢|领先|胜出", m[0]):
                    continue
                if int(m[1]) not in counts:
                    return "领先的状态数与逐状态比较结果不符。"
        return ""


def state_counts(results, question):
    """Only compare co-deployed operators and condition-matched, complete samples."""
    if not asks_state_counts(question):
        return None
    valid = [r for r in results if r.get("_partial_verified") and r.get("complete") and not r.get("warnings")]
    if len(valid) != 1:
        return None
    r = valid[0]
    targets, metric = r.get("targets", {}), r.get("metric")
    if (not targets or not r.get("seeds") or not r.get("window_s") or metric not in ("damage", "leader_damage")
            or r.get("skills_missing_for_comparison") or r.get("missing_focus") or r.get("matrix", {}).get("equipment")):
        return None
    sample = next(iter(targets))
    names, rows, labels = (), [], set()
    for plan in r["plans"]:
        slots = plan.get("focus", ())
        roster = {u["uid"]: u for u in plan["roster"]}
        # The engine may record the entire lineup as focus. Only a direct
        # comparison clause can narrow it down to a specific pair.
        comparisons = set()
        for clause in re.split(r"[，,。；;！？?]", question):
            if _COMPARISON.search(clause):
                pair = tuple(sorted(s for s,u in roster.items() if u["name"] in clause))
                if len(pair) == 2:
                    comparisons.add(pair)
        if len(comparisons) == 1:
            slots = next(iter(comparisons))
        if len(comparisons) > 1 or len(slots) != 2 or slots[0] == slots[1]:
            return None
        if any(s not in roster or type(roster[s].get("skillIndex")) is not int for s in slots):
            return None
        actors = [roster[s] for s in slots]
        if actors[0]["name"] == actors[1]["name"]:
            return None
        if all(u["name"] in question for u in actors):
            actors.sort(key=lambda u: question.index(u["name"]))
        pair = tuple(f"{u['name']} S{u['skillIndex']+1}" for u in actors)
        if names and pair != names:
            return None
        names = pair
        for point in plan["points"]:
            if not point.get("complete"):
                return None
            label = plan["label"]
            if r.get("matrix", {}).get("layers"):
                levels = [f"{name} {point['bonds'][key]['layers']} 层"
                          for key, name in r.get("layer_names", {}).items()
                          if name in r["matrix"]["layers"] and "layers" in point.get("bonds", {}).get(key, {})]
                if levels:
                    label = "、".join(levels)
            if r.get("sweep"):
                label += f" · {r['sweep']['name']} {point['x']} 层"
            if label in labels:
                return None
            labels.add(label)
            pairs = {}
            for f in point["fights"]:
                key = f["target"]
                units = [f["units"].get(u["uid"], {}) for u in actors]
                values = tuple(u.get(metric) for u in units)
                if (key in pairs or f.get("warnings") or any(u.get("first_deploy_s") is None for u in units)
                        or any(type(v) not in (int, float) or not isfinite(v) or v < 0 for v in values)):
                    return None
                pairs[key] = values
            if set(pairs) != set(targets):
                return None
            left = sum(a > b for a, b in pairs.values())
            right = sum(a < b for a, b in pairs.values())
            rows.append(Outcome(label, left, right, len(pairs)-left-right, pairs[sample]))
    if not rows or len(rows) > 24:
        return None  # Use the full Python table for large or differently shaped experiments.
    target = targets[sample]
    return StateCounts(*names, tuple(rows), "对领袖伤害" if metric == "leader_damage" else "全敌伤害",
                       target.get("label", target.get("name", sample)), r["window_s"], len(r["seeds"]), r["model"])


@dataclass(frozen=True)
class ShareFacts:
    summary: str
    entries: int
    gap: tuple
    common_stats: tuple
    mixed: tuple
    overview: str
    actors: tuple

    def conflict(self, text):
        """Check global ranges in the lead only. A single phase can have a narrower range."""
        from .battle_findings import _clean, _matches
        from .report_layout import parse_report_fields
        lead = parse_report_fields(text).get("conclusion")
        lead = _clean(lead if isinstance(lead, str) else text.split("\n", 1)[0])
        issues = []
        if self.gap:
            amount = r"(\d{1,12}(?:\.\d{1,6})?)(万|亿)?"
            pattern = r"(?:差距|相差|领先幅度)(?:在|为|约|大约|介于)*" + amount + r"(?:至|到|[-—~～])" + amount
            for sentence in re.split(r"[。！；\n]", lead):
                if re.search(r"生命|血量|某档|仅看|只看|阶段|低血|高血|单档|增量|占比|每秒|DPS", sentence, re.I):
                    continue
                claim = re.search(pattern + r"(?![\d.万亿%层秒次])", sentence)
                if claim and not (_matches(claim[1], claim[2] or claim[4], self.gap[0])
                                  and _matches(claim[3], claim[4] or claim[2], self.gap[1])):
                    issues.append(f"各组伤害差距为 {self.gap[0]:,.3f} 至 {self.gap[1]:,.3f}，请核对摘要范围")
                    break
        clean = _clean(text)
        if self.common_stats and re.search(
                r"(?<!不)(?<!并非)(?:来自|源于|因为|归因于|由于)[^。！；，,否不无没]{0,20}"
                r"(?:防抗|防御和法抗|防御与法抗)(?:的)?(?:变化|改变|差异|不同|降低|提高)", clean):
            issues.append("各状态的初始防御和法抗一致，不能直接归因于防抗变化")
        for name in self.mixed:
            if re.search(re.escape(name) + r"(?:S[123])?(?:的)?(?:总伤害|累计伤害|全程伤害|整场输出)(?:均|全|都)?是纯(?:物理|法术|真实)", clean, re.I):
                issues.append(name + "的同场累计伤害含多种类型，请区分技能本体和额外伤害")
        return "。".join(issues)


def team_shares(results, question, *, subjects=(), bases=(ShareBasis(),)):
    """Summarize comparable same-fight damage shares from one verified run."""
    if not isinstance(question, str) or not isinstance(results, (list, tuple)) or any(
        not isinstance(result, dict) for result in results
    ):
        return None
    if (not bases or not SHARE_QUERY.search(question)
            or not subjects and not re.search(r'同队|同场|全队|整队|队伍|团队|各自|分别|各占', question)
            or not subjects and re.search(r'(?:不用|无需|不要|不必|不需要).{0,8}占比', question)):
        return None
    valid = [r for r in results if r.get('_partial_verified') and r.get('complete') and not r.get('warnings')]
    if len(valid) != 1:
        return None
    r = valid[0]
    try:
        from .battle_delivery import measurement_gap
        targets, seeds, metric = r['targets'], r['seeds'], r['metric']
        plans = r['plans']
        if (not r.get('rules_revision') or not targets or not seeds or not plans
                or metric not in ('damage', 'leader_damage') or measurement_gap(r)
                or r.get('skills_missing_for_comparison') or r.get('missing_focus')
                or r.get('matrix', {}).get('equipment')):
            return None
        actors = None
        rows = []
        measured = []
        kinds = {}
        sweep = r.get('sweep') or {}
        matrix = r.get('matrix') or {}
        layers = matrix.get('layers') or {}
        layer_ids = {v: k for k, v in r.get('layer_names', {}).items()}
        if len(layers) > 2 or any(name not in layer_ids for name in layers):
            return None
        axis = next(iter(layers)) if len(layers) == 1 and not sweep else sweep.get('name') if sweep and not layers else None
        axis_key = layer_ids[axis] if axis and layers else sweep.get('id') if axis else None
        baseline = None
        for plan in plans:
            roster = {u['uid']: u for u in plan['roster']}
            slots = named_slots(plan, subjects)
            if not 2 <= len(slots) <= 6 or len(set(slots)) != len(slots) or any(s not in roster for s in slots):
                return None
            names = tuple((roster[s]['name'], roster[s].get('skillIndex')) for s in slots)
            if (len({name for name, _ in names}) != len(names)
                    or any(type(skill) is not int for _, skill in names)):
                return None
            mentioned = {name for name, _ in names if name in question}
            if not subjects and len(mentioned) < 2 and not re.search(r'每(?:个|名|位)?干员|全部干员|全体干员|阵容每人|全队每人', question):
                return None
            if not subjects and mentioned and mentioned != {name for name, _ in names}:
                return None
            if actors is None:
                actors = names
            elif set(actors) != set(names):
                return None
            for point in plan['points']:
                if not point.get('complete'):
                    return None
                levels = tuple((name, point['bonds'][layer_ids[name]]['layers']) for name in layers)
                if any(not isinstance(v, (int, float)) or not isfinite(v) for _, v in levels):
                    return None
                axis_value = (levels[0][1] if axis and layers else point.get('x') if axis else None)
                if axis is not None and (type(axis_value) not in (int, float) or not isfinite(axis_value)):
                    return None
                if axis:
                    # Only compare incremental changes when every other input
                    # and activation is the same across the axis.
                    stable = json.dumps({
                        'roster': sorted(plan['roster'], key=lambda u: u['uid']),
                        'layers': {k:v for k,v in plan.get('layers', {}).items() if k != axis_key},
                        'bonds': {k:v for k,v in point.get('bonds', {}).items() if k != axis_key},
                        'activation': {k:v for k,v in point.get('bonds', {}).get(axis_key, {}).items() if k != 'layers'},
                        'effective_output_s': plan.get('effective_output_s'),
                        'warmup_s': plan.get('warmup_s'), 'output_windows_s': plan.get('output_windows_s'),
                    }, sort_keys=True, ensure_ascii=False)
                    if baseline is None:
                        baseline = stable
                    elif stable != baseline:
                        return None
                label = plan['label']
                if levels:
                    label += '（' + '、'.join(f'{name}{value:g}层' for name,value in levels) + '）'
                if sweep:
                    label += f'（{sweep.get("name", "扫描")} {point.get("x")}）'
                for fight in point['fights']:
                    if fight.get('warnings'):
                        return None
                    target = fight['target']
                    team = fight.get('team', {}).get(metric)
                    if (target not in targets or type(team) not in (int, float)
                            or not isfinite(team) or team <= 0):
                        return None
                    units = fight.get('units', {})
                    values = {}
                    for slot in slots:
                        u = units.get(slot, {})
                        value = u.get(metric)
                        if (u.get('first_deploy_s') is None or type(value) not in (int, float)
                                or not isfinite(value) or value < 0 or value > team + .0011):
                            return None
                        name = roster[slot]['name']
                        values[name] = value
                        damage_types = u.get('leader_types' if metric == 'leader_damage' else 'types') or {}
                        kinds.setdefault(name, []).append(frozenset(k for k, v in damage_types.items() if v > 0))
                    portions = [b.measure(fight, metric, slots, len(seeds)) for b in bases]
                    if not all(portions):
                        return None
                    measured.append([(p.total, dict(zip(values, p.ratios))) for p in portions])
                    rows.append((label, axis_value, target, team, values))
        if len(rows) < 2 or len(rows) > 48 or (len(targets) == 1 and len({r[1] for r in rows}) <= 1):
            return None
        if len({(label, x, target) for label, x, target, _, _ in rows}) != len(rows):
            return None
        if axis:
            expected = set(layers[axis]) if layers else set(sweep.get('points', ()))
            if len(expected) < 2 or any({x for _,x,key,_,_ in rows if key == target} != expected
                                        for target in targets):
                return None
        target_labels = {k: v.get('label', v.get('name', k)) for k, v in targets.items()}
        measure = '领袖伤害' if metric == 'leader_damage' else '总伤害'
        lines = [f"同场逐人{measure}及占比，"
                 f"{r.get('model', '')}，{r['window_s']:g} 战斗秒，{len(seeds)} 个种子均值。"]
        overview = []
        for i, basis in enumerate(bases):
            method = basis.description(len(actors), measure)
            lines.append(method + "。")
            ranges = []
            for name, _ in actors:
                samples = [item[i][1][name] for item in measured]
                low, high = f"{min(samples):.2%}", f"{max(samples):.2%}"
                ranges.append(f"{name} {low}" + (f"–{high}" if low != high else ""))
            overview.append(f"{method}，{len(rows)} 组实测中，" + "，".join(ranges) + "。")
            for (label, _, target, _, values), item in zip(rows, measured):
                total, ratios = item[i]
                ranking = ratios if basis.per_fight else values
                leaders = '、'.join(name for name, v in ranking.items() if v == max(ranking.values()))
                details = '；'.join(f'{name} {value:,.3f}（{ratios[name]:.2%}）' for name,value in values.items())
                lines.append(f'{label} · {target_labels[target]}，{basis.label(len(actors))} {total:,.3f}，'
                             f'{details}，占比领先 {leaders}。')
        if axis is not None:
            for target in targets:
                relevant = sorted((x, vals) for _, x, key, _, vals in rows if key == target)
                if len(relevant) >= 2 and len({x for x,_ in relevant}) == len(relevant):
                    lo, first = relevant[0]
                    hi, last = relevant[-1]
                    diffs = {name: last[name] - first[name] for name,_ in actors}
                    largest = max(diffs.values())
                    leaders = '、'.join(name for name, diff in diffs.items() if abs(diff-largest) <= .0011)
                    detail = '；'.join(f'{name} {diff:+,.3f}' for name,diff in diffs.items())
                    lines.append(f'{target_labels[target]} · {axis} {lo:g}→{hi:g}，伤害变化 {detail}，增量最大 {leaders}。')
        gap = stats = ()
        if len(actors) == 2:
            gaps = [max(v.values()) - min(v.values()) for *_, v in rows]
            gap = min(gaps), max(gaps)
            lines.append(f'两人各组伤害差距为 {gap[0]:,.3f} 至 {gap[1]:,.3f}。')
        if len(targets) > 1 and metric == 'leader_damage':
            pairs = {(t.get('stats', {}).get('def'), t.get('stats', {}).get('res')) for t in targets.values()}
            if len(pairs) == 1 and None not in next(iter(pairs)):
                stats = next(iter(pairs))
                lines.append(f'各目标初始防御均为 {stats[0]}，法抗均为 {stats[1]}。')
        mixed = tuple(name for name, samples in kinds.items() if all(len(types) > 1 for types in samples))
        if mixed:
            lines.append('、'.join(mixed) + ' 的累计伤害包含多种伤害类型。')
        text = '\n'.join(lines)
        return ShareFacts(text, len(actors) * len(rows) * len(bases), gap, stats, mixed,
                          "\n".join(overview), tuple(name for name, _ in actors)) if len(text) <= 16000 else None
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, ZeroDivisionError, OverflowError):
        return None
