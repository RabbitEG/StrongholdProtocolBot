"""Collect figures from verified calculator outputs for a single reply."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from math import isfinite

from .report_components import battle_damage_labels, battle_peer_sweeps, battle_scenario_id, round15_report_groups
from .report_image import Chart, Series
from .report_layout import record_components


_MAX_CHARTS = 3
_MAX_SERIES = 4
_DAMAGE_SCALE = 10_000
_BATTLE_TIME = "开战后时间（秒）"
_S3_DAMAGE = "首轮 S3 累计伤害（万）"
_WINDOW_DAMAGE = "窗口累计伤害（万）"


@dataclass
class _ReplyFigures:
    charts: list[Chart] = field(default_factory=list)
    keys: list[object] = field(default_factory=list)
    draw_samples: dict[tuple[int, int, int], dict[int, float]] = field(default_factory=dict)
    peer_chart_rank: dict[tuple, tuple] = field(default_factory=dict)

    def add(self, chart: Chart, key=None) -> None:
        if key is not None and key in self.keys:
            index = self.keys.index(key)
            self.charts[index] = replace(chart, after_paragraph=self.charts[index].after_paragraph)
        elif len(self.charts) < _MAX_CHARTS and not any(
            current == replace(chart, after_paragraph=current.after_paragraph) for current in self.charts
        ):
            self.keys.append(key)
            paragraph = chart.after_paragraph if chart.anchor else 1 + 2 * len(self.charts)
            self.charts.append(replace(chart, after_paragraph=paragraph))


_CURRENT_FIGURES: ContextVar[_ReplyFigures | None] = ContextVar("reply_figures", default=None)


@contextmanager
def capture_charts():
    """Yield reply-local figures; concurrent requests cannot share them."""
    figures = _ReplyFigures()
    token = _CURRENT_FIGURES.set(figures)
    try:
        yield figures.charts
    finally:
        _CURRENT_FIGURES.reset(token)


def current_charts() -> tuple[Chart, ...]:
    figures = _CURRENT_FIGURES.get()
    return tuple(figures.charts) if figures is not None else ()


def _number(value) -> float:
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("Chart coordinates require finite measured numbers")
    return float(value)


def _series(label: str, xs, ys, *, scale: float = 1) -> Series:
    points = tuple((_number(x), None if y is None else _number(y) * scale) for x, y in zip(xs, ys, strict=True))
    return Series(label=label, points=points)


def _agility_cases(figures: _ReplyFigures, result: dict) -> None:
    times = result["checkpoints_s"]
    if len(times) < 2:
        return
    layer_series = {}
    battle_duration = result.get("battle_duration_s")
    for case in result["cases"]:
        coverage = case["elite_agility_layers"]
        elite_name = "精锐克 · 无灵巧覆盖" if coverage is None else f"精锐克 · {coverage} 层灵巧"
        series = layer_series.setdefault(case["aegir_layers"], {})
        for name, choice in (("普通克 · 40 层灵巧", "A"), (elite_name, "B")):
            if battle_duration is not None:
                timeline = case["battle_window"][choice]["timeline"]
                series[name] = _series(name, (row["battle_time_s"] for row in timeline),
                                       (row["mean_cumulative_damage"] for row in timeline), scale=1 / _DAMAGE_SCALE)
            else:
                series[name] = _series(name, times, case["first_s3_cumulative_damage"][choice], scale=1 / _DAMAGE_SCALE)
    if not layer_series:
        return

    max_damage = max((y for series in layer_series.values() for line in series.values() for _, y in line.points
                      if y is not None), default=0)
    scope = f"首轮 S3 加前后普攻，窗口 {battle_duration:g} 秒。" if battle_duration is not None else ""
    for paragraph, (layers, series) in enumerate(layer_series.items(), start=2):
        figures.add(Chart(
            title=f"{layers} 层阿戈尔｜" + ("战斗窗口伤害" if scope else "首轮 S3 伤害"),
            x_label=_BATTLE_TIME, y_label=_WINDOW_DAMAGE if scope else _S3_DAMAGE, series=tuple(series.values()),
            note=f"{scope}每种配置 {result['trials']:,} 次仿真，种子 {result['seed']}。各图共用纵轴，标记为实算时点。",
            after_paragraph=paragraph,
            y_limits=(0, max(1.0, max_damage * 1.07)),
            anchor=(f"{layers} 阿", f"阿戈尔 {layers}", f"{layers} 层阿戈尔"),
        ))


def _direct_simulation(figures: _ReplyFigures, result: dict) -> None:
    window = result.get("battle_window")
    timeline = window["timeline"] if window is not None else result.get("first_s3_timeline", [])
    if len(timeline) < 2:
        return
    inputs = result["inputs"]
    rank = "精锐" if inputs["elite"] else "普通"
    aura = f"{inputs['agility_layers']} 灵" if "agility_layers" in inputs else "无灵巧"
    label = f"{rank} · {inputs['aegir_layers']} 阿 · {aura} · {inputs['start_time_s']:g} 秒开技"
    config = _series(label, (row["battle_time_s"] for row in timeline),
                     (row["mean_cumulative_damage"] for row in timeline), scale=1 / _DAMAGE_SCALE)
    key = "direct_battle_window" if window is not None else "direct_s3"
    previous = figures.charts[figures.keys.index(key)].series if key in figures.keys else ()
    if any(line.points == config.points and (line.label == label or line.label.startswith(label + "（")) for line in previous):
        return
    if len(previous) >= _MAX_SERIES:
        return
    if any(line.label == label for line in previous):
        config = replace(config, label=f"{label}（情景 {len(previous) + 1}）")
    figures.add(Chart(
        title="固定单体｜" + ("战斗窗口伤害" if window is not None else "首轮 S3 伤害"),
        x_label=_BATTLE_TIME, y_label=_WINDOW_DAMAGE if window is not None else _S3_DAMAGE, series=(*previous, config),
        note=("仅开一轮 S3，计入前后普攻。各点为已算出的时刻均值。" if window is not None
              else "每个点是该时刻的仿真均值。开技前为 0，首轮结束或仿真截断后保留末值。"),
    ), key)


def _round15(figures: _ReplyFigures, result: dict) -> None:
    for index, (layers, plans) in enumerate(round15_report_groups(result).items()):
        lines = []
        incomplete = False
        for label, comparison, side in plans[:_MAX_SERIES]:
            if "equal_mean" not in comparison:
                continue
            window = comparison["equal_mean"][side]["battle_window"]
            timeline = window["timeline"]
            if len(timeline) < 2:
                continue
            lines.append(_series(label, (point["battle_time_s"] for point in timeline),
                                 (point["mean_cumulative_damage"] for point in timeline), scale=1 / _DAMAGE_SCALE))
            incomplete |= bool(window["incomplete_trials"])
        if len(lines) < 2:
            continue
        title = "六头领袖等权均值" + (f"｜{layers} 层阿戈尔" if layers is not None else "")
        note = "首轮 S3 加前后普攻，每个点为六场等权的实算均值。"
        if incomplete:
            note += "未完成作战窗口的累计伤害为已知下界。"
        figures.add(Chart(
            title=title if index == 0 else f"附录｜{title}", x_label=_BATTLE_TIME, y_label=_WINDOW_DAMAGE,
            series=tuple(lines), note=note,
        ), ("round15", layers))


def _swallow_sensitivity(figures: _ReplyFigures, result: dict) -> None:
    scans = result.get("scans", [result])
    if not scans:
        return
    window = all("battle_dps_delta_a_minus_b" in row for scan in scans for row in scan["samples"])
    metric = "battle_dps_delta_a_minus_b" if window else "dps_delta_a_minus_b"
    series = []
    for scan in scans:
        rows = scan["samples"]
        if not any(row.get(metric) is not None for row in rows):
            continue
        label = f"{scan['aegir_layers']} 阿" if "aegir_layers" in scan else "方案 A − 方案 B"
        series.append(_series(label, (row["swallowed_attack"] for row in rows), (row.get(metric) for row in rows)))
    if not series:
        return
    note = "两套方案使用同一吞噬加攻。正数表示 A 领先。相邻点之间只有采样区间。"
    if "scans" in result:
        note += "A 为普通克配 40 灵巧，B 为精锐克保留 20 灵巧。"
    figures.add(Chart(
        title="吞噬加攻敏感性", x_label="吞噬加攻（攻击力）",
        y_label=("窗口 DPS 差" if window else "技能期 DPS 差") + "（A − B，伤害／秒）",
        series=tuple(series), note=note, after_paragraph=4, anchor=("吞噬加攻", "敏感性"),
    ), "swallow_sensitivity")


_SCAN_METRICS = {
    "mean_dps": ("平均 DPS（伤害／秒）", 1),
    "mean_damage": ("平均伤害（万）", 1 / _DAMAGE_SCALE),
    "damage": ("伤害（万）", 1 / _DAMAGE_SCALE),
    "mean_cumulative_damage": ("首轮 S3 平均累计伤害（万）", 1 / _DAMAGE_SCALE),
    "mean_seconds": ("平均时长（秒）", 1),
    "mean_erosion_bursts": ("平均侵蚀爆条次数", 1),
    "probability": ("概率（%）", 100),
    "probability_pct": ("概率（%）", 1),
    "expected_hits": ("期望命中数", 1),
    "active_seconds": ("有效输出时长（秒）", 1),
}
_SCAN_AXES = {
    "aegir_layers": "阿戈尔层数", "agility_layers": "灵巧层数", "draws": "抽取次数",
    "base_attack": "攻击力", "defense": "防御力", "attack_speed_bonus": "额外攻速",
    "swallowed_attack": "吞噬加攻",
    "max_duration_s": "单次仿真上限（秒）", "ammo_duration_s": "弹药时长（秒）", "start_time_s": "开技时间（秒）",
}


def _scan(figures: _ReplyFigures, result: dict) -> None:
    metric = _SCAN_METRICS.get(result["metric_path"][-1])
    if metric is None:
        return
    unit, scale = metric
    if "battle_window" in result["metric_path"]:
        unit = {"mean_dps": "窗口平均 DPS（伤害／秒）", "mean_damage": _WINDOW_DAMAGE,
                "mean_cumulative_damage": _WINDOW_DAMAGE}.get(result["metric_path"][-1], unit)
    values = [result["baseline"]["value"], *(case.get("value") for case in result["cases"])]
    if sum(value is not None for value in values) < 2:
        return
    sampled = result.get("sampled_axis", {})
    parameter = sampled.get("parameter")
    if parameter in _SCAN_AXES:
        xs = [result["baseline"]["inputs"][parameter], *(case["overrides"][parameter] for case in result["cases"])]
        xs, values = zip(*sorted(zip(xs, values, strict=True)))
        categories = ()
        x_label = _SCAN_AXES[parameter]
    else:
        xs = range(len(values))
        categories = tuple(zip(xs, ("基准", *(case["label"][:16] for case in result["cases"])), strict=True))
        x_label = "计算情景"
    missing = [name for index, name in categories if values[index] is None]
    if not categories:
        missing = [f"{x:g}" for x, value in zip(xs, values, strict=True) if value is None]
    figures.add(Chart(
        title="情景扫描", x_label=x_label, y_label=unit, series=(_series("实算结果", xs, values, scale=scale),),
        category_labels=categories,
        note="每个点是一项本地计算结果。" + ("缺值项为 " + "、".join(missing) + "。" if missing else ""),
    ))


def _conversion_chart(
    figures: _ReplyFigures, title: str, samples: list[dict], crossover: dict, *, single_hit: bool,
) -> None:
    metric = "damage" if single_hit else "multiplier"
    points = {
        _number(row["cold_damage_share"]) * 100:
            (_number(row[f"kjerag_{metric}"]), _number(row[f"victoria_{metric}"]))
        for row in samples
    }
    if len(points) < 2:
        return
    note = "覆盖率指符合增伤条件的基准伤害中，有多少是在目标寒冷或冻结时打出的。"
    note += "曲线给出单次攻击的估算伤害。" if single_hit else "以不转职方案的伤害为 1。"
    crossing = crossover["cold_damage_share"]
    marker = ()
    if crossing is not None:
        x = _number(crossing) * 100
        # The Victoria value is independent of cold coverage within this calculation.
        y = next(iter(points.values()))[1]
        points[x] = (y, y)
        marker = (Series("伤害相同", ((x, y),)),)
        note += f"两种方案在覆盖率为 {crossing:.2%} 时伤害相同。"
    elif crossover["status"] == "tie_all":
        note += "在整个覆盖范围内，两种方案的伤害相同。"
    else:
        note += "在 0% 至 100% 的覆盖范围内，两种方案的伤害不会相同。"

    xs, values = zip(*sorted(points.items()), strict=True)
    kjerag, victoria = zip(*values, strict=True)
    figures.add(Chart(
        title=title, x_label="寒冷或冻结覆盖率（%）", y_label="单次伤害" if single_hit else "伤害倍率",
        series=(_series("转职为谢拉格", xs, kjerag), _series("转职为维多利亚", xs, victoria), *marker),
        note=note, connect_points=True,
    ), ("secondary_conversion", title))


def _secondary_conversion(figures: _ReplyFigures, result: dict) -> None:
    examples = result.get("worked_examples", {}).get("rows", [])
    if examples:
        for example in examples:
            _conversion_chart(figures, example["label"], example["coverage"], example["crossover"], single_hit=True)
        return
    _conversion_chart(figures, "转职伤害随寒冷或冻结覆盖率变化", result["sensitivity"]["coverage"],
                      result["crossover"], single_hit=False)


def _probability(figures: _ReplyFigures, result: dict) -> None:
    if result.get("model") != "等概率无放回抽样":
        return
    population, targets, at_least = (result[key] for key in ("population", "targets", "at_least"))
    key = (population, targets, at_least)
    samples = figures.draw_samples.setdefault(key, {})
    samples[result["draws"]] = _number(result["probability_pct"])
    if len(samples) >= 2:
        figures.add(Chart(
            title=f"至少命中 {at_least} 个目标的概率", x_label="抽取次数", y_label="命中概率（%）",
            series=(Series("计算值", tuple(sorted(samples.items()))),),
            note=f"候选 {population} 项，目标 {targets} 项。按等概率无放回抽样。",
            y_limits=(0, 100),
        ), key)


def _damage_windows(figures: _ReplyFigures, result: dict) -> None:
    rows = result["comparison"]
    if not 2 <= len(rows) <= 8:
        return
    xs = range(len(rows))
    figures.add(Chart(
        title="有效输出区间｜累计伤害比较", x_label="干员", y_label="累计伤害（万）",
        series=(_series("区间累计伤害", xs, (row["damage"] for row in rows), scale=1 / _DAMAGE_SCALE),),
        category_labels=tuple((index, row["name"][:16]) for index, row in enumerate(rows)),
        note="按各段提供的伤害速率、时长和倍率计算。",
    ))


def _skill_timing(figures: _ReplyFigures, result: dict) -> None:
    rounds = range(1, 1 + len(result["clementia_windows_s"]))
    support = result["support"]
    if len(support) < 2 or not rounds:
        return
    figures.add(Chart(
        title="克莱门莎 S3｜辅助覆盖", x_label="技能轮次", y_label="覆盖时长（秒）",
        series=tuple(_series(name, rounds, values["coverage_seconds_by_round"]) for name, values in support.items()),
        category_labels=tuple((number, f"第 {number} 轮") for number in rounds),
        note="按指定的弹药耗尽时间和辅助开技时间，分别计算每种辅助与克 S3 的重叠时长。",
    ))


def _battle_peer_charts(figures: _ReplyFigures, result: dict) -> None:
    for plan, heading, labels, by_state in battle_peer_sweeps(result):
        # A single state has one physical denominator; another state's shares cannot be averaged in.
        for target_id, samples in by_state.items():
            if any(sum(shares.get(slot) is not None for _, shares in samples) < 2 for slot in labels):
                continue
            axis = result["sweep"]
            state = result["targets"][target_id]
            name = state.get("label") or state["name"]
            measure = "领袖伤害" if result["metric"] == "leader_damage" else "累计伤害"
            lines = tuple(_series(label, (x for x, _ in samples), (v[slot] for _, v in samples), scale=100)
                          for slot, label in labels.items())
            # Rank complete curves as a unit so a local narrow retest cannot replace the full sweep.
            scenario = battle_scenario_id({**result, "seeds": None, "sweep": {"id": axis["id"]},
                                            "plans": [{**plan, "label": ""}]})
            key = ("battle_peer", scenario, target_id, *labels)
            rank = (samples[-1][0] - samples[0][0], len(samples), len(result["seeds"]))
            if rank >= figures.peer_chart_rank.get(key, ()):
                figures.peer_chart_rank[key] = rank
                figures.add(Chart(
                    title=f"{heading}｜{measure}占比", x_label=f"{axis['name']}层数",
                    y_label=f"占全队{measure}（%）", series=lines, connect_points=True,
                    note=f"{name}，{result['model']}，开战后 {result['window_s']:g} 秒。"
                         f"每档 {len(result['seeds'])} 个种子，按同场全队{measure}合计计算占比。"
                         "连线仅连接实测层数，其余状态见附录。",
                ), key)
            break


def _battle_experiment(figures: _ReplyFigures, result: dict) -> None:
    if len(result["targets"]) > 1 and not result.get("aggregation"):
        _battle_peer_charts(figures, result)
        return
    scope = "领袖" if result["target_kind"] in {"round15", "round15_profile"} and result["metric"] == "leader_damage" else "目标"
    axis = result["sweep"]
    counts = tuple(plan["points"][0]["bonds"].get(axis["id"], {}).get("count") for plan in result["plans"]) if axis else ()
    heading = f"{axis['name']}层数与累计伤害" if axis else f"{scope}累计伤害"
    if counts and counts[0] and len(set(counts)) == 1:
        heading = f"{counts[0]} 人{axis['name']}｜累计伤害"
    subject, labels = battle_damage_labels(result["plans"])
    if subject:
        heading = f"{subject}｜{heading}"
    if result["model"] == "L2":
        heading = f"L2 条件对照｜{heading}"
    lines = []
    for plan, label in zip(result["plans"][:_MAX_SERIES], labels[:_MAX_SERIES], strict=True):
        if axis:
            points = plan["points"]
            line = _series(label, (point["x"] for point in points), (point["value"] for point in points),
                           scale=1 / _DAMAGE_SCALE)
        else:
            line = _series(label, result["times"], plan["points"][0]["timeline"], scale=1 / _DAMAGE_SCALE)
        lines.append(line)
    note = f"{result['simulations']:g} 场逐帧仿真，{result['window_s']:g} 秒战斗窗口。"
    if aggregation := result.get("aggregation"):
        note += aggregation["method"] + "。"
    if result["warnings"]:
        note += "部分场景或技能覆盖不足。"
    figures.add(Chart(
        title=heading,
        x_label=f"{axis['name']}层数" if axis else _BATTLE_TIME, y_label=f"{scope}累计伤害（万）",
        series=tuple(lines), note=note, connect_points=True,
    ), ("battle_experiment", battle_scenario_id(result)))


_CALCULATIONS = {
    "clementia_agility_examples": _agility_cases,
    "compare_round15_clementia_bosses": _round15,
    "prepared_round15_tradeoff": _round15,
    "simulate_clementia_s3": _direct_simulation,
    "calculate_swallow_sensitivity": _swallow_sensitivity,
    "prepared_swallow_sensitivity": _swallow_sensitivity,
    "scan_scenarios": _scan,
    "calculate_draw_probability": _probability,
    "compare_damage_windows": _damage_windows,
    "compare_skill_timing": _skill_timing,
    "compare_secondary_conversion": _secondary_conversion,
    "run_battle_experiment": _battle_experiment,
}


def record_calculation(name: str, result: dict) -> None:
    """Register a supported verified result without interrupting the reply."""
    if not isinstance(result, dict) or result.get("error"):
        return
    record_components(name, result)
    figures = _CURRENT_FIGURES.get()
    chart = _CALCULATIONS.get(name)
    if figures is None or chart is None:
        return
    try:
        chart(figures, result)
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError):
        # Keep incomplete calculation metadata from suppressing the text answer.
        return
