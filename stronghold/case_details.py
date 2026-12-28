"""Player-facing projections of executed analytical cases, never a completion check."""

from dataclasses import dataclass, replace
from math import isfinite, ulp
import re

from .case_conditions import condition_value
from .count_words import HAN_COUNT, count_value
from .research import initial_value, public_note


TABLE_ID = "calculated-cases"
_LABEL = re.compile(r"[\w .%％·，、+＋()（）×*⁻²³°℃≤≥±＝=~～\-]+")
_PRIVATE = re.compile(r"(?i)qq号|群号|账号|身份|user_?id|group_?id|author_?id|token|密码|密钥|凭据|私钥|api_?key|提示词|代码|原文")


def _label(value, limit=40):
    if (isinstance(value, str) and 0 < len(value) <= limit and _LABEL.fullmatch(value)
            and not _PRIVATE.search(value) and not re.search(r"\d{9,}", value)):
        return public_note(value)
    return ""


def _number(value):
    return type(value) in (int, float) and abs(value) <= 1e100 and isfinite(value)


def trial_number(value, digits=6):
    """Keep meaningful differences near an integer, including near-certainty."""
    short = f"{value:.{digits}g}"
    rounded = float(short)
    # Ordinary arithmetic such as 100 * (1 - 4/5) can miss an integer by
    # one representable step. Never hide even that step below 1 or 100.
    if abs(rounded - value) <= ulp(value) and not (value < rounded and rounded in (1, 100)):
        return short
    if rounded.is_integer() and rounded != value and abs(value) < 1e16:
        for precision in range(digits + 1, 17):
            longer = f"{value:.{precision}g}"
            if not float(longer).is_integer():
                return longer
        return str(condition_value(value))
    return short


def _condition(value):
    if isinstance(value, bool):
        return "是" if value else "否"
    if _number(value):
        return str(condition_value(value))
    return _label(value)


def _row(row):
    if not isinstance(row, dict) or not _number(row.get("value")):
        return
    conditions = row.get("conditions")
    metric, unit = _label(row.get("metric")), row.get("unit")
    # Units such as 次/场 are valid, paths and arbitrary text are not.
    if not metric or not isinstance(unit, str) or len(unit) > 20 or not all(_label(x, 12) for x in unit.split("/")):
        return
    if not isinstance(conditions, dict) or not 0 < len(conditions) <= 12:
        return
    pairs = [(_label(key, 24), _condition(value)) for key, value in conditions.items()]
    if not all(k and v for k, v in pairs) or len({k for k, v in pairs}) != len(pairs):
        return
    if len(_describe(dict(pairs))) <= 120:
        return (tuple(sorted(pairs)), metric, unit.strip()), dict(pairs), row["value"]


def _describe(conditions):
    return "，".join(f"{key} {value}" for key, value in conditions.items())


def initial_measurement(result, entry, previous):
    """When a preview accompanies a table, identify its row before publishing."""
    statistic = f"{entry['metric']} {trial_number(entry['value'])}{entry['unit']}。"
    if "cases" not in result["result"]:
        return f"{entry['conditions']}。{statistic}"
    details = case_details([("calculate_python", result)])
    if details.notice:
        return ""
    matches = [row for row in details.rows if row[1:] == (entry["metric"], entry["value"], entry["unit"])]
    if len(matches) != 1:
        return ""
    prior = [(name, data) for name, data in previous if name == "calculate_python"]
    merged = case_details([*prior, ("calculate_python", result)]) if prior else details
    if matches[0] not in merged.rows:
        return ""
    if (estimate := details.estimate()) and estimate.point == matches[0]:
        if prior and not all(row in merged.rows for row in details.rows):
            return ""
        return estimate.note
    return f"{_describe(matches[0][0])}。{statistic}"


def comparison_preview(results):
    """Quote a pair of like-for-like trials. Leave interpretation to the model."""
    for name, result in results:
        if name != "calculate_python":
            continue
        body = result.get("result")
        if (not isinstance(body, dict) or "initial" in body or result.get("partial_sources")
                or result.get("complete") is False or result.get("error")):
            return ""
    details = case_details(results)
    if details.notice or len(details.rows) < 2:
        return ""
    if estimate := details.estimate():
        text = f"初算 · {estimate.note}\n这是本次试算的结果，条件和结论还在核对。"
        return public_note(text) if len(text) <= 160 else ""
    if len(details.rows) > 128:
        return ""
    if note := details.metric_summary():
        text = f"初算 · {note}\n仅比较已算档位，假设和结论还在核对。"
        if len(text) <= 160:
            return public_note(text)
    # Prefer comparing alternatives at one setting to two points on a curve.
    pairs = {}
    for conditions, metric, value, unit in details.rows:
        if abs(value) > 1e30:
            continue
        for key in conditions:
            fixed = tuple(sorted((k, v) for k, v in conditions.items() if k != key))
            group = metric, unit, key, fixed
            pairs.setdefault(group, []).append((conditions[key], value))
    for metric, unit, key, fixed in sorted(pairs, key=lambda group: group[2] in details.numeric_keys):
        rows = pairs[metric, unit, key, fixed]
        if len(rows) != 2:
            continue
        (a, x), (b, y) = rows
        if x != y and f"{x:.6g}" == f"{y:.6g}":
            continue
        common = _describe(dict(fixed)) + "。" if fixed else ""
        text = (f"初算 · {common}{metric}（按{key}对比）\n{a} 为 {trial_number(x)}{unit}，{b} 为 {trial_number(y)}{unit}。"
                "\n这里只列两项试算，其他条件和完整结果还在核对。")
        if len(text) <= 160:
            return public_note(text)
    return ""


def _quoted(value, unit, text, other):
    """Accept an ordinary rounded quotation of the same unit, including percentages."""
    suffix = r"[%％]" if unit in ("%", "％") else re.escape(unit)
    for m in re.finditer(r"(?<![.\d-])(-?\d+(?:\.\d+)?)\s*" + suffix, text.replace(",", "")):
        number = m[1]
        decimals = len(number.partition(".")[2])
        if (len(number) <= 32 and float(number) == round(value, decimals)
                and (value == other or round(value, decimals) != round(other, decimals))):
            return True
    return False


@dataclass(frozen=True)
class TrialComparison:
    note: str
    initial: float
    later: float
    unit: str
    before: str
    after: str
    crossed: bool

    def delivery(self, answer):
        """Avoid replaying both numbers. Put the comparison first if only the initial one was quoted."""
        x, y = self.initial, self.later
        early = _quoted(x, self.unit, answer, y)
        late = _quoted(y, self.unit, answer, x)
        if early and late and (x != y or (self.before in answer and self.after in answer)):
            return "", False
        return self.note, self.crossed and early and not late


def _between(details, row, field, y):
    """Quote a unique categorical alternative, never declare a larger number better."""
    if len(details.rows) != 3:
        return ""
    first, metric, x, unit = row
    for c, m, value, u in details.rows:
        if (m, u) != (metric, unit) or c.keys() != first.keys() or not min(x, y) < value < max(x, y):
            continue
        context = {k: v for k, v in c.items() if first[k] != v}
        if (len(context) != 2 or field not in context or context.keys() & details.numeric_keys
                or f"{value:.6g}" in {f"{x:.6g}", f"{y:.6g}"}):
            continue
        return f"对照组（{_describe(context)}）为 {trial_number(value)}{unit}，介于初算和补算之间。"
    return ""


def initial_comparison(results, details, preview):
    """Compare a recorded preview with exactly one later like-for-like alternative."""
    if not preview or details.notice or not 2 <= len(details.rows) <= 128:
        return None
    for index, (name, result) in enumerate(results):
        if name != "calculate_python":
            continue
        body = result.get("result")
        if (not isinstance(body, dict) or not body.get("cases")
                or not body.get("initial") or public_note(initial_value(result)) != preview):
            continue
        entry = body["initial"]
        original = case_details([(name, result)])
        row, = [r for r in original.rows if r[1:] == (entry["metric"], entry["value"], entry["unit"])]
        break
    else:
        return None
    if row not in details.rows:
        return None
    first, metric, x, unit = row
    alternatives = []
    for settings, m, y, u in details.rows:
        if (m, u) != (metric, unit) or settings.keys() != first.keys():
            continue
        changed = [k for k in first if first[k] != settings[k]]
        if len(changed) == 1:
            alternatives.append((changed[0], settings, y))
    if len(alternatives) > 1:
        # In a paired sweep, adjacent points on the same curve also change
        # one field. Only compare the two methods at the preview's setting.
        grid = details.paired_grid()
        if grid is None:
            return None
        _, group, _, _ = grid
        alternatives = [item for item in alternatives if item[0] == group]
    if len(alternatives) != 1:
        return None
    field, second, y = alternatives[0]
    if (second, metric, y, unit) in case_details(results[:index + 1]).rows:
        return None
    if abs(y) > 1e30 or (x != y and f"{x:.6g}" == f"{y:.6g}"):
        return None
    fixed = _describe({k: v for k, v in first.items() if k != field})
    prefix = fixed + "。" if fixed else ""
    suffix = "个百分点" if unit in ("%", "％") else unit
    change = "两次结果相同" if x == y else f"比初算{'高' if y > x else '低'} {abs(y-x):.5g} {suffix}"
    precision = ""
    if (estimate := details.estimate()) and estimate.point == row:
        precision = f"标准误为 {trial_number(estimate.error, 4)}{estimate.error_unit}，"
    note = (f"初算对照 · {prefix}按{field}比较「{metric}」，初算（{first[field]}）为 {trial_number(x)}{unit}，"
            f"{precision}补算（{second[field]}）为 {trial_number(y)}{unit}，{change}。")
    reference = _between(details, row, field, y)
    if reference and len(note + reference) <= 200:
        note += reference
    else:
        reference = ""
    if len(note) <= 200 and public_note(note):
        return TrialComparison(note, x, y, unit, first[field], second[field], bool(reference))
    return None


_ERROR_METRIC = re.compile(r"(.*?)(?:的|[（(])?(?:配对|抽样|估计)?标准误(?:差)?[）)]?$")
_DISCARDED = re.compile(r"算错|有误(?!差)|错误|作废|撤回|不适用|不成立|不采[信纳]|不沿用|无效|不可靠|舍弃|不能用|待核对|无法(?:使用|采用|核实|计算)")
_BRIEF = re.compile(r"只(?:说|答|给|报)|不用.{0,4}(?:数字|数值|明细)|不要.{0,4}(?:数字|数值|明细)")
_RECOMMENDATION = re.compile(r"(?:^|[。！!，,\n])\s*(?:直接|建议|优先|推荐)?选[\w·]{1,12}\s*(?:[。！!]|$)")
_ALL_POINTS = re.compile(r"(?:每一?|各|所有|全部)(?:档位?|个?采样点|个?测试点)|全程|始终|一直")


@dataclass(frozen=True)
class TrialEstimate:
    """Already executed rows. A standard error never implies a confidence level."""
    note: str
    point: tuple[dict[str, str], str, int | float, str]
    error: float
    error_unit: str
    exact: float | None

    def delivery(self, question, answer):
        if not answer.strip() or _DISCARDED.search(answer) or _BRIEF.search(question):
            return "", False
        # Do not turn incidental simulation diagnostics into a new topic.
        _, metric, value, unit = self.point
        if not (re.search(r"标准误|误差|抽样|显著|更稳|稳不稳", question)
                or _quoted(value, unit, answer, self.error)):
            return "", False
        cited = "标准误" in answer and _quoted(self.error, self.error_unit, answer, self.error)
        checked = (self.exact is None or _quoted(self.exact, unit, answer, value)
                   or self.exact == 0 and re.search(r"(?:枚举|精确|穷举).{0,32}(?:持平|相同|一样|无差|没有差|为零)", answer))
        if cited and checked:
            return "", False
        # Report these values together, without declaring a winner or a tie.
        first = bool((abs(value) <= self.error or self.exact == 0)
                     and re.search(r"差|减|增量|多出|提升", metric)
                     and _RECOMMENDATION.search(answer)
                     and not re.search(r"不|没|未必|仅凭|取决于|如果|还要|看情况|无法", answer))
        return "试算核对 · " + self.note, first


def _enumeration(rows, conditions, metric, unit):
    """Only pair explicitly labelled methods that agree on every scenario input."""
    fields = [k for k in ("方法", "试算", "计算方法", "算法")
              if conditions.get(k) in ("模拟", "抽样", "配对模拟", "配对抽样", "随机模拟", "蒙特卡洛")]
    if len(fields) != 1:
        return
    method, = fields
    fixed = {k: v for k, v in conditions.items() if k not in (method, "样本量", "抽样次数", "种子")}
    matches = []
    for c, m, x, u in rows:
        if (m, u) != (metric, unit) or c.get(method) not in ("精确枚举", "完整枚举", "穷举", "全枚举"):
            continue
        inputs = {k: v for k, v in c.items() if k not in (method, "等可能组合")}
        if inputs == fixed:
            matches.append((c, x, True))
        # 局数 alone could mean games per sample or the sample size. Show
        # the other row separately, never infer that the settings matched.
        elif ("局数" in fixed and not conditions.keys() & {"样本量", "抽样次数"}
              and inputs == {k: v for k, v in fixed.items() if k != "局数"}):
            matches.append((c, x, False))
    if len(matches) == 1:
        return matches[0]


@dataclass
class CaseDetails:
    rows: list[tuple[dict[str, str], str, int | float, str]]
    notice: str = ""
    numeric_keys: frozenset[str] = frozenset()
    axis_hints: frozenset[str] = frozenset()
    dispute: str = ""
    initial_disputed: bool = False
    refinement: str = ""

    def estimate(self):
        """One unambiguous statistic and its error, on the same rows as the appendix."""
        if self.notice or self.refinement or len(self.rows) < 2:
            return
        errors = [(row, match[1]) for row in self.rows if (match := _ERROR_METRIC.fullmatch(row[1]))]
        if len(errors) != 1:
            return
        (conditions, label, error, error_unit), target = errors[0]
        # A percentage estimate can have an absolute standard error in
        # percentage points. Preserve both supplied units without rescaling.
        values = [(m, x, u) for c, m, x, u in self.rows if c == conditions and m != label
                  and (u == error_unit or (u in ("%", "％") and error_unit == "个百分点"))
                  and (not target or m == target)]
        if error < 0 or len(values) != 1:
            return
        metric, value, unit = values[0]
        note = (f"{_describe(conditions)}。{metric} {trial_number(value)} {unit}，"
                f"{label} {trial_number(error, 4)} {error_unit}。")
        exact = None
        if other := _enumeration(self.rows, conditions, metric, unit):
            inputs, result, aligned = other
            if aligned:
                exact = result
            else:
                note += "枚举未注明局数，单列结果。"
            note += f"{_describe(inputs)}。{metric} {trial_number(result)} {unit}。"
        if len(note) <= 190 and public_note(note):
            return TrialEstimate(note, (conditions, metric, value, unit), error, error_unit, exact)

    def missing_result(self, question, answer):
        """Show a small, single-scenario calculation when prose only repeats the inputs."""
        if not answer.strip() or self.notice or self.refinement or not 1 <= len(self.rows) <= 3:
            return ""
        conditions = self.rows[0][0]
        if not all(c == conditions for c, *_ in self.rows):
            return ""
        if (not re.search(r"多少|几(?!乎)|占比|百分比|概率|期望|均值|次数|数值", question)
                or _BRIEF.search(question) or _DISCARDED.search(answer) or "无法" in answer):
            return ""
        # A new number might be an equivalent unit, a derived quantity or
        # a correction. Leave the model's synthesis alone in that case.
        def numbers(text):
            return set(re.findall(r"-?\d+(?:\.\d+)?", text.replace(",", "")))
        quoted = numbers(answer)
        if quoted - numbers(question):
            return ""
        values = []
        for _, metric, value, unit in self.rows:
            if any(count_value(m[1]) == value for m in re.finditer(f"({HAN_COUNT})\\s*" + re.escape(unit), answer)):
                return ""
            if any(float(n) == value for n in quoted) and _quoted(value, unit, answer, value):
                return ""
            gap = "" if unit in ("%", "％") else " "
            values.append(f"{metric} {trial_number(value)}{gap}{unit}")
        note = f"试算结果（{_describe(conditions)}）\n" + "，".join(values) + "。"
        return public_note(note) if len(note) <= 180 else ""

    def paired_grid(self, axis=None):
        """Two series measured at precisely the same points on a single axis."""
        if self.notice or not 4 <= len(self.rows) <= 128:
            return None
        first, metric, _, unit = self.rows[0]
        if not all(c.keys() == first.keys() and (m, u) == (metric, unit) for c, m, _, u in self.rows):
            return None
        varying = {k for k in first if any(c[k] != first[k] for c, *_ in self.rows)}
        candidates = self.numeric_keys & varying
        axes = {axis} if axis else self.axis_hints or candidates
        if len(varying) != 2 or len(axes) != 1 or not axes <= candidates:
            return None
        axis, = axes
        group, = varying - axes
        groups = list(dict.fromkeys(c[group] for c, *_ in self.rows))
        if len(groups) != 2 or any(len(name) > 20 for name in groups):
            return None
        pairs = {}
        for row in self.rows:
            c = row[0]
            pairs.setdefault(c[axis], {})[c[group]] = row
        if any(len(pair) != 2 for pair in pairs.values()):
            return None
        if len(set(map(float, pairs))) != len(pairs):
            return None
        return axis, group, groups, pairs

    def by_metric(self):
        groups = {}
        for row in self.rows:
            groups.setdefault((row[1], row[3]), []).append(row)
        return {key: replace(self, rows=rows) for key, rows in groups.items()}

    def direction_conflict(self, text):
        """Find a measured counterexample to a direct, unqualified ordering claim."""
        if (self.notice or self.refinement or not 4 <= len(self.rows) <= 128 or not isinstance(text, str)
                or _DISCARDED.search(text) or not _ALL_POINTS.search(text)):
            return ""
        metrics = self.by_metric()
        if len({m for m, _ in metrics}) != len(metrics):
            return ""
        for (metric, unit), series in metrics.items():
            grid = series.paired_grid()
            if not grid or metric not in text:
                continue
            axis, group, (a, b), points = grid
            if group in self.numeric_keys or a in b or b in a or {a, b} & {"是", "否"}:
                continue
            for sentence in re.split(r"[。\n！!；;]", text):
                # A qualifier in the first clause can restrict all later ones.
                # Only a standalone assertion at the start is unambiguous.
                claim = re.split(r"[，,]", sentence, 1)[0].strip().replace("**", "")
                if metric not in claim or not _ALL_POINTS.search(claim) or re.search(r"并非|不对|不成立|说反|有误", sentence):
                    continue
                claim = _ALL_POINTS.sub("", claim.replace(metric, "")).replace(" ", "")
                for left, right in ((a, b), (b, a)):
                    match = re.fullmatch(r"(?:在|按|看|的)*" + re.escape(left) + r"(?:在|的|都|均|是)*"
                                         + rf"(?:比{re.escape(right)})?更?(高|低)", claim)
                    if not match:
                        continue
                    for x in sorted(points, key=float):
                        u, v = points[x][left][2], points[x][right][2]
                        if f"{u:.6g}" == f"{v:.6g}" or (u > v) == (match[1] == "高"):
                            continue
                        context = _describe({k: val for k, val in points[x][left][0].items() if k != group})
                        return (f"试算核对 · {context} 时，{left}的{metric}为 {trial_number(u)}{unit}，"
                                f"{right}为 {trial_number(v)}{unit}。{left}并非每档都更{match[1]}。")
        return ""

    def aligned_metrics(self):
        """Each metric must describe exactly the same inputs in a single unit."""
        if self.notice or self.refinement or len(self.rows) < 4:
            return {}
        groups = self.by_metric()
        if not 2 <= len(groups) <= 3 or len({m for m, _ in groups}) != len(groups):
            return {}
        conditions = None
        for series in groups.values():
            points = {tuple(sorted(row[0].items())) for row in series.rows}
            if len(points) != len(series.rows) or conditions is not None and conditions != points:
                return {}
            conditions = points
        return groups

    def metric_summary(self):
        """Keep each outcome in its own units, over exactly the same observations."""
        if not 8 <= len(self.rows) <= 128 or not (groups := self.aligned_metrics()):
            return ""
        notes = []
        for (metric, _), series in groups.items():
            comparison = series._comparison(include_stable=True)
            if not comparison:
                return ""
            notes.append(f"{metric} · {comparison[0]}")
        first = self.rows[0][0]
        fixed = {k: v for k, v in first.items() if all(c[k] == v for c, *_ in self.rows)}
        if fixed:
            notes.insert(0, _describe(fixed))
        note = "\n".join(notes)
        return public_note(note) if len(note) <= 300 else ""

    def reversal(self, axis=None):
        return self._comparison(axis, include_stable=False)

    def _comparison(self, axis=None, *, include_stable):
        """One measured change of order, with both observations on each side."""
        grid = self.paired_grid(axis)
        if not grid:
            return None
        axis, group, groups, pairs = grid
        unit = self.rows[0][3]
        left, right = (f"{group} {g}" if group in self.numeric_keys or g in ("是", "否") else g
                       for g in groups)
        points = sorted(pairs, key=float)
        differences = []
        for x in points:
            a, b = (pairs[x][g][2] for g in groups)
            if a == b or f"{a:.6g}" == f"{b:.6g}":
                return None
            differences.append(a - b)
        changes = [i for i in range(1, len(points)) if (differences[i-1] > 0) != (differences[i] > 0)]
        suffix = "个百分点" if unit in ("%", "％") else unit
        if not changes and include_stable:
            low, high = min(map(abs, differences)), max(map(abs, differences))
            gap = trial_number(low)
            if high != low:
                if gap == trial_number(high):
                    return None
                gap += " 至 " + trial_number(high)
            direction = "高" if differences[0] > 0 else "低"
            return f"已算的 {len(points)} 档中，{left}比{right}均{direction} {gap} {suffix}。", []
        if len(changes) != 1:
            return None
        i, = changes

        def describe(j):
            direction = "高" if differences[j] > 0 else "低"
            return f"{axis} {points[j]} 时，{left}比{right}{direction} {abs(differences[j]):.4g} {suffix}。"

        sample = [pairs[x][g] for x in points[i-1:i+1] for g in groups]
        return describe(i-1) + describe(i), sample

    def summary(self, *, comparison=None):
        if not self.rows:
            return self.notice
        lines = ["按所列条件试算，假设仍待核对"]
        sample = self.rows if len(self.rows) <= 4 else self.rows[:2] + self.rows[-2:]
        reversal = self.reversal()
        if reversal:
            note, sample = reversal
            lines.append(note)
        elif len(self.rows) > 4 and not comparison and (estimate := self.estimate()):
            lines.append(estimate.note)
            lines.append(f"共 {len(self.rows)} 项，这里先列带标准误的试算。")
            return "\n".join(lines)
        elif comparison and len(self.rows) > 4 and not self.notice:
            lines.append(comparison.note)
            lines.append(f"共 {len(self.rows)} 项，这里先列与初算对应的试算。")
            return "\n".join(lines)
        elif note := self.metric_summary():
            lines.append(note)
            lines.append(f"共 {len(self.rows)} 项，只比较已计算的档位。")
            return "\n".join(lines)
        for conditions, metric, value, unit in sample:
            lines.append(f"{_describe(conditions)}。{metric} {trial_number(value)} {unit}")
        if len(self.rows) > 4:
            selection = "高低互换前后的 4 项" if reversal else "开头和末尾各 2 项"
            lines.append(f"共 {len(self.rows)} 项，这里只列{selection}。")
        if self.notice:
            lines.append(self.notice)
        return "\n".join(lines)

    def _metric_columns(self):
        if not (groups := self.aligned_metrics()):
            return None
        first = self.rows[0][0]
        if len(first) + len(groups) > 5 or any(c.keys() != first.keys() for c, *_ in self.rows):
            return None
        headers = [*first, *(f"{metric}（{unit}）" for metric, unit in groups)]
        if len(set(headers)) != len(headers):
            return None
        values = {}
        for conditions, metric, value, unit in self.rows:
            key = tuple(conditions[k] for k in first)
            values.setdefault(key, {})[metric, unit] = trial_number(value, 10)
        rows = [[*key, *(results[m] for m in groups)] for key, results in values.items()]
        return headers, rows, len(groups)

    def table(self):
        """Keep one bounded table per request, including across restarts."""
        pages = []
        columns = self._metric_columns()
        width = columns[2] if columns else 1
        start = 0
        while start < len(self.rows):
            page = self._page(start, columns)
            pages.append(page)
            start += len(page["rows"]) * width
        first, *rest = pages
        if rest:
            first["more_pages"] = rest
        return first

    def _page(self, start, columns):
        # Keep comparable inputs in aligned columns. Mixed schemas retain
        # their own full conditions without inventing cells for missing inputs.
        batch = self.rows[start:start+128]
        first, metric, _, unit = batch[0]
        note = "按所列假设计算，未核验假设是否符合实战。结果通常保留至多 10 位有效数字。"
        width = 1
        if columns:
            headers, aligned, width = columns
            offset = start // width
            rows = aligned[offset:offset + 128 // width]
        elif (len(first) <= 4 and all(c.keys() == first.keys() and m == metric and u == unit
                                    for c, m, _, u in batch)):
            headers = [*first, f"{metric}（{unit}）"]
            rows = [[*(c[k] for k in first), trial_number(value, 10)] for c, _, value, _ in batch]
        else:
            headers = ["试算条件", "指标", "结果", "单位"]
            rows = [[_describe(c), m, trial_number(value, 10), u] for c, m, value, u in batch]
        # Bound the text fallback as well as the row count. Split on a
        # whole observation so no record is bisected between requests.
        size = 0
        for i, row in enumerate(rows):
            size += len(" / ".join(row)) + 1
            if size > 4800 and i:
                rows = rows[:i]
                break
        if len(self.rows) > len(rows) * width:
            note = f"第 {start+1}–{start+len(rows)*width} 项，共 {len(self.rows)} 项。" + note
        return dict(id=TABLE_ID, kind="table", title="按条件分组的试算结果", appendix=True,
                    headers=headers, rows=rows, note=note + self.refinement + self.notice)


def _refinements(last_seen, values, conflicts):
    """Later observations must reproduce every disputed value under one extra condition."""
    if not conflicts:
        return {}
    groups = {}
    for key, when in last_seen.items():
        pairs, metric, unit = key
        for i, (field, _) in enumerate(pairs):
            base = (pairs[:i] + pairs[i+1:], metric, unit)
            if base in conflicts and last_seen[base] < when:
                groups.setdefault((base, field), []).append(key)
    matches = {}
    for (base, field), keys in groups.items():
        if (len(keys) == len(conflicts[base]) and not any(k in conflicts for k in keys)
                and {values[k][1] for k in keys} == conflicts[base]):
            matches.setdefault(base, set()).add(field)
    return {key: next(iter(fields)) for key, fields in matches.items() if len(fields) == 1}


def case_details(results):
    """Keep separate scenarios, coalesce retries and withhold disputed cells."""
    values, conflicts, last_seen = {}, {}, {}
    initial_keys = set()
    numeric_fields = {}
    axes = set()
    omitted = 0
    for batch, (name, result) in enumerate(results):
        # Battle tables have their own acceptance rules. A Python row cannot
        # prove which experiment was used or clear a rejected measurement.
        if name == "run_battle_experiment":
            return CaseDetails([])
        if (name != "calculate_python" or result.get("execution") != "isolated_python"
                or result.get("error") or result.get("partial_sources") or result.get("complete") is False):
            continue
        body = result.get("result")
        cases = body.get("cases") if isinstance(body, dict) else None
        if not isinstance(cases, list):
            continue
        if cases and "x_axis" in body:
            axes.add(_label(body["x_axis"], 24))
        initial = body.get("initial")
        candidates = []
        for case in cases:
            entry = _row(case)
            if not entry:
                omitted += 1
                continue
            key, conditions, value = entry
            last_seen[key] = batch
            if isinstance(initial, dict) and (key[1], value, key[2]) == (
                    initial.get("metric"), initial.get("value"), initial.get("unit")):
                candidates.append(key)
            # A numeric-looking identifier or a boolean is not a coordinate.
            numeric = {k.strip() for k, v in case["conditions"].items() if _number(v)}
            numeric_fields.setdefault(key, numeric).intersection_update(numeric)
            if key in values:
                if values[key][1] != value:
                    conflicts.setdefault(key, {values[key][1]}).add(value)
            else:
                values[key] = conditions, value
        if len(candidates) == 1:
            initial_keys.add(candidates[0])
    notes, dispute, refinement = [], "", ""
    explained = _refinements(last_seen, values, conflicts)
    if explained:
        fields = "、".join(sorted(set(explained.values()))[:3])
        refinement = f"后续试算按「{fields}」区分了先前的不同结果。明细只列标明条件的记录。"
    disputed = conflicts.keys() - explained.keys()
    disputed_initial = initial_keys & disputed
    if disputed:
        # Describe a disputed key, never publish either value as a result.
        key = next(k for k in values if k in (disputed_initial or disputed))
        _, metric, unit = key
        other = f"另有 {len(disputed)-1} 项也有分歧。" if len(disputed) > 1 else ""
        dispute = (f"「{metric}」（{unit}）在同一条件下出现不同结果（{_describe(values[key][0])}）。"
                   f"{other}可能使用了不同的假设或样本，这些数值暂不列入明细。")
        notes.append(dispute)
    if omitted:
        notes.append(f"另有 {omitted} 条记录字段不全或无法安全展示。")
    rows = []
    numeric_keys = None
    for key, (conditions, value) in values.items():
        if key not in conflicts:
            rows.append((conditions, key[1], value, key[2]))
            numeric = numeric_fields[key]
            numeric_keys = numeric if numeric_keys is None else numeric_keys & numeric
    return CaseDetails(rows, "".join(notes), frozenset(numeric_keys or ()), frozenset(axes),
                       dispute=dispute, initial_disputed=bool(disputed_initial), refinement=refinement)
