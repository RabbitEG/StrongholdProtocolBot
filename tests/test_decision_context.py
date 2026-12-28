import json
import os
import unittest

from stronghold.analysis_focus import AnalysisFocus, project_battle_detail, project_experiment
from stronghold.decision_context import battle_detail, compact_tool_result, promotion_review


class DecisionContextTest(unittest.TestCase):
    def test_promotion_review_uses_panels_and_gear_across_batches(self):
        def batch(elite, items, complete=True):
            fight = dict(panels_first_seed={"A": dict(elite=elite), "B": dict(elite=not elite)})
            plan = dict(label="普通", focus=["A"], points=[dict(fights=[fight])],
                        roster=[dict(name="甲", uid="A", items=items), dict(name="乙", uid="B", items=[])])
            return dict(complete=complete, plans=[plan])

        runs = [batch(True, []), batch(True, ["转职器", "基础"]), batch(True, ["转职器", "进阶"]),
                batch(False, [], False), batch(None, [])]
        note = promotion_review(runs)
        self.assertIn("甲共3套配装，只有精锐3套", note)
        self.assertNotIn("乙", note)
        self.assertIn("两档都有0套", note)
        runs.extend([batch(False, []), batch(False, ["基础", "转职器"])])
        self.assertIn("只有精锐1套，只有普通0套，两档都有2套", promotion_review(runs))
        self.assertFalse(promotion_review([batch(None, [])]))

    def test_python_table_keeps_every_value_and_does_not_mutate_report_or_errors(self):
        grid = [dict(target_state=f"领袖{i}", skill_start_seconds=None if i==0 else i/20,
                     damage_by_type={"物理": i**4, "元素": .002*i}, legal=i%2==0) for i in range(40)]
        source = dict(result=dict(samples=grid, seed=42), execution="isolated_python", warnings=["条件限制"])
        original = json.dumps(source)
        view = compact_tool_result("calculate_python", source)
        table = view["result"]["samples"]
        self.assertLess(len(json.dumps(view)), len(original)*.85)
        self.assertEqual([dict(zip(table["columns"], row)) for row in table["rows"]], grid)
        self.assertEqual(view["warnings"], source["warnings"])
        self.assertEqual(view["result"]["seed"], 42)
        self.assertEqual(json.dumps(source), original)
        error = dict(source, error="执行失败")
        self.assertIs(compact_tool_result("calculate_python", error), error)
        del grid[5]["legal"]
        self.assertIs(compact_tool_result("calculate_python", source), source)

    def test_catalog_reuses_only_unchanged_rows(self):
        seen = {}
        base = {"id": "normal", "name": "乙", "elite": False, "default_skill": 1}
        first = compact_tool_result("lookup_battle_catalog", {"operators": [base]}, seen_references=seen)
        latest = compact_tool_result("lookup_battle_catalog", {"operators": [base, dict(base, default_skill=2)]},
                                     seen_references=seen)
        self.assertEqual(latest["operators"][0]["unchanged_catalog_row"], first["operators"][0]["catalog_row_id"])
        self.assertEqual(latest["operators"][1]["default_skill"], 2)

    @unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
    def test_grid_and_details_share_the_same_team_measurements(self):
        from stronghold.battle_engine import BATTLE_NAME, BattleEngine
        from stronghold.settings import load_config

        load_config()
        result = BattleEngine.configured().run(BATTLE_NAME, {
            "time_s": 10, "trials": 2, "plans": [{"label": "同队", "units": [{"name": "贝洛内"}, {"name": "斥罪"}],
                                                 "focus": ["贝洛内"]}],
        })
        self.assertNotIn("error", result)
        result["battle_result_id"] = 1
        seen = {}
        view = compact_tool_result(BATTLE_NAME, result, seen_references=seen)
        plan = view["plans"][0]
        target, row = next(iter(plan["points"][0]["by_target"].items()))
        detail = battle_detail(result, "同队", target)
        self.assertEqual(row[1], detail["team"])
        self.assertEqual(row[3], [[detail["units"][slot][result["metric"]], detail["units"][slot]["team_share"]]
                                  for slot in plan["unit_slots"]])
        self.assertEqual(len(detail["focus_seed_values"]), 2)
        detail["battle_result_id"] = result["battle_result_id"]
        time_view = project_battle_detail(detail, AnalysisFocus.DEFEAT_TIME)
        for key in ("target", "target_profile", "actual_span_s", "end_reasons", "focus_timeline", "focus_seed_values"):
            self.assertEqual(time_view[key], detail[key])
        self.assertEqual(time_view["read_battle_result"]["battle_result_id"], 1)
        ranking_view = project_experiment(result, AnalysisFocus.RANKING, {"贝洛内"})
        self.assertEqual(set(ranking_view["targets"]), set(result["targets"]))
        self.assertEqual(ranking_view["plans"][0]["rows"][0][0][:2], row[:2])
        self.assertIsNone(project_experiment(result, AnalysisFocus.DAMAGE_CAP, {"贝洛内"}))
        self.assertEqual(compact_tool_result(BATTLE_NAME, dict(result, battle_result_id=2),
                                             seen_references=seen)["previous_battle_result"], 1)
        with self.assertRaises(ValueError):
            battle_detail(result, "同队", target, -1)
    def test_repeated_excerpts_point_to_first_result_without_losing_distinct_passages(self):
        first = {
            "title": "盟约报告", "subject": "谢拉格", "section": "核心盟约",
            "url": "https://prts.wiki/example", "revision": 8, "text": "开头" + "甲" * 1800 + "结尾",
        }
        neighbors = [dict(first, subject=f"装备{i}", text="属性") for i in range(6)]
        seen = {}
        initial = compact_tool_result("initial_evidence", {
            "reference_version": {"patch": "1.0.1"},
            "matches": [first, *neighbors],
            "已执行试算": {"hypothesis": "条件试算"},
        }, seen_references=seen)
        self.assertEqual(initial["reference_version"], {"patch": "1.0.1"})
        self.assertEqual(initial["已执行试算"], {"hypothesis": "条件试算"})
        self.assertEqual(len(initial["matches"]), 4)
        self.assertEqual(initial["omitted_reference_counts"], {"matches": 3})
        first_excerpt = initial["matches"][0]
        self.assertLessEqual(len(first_excerpt["text"]), 1100)
        self.assertTrue(first_excerpt["text"].endswith("结尾"))
        self.assertEqual(first["text"].count("甲"), 1800)

        changed = dict(first, text="同页同锚点的不同段落")
        followup = compact_tool_result("search_reference", {"matches": [first, changed]}, seen_references=seen)
        repeated, different = followup["matches"]
        self.assertEqual(repeated["reference_id"], first_excerpt["reference_id"])
        self.assertTrue(repeated["excerpt_already_in_history"])
        self.assertNotIn("text", repeated)
        self.assertEqual(repeated["revision"], 8)
        self.assertNotEqual(different["reference_id"], repeated["reference_id"])
        self.assertEqual(different["text"], changed["text"])

    def test_model_view_preserves_every_simulated_point_and_effective_coverage(self):
        timeline = [{"battle_time_s": i, "mean_cumulative_damage": i * 120.25} for i in range(35)]
        plan = {"first_s3_timeline": timeline, "battle_window": {"timeline": timeline, "incomplete_trials": 7}}
        raw = {
            "bosses": [{
                "boss": {"alias": "铳", "physical_reduction_percent": 80},
                "plan_a": plan,
                "plan_b": plan,
                "scope_applied_multipliers": {"A": 1.5, "B": 1},
            }],
            "equal_mean": {"plan_a": plan, "battle_damage_delta_a_minus_b": None},
            "trials_per_plan_per_boss": 30,
            "warnings": ["本窗口未完成。"],
        }
        view = compact_tool_result("compare_round15_clementia_bosses", raw)
        compiled = view["bosses"][0]
        self.assertEqual(compiled["boss"], raw["bosses"][0]["boss"])
        self.assertEqual(compiled["scope_applied_multipliers"], {"A": 1.5, "B": 1})
        self.assertEqual(compiled["plan_a"]["battle_window"]["incomplete_trials"], 7)
        self.assertEqual(view["equal_mean"]["battle_damage_delta_a_minus_b"], None)
        self.assertEqual(view["trials_per_plan_per_boss"], 30)
        self.assertEqual(view["warnings"], raw["warnings"])
        packed = compiled["plan_a"]["battle_window"]["timeline"]
        decoded = [dict(zip(packed["columns"], row, strict=True)) for row in packed["rows"]]
        self.assertEqual(decoded, timeline)
        self.assertEqual(raw["bosses"][0]["plan_a"]["battle_window"]["timeline"], timeline)
        self.assertLess(len(json.dumps(view)), len(json.dumps(raw)) // 2)

    def test_lookup_operator_preserves_numeric_skill_fields_and_selected_operator(self):
        result = {
            "roster": [{"names": ["克莱门莎"], "covenants": ["阿戈尔"], "elite_trait": "甲" * 2000}],
            "skills": [
                {"operator": "克莱门莎", "skill_number": 3, "rank_4": {"description": "乙" * 1200, "initial_sp": 3},
                 "rank_7": None, "revision": 8},
            ],
        }
        shortened = compact_tool_result("lookup_operator", result)
        self.assertEqual(shortened["roster"][0]["names"], ["克莱门莎"])
        self.assertEqual(shortened["roster"][0]["covenants"], ["阿戈尔"])
        self.assertLessEqual(len(shortened["roster"][0]["elite_trait"]), 850)
        self.assertEqual(shortened["skills"][0]["revision"], 8)
        self.assertEqual(shortened["skills"][0]["skill_number"], 3)
        self.assertEqual(shortened["skills"][0]["rank_4"]["initial_sp"], 3)
        self.assertLessEqual(len(shortened["skills"][0]["rank_4"]["description"]), 1000)
