import asyncio
import unittest

from stronghold.calculator import clementia_agility_examples, simulate_clementia_s3
from stronghold.clementia_analysis import prepare_clementia_tradeoff
from stronghold.conversion_analysis import compare_secondary_conversion
from stronghold.probability import calculate_draw_probability
from stronghold.report_data import capture_charts, record_calculation
from stronghold.appendix import report_sections
from stronghold.report_layout import capture_report, compose_report, layout_instructions, text_report
from stronghold.report_snapshot import dump_report, load_report
from stronghold.round15_bosses import compare_round15_clementia_bosses


class ReportDataTest(unittest.IsolatedAsyncioTestCase):
    def test_conversion_members_remain_visible_after_restoring_the_current_and_previous_trial(self):
        with capture_charts() as charts, capture_report(True, show_citations=False) as report:
            for n in (3, 2):
                record_calculation("compare_secondary_conversion", compare_secondary_conversion(
                    primary_layers=400, kjerag_layers=90, victoria_layers=80, kjerag_members=n))
            saved, figures = load_report(dump_report(report, charts))
        parts = compose_report(saved, "谢拉格只有两人呢？", "对照", figures)[2]
        current, = [s for s in report_sections(parts, False) if s["kind"] == "table"]
        other, = [s for s in report_sections(parts, True) if s.get("appendix")]
        self.assertIn("叙拉古 400 层（6人）", current["title"])
        self.assertIn("谢拉格 90 层（2人，未激活）", current["title"])
        self.assertIn("谢拉格 90 层（3人）", other["title"])
        self.assertNotIn("未激活", other["title"])
        self.assertEqual(len(figures), 2)
        for chart in figures:
            self.assertIn("谢拉格 90 层（2人，未激活）", chart.note)
            self.assertIn("转维多利亚的伤害始终更高", chart.note)

    def test_peer_sweep_charts_keep_broad_measured_curves_and_state_specific_appendices(self):
        def experiment(xs, seeds, label):
            points = []
            for x in xs:
                fights = [{"target": "open", "units": {"a": {"team_share": .1 + .002 * x},
                                                        "b": {"team_share": .2}}},
                          {"target": "shield", "units": {"a": {"team_share": None},
                                                         "b": {"team_share": None}}}]
                points.append({"x": x, "fights": fights, "bonds": {"magic": {"count": 2}}})
            return {"targets": {"open": {"name": "领袖", "label": "领袖 · 常态"},
                                "shield": {"name": "领袖", "label": "领袖 · 护盾"}},
                    "model": "L1", "metric": "leader_damage", "target_kind": "round15_profile", "window_s": 60,
                    "seeds": seeds, "sweep": {"id": "magic", "name": "奥术", "points": xs},
                    "layer_names": {"home": "叙拉古"}, "plans": [
                        {"label": label, "layers": {"home": 400}, "points": points, "focus": ["a", "b"],
                         "roster": [{"name": "甲", "uid": "a", "skillIndex": 1},
                                    {"name": "乙", "uid": "b", "skillIndex": 0}]}]}

        with capture_charts() as charts, capture_report(True) as report:
            for result in [experiment([0, 100], [42], "粗测"), experiment([0, 50, 75, 100], [42, 43], "完整"),
                           experiment([50, 65, 75], [42, 43, 44], "近点复算")]:
                record_calculation("run_battle_experiment", result)
        [chart] = charts
        self.assertTrue(chart.connect_points)
        self.assertIn("领袖 · 常态", chart.note)
        self.assertIn("400 层叙拉古", chart.title)
        self.assertIn("2 个种子", chart.note)
        self.assertEqual([s.label for s in chart.series], ["甲 S2", "乙 S1"])
        self.assertEqual([x for x, _ in chart.series[0].points], [0, 50, 75, 100])
        self.assertAlmostEqual(chart.series[0].points[-1][1], 30)
        self.assertAlmostEqual(chart.series[1].points[-1][1], 20)
        tables = list(report.components.values())
        self.assertEqual(len(tables), 3)
        self.assertTrue(all(t["appendix"] for t in tables))
        self.assertEqual(tables[1]["rows"], [["领袖 · 常态", "起点 0 落后；0 → 50 转为平局；50 → 75 转为领先"],
                                             ["领袖 · 护盾", "数据不全"]])

    def test_prepared_damage_panels_share_the_scale_and_avoid_duplicate_scenarios(self):
        result = clementia_agility_examples((300, 500), trials=500)

        with capture_charts() as charts:
            record_calculation("clementia_agility_examples", result)
            record_calculation("clementia_agility_examples", result)

        self.assertEqual(len(charts), 2)
        self.assertIn("300 层", charts[0].title)
        self.assertIn("500 层", charts[1].title)
        self.assertEqual(charts[0].y_limits, charts[1].y_limits)
        self.assertEqual(charts[0].y_limits[0], 0)
        self.assertEqual([len(chart.series) for chart in charts], [3, 3])
        self.assertEqual([chart.after_paragraph for chart in charts], [2, 3])
        self.assertIn("500 阿", charts[1].anchor)
        self.assertEqual(tuple(x for x, _ in charts[1].series[0].points), tuple(result["checkpoints_s"]))
        sample_index = result["checkpoints_s"].index(60)
        self.assertAlmostEqual(charts[1].series[0].points[sample_index][1],
                               result["cases"][2]["first_s3_cumulative_damage"]["A"][sample_index] / 10_000)

    def test_direct_simulation_keeps_actual_zero_and_discrete_time_points(self):
        inputs = {"base_attack": 850, "defense": 800, "start_time_s": 30, "trials": 5,
                  "battle_checkpoints_s": [0, 30, 72]}
        normal = simulate_clementia_s3(**inputs, elite=False)
        elite = simulate_clementia_s3(**inputs, elite=True)

        with capture_charts() as charts:
            record_calculation("simulate_clementia_s3", normal)
            record_calculation("simulate_clementia_s3", elite)
            record_calculation("simulate_clementia_s3", {"error": "没有输入数据"})
        self.assertEqual(len(charts), 1)
        self.assertEqual(len(charts[0].series), 2)
        self.assertEqual(charts[0].series[0].points[0], (0, 0))
        self.assertEqual([x for x, _ in charts[0].series[0].points], [0, 30, 72])
        self.assertGreater(charts[0].series[0].points[1][1], 0)

    def test_prepared_window_and_swallow_chart_use_the_matching_measured_data(self):
        examples, scans = prepare_clementia_tradeoff((300, 500), trials=12)
        with capture_charts() as charts:
            record_calculation("clementia_agility_examples", examples)
            record_calculation("prepared_swallow_sensitivity", {"scans": scans})

        self.assertEqual(len(charts), 3)
        self.assertIn("窗口", charts[0].y_label)
        self.assertAlmostEqual(charts[0].series[0].points[-1][1],
                               examples["cases"][0]["battle_window"]["A"]["mean_damage"] / 1e4)
        self.assertEqual(charts[2].series[0].points,
                         tuple((row["swallowed_attack"], row["battle_dps_delta_a_minus_b"]) for row in scans[0]["samples"]))

    def test_scan_preserves_failed_sample_as_gap(self):
        result = {
            "metric_path": ["mean_dps"],
            "baseline": {"inputs": {"aegir_layers": 300}, "value": 12_300},
            "cases": [
                {"label": "第二档", "overrides": {"aegir_layers": 500}, "error": "试算失败"},
                {"label": "第三档", "overrides": {"aegir_layers": 700}, "value": 25_700},
            ],
            "sampled_axis": {"parameter": "aegir_layers"},
        }

        with capture_charts() as charts:
            record_calculation("scan_scenarios", result)

        self.assertEqual(charts[0].series[0].points, ((300, 12_300), (500, None), (700, 25_700)))
        self.assertIn("500", charts[0].note)

    def test_conversion_draws_named_damage_curves_and_marks_the_calculated_crossing(self):
        result = compare_secondary_conversion(kjerag_layers=150, victoria_layers=60, cold_damage_share=0.5)
        with capture_charts() as charts:
            record_calculation("compare_secondary_conversion", result)
            record_calculation("compare_secondary_conversion", result)

        rows = result["worked_examples"]["rows"]
        self.assertEqual(len(charts), len(rows))
        for chart, row in zip(charts, rows, strict=True):
            self.assertTrue(chart.connect_points)
            self.assertEqual(chart.title, row["label"])
            self.assertEqual(chart.y_label, "单次伤害")
            kjerag, victoria, crossing = chart.series
            self.assertEqual([x for x, _ in kjerag.points], [x for x, _ in victoria.points])
            self.assertEqual(dict(kjerag.points)[50], row["damage"]["kjerag"])
            ((crossing_x, crossing_y),) = crossing.points
            self.assertAlmostEqual(crossing_x, 100 * row["crossover"]["cold_damage_share"])
            self.assertEqual(dict(kjerag.points)[crossing_x], crossing_y)
            self.assertEqual(crossing_y, row["damage"]["victoria"])

    def test_conversion_without_an_attainable_crossing_draws_only_the_two_multiplier_curves(self):
        result = compare_secondary_conversion(kjerag_member=False, baseline_damage=100)
        with capture_charts() as charts:
            record_calculation("compare_secondary_conversion", result)

        (chart,) = charts
        self.assertTrue(chart.connect_points)
        self.assertEqual(chart.y_label, "伤害倍率")
        self.assertIn("不会相同", chart.note)
        kjerag, victoria = chart.series
        self.assertEqual(kjerag.points,
                         tuple((row["cold_damage_share"] * 100, row["kjerag_multiplier"])
                               for row in result["sensitivity"]["coverage"]))
        self.assertTrue(all(k_damage < v_damage
                            for (_, k_damage), (_, v_damage) in zip(kjerag.points, victoria.points, strict=True)))

    def test_conversion_recalculation_keeps_one_scope_and_archives_the_other_table(self):
        name = "compare_secondary_conversion"
        example = compare_secondary_conversion(victoria_layers=60)
        specific = compare_secondary_conversion(
            victoria_layers=80, cold_damage_share=.6,
            hit_profile=dict(base_attack=1050, attack_bonus_percent=110, damage_type="physical", mitigation_stat=900),
        )
        with capture_charts() as charts, capture_report(True, show_citations=False) as report:
            for result in (example, specific, specific, {"error": "缺条件"}):
                record_calculation(name, result)
            self.assertIn("维多利亚 60 层", layout_instructions(charts))
            saved, figures = load_report(dump_report(report, charts))
            self.assertEqual(len(figures), 1)
            self.assertIn("维多利亚 80 层", figures[0].note)
            sections = compose_report(saved, "转职", "按面板计算。", figures)[2]
            brief = report_sections(sections, False)
            self.assertNotIn("贝洛内", str(brief))
            self.assertNotIn("60 层", text_report(saved, "比较"))
            self.assertIn("60 层", text_report(saved, "比较", details=True))
            latest, = [part for part in brief if part["kind"] == "table"]
            self.assertEqual([r[-1] for r in latest["rows"]], ["1,305", "2,492.55", "2,764.125"])
            for fact in ("60%", "2,362.5", "目标防御 900", "78.92%"):
                self.assertIn(fact, latest["note"])
            previous, = [s for s in report_sections(sections, True) if s.get("appendix")]
            self.assertIn("60 层", previous["title"])
            self.assertIn("突袭", previous["note"])
            self.assertEqual(previous["rows"][0][-1], "49.00%")
            # A switched-back calculation must not leave a duplicate detail or an old multiplier curve.
            record_calculation(name, example)
            self.assertEqual(len(charts), 2)
            self.assertTrue(all(c.y_label == "单次伤害" and "60 层" in c.note for c in charts))
            self.assertEqual(len(report.components), 2)
            self.assertIn("2,492.55", text_report(report, "比较", details=True))

    def test_select_two_layer_cases_and_keep_unrelated_plot(self):
        with capture_charts() as charts, capture_report(True) as report:
            for draws in (2, 4):
                record_calculation("calculate_draw_probability", calculate_draw_probability(
                    population=20, targets=2, draws=draws, at_least=1))
            unrelated, = charts
            for layers in (45, 125, 45):
                record_calculation("compare_secondary_conversion", compare_secondary_conversion(
                    kjerag_layers=layers, victoria_layers=70, deployment_limit=7))
            prev, = [key for key in report.components if key.startswith("conversion-trial-")]
            report.layout = [(prev, ""), ("secondary-conversion", "")]
            parts = compose_report(report, "比较", "两种情况。", charts)[2]
            first, second = [s for s in report_sections(parts, False) if s["kind"] == "table"]
            self.assertIn("125 层", first["title"])
            self.assertIn("45 层", second["title"])
            self.assertIn("超过上限 7", second["note"])
            self.assertNotEqual(first["rows"][0][-1], second["rows"][0][-1])
            self.assertEqual(len(charts), 3)
            self.assertEqual(charts[0], unrelated)
            self.assertIn("125 层", text_report(report, "比较"))

    def test_round15_chart_uses_measured_equal_means_by_layer(self):
        result = compare_round15_clementia_bosses(plan_a={"base_attack": 840}, plan_b={"base_attack": 954},
                                                  battle_checkpoints_s=[0, 60, 120], trials=2, aggregate=True)
        cases = [{"aegir_layers": layers, "elite_agility_layers": 20, "comparison": result} for layers in (300, 500)]
        with capture_charts() as charts:
            record_calculation("prepared_round15_tradeoff", {"cases": cases})
        self.assertEqual([chart.title for chart in charts], ["六头领袖等权均值｜300 层阿戈尔", "附录｜六头领袖等权均值｜500 层阿戈尔"])
        timeline = result["equal_mean"]["plan_b"]["battle_window"]["timeline"]
        for actual, expected in zip(charts[1].series[1].points, timeline, strict=True):
            self.assertEqual(actual[0], expected["battle_time_s"])
            self.assertAlmostEqual(actual[1], expected["mean_cumulative_damage"] / 10_000)

    async def test_probability_plots_are_request_local(self):
        async def answer(population):
            with capture_charts() as charts:
                for draws in (3, 5):
                    await asyncio.sleep(0)
                    record_calculation("calculate_draw_probability", calculate_draw_probability(
                        population=population, targets=2, draws=draws,
                    ))
            return charts

        small, large = await asyncio.gather(answer(20), answer(50))
        self.assertEqual(len(small), 1)
        self.assertEqual(len(large), 1)
        self.assertIn("20 项", small[0].note)
        self.assertIn("50 项", large[0].note)
        self.assertGreater(small[0].series[0].points[1][1], large[0].series[0].points[1][1])
