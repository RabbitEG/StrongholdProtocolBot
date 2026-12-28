"""Build requested figures from exactly the analytical rows shown in the appendix."""

import re
import unicodedata

from .case_details import CaseDetails
from .report_image import Chart, Series


_X = r"(?:横轴|横坐标|x轴)"
_SEPARATOR = re.compile(r"[,，。;；!?！？\n]")
_AXIS_FIRST = re.compile(rf"{_X}(?:改用|改成|设为|换成|用|选|放|为|取|是|[:=])(.+)")
_AXIS_LAST = re.compile(rf"(.+?)(?:作为|设为|当作|放在|作|做|为|当){_X}")


def _normalized(text):
    return re.sub(r"""[\s"'‘’“”「」]""", "", unicodedata.normalize("NFKC", text)).casefold()


def _requested_axes(question, keys):
    """Only match whole condition names in explicit axis directions in this turn."""
    requested = set()
    for clause in _SEPARATOR.split(question):
        clause = _normalized(clause)
        if match := _AXIS_FIRST.search(clause):
            field = match[1]
        elif match := _AXIS_LAST.match(clause):
            field = match[1]
            if not any(_normalized(key) == field for key in keys):
                field = re.sub(r"^(?:请|帮我|给我)?(?:画一?张?)?(?:把|将|用|以|拿)", "", field)
        else:
            continue
        matches = {key for key in keys if _normalized(key) == field}
        if len(matches) != 1:
            return {""}
        requested.update(matches)
    return requested


def _label(pairs):
    return "，".join(f"{name} {value}" for name, value in pairs)


def _line_limits(series, question):
    """Fit a narrow positive band without amplifying tiny differences indefinitely."""
    if len(series) < 2 or re.search(
            r"纵轴|纵坐标|y轴|y坐标|坐标范围|从[0零]|零点|原点|基线|同一刻度|同一尺度|等比例|放大|缩放",
            _normalized(question)):
        return None
    values = [y for s in series for _, y in s.points if y is not None]
    low, high = min(values), max(values)
    span = high - low
    # Use all observed points and at least a tenth of the absolute scale.
    if low <= 0 or not 0 < span <= high / 4:
        return None
    pad = max(span * .06, (high / 10 - span) / 2)
    if low - pad == low or high + pad == high:
        return None
    return low - pad, high + pad


def plots(details: CaseDetails, *, limit: int, max_series: int, question="") -> tuple[list[Chart], str]:
    rows = details.rows
    if details.notice:
        return [], "有冲突或未能展示的记录，只列可复核的试算值。"
    if not 2 <= len(rows) <= 128:
        return [], "试算图需要 2 至 128 条可复核的记录。"
    first = rows[0][0]
    if not all(row.keys() == first.keys() for row, *_ in rows):
        return [], "试算的条件字段不同，暂不合图。"
    varying = [key for key in first if any(row[key] != first[key] for row, *_ in rows)]
    candidates = details.numeric_keys.intersection(varying)
    requested = _requested_axes(question, first)
    if requested and (len(requested) != 1 or not requested <= candidates):
        return [], "指定横轴未对应唯一且发生变化的数值条件。请在各行 conditions 中用原题的字段名记录实算值。"
    axes = requested or details.axis_hints or candidates
    if len(axes) != 1 or not axes <= candidates:
        return [], "未确定唯一的数值横轴。可用 result.x_axis 指定 conditions 里的一个数值字段名。"
    axis, = axes
    common = _label((k, v) for k, v in first.items() if k not in varying)
    panels = {}
    for conditions, metric, value, unit in rows:
        x = float(conditions[axis])
        if abs(x) > 1e15 or abs(value) > 1e15:
            return [], "数值超出图表坐标范围。"
        group = tuple((k, conditions[k]) for k in varying if k != axis)
        samples = panels.setdefault((metric, unit), {}).setdefault(group, {})
        if x in samples:
            return [], "相同横坐标对应多条试算，暂不连线。"
        samples[x] = value
    if len(panels) > limit or any(len(groups) > max_series for groups in panels.values()):
        return [], "图表放不下全部指标或方案，保留分组表格。"

    charts = []
    measurements = details.by_metric()
    for (metric, unit), groups in panels.items():
        xs = sorted({x for samples in groups.values() for x in samples})
        if len(xs) < 2 or not any(len(samples) >= 2 for samples in groups.values()):
            return [], "同一方案没有两个不同横坐标的试算值。"
        series = []
        for group, samples in groups.items():
            label = _label(group) or "试算值"
            if len(label) > 40 or any(s.label == label for s in series):
                return [], "图例过长或方案名称无法区分。"
            # Account for a sample present on one line but missing from another.
            # The renderer breaks a path at None and never replaces it with 0.
            series.append(Series(label, tuple((x, samples.get(x)) for x in xs)))
        note = (common + "。" if common else "") + "按所列假设试算。连线只示趋势，未计算的位置不作估计。"
        if reversal := measurements[metric, unit].reversal(axis):
            note = reversal[0] + note
        bounds = _line_limits(series, question) if sum(u == unit for _, u in panels) == 1 else None
        if bounds:
            note = "纵轴局部放大，未从零开始。" + note
        charts.append(Chart(title=f"试算｜{metric}随{axis}变化", x_label=axis,
                            y_label=f"{metric}（{unit}）", series=tuple(series), note=note, y_limits=bounds,
                            connect_points=True))
    return charts, ""
