import json
import os
import unittest

from stronghold.analysis_focus import AnalysisFocus, project_battle_detail, project_experiment
from stronghold.decision_context import battle_detail, compact_tool_result


class DecisionContextTest(unittest.TestCase):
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
        self.assertEqual(ranking_view["plans"][0]["rows"][0][0][:2], [round(row[0]), round(row[1])])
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
