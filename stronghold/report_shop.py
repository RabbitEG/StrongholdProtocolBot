"""Build equipment waiting charts and tables from this answer's local lookups."""
from dataclasses import dataclass, field
import json
from math import isfinite

from .probability import display_probability as _percent
from .report_image import Chart, Series


def _basis(result, shop):
    parts = []
    if shop.get("p_override") is not None:
        parts.append("题设单刷概率 " + _percent(shop["p_override"]))
    else:
        parts.append("社区模型估算")
        for key, label in (("known_banned", "禁用"), ("known_active", "未禁")):
            if result.get(key):
                parts.append(label + "、".join(result[key]))
        if result.get("given_description"):
            parts.append(result["given_description"])
        if len(parts) == 1:
            parts.append("禁用未知")
    for key, label in (("item_taken", "装备已占"), ("operator_taken", "干员已占")):
        if taken := shop.get(key):
            parts.append(label + "、".join(f"{name}×{taken[name]}" for name in sorted(taken) if taken[name]))
    if missed := shop["missed_rows"]:
        parts.append(f"此前连续 {missed} 刷未出")
    basis = "，".join(parts)
    if len(basis) > 300:
        basis = basis[:280] + "…（仅列部分条件）"
    return basis + "。其余库存固定，从下一刷起算。"


def scope(result):
    """Only the level and sampled budgets may vary within a comparison."""
    shop = result["equipment_shop"]
    conditions = {k: result.get(k) for k in ("asset_version", "mode_id", "known_banned", "known_active", "given")}
    for k in ("target", "copies", "missed_rows", "item_taken", "operator_taken", "p_override", "plot", "table"):
        conditions[k] = shop.get(k)
    return json.dumps(conditions, ensure_ascii=False, sort_keys=True)


@dataclass
class WaitGroup:
    index: int
    levels: dict = field(default_factory=dict)
    samples: dict = field(default_factory=dict)
    budgets: set = field(default_factory=set)
    title: str = ""
    copies: int = 1
    note: str = ""
    metrics: tuple = ()
    table_metrics: tuple = ()

    def add(self, result):
        shop = result["equipment_shop"]
        level = shop["level"]
        rows = [*shop["rows"], *shop.get("plot_rows", [])]
        if any(type(r["n"]) is not int or r["n"] < 0 or
               any(not isfinite(r[k]) or not 0 <= r[k] <= 1 for k in ("cdf", "pmf")) for r in rows):
            raise ValueError("Invalid waiting probability")
        self.levels[level] = shop
        self.budgets.update(r["n"] for r in shop["rows"])
        self.samples.setdefault(level, {}).update({r["n"]: r for r in rows})
        self.copies = shop["copies"]
        self.title = f"{shop['target']} · 还需 {self.copies} 件"
        self.note = _basis(result, shop)
        if self.copies > 1:
            self.note += "假设每次刷出都买走，库存不回补。"
        self.note += "只算刷出机会，未核购买预算。"
        def metrics(key):
            value = shop.get(key)
            return ("cdf", "pmf") if value == "both" else (value,) if value else ()
        self.metrics = metrics("plot")
        self.table_metrics = tuple(dict.fromkeys(self.metrics + metrics("table")))

    def event(self, metric):
        if metric == "cdf":
            return "累计出现概率" if self.copies == 1 else f"累计出现至少 {self.copies} 次的概率"
        occurrence = "首次" if self.copies == 1 else f"第 {self.copies} 次"
        return f"恰好在该刷{occurrence}出现"

    def charts(self):
        for metric in self.metrics:
            cumulative = metric == "cdf"
            lines = []
            for level, data in sorted(self.samples.items()):
                if not self.levels[level]["possible"] or len(data) < 2:
                    continue
                points = tuple((n, data[n][metric] * 100) for n in sorted(data))
                lines.append(Series(f"{level} 本", points))
            if lines:
                yield metric, Chart(
                    title=self.title + "｜" + self.event(metric),
                    x_label="再刷新次数（次）", y_label="累计概率（%）" if cumulative else "该次达标概率（%）",
                    series=tuple(lines), connect_points=True, y_limits=(0, 100) if cumulative else None,
                    note=self.note + "连线仅示趋势，按整数刷数取值。",
                )

    def tables(self):
        key = f"shop-wait-{self.index}"
        rows, reasons = [], []
        for level, shop in sorted(self.levels.items()):
            mean = shop.get("expected_refreshes")
            quantiles = shop.get("quantiles", {})
            if shop.get("reason"):
                reasons.append(f"{level} 本{shop['reason']}。")
            rows.append([f"{level} 本", _percent(shop["per_refresh"]) if "per_refresh" in shop else "—",
                         f"{mean:.2f}" if mean is not None else "无有限值",
                         *(str(quantiles.get(q) or "不可达") for q in ("50", "90"))])
        note = f"50% 和 90% 列表示{self.event('cdf')}首次达到该值所需的刷数。" + "".join(reasons)
        yield dict(id=key, kind="table", title=self.title + "｜还要刷几次",
                   headers=["本数", "下一刷出现", "平均刷数", "50%", "90%"], rows=rows,
                   note=self.note + note)
        for metric in self.table_metrics:
            if not self.budgets:
                continue
            levels = sorted(self.samples)
            values = []
            for n in sorted(self.budgets):
                row = [str(n)]
                for level in levels:
                    point = self.samples[level].get(n)
                    if point is None:
                        row.append("未计算")
                    elif (point[metric] == 1 and metric == "cdf"
                          and self.levels[level].get("p_range", [1])[0] < 1):
                        row.append(">99.99%")
                    else:
                        row.append(_percent(point[metric]))
                values.append(row)
            yield dict(id=key + "-" + metric, kind="table", appendix=True,
                       wait_distribution=metric not in self.metrics,
                       title=self.title + "｜" + self.event(metric),
                       headers=["再刷次数", *(f"{level} 本" for level in levels)], rows=values, note=self.note)
