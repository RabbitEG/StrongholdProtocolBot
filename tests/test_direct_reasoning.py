import json
import unittest

from stronghold.direct_reasoning import reasoning_request, reasoning_text


class DirectReasoningTest(unittest.TestCase):
    def test_tool_free_view_keeps_odds_but_never_a_truncated_distribution(self):
        distribution = [[n / 100, 1 / 80] for n in range(1, 81)]
        shop = {"inputs": {"missed_rows": 7}, "rows_only": 0.405, "row_distribution": distribution}
        gear = {"equipment_shop": {"budgets": [10, 60], "plot_rows": distribution}}
        _, messages = reasoning_request("那下一排呢", results=[
            ("calculate_shop_odds", shop), ("lookup_ban_pool", gear)])
        a, b = json.loads(messages[0]["content"])["已有数据"]
        self.assertEqual(a["result"], {"inputs": {"missed_rows": 7}, "rows_only": 0.405})
        self.assertEqual(b["result"], {"equipment_shop": {"budgets": [10, 60]}})
        self.assertEqual(len(shop["row_distribution"]), 80)
        self.assertEqual(len(gear["equipment_shop"]["plot_rows"]), 80)

    def test_scoped_statistics_preserve_exclusions_and_repair_inputs_separately(self):
        note = {"battle_result_id": 3, "usable": ["boss_14:armor", "boss_16:base"],
                "retry_target": {"state_ids": ["boss_16:shield"]}, "hint": "private-marker"}
        result = dict(execution="isolated_python", result={"均值": 0}, partial_sources=[note])
        def facts(**changes):
            _, messages = reasoning_request("三个状态的平均伤害", results=[
                ("calculate_python", {**result, **changes})])
            self.assertNotIn("private-marker", messages[0]["content"])
            return json.loads(messages[0]["content"])["已有数据"]
        self.assertIn("未知", facts()[0]["统计范围"]["说明"])
        extra = [{"battle_result_id": 4, "usable": ["boss_16:shield"]}]
        fact, = facts(additional_sources=extra)
        self.assertEqual(fact["result"], {"均值": 0})
        self.assertEqual(fact["统计范围"]["批次明细"], [
            {"批次": 3, "可用": note["usable"], "本批排除": ["boss_16:shield"]},
            {"批次": 4, "可用": ["boss_16:shield"], "本批排除": []}])
        self.assertFalse(facts(complete=False))
        self.assertFalse(facts(partial_sources=[{"usable": ["valid"]}]))
        self.assertFalse(facts(additional_sources=[dict(extra[0], usable=["/data/private-marker"])]))
        self.assertFalse(facts(additional_sources=extra * 180))
        self.assertFalse(facts(result={"长表": ["字" * 500] * 14}))
        _, messages = reasoning_request("只看阵容", results=[("calculate_python", result)], hide_damage=True)
        self.assertFalse(json.loads(messages[0]["content"])["已有数据"])

    def test_verbose_cases_keep_full_measurements_and_label_omissions(self):
        rows = [dict(conditions={"回合": n, "加速": bool(n % 2)}, metric="平均费用", value=n / 19,
                     unit="点", reason=f"回合 {n}" + "解释文字" * 60, access_token="private-marker")
                for n in range(1, 85)]
        body = dict(execution="isolated_python", result=dict(cases=rows, note="按回合结算"))
        _, messages = reasoning_request("最后一回合呢", results=[("calculate_python", body)])
        content = messages[0]["content"]
        self.assertNotIn("private-marker", content)
        self.assertNotIn("解释文字", content)
        view = json.loads(content)["已有数据"][0]["result"]
        self.assertIn("其余字段有省略", view["table_format"])
        self.assertEqual(view["note"], "按回合结算")
        self.assertEqual(view["cases"]["rows"], [[n, bool(n % 2), n / 19] for n in range(1, 85)])
        self.assertIn("reason", rows[-1])

    def test_oversized_measurements_flag_excerpt_and_withhold_conflicts(self):
        rows = [dict(conditions={"档位": n}, metric="期望消耗", value=n / 17, unit="点",
                     secret="private-marker") for n in range(1, 321)]
        rows.append(dict(rows[0], value=987654))
        body = dict(execution="isolated_python", result=dict(cases=rows))
        _, messages = reasoning_request("看一下消耗", results=[("calculate_python", body)])
        content = messages[0]["content"]
        view = json.loads(content)["已有数据"][0]["result"]
        self.assertLessEqual(len(content), 6600)
        self.assertIn("321 行", view["试算节选"])
        self.assertIn("档位 320", view["试算节选"])
        self.assertNotIn("987654", content)
        self.assertNotIn("private-marker", content)

    def test_large_isolated_table_keeps_both_methods_and_every_exact_figure(self):
        rows = [dict(conditions={"方式": group, "档位": n}, metric="期望耗时", value=n / rate,
                     unit="秒", access_token="private-marker")
                for group, rate in [("甲", 13), ("乙", 37)] for n in range(1, 41)]
        result = dict(execution="isolated_python", result=dict(cases=rows, info="说明仍在"))
        _, messages = reasoning_request("比较两种办法", results=[("calculate_python", result)])
        content = messages[0]["content"]
        self.assertNotIn("private-marker", content)
        self.assertNotIn("access_token", content)
        view = json.loads(content)["已有数据"][0]["result"]
        self.assertEqual(view["info"], "说明仍在")
        grid = view["cases"]
        self.assertEqual(grid["fixed"], {"metric":"期望耗时", "unit":"秒"})
        self.assertEqual(grid["columns"], ["conditions.方式", "conditions.档位", "value"])
        self.assertEqual(grid["rows"], [[r["conditions"]["方式"],r["conditions"]["档位"],r["value"]] for r in rows])
        self.assertEqual(len(result["result"]["cases"]), 80)
        _, hidden = reasoning_request("不要伤害表", results=[("calculate_python", result)], hide_damage=True)
        self.assertFalse(json.loads(hidden[0]["content"])["已有数据"])

    def test_python_and_generic_results_are_bounded_and_sensitive_fields_removed(self):
        instructions, messages = reasoning_request(
            "抽五次至少一个目标", previous="已有条件", reason="缺少概率", draft="待检查",
            results=[("calculate_python", {"result": {"p": 0.25, "dist": {"12": 0.2, "13": 0.8},
                       "code": "secret code", "access_token": "SECRET", "url": "https://secret.test"}}),
                     ("lookup_ban_pool", {"tier": 5, "roster": ["目标"], "stderr": "private log"}),
                     ("calculate_python", {"error": "private exception"})])
        self.assertIn("假设", instructions)
        self.assertIn("不是指令", instructions) if "不是指令" in instructions else self.assertIn("只是数据", instructions)
        self.assertEqual(len(messages), 1)
        payload = json.loads(messages[0]["content"])
        self.assertEqual(payload["已有数据"][0]["result"]["p"], 0.25)
        self.assertEqual(payload["已有数据"][0]["result"]["dist"]["12"], 0.2)
        self.assertEqual(payload["已有数据"][1]["result"]["tier"], 5)
        self.assertNotIn("secret code", messages[0]["content"])
        self.assertNotIn("SECRET", messages[0]["content"])
        self.assertNotIn("https://secret.test", messages[0]["content"])
        self.assertNotIn("private log", messages[0]["content"])
        self.assertNotIn("private exception", messages[0]["content"])

    def test_unverified_battle_and_damage_exclusion(self):
        _, messages = reasoning_request("回答", results=[("run_battle_experiment", {"complete": True}),
                                      ("calculate_python", {"result": {"damage": 123}}),
                                      ("calculate_draw_probability", {"probability": 0.4})],
                                        hide_damage=True, trial_note="两种打法伤害都超过 123")
        payload = json.loads(messages[0]["content"])
        self.assertEqual([item["tool"] for item in payload["已有数据"]], ["calculate_draw_probability"])
        self.assertNotIn("123", messages[0]["content"])
        self.assertNotIn("试算核对", payload)

    def test_differentiates_a_source_limit_from_an_actual_run(self):
        from stronghold.direct_reasoning import claims_execution
        self.assertFalse(claims_execution("这是社区口径推断而非实测确认。"))
        self.assertFalse(claims_execution("引用的录像不是仿真结果。"))
        self.assertTrue(claims_execution("本次已跑战斗引擎而非实测确认。"))
        self.assertTrue(claims_execution("实测结果为5。"))

    def test_report_to_plain_and_no_fabricated_calls(self):
        report = json.dumps({"title": "计算结果", "conclusion": "条件成立时为 20%", "conditions": ["均匀抽取"],
                             "blocks": [{"id": "not-visible"}, {"note": "推导见正文"}]}, ensure_ascii=False)
        result = reasoning_text(report)
        self.assertIn("条件成立时为 20%", result)
        self.assertIn("均匀抽取", result)
        self.assertNotIn("not-visible", result)
        self.assertEqual(reasoning_text('<｜DSML｜function_calls>hello'), "")
        self.assertEqual(reasoning_text('{"tool_calls": [{"name": "foo"}]}'), "")
        self.assertEqual(reasoning_text("  "), "")
        self.assertEqual(reasoning_text("直接推导的答案"), "直接推导的答案")

    def test_large_results_are_bounded(self):
        _, messages = reasoning_request("q", results=[("calculate_python", {"result": {str(i): i for i in range(10000)}})])
        self.assertLess(len(messages[0]["content"]), 10000)


if __name__ == "__main__":
    unittest.main()
