import copy
import unittest

from stronghold.calculator import clementia_agility_examples, simulate_clementia_s3
from stronghold.clementia_analysis import prepare_clementia_tradeoff
from stronghold.report_components import build_components
from stronghold.report_layout import Report, compose_report, text_report
from stronghold.round15_bosses import compare_round15_clementia_bosses


class ComponentTests(unittest.TestCase):
    def test_battle_table_names_the_same_focus_in_the_title_and_mixed_focus_in_columns(self):
        targets = {"a": {"name": "胄"}, "b": {"name": "铳"}}
        point = {"x": None, "fights": [{"target": key, "warnings": []} for key in targets],
                 "target_values": {key: {"value": 400} for key in targets}}
        roster = [{"uid": "one", "name": "奥尔佳", "skillIndex": 0},
                  {"uid": "two", "name": "塔露拉", "skillIndex": 2}]
        plans = [{"label": f"奥术{layers}", "points": [point], "roster": roster, "focus": ["one"]}
                 for layers in (0, 100, 200)]
        result = {"model": "L1", "metric": "leader_damage", "targets": targets, "window_s": 90,
                  "seeds": [1], "sweep": None, "plans": plans}
        [table] = build_components("run_battle_experiment", result)
        self.assertEqual(table["title"], "奥尔佳 S1｜各领袖累计伤害")
        self.assertEqual(table["headers"], ["领袖／状态", "奥术0", "奥术100", "奥术200"])

        plans[1]["focus"] = ["two"]
        plans[2]["focus"] = ["one", "two"]
        [table] = build_components("run_battle_experiment", result)
        self.assertEqual(table["headers"], ["领袖／状态", "奥术0｜奥尔佳 S1", "奥术100｜塔露拉 S3", "奥术200｜全队"])
        self.assertEqual(table["rows"][0], ["胄", "0.04 万", "0.04 万", "0.04 万"])
        report = Report(conclusion="个人伤害对照", components={table["id"]: table})
        self.assertEqual(compose_report(report, "", report.conclusion, ())[2], [])
        self.assertEqual(text_report(report, report.conclusion), report.conclusion)
        report.layout.append((table["id"], ""))
        self.assertEqual(compose_report(report, "", report.conclusion, ())[2], [table])
        self.assertIn("奥术200｜全队", text_report(report, report.conclusion))
        plans[0]["label"], plans[1]["label"] = "奥尔佳S1", "塔露拉 S3"
        [table] = build_components("run_battle_experiment", result)
        self.assertEqual(table["headers"], ["领袖／状态", "奥尔佳 S1", "塔露拉 S3", "奥术200｜全队"])

    def test_named_tables_distinguish_fixed_layers_in_separate_batches(self):
        point = {"x": None, "fights": [{"target": key, "warnings": []} for key in ("a", "b")],
                 "target_values": {key: {"value": 400} for key in ("a", "b")}}
        result = {"model": "L1", "targets": {"a": {"name": "胄"}, "b": {"name": "铳"}},
                  "layer_names": {"siracusaShip": "叙拉古"}, "window_s": 90, "seeds": [1], "sweep": None,
                  "plans": [{"label": "基准", "points": [point], "effective_output_s": 90,
                             "layers": {"siracusaShip": 300}}]}
        [table1] = build_components("run_battle_experiment", result)
        self.assertIn("300 层叙拉古", table1["title"])
        self.assertEqual(table1, build_components("run_battle_experiment", result)[0])
        result["plans"][0]["layers"]["siracusaShip"] = 500
        [table2] = build_components("run_battle_experiment", result)
        self.assertNotEqual(table1["id"], table2["id"])
        self.assertIn("500 层叙拉古", table2["title"])

    @classmethod
    def setUpClass(cls):
        cls.examples, cls.swallow_scans = prepare_clementia_tradeoff((300, 500), trials=12)

    def test_window_table_displays_measured_values_and_elite_coverage(self):
        by_id = {section["id"]: section for section in build_components("clementia_agility_examples", self.examples)}
        self.assertEqual([item["value"] for item in by_id["first-open"]["items"]], ["31 秒", "17 秒", "14 秒"])
        panel = by_id["comparison-500"]
        self.assertEqual(panel["headers"], ["配置", "技能 DPS", "120 战斗秒累计", "240 战斗秒累计", "窗口 DPS"])
        self.assertEqual(len(panel["rows"]), 3)
        case = next(row for row in self.examples["cases"] if row["aegir_layers"] == 500 and row["elite_agility_layers"] == 20)
        window = case["battle_window"]["B"]
        at_120 = next(row["mean_cumulative_damage"] for row in window["timeline"] if row["battle_time_s"] == 120)
        self.assertEqual(panel["rows"][2], [
            "精锐 · 20 层灵巧", f"{case['B']['mean_dps']:,.0f}", f"{at_120 / 10_000:,.2f} 万",
            f"{window['mean_damage'] / 10_000:,.2f} 万", f"{window['mean_dps']:,.0f}",
        ])
        self.assertEqual(by_id["sources"]["items"][-1]["url"], self.examples["sources"][-1]["revision_url"])

    def test_crossing_uses_latest_post_open_change_and_labels_incomplete_windows(self):
        result = copy.deepcopy(self.examples)
        cases = result["cases"]
        cases[0]["battle_window"]["crossover_intervals"] = [
            {"from_s": 16, "to_s": 17, "new_leader": "B"},
            {"from_s": 75, "to_s": 76, "new_leader": "A"},
            {"from_s": 91, "to_s": 92, "new_leader": "B"},
        ]
        cases[1]["battle_window"]["crossover_intervals"] = None
        windows = cases[1]["battle_window"]["B"]
        windows["incomplete_trials"] = 3
        windows["mean_damage"] = 12_349.65
        windows["mean_dps"] = 102.92

        components = {section["id"]: section for section in build_components("clementia_agility_examples", result)}
        self.assertEqual(components["crossings"]["rows"][0][-1], "91～92 秒 精锐克居先")
        self.assertEqual(components["crossings"]["rows"][1][-1], "采样不完整")
        self.assertEqual(components["comparison-300"]["rows"][2][-2:], ["≥1.23 万", "≥102"])

    def test_swallow_rows_and_mechanical_threshold_are_separate(self):
        tables = {section["id"]: section for section in build_components(
            "prepared_swallow_sensitivity", {"scans": self.swallow_scans},
        )}
        table = tables["swallow-sensitivity"]
        row = self.swallow_scans[1]["samples"][0]
        self.assertIn(["500 层", f"{row['swallowed_attack']:,}", f"{row['dps_delta_a_minus_b']:+,.1f}",
                       f"{row['battle_dps_delta_a_minus_b']:+,.1f}", f"{row['battle_dps_difference_se_upper_bound']:,.1f}"], table["rows"])
        self.assertIn("精锐克保留 20 层灵巧", table["note"])
        self.assertIn(["普通克", "无乌尔比安覆盖", "0", "4,716"], tables["swallow-thresholds"]["rows"])

    def test_skill_only_scope_and_distinct_direct_simulation_ids(self):
        old = clementia_agility_examples((300,), trials=4)
        table = next(section for section in build_components("clementia_agility_examples", old) if section["id"] == "comparison-300")
        self.assertEqual(table["headers"][-1], "S3 总伤")
        self.assertIn("只统计首轮 S3", table["note"])

        plan_a = simulate_clementia_s3(base_attack=850, defense=800, trials=4, battle_duration_s=60)
        plan_b = simulate_clementia_s3(base_attack=850, defense=800, trials=4, battle_duration_s=120)
        [components_a] = build_components("simulate_clementia_s3", plan_a)
        [components_b] = build_components("simulate_clementia_s3", plan_b)
        self.assertNotEqual(components_a["id"], components_b["id"])
        self.assertEqual(components_a["items"][-1]["value"], f"{plan_a['battle_window']['mean_dps']:,.0f}")
        self.assertEqual(build_components("unsupported", {"result": 123}), [])
        self.assertEqual(build_components("simulate_clementia_s3", {"error": "无资料"}), [])

    def test_round15_report_keeps_all_bosses_in_main_body(self):
        result = compare_round15_clementia_bosses(
            plan_a={"base_attack": 840, "elite": False, "agility_layers": 40, "aegir_layers": 300},
            plan_b={"base_attack": 954, "elite": True, "agility_layers": 20, "aegir_layers": 300},
            battle_checkpoints_s=[0, 60, 120], trials=2, aggregate=True,
        )
        components = {section["id"]: section for section in build_components("compare_round15_clementia_bosses", result)}
        main, appendix = components["round15-mean"], components["round15-bosses-pair"]
        self.assertEqual(main["headers"], ["配置", "60 战斗秒累计", "240 战斗秒累计", "窗口 DPS", "技能 DPS"])
        boss = result["equal_mean"]["plan_a"]["battle_window"]
        at_60 = next(row["mean_cumulative_damage"] for row in boss["timeline"] if row["battle_time_s"] == 60)
        self.assertEqual(main["rows"][0][:4],
                         ["方案 A", f"{at_60 / 10_000:,.2f} 万", f"{boss['mean_damage'] / 10_000:,.2f} 万",
                          f"{boss['mean_dps']:,.0f}"])
        self.assertFalse(appendix.get("appendix", False))
        self.assertEqual([row[0] for row in appendix["rows"]], [entry["boss"]["name"] for entry in result["bosses"]])

        cases = [{"aegir_layers": 300, "elite_agility_layers": layers, "comparison": result} for layers in (None, 20)]
        prepared = {section["id"]: section for section in build_components("prepared_round15_tradeoff", {"cases": cases})}
        self.assertEqual([row[0] for row in prepared["round15-mean"]["rows"]],
                         ["300 阿 · 普通克 · 40 灵", "300 阿 · 精锐克 · 未覆盖", "300 阿 · 精锐克 · 20 层灵巧"])
        self.assertEqual(len(prepared["round15-bosses-300"]["rows"]), 6)
