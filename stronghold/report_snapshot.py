"""JSON-safe snapshots of a generated report and its measured charts."""

from dataclasses import asdict
import json

from .report_image import Chart, Series
from .report_layout import Report


_VERSION = 1


def dump_report(report: Report | None, charts: list[Chart]) -> dict:
    """Return an independent JSON-compatible object for durable storage."""
    if report is not None and not isinstance(report, Report):
        raise ValueError("报告快照需要 Report 或 None")
    if not isinstance(charts, (list, tuple)) or any(not isinstance(chart, Chart) for chart in charts):
        raise ValueError("报告快照中的图表格式无效")
    snapshot = {
        "version": _VERSION,
        "report": asdict(report) if report is not None else None,
        "charts": [asdict(chart) for chart in charts],
    }
    try:
        return json.loads(json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("报告包含无法保存为 JSON 的内容") from exc


def load_report(data: dict) -> tuple[Report | None, list[Chart]]:
    """Restore a snapshot, rejecting unknown versions and malformed data."""
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != _VERSION:
        raise ValueError("报告快照版本无效或不受支持")
    try:
        # Reject non-JSON values and make sure restored data does not alias the input.
        saved = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
        raw_report = saved["report"]
        report = None
        if raw_report is not None:
            if not isinstance(raw_report, dict) or not isinstance(raw_report.get("components"), dict):
                raise ValueError("报告内容格式无效")
            if not isinstance(raw_report.get("conditions"), list) or not isinstance(raw_report.get("layout"), list):
                raise ValueError("报告布局格式无效")
            layout = raw_report["layout"]
            if any(not isinstance(item, list) or len(item) != 2 or
                   any(not isinstance(value, str) for value in item) for item in layout):
                raise ValueError("报告布局格式无效")
            if any(not isinstance(line, str) for line in raw_report["conditions"]):
                raise ValueError("报告条件格式无效")
            if any(not isinstance(raw_report.get(key), str) for key in ("title", "conclusion", "metadata")):
                raise ValueError("报告文字格式无效")
            if type(raw_report.get("show_citations")) is not bool:
                raise ValueError("报告引用设置格式无效")
            raw_report["layout"] = [tuple(item) for item in layout]
            report = Report(**raw_report)

        raw_charts = saved["charts"]
        if not isinstance(raw_charts, list):
            raise ValueError("图表列表格式无效")
        charts = []
        for raw_chart in raw_charts:
            if not isinstance(raw_chart, dict) or not isinstance(raw_chart.get("series"), list):
                raise ValueError("图表格式无效")
            series = []
            for raw_series in raw_chart.pop("series"):
                if not isinstance(raw_series, dict) or not isinstance(raw_series.get("points"), list):
                    raise ValueError("图表数据格式无效")
                points = raw_series["points"]
                if any(not isinstance(point, list) or len(point) != 2 for point in points):
                    raise ValueError("图表数据格式无效")
                series.append(Series(label=raw_series["label"], points=tuple(tuple(point) for point in points)))
            labels = raw_chart.get("category_labels", [])
            if not isinstance(labels, list) or any(not isinstance(item, list) or len(item) != 2 for item in labels):
                raise ValueError("图表类别格式无效")
            raw_chart["category_labels"] = tuple(tuple(item) for item in labels)
            limits = raw_chart.get("y_limits")
            if limits is not None:
                if not isinstance(limits, list) or len(limits) != 2:
                    raise ValueError("图表范围格式无效")
                raw_chart["y_limits"] = tuple(limits)
            anchors = raw_chart.get("anchor", [])
            if not isinstance(anchors, list) or any(not isinstance(item, str) for item in anchors):
                raise ValueError("图表位置格式无效")
            raw_chart["anchor"] = tuple(anchors)
            if type(raw_chart.get("fixed_timeline", False)) is not bool:
                raise ValueError("固定靶时间线标记格式无效")
            charts.append(Chart(series=tuple(series), **raw_chart))
        return report, charts
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError("报告快照内容无效") from exc
