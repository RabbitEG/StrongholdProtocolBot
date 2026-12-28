"""Read sampled cumulative-damage lead reversals from comparable verified runs."""

from bisect import bisect_left
from dataclasses import dataclass
from math import isfinite
import re


def _number(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _sign(left, right):
    delta = left - right
    return 1 if delta > 0.0011 else -1 if delta < -0.0011 else 0


def _tokens(label):
    # Exact labels and familiar one-letter module designations only. Do not
    # infer semantics from arbitrary substrings of a user's plan label.
    values = {label}
    if m := re.match(r"^\s*([XYΔδ])\s*模组", label, re.I):
        values.add(m.group(1))
        values.add(m.group(1) + "模组")
    if label.startswith("无模组"):
        values.add("无模组")
    return values


def _sample_claims(parts, labels, clock):
    """Read consecutive, explicitly timed comparisons, never search inside an arbitrary condition."""
    lead_in = re.compile(r"(?:(?:按|根据)?(?:本次|这次)?(?:实测|模拟|仿真)(?:结果|数据)?"
                         r"(?:显示|表明|来看)?[，,：:])?")
    at = r"(?:第|在|打到|打满|截至)?(\d{1,3}(?:\.\d+)?)" + clock + r"(?:时|处|采样点)?[，,：:]?"
    plan = r"[「“]?(" + "|".join(map(re.escape, labels)) + r")[」”]?"
    metric = r"(?:的)?(?:累计伤害|累积伤害|累计输出|总伤害|总伤)?"
    claim = re.compile(at + plan + metric + r"(?:(?:领先|更高|最高|胜出|占优|赢)"
                       + r"|比" + plan + metric + r"(?:更)?([高低])"
                       + r"|([高低])于" + plan + r")(?=$|[，,])")
    for part in parts:
        if not isinstance(part, str):
            continue
        for sentence in re.split(r"[。；;！!\n]", part):
            clause = re.sub(r"[\s*]", "", sentence)
            if re.search(r"[？?]|假设|如果|未必|并非|不确定|暂不|有误|说错|写反|误读|未验证|不成立", clause):
                continue
            pos = lead_in.match(clause).end()
            measured = pos > 0
            while match := claim.match(clause, pos):
                time, first, after_bi, direction, relative, after_yu = match.groups()
                second = after_bi or after_yu
                if first != second:
                    winner = second if (direction or relative) == "低" else first
                    yield float(time), labels.index(winner), measured
                pos = match.end() + 1


@dataclass(frozen=True)
class LeadChanges:
    labels: tuple
    times: tuple
    series: tuple
    target: str
    metric: str
    seed_count: int
    changes: tuple

    @property
    def sample_interval(self):
        """Return the uniform battle-time sampling interval, if there is one."""
        intervals = [b - a for a, b in zip(self.times, self.times[1:])]
        if len(intervals) < 2 or any(abs(value - intervals[0]) > 1e-6 for value in intervals[1:]):
            return None
        return intervals[0]

    @property
    def summary(self):
        metric = "对领袖累计伤害" if self.metric == "leader_damage" else "累计伤害"
        if len(self.times) == 2:
            return (f"单目标「{self.target}」的{metric}，{self.seed_count} 个种子均值。"
                    f"只记录了起点和 {self.times[-1]:g} 战斗秒的终点，无法判断中途谁领先。")
        spacing = (
            f"采样间隔 {self.sample_interval:g} 战斗秒"
            if self.sample_interval is not None
            else "采样间隔不等"
        )
        lines = [
            f"单目标「{self.target}」的{metric}，{self.seed_count} 个种子均值；{spacing}。观察到 {len(self.changes)} 次领先变化，不能据此确定精确时刻。"
        ]
        for i, (start, before, end, after) in enumerate(self.changes):
            if 6 <= i < len(self.changes) - 3:
                if i == 6:
                    lines.append("中间变化已略，完整曲线见实验记录。")
                continue
            lines.append(
                f"{start:g} 秒采样「{self.labels[before]}」领先，{end:g} 秒采样「{self.labels[after]}」领先。"
            )
        return "\n".join(lines)

    def _mentioned(self, text):
        found = set()
        for i, label in enumerate(self.labels):
            for token in _tokens(label):
                escaped = re.escape(token)
                if len(token) == 1 and token.isascii() and token.isalpha():
                    escaped = r"(?<![a-zA-Z])" + escaped + r"(?![a-zA-Z])"
                if re.search(escaped, text, re.I):
                    found.add(i)
        return found

    def _pair_reverses(self, a, b):
        signs = {_sign(x, y) for x, y in zip(self.series[a], self.series[b])}
        return 1 in signs and -1 in signs

    def claims(self, text, explicit_clock):
        if len(self.labels) != 2:
            return
        from .report_layout import parse_report_fields
        fields = parse_report_fields(text)
        parts = [fields.get("conclusion")] if fields else [text]
        if isinstance(fields.get("blocks"), list):
            parts.extend(b.get("note") for b in fields["blocks"] if isinstance(b, dict))
        labels = [re.sub(r"\s+", "", label) for label in self.labels]
        if len(set(labels)) != 2:
            return
        clock = r"战斗秒" if explicit_clock else r"(?:战斗)?秒"
        yield from _sample_claims(parts, labels, clock)

    def at_sample(self, t, index, claimed):
        a, b = (row[index] for row in self.series)
        sign = _sign(a, b)
        leader = 0 if sign > 0 else 1
        if not sign or claimed == leader:
            return ""
        return (f"{t:g} 战斗秒时，「{self.labels[0]}」{a:,.3f} 点，"
                f"「{self.labels[1]}」{b:,.3f} 点，"
                f"「{self.labels[leader]}」多 {abs(a-b):,.3f} 点。")

    def point_conflict(self, text, *, explicit_clock=False):
        """Distinguish a contradicted winner from an explicitly claimed but missing sample."""
        findings, missing = {}, {}
        for t, claimed, measured in self.claims(text, explicit_clock):
            index = bisect_left(self.times, t)
            if index == len(self.times) or self.times[index] != t:
                if measured:
                    if index == len(self.times):
                        missing[t] = f"本次只测到 {self.times[-1]:.10g} 战斗秒，没有 {t:.10g} 战斗秒的实测值。"
                    else:
                        missing[t] = (f"第 {t:.10g} 战斗秒没有采样，相邻记录在 {self.times[index-1]:.10g} 和"
                                      f" {self.times[index]:.10g} 战斗秒，不能据此确认该时刻谁领先。")
                continue
            if issue := self.at_sample(t, index, claimed):
                findings[t] = issue
        message = "采样点的累计伤害高低与答复相反。" if findings else ""
        return message + "".join([*findings.values(), *missing.values()][:4])

    def conflict(self, text):
        if not isinstance(text, str):
            return ""
        # Conditions, short subwindows, and unobserved scenes cannot be
        # interpreted as assertions about this entire experiment.
        for clause in re.split(r"[。！？!?\n；;]", text):
            if not clause or re.search(
                r"如果|假设|假如|若|可能|也许|未必|不一定|另一|其他|别的|不同|"
                r"不考虑|未计算|未观察|无法判断|尚不确定|不能确定|"
                r"初期|前期|后期|局部|某段|开局前|前\s*\d+\s*秒",
                clause,
            ):
                continue
            # A named sampling interval is distinct from a sampled instant.
            # Do not interpret “第3秒采样” or “3秒时的采样点” as a 3s step.
            if self.sample_interval is not None and not re.search(
                r"不是|并非|而非|不为|不等于|没有按|未按|不按|未以|不以", clause
            ):
                number = r"(\d+(?:\.\d+)?)\s*(?:战斗)?秒"
                patterns = (
                    r"采样(?:时间)?(?:间隔|步长|周期)(?:为|是|[:：=])?\s*" + number,
                    r"相邻(?:的)?采样点(?:的)?(?:间隔|相距|相隔|相差)(?:为|是|[:：=])?\s*" + number,
                    r"(?:每隔|每)\s*" + number + r"(?:进行)?(?:采样|取样|记录)",
                    r"(?:按|以|的|固定|等间隔)\s*" + number + r"(?:的)?采样(?:点|间隔|步长)?",
                )
                for pattern in patterns:
                    for match in re.finditer(pattern, clause):
                        if abs(float(match.group(1)) - self.sample_interval) > 1e-6:
                            return f"实测采样间隔为 {self.sample_interval:g} 战斗秒，答复中写出的采样间隔不符，请按实验时间点修正。"
            durations = [float(n) for n in re.findall(r"(?<!\d)(\d+(?:\.\d+)?)\s*(?:战斗|现实)?秒", clause)]
            if durations and (
                any(abs(n - self.times[-1]) > 1e-6 for n in durations) or re.search(r"[-~～至到]", clause)
            ):
                continue
            full = re.search(
                r"全程|始终|一直|整个(?:战斗|过程|时间|窗口)|全(?:部)?\s*\d+\s*秒|"
                r"\d+\s*(?:战斗)?秒(?:内|中)",
                clause,
            )
            if not full:
                continue
            mentioned = self._mentioned(clause)
            if re.search(
                r"(?:无|没有|不存在|不会有|未出现)(?:任何|一个|发生)?(?:交点|交叉|交汇|反超|领先变化)", clause
            ):
                # If the claim explicitly names a pair, inspect exactly that
                # pair; otherwise require an unambiguous all-curves claim.
                if len(mentioned) == 2:
                    bad = self._pair_reverses(*sorted(mentioned))
                elif len(mentioned) == 0 or (len(mentioned) == len(self.labels) and len(mentioned) > 2):
                    bad = bool(self.changes)
                else:
                    bad = False
                if bad:
                    return "实测采样中累计伤害的领先次序发生变化，不能称全程无交点或无反超。请核对采样区间。"
            # A strict global winner is contradicted by any sampled point
            # with another strict leader. Pairwise "领先于某人" is not a
            # global-winner assertion and must not be handled here.
            for index in mentioned:
                for token in _tokens(self.labels[index]):
                    pattern = re.escape(token)
                    if len(token) == 1 and token.isascii() and token.isalpha():
                        pattern = r"(?<![a-zA-Z])" + pattern + r"(?![a-zA-Z])"
                    suffix = r"(?:模组|方案)?(?:始终|一直|全程)?(?:是|为)?(?:最高|第一|领先|最强)"
                    prefix = r"(?:始终|一直|全程)(?:是|为|由)?"
                    matches = list(
                        re.finditer(
                            pattern
                            + suffix
                            + "|"
                            + prefix
                            + pattern
                            + r"(?:模组|方案)?(?:最高|第一|领先|最强)",
                            clause,
                            re.I,
                        )
                    )
                    for match in matches:
                        tail = clause[match.end() :]
                        if match.group(0).endswith("领先"):
                            direct = tail.lstrip()
                            if re.match(r"(?:于|过|着)", direct) or any(
                                direct.startswith(t)
                                for j, label in enumerate(self.labels)
                                if j != index
                                for t in _tokens(label)
                            ):
                                continue
                        if any(
                            any(_sign(other[k], self.series[index][k]) > 0 for other in self.series)
                            for k in range(len(self.times))
                        ):
                            return "实测采样中并非该方案全程累计伤害最高，请按采样结果说明领先变化。"
        return ""


def _one(result, *, include_stable=False):
    if (
        not isinstance(result, dict)
        or not result.get("_partial_verified")
        or not result.get("complete")
        or result.get("warnings")
        or result.get("metric") not in ("damage", "leader_damage")
    ):
        return None
    targets, plans, seeds = result.get("targets"), result.get("plans"), result.get("seeds")
    window = result.get("window_s")
    if not isinstance(targets, dict) or len(targets) != 1 or not isinstance(plans, list) or len(plans) < 2:
        return None
    if (
        not _number(window)
        or window <= 0
        or not isinstance(seeds, list)
        or not seeds
        or not all(type(seed) is int for seed in seeds)
        or len(set(seeds)) != len(seeds)
    ):
        return None
    sweep = result.get("sweep") or {}
    if not isinstance(sweep, dict) or len(sweep.get("points") or ()) > 1:
        return None
    target_id, target = next(iter(targets.items()))
    if not isinstance(target, dict):
        return None
    labels, values, common_times, config, common_point = [], [], None, None, object()
    for plan in plans:
        if not isinstance(plan, dict) or not isinstance(plan.get("label"), str) or not plan["label"].strip():
            return None
        points, focus = plan.get("points"), plan.get("focus")
        if not isinstance(points, list) or len(points) != 1 or not isinstance(focus, list) or not focus:
            return None
        signature = (
            len(focus),
            plan.get("effective_output_s"),
            plan.get("warmup_s"),
            repr(plan.get("output_windows_s")),
        )
        if config is None:
            config = signature
        elif config != signature:
            return None
        point = points[0]
        if not isinstance(point, dict) or not point.get("complete"):
            return None
        if not labels:
            common_point = point.get("x")
        elif point.get("x") != common_point:
            return None
        fights = point.get("fights")
        if not isinstance(fights, list) or len(fights) != 1 or not isinstance(fights[0], dict):
            return None
        fight = fights[0]
        if (
            fight.get("target") != target_id
            or fight.get("warnings")
            or not isinstance(fight.get("seed_values"), list)
            or len(fight["seed_values"]) != len(seeds)
        ):
            return None
        timeline = fight.get("timeline")
        if (
            not isinstance(timeline, list)
            or len(timeline) < (2 if include_stable else 3)
            or not all(isinstance(x, dict) for x in timeline)
        ):
            return None
        times = tuple(x.get("t") for x in timeline)
        series = tuple(x.get(result["metric"]) for x in timeline)
        if (
            not all(map(_number, times))
            or not all(map(_number, series))
            or ("times" in result and result["times"] != list(times))
            or times[0] != 0
            or abs(times[-1] - window) > 1e-6
            or any(b <= a for a, b in zip(times, times[1:]))
            or any(b + 0.0011 < a for a, b in zip(series, series[1:]))
        ):
            return None
        target_values = point.get("target_values", {})
        if not isinstance(target_values, dict) or set(target_values) != {target_id}:
            return None
        recorded = target_values[target_id]
        if not isinstance(recorded, dict) or recorded.get("timeline") != list(series):
            return None
        if len(times) == 2:
            # A single interval can verify the end value, never a crossing
            # or a sampling cadence. Cross-check both reported totals.
            totals = (recorded.get("value"), point.get("value"))
            if series[0] != 0 or any(not _number(v) or _sign(v, series[-1]) for v in totals):
                return None
        if common_times is None:
            common_times = times
        elif common_times != times:
            return None
        labels.append(plan["label"].strip())
        values.append(series)
    if len(set(labels)) != len(labels):
        return None
    return _observations(labels, common_times, values, str(target.get("name") or target_id),
                         result["metric"], len(seeds), include_stable)


def _observations(labels, common_times, values, target, metric, seed_count, include_stable):
    changes, last = [], None
    for k, time in enumerate(common_times):
        highest = max(series[k] for series in values)
        winners = [i for i, series in enumerate(values) if _sign(highest, series[k]) == 0]
        if len(winners) != 1:
            continue
        winner = winners[0]
        if last is not None and last[1] != winner:
            changes.append((last[0], last[1], time, winner))
        last = (time, winner)
    if not changes and not include_stable:
        return None
    return LeadChanges(
        tuple(labels),
        common_times,
        tuple(values),
        target,
        metric,
        seed_count,
        tuple(changes),
    )


def _without_samples(result, *, setup_only=False):
    """Compare the full setup and fight outputs except the sampling grid and derived curves."""
    def omit(row, *keys):
        return {k: v for k, v in row.items() if k not in keys}

    setup = omit(result, "plans", "times", "battle_result_id", "comparisons", "comparison_columns",
                 "corrected_equipment_labels")
    if setup_only:
        setup = omit(setup, "seeds", "simulations")
    plans = []
    for plan in result["plans"]:
        point, = plan["points"]
        if setup_only:
            plans.append((omit(plan, "points"), omit(point, "timeline", "fights", "target_values", "value")))
            continue
        fight, = point["fights"]
        target, = point["target_values"].values()
        plans.append((omit(plan, "points"), omit(point, "timeline", "fights", "target_values"),
                      omit(fight, "timeline"), omit(target, "timeline")))
    return setup, plans


def repeated_samples(results):
    """Join only repeated measurements of the same pair, never different battles."""
    if len(results) < 2:
        return None
    items = []
    identity = None
    for result in results:
        item = _one(result, include_stable=True)
        if not item or len(item.labels) != 2:
            return None
        key = _without_samples(result)
        if identity is None:
            identity = key
        elif identity != key:
            return None
        items.append(item)
    return aligned_samples(items)


def aligned_samples(items):
    """Combine validated timelines after the caller has matched the two builds and conditions."""
    if not items:
        return None
    samples = {}
    for item in items:
        if item.labels != items[0].labels:
            return None
        for t, pair in zip(item.times, zip(*item.series)):
            if samples.setdefault(t, pair) != pair:
                return None
    times = tuple(sorted(samples))
    values = tuple(zip(*(samples[t] for t in times)))
    if any(_sign(a, b) > 0 for row in values for a, b in zip(row, row[1:])):
        return None
    return _observations(item.labels, times, values, item.target, item.metric, item.seed_count, True)


@dataclass(frozen=True)
class SeparateSamples:
    """A different seed set is a separate observation, not a longer trajectory."""
    batches: tuple

    def point_conflict(self, text, *, explicit_clock=False):
        findings = {}
        for t, claimed, measured in self.batches[0][1].claims(text, explicit_clock):
            if not measured:
                continue
            matches = [(r, item) for r, item in self.batches if t in item.times]
            if not matches:
                findings[t] = f"这些实验都没有记录第 {t:g} 战斗秒的伤害。"
                continue
            # Different sample means may support different interpretations.
            # Quote a point only when its two values are unambiguous.
            values = {tuple(row[item.times.index(t)] for row in item.series) for _, item in matches}
            if len(values) != 1:
                continue
            result, item = matches[0]
            if issue := item.at_sample(t, item.times.index(t), claimed):
                if len(matches) == 1:
                    seeds = result["seeds"]
                    numbers = "种子 " + "、".join(map(str, seeds)) if len(seeds) <= 4 else f"{len(seeds)} 个种子"
                    source = f"只有第 {result['battle_result_id']} 次实验记录了这一时刻（{numbers}）"
                else:
                    source = f"记录这一时刻的 {len(matches)} 次实验数值一致"
                findings[t] = f"{source}，实测高低与答复相反。{issue}"
        return "".join(list(findings.values())[:4])


def point_evidence(results):
    """Keep separate seed batches addressable without pooling their samples."""
    if len(results) < 2:
        return None
    seeds = [r.get("seeds") for r in results]
    if all(group == seeds[0] for group in seeds):
        return repeated_samples(results)
    batches, seen_ids = [], set()
    identity = None
    for r in results:
        item = _one(r, include_stable=True)
        number = r.get("battle_result_id")
        if not item or len(item.labels) != 2 or type(number) is not int or number <= 0 or number in seen_ids:
            return None
        seen_ids.add(number)
        setup = _without_samples(r, setup_only=True)
        if identity is not None and identity != setup:
            return None
        identity = setup
        batches.append((r, item))
    return SeparateSamples(tuple(batches))


def lead_changes(results, *, include_stable=False):
    """Return evidence only when one unambiguous validated experiment qualifies."""
    if not isinstance(results, (tuple, list)):
        return None
    found = [_one(item, include_stable=include_stable) for item in results]
    found = [item for item in found if item is not None]
    return found[0] if len(found) == 1 else None
