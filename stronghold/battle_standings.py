"""Cross-tabulate strict leads using each actor's damage in the very same fight."""
from dataclasses import dataclass
from itertools import product
import json
from math import isfinite
import re

from .battle_delivery import measurement_gap
from .battle_scope import compared_lineup_subjects


def team_total_requested(question):
    """A request for a team total is distinct from a share of that total."""
    q = re.sub(r"\s+", "", question)
    for m in re.finditer(r"(?:全队|整队|队伍|团队)(?:的)?(?:对领袖|领袖)?(?:的)?"
                         r"(?:总伤(?:害)?|总输出|(?:累计|合计|累积|总)?(?:伤害|输出|dps))", q, re.I):
        if (not re.search(r"(?:占(?:了|的|到)?|不(?:看|测|算|比较|考虑|要))$", q[max(0,m.start()-4):m.start()])
                and not re.match(r"(?:占比|比例|百分比|份额)", q[m.end():])):
            return True
    return False


def _table(key, title, headers, rows, note):
    return dict(kind="table", id="measured-" + key, title=title, headers=headers, rows=rows, note=note)


@dataclass
class MeasuredTables:
    tables: list
    experiments: set
    lead: str
    covered_raw_table_ids: frozenset[str] = frozenset()

    @property
    def summary(self):
        parts = [self.lead]
        for t in self.tables:
            parts.extend((t["title"], "｜".join(t["headers"])))
            parts.extend("｜".join(row) for row in t["rows"])
            parts.append(t["note"])
        return "\n".join(parts)

    def review_draft(self, text, fields):
        """Replace summaries of this grid only. Keep assumptions and unrelated analysis."""
        first = next((t for t in self.tables if t["id"] == "measured-first"), None)
        if not first:
            return text
        sample = next((t for t in self.tables if t["id"] == "measured-sample"), None)
        width = len(first["headers"]) - 1
        # Models sometimes transcribe the grid as one line per state using
        # colon and slash, even when asked to leave the table to the renderer.
        entry = r"(?:\d+层?|未领先|未超过|无|—)"
        row = re.compile(r"^.{1,40}[：:]\s*" + entry +
                         rf"(?:\s*[/／、]\s*{entry}){{{width - 1}}}[。；;]?\s*$")

        def clean(prose):
            if not isinstance(prose, str):
                return prose
            lines = prose.splitlines()
            repeated = (re.search(r"(?:首次|最早).{0,10}(?:领先|超过|反超)", prose)
                        and sum(bool(row.match(line)) for line in lines) >= 2)
            keep = []
            for line in lines:
                if repeated and (row.match(line) or re.search(r"(?:首次|最早).*?[：:]\s*$", line)):
                    continue
                if (re.search(r"(?:同时)?(?:领先|超过).*?状态数", line) and
                        len(re.findall(r"\d+\s*[/／]\s*\d+", line)) >= 2):
                    continue
                if (sample and line.count("%") >= len(sample["rows"]) and
                        all(r[0] in line for r in sample["rows"]) and "全队" in line):
                    continue
                keep.append(line)
            return "\n".join(keep).strip()

        def headline(prose):
            # Use the measured maximum, including the runner-up when unique,
            # so model-written comparisons cannot disagree with the table.
            parts = []
            replaced = False
            for sentence in re.split(r"(?<=[。！？])", prose):
                if (re.search(r"领先|超过|反超|最多|赢|胜出", sentence) and
                        re.search(r"\d+\s*[/／]\s*\d+|\d+\s*(?:个|种)状态|状态数.{0,12}\d", sentence)):
                    if not replaced:
                        parts.append(self.lead)
                    replaced = True
                else:
                    parts.append(sentence)
            return "".join(parts)

        if isinstance(fields.get("blocks"), list) and isinstance(fields.get("conclusion"), str):
            data = dict(fields, conclusion=headline(fields["conclusion"]))
            data["blocks"] = [dict(b, note=clean(b["note"])) if isinstance(b, dict) and "note" in b else b
                              for b in fields["blocks"]]
            return json.dumps(data, ensure_ascii=False) if data != fields else text
        if fields or text.lstrip().startswith(("{", "```")):
            return text
        top, sep, body = text.partition("\n")
        return (headline(top) + sep + clean(body)).strip()

    def conflict(self, text):
        # Do not let a second hand-transcribed grid override measured values.
        wins = [t for t in self.tables if t.get("id", "").startswith("measured-wins-")]
        if not wins:
            return ""
        for part in re.split(r"[。；;]|\\n|\n", text):
            if re.search(r"(?:状态|领袖|目标).{0,10}[|｜].*\d.*[|｜].*\d", part):
                return "文字答复重复列出了状态表，以下保留直接从仿真结果生成的表格。"
        # Match only explicit counts in the measured order. A statement about
        # another axis, a single peer or a different ordering is ambiguous.
        for table in wins:
            if len(table["rows"]) < 2:
                continue
            axis = table["headers"][0].removesuffix("层数")
            for col, level in enumerate(table["headers"][1:], 1):
                pattern = (re.escape(axis) + r"(?:叠到|达到|为|取)?\s*" + re.escape(level)
                           + r"(?!\d)\s*(?:层)?(?:时)?[，,]?\s*(?:各|[两二三四五六七八九\d]+)档分别领先"
                             r"\s*(\d+(?:\s*[、,，/]\s*\d+)+)\s*(?:个|种)?状态")
                expected = [int(row[col]) for row in table["rows"]]
                for match in re.finditer(pattern, text):
                    counts = list(map(int, re.findall(r"\d+", match[1])))
                    if len(counts) == len(expected) and counts != expected:
                        return f"{axis} {level} 层时的领先状态数与逐场对照结果不符。"
        return ""


def _requested_sample(question, axes, levels, targets):
    """Find a specified comparison example only when both point and state are unique."""
    for clause in re.split(r"[。；;!?？]", question):
        if not re.search(r"占比|占全队|占队伍|占团队", clause):
            continue
        point = []
        for name, values in zip(axes, levels):
            word = re.escape(name)
            if len([a for a in axes if a.startswith(name[0])]) == 1:
                word = f"(?:{word}|{re.escape(name[0])})"
            hits = [v for v in values if re.search(
                rf"(?<!\d){v:g}(?:层)?{word}|(?<![\d层]){word}(?:为|取|在)?{v:g}(?!\d)", clause)]
            if len(hits) != 1:
                break
            point.append(hits[0])
        if len(point) != len(axes):
            continue
        matches = []
        for key, target in targets.items():
            name = target.get("name", "").split("：")[-1]
            state = target.get("state", "")
            if not name or name not in clause:
                continue
            if (state and state in clause or len(targets) == 1
                    or "≥" in state and "高血" in clause or "<" in state and "低血" in clause):
                matches.append(key)
        if len(matches) == 1:
            return tuple(point), matches[0]
    return None


def _collect(results, actors, axes):
    data = {}
    fingerprint = None
    for r in results:
        if (not r.get("complete") or r.get("warnings") or not r.get("rules_revision")
                or r.get("metric") not in ("leader_damage", "damage") or measurement_gap(r)):
            return None
        for plan in r["plans"]:
            roster = {unit["name"]: unit["uid"] for unit in plan["roster"]}
            if len(roster) != len(plan["roster"]) or not set(actors) <= roster.keys():
                return None
            for p in plan["points"]:
                if any(key not in p["bonds"] for key in axes):
                    return None
                levels = tuple(p["bonds"][k]["layers"] for k in axes)
                # Multiple calls are comparable only if the lineup, rules, seeds
                # and all non-varying inputs agree, including bond activation.
                fixed = json.dumps([
                    [r.get(k) for k in ("metric", "model", "seeds", "clock", "targets", "window_s",
                                         "rules", "rules_revision", "engine_commit", "lock_layers", "stage")],
                    [plan.get(k) for k in ("roster", "effective_output_s", "warmup_s", "output_windows_s")],
                    {k: {field: val for field, val in row.items() if field != "layers" or k not in axes}
                     for k, row in p["bonds"].items()},
                ], sort_keys=True)
                if fingerprint is None:
                    fingerprint = fixed
                elif fingerprint != fixed:
                    return None
                for fight in p["fights"]:
                    units = [fight["units"][roster[name]] for name in actors]
                    values = tuple(u[r["metric"]] for u in units)
                    team = fight["team"][r["metric"]]
                    if (fight.get("warnings") or any(u.get("first_deploy_s") is None for u in units)
                            or not all(isfinite(v) and v >= 0 for v in (*values, team))
                            or sum(values) > team + .001 * (len(values) + 1)):
                        return None
                    key = (levels, fight["target"])
                    if data.setdefault(key, (values, team)) != (values, team):
                        return None
    return data


def lead_tables(results, question, scope):
    """Tabulate only unambiguous multi-peer comparisons on explicit, finite layer grids."""
    if (not scope.same_team or len(scope.individuals) < 3 or scope.pending()
            or not re.search(r"同时(?:超过|反超|高于|领先)|均超过", question)
            or not re.search(r"状态数|几个状态|多少(?:个|种)?状态|首次.{0,8}领先", question)
            or re.search(r"不低于|大于等于|持平也|合计超过|超过.{0,9}之和", question)):
        return None
    actors = compared_lineup_subjects(question, scope.subjects)
    if not actors or tuple(scope.individuals) != actors:
        return None
    rows = list(scope.cells.values())
    if not rows or len(rows) > 60 or any(set(c) != set(rows[0]) for c in rows):
        return None
    axes = [k for k in rows[0] if len({c[k] for c in rows}) > 1]
    if not 1 <= len(axes) <= 2:
        return None
    if len(axes) == 2:
        chosen = [k for k in axes if re.search(
            r"(?:首次|最早|第一).{0,12}" + re.escape(scope.names[k]) + r"(?:档位|层数|哪档|档)", question)]
        if len(chosen) != 1:
            return None
        axes.sort(key=lambda k: k == chosen[0])
    names = [scope.names[k] for k in axes]
    levels = [sorted({c[k] for c in rows}) for k in axes]
    if len(levels[-1]) > 10 or len(levels) == 2 and len(levels[0]) > 5:
        return None
    valid = [r for r in results if r.get("_partial_verified")]
    if not valid:
        return None
    r = valid[0]
    targets = r["targets"]
    try:
        data = _collect(valid, actors, axes)
    except (TypeError, AttributeError, KeyError, ValueError, IndexError):
        return None
    if not data or set(data) != {(p, t) for p in product(*levels) for t in targets}:
        return None
    wins = {key for key, (values, _) in data.items() if values[0] > max(values[1:])}
    series = list(product(*levels[:-1]))
    axis = names[-1]
    xs = levels[-1]
    counts = [[sum((s + (x,), t) in wins for t in targets) for x in xs] for s in series]
    who = actors[0] + "同时超过" + "、".join(actors[1:])
    metric = "对领袖伤害" if r["metric"] == "leader_damage" else "全敌伤害"
    note = (f"{r['model']}，{r['window_s']:g} 战斗秒。按同一场每人{metric}的 {len(r['seeds'])} 个种子均值比较，"
            f"共 {len(targets)} 个状态，持平不计领先。")
    labels = [f"{names[0]} {s[0]:g}" if s else "全部" for s in series]
    tables = []
    for i in range(0, len(xs), 5):
        tables.append(_table("wins-" + str(i), who + "｜领先状态数",
            [axis + "层数", *map(str, xs[i:i+5])],
            [[label, *map(str, row[i:i+5])] for label, row in zip(labels, counts)], note))
    first_rows = []
    for t, meta in targets.items():
        first = [next((str(x) for x in xs if (s + (x,), t) in wins), "未领先") for s in series]
        first_rows.append([meta.get("label", t).removeprefix("假想敌："), *first])
    tables.append(_table("first", who + "｜首次领先的" + axis + "层数", ["领袖／状态", *labels],
                         first_rows, "只比较实测档位。0 表示起点就领先，未领先表示所有已测档位均未超过。"))
    if sample := _requested_sample(question, names, levels, targets):
        point, t = sample
        values, total = data[sample]
        if total > 0:
            label = "、".join(f"{n} {x:g} 层" for n, x in zip(names, point))
            tables.append(_table("sample", targets[t].get("label", t) + "｜" + label, ["干员", metric, "全队占比"],
                    [[name, f"{v:,.3f}", f"{v/total:.2%}"] for name,v in zip(actors, values)],
                    f"同场全队{metric} {total:,.3f}，所列干员合计 {sum(values)/total:.2%}。"))
    lead = who + "的状态数，" + "，".join(f"{label} 最多 {max(row)}/{len(targets)}"
                                    for label, row in zip(labels, counts)) + "。"
    peaks = {i for row in counts for i, val in enumerate(row) if val == max(row)}
    if len(peaks) == 1 and len(xs) > 1:
        peak = next(iter(peaks))
        other = max(val for row in counts for i, val in enumerate(row) if i != peak)
        prefix = (names[0] + "、".join(f"{s[0]:g}" for s in series) + "层分别为" if len(axes) == 2 else "共")
        lead = (f"{axis}{xs[peak]:g}层时，{who}的状态数最多。"
                + prefix + "、".join(f"{row[peak]}/{len(targets)}" for row in counts)
                + f"，其余已测{axis}档位最多 {other}/{len(targets)}。")
    return MeasuredTables(tables, {e.get("battle_result_id") for e in valid}, lead)
