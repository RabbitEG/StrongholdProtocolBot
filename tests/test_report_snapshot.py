import json
import unittest

from stronghold.report_image import Chart, Series
from stronghold.report_layout import Report, compose_report
from stronghold.report_snapshot import dump_report, load_report


class ReportSnapshotTest(unittest.TestCase):
    def test_json_round_trip_preserves_components_charts_and_layout(self):
        report = Report(
            components={"table": {"id": "table", "kind": "table", "title": "排名",
                                  "headers": ["项", "伤害"], "rows": [["甲", "123 万"]]}},
            title="比较", conclusion="甲领先", conditions=["固定窗口"],
            layout=[("table", "实际测量")], metadata="1.0.1", show_citations=False,
        )
        chart = Chart(
            "伤害", "时间", "总伤", (Series("甲", ((0, 0), (1, None), (2, 12.5))),),
            after_paragraph=3, note="说明", category_labels=((0, "起点"), (2, "终点")),
            y_limits=(0, 20), anchor=("关键词",), connect_points=True,
        )
        payload = json.loads(json.dumps(dump_report(report, [chart]), ensure_ascii=False))
        restored, charts = load_report(payload)
        self.assertEqual(restored, report)
        self.assertEqual(charts, [chart])
        self.assertEqual(compose_report(restored, "问题", "回答", charts),
                         compose_report(report, "问题", "回答", [chart]))
        payload["report"]["components"]["table"]["rows"][0][1] = "篡改"
        self.assertEqual(restored.components["table"]["rows"][0][1], "123 万")
        self.assertEqual(report.components["table"]["rows"][0][1], "123 万")

    def test_empty_report_and_invalid_snapshots(self):
        self.assertEqual(load_report(dump_report(None, [])), (None, []))
        for payload in ({}, {"version": 99, "report": None, "charts": []},
                        {"version": 1, "report": None, "charts": "bad"},
                        {"version": 1, "report": None, "charts": [{"series": [{"points": [[1]]}]}]}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                load_report(payload)

    def test_non_finite_values_are_rejected(self):
        chart = Chart("图", "x", "y", (Series("甲", ((0, float("nan")),)),))
        with self.assertRaises(ValueError):
            dump_report(None, [chart])


if __name__ == "__main__":
    unittest.main()
