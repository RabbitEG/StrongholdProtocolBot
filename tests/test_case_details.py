"""Trace model-written calculations through projections, delivery and read-only retrieval."""
import json
import unittest
from unittest.mock import patch

from stronghold.analysis_partial import partial_analysis_text
from stronghold.appendix import report_sections
from stronghold.assistant import Assistant
from stronghold.case_details import TABLE_ID, case_details, comparison_preview, initial_comparison
from stronghold.research import initial_value
from stronghold.case_plots import plots
from stronghold.report_data import capture_charts, current_case_charts, update_case_charts
from stronghold.report_layout import capture_report, compose_report, record_case_details, text_report
from stronghold.report_snapshot import load_report
from stronghold.routing import TopicRouter
from tests import test_task_qq as durable
from tests.test_assistant import SampleStore, TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def executed(*rows, **changes):
    return "calculate_python", dict({"execution": "isolated_python", "result": {"cases": list(rows)}}, **changes)


def case(n, value, **extra):
    return dict({"conditions": {"次数": n, "方案": "甲"}, "metric": "期望收益", "unit": "点", "value": value}, **extra)


class CalculatedDetails(unittest.TestCase):
    def test_percentage_points_keep_their_own_unit_in_initial_and_followup(self):
        c = {"方法":"模拟", "预算":47}
        point = case(1, 51, conditions=c, metric="成功率", unit="%")
        error = dict(point, metric="标准误", value=.4, unit="个百分点")
        first = executed(point, error)
        first[1]["result"]["initial"] = dict(point, conditions="试算", omitted="全枚举", next="核对")
        later = executed(dict(point, conditions=dict(c, 方法="穷举"), value=50))
        results = [first, later]
        details = case_details(results)
        preview = initial_value(first[1])
        self.assertIn("标准误 0.4 个百分点", preview)
        change = initial_comparison(results, details, preview)
        self.assertIn("标准误为 0.4个百分点", change.note)
        self.assertIn("低 1 个百分点", change.note)
        estimate = details.estimate()
        self.assertIn("0.4 个百分点", estimate.delivery("抽样的误差呢", "可能有误差。")[0])
        self.assertFalse(estimate.delivery("抽样的误差呢", "这次计算有误。")[0])
        self.assertIsNone(case_details([executed(dict(point, unit="比例"), error)]).estimate())

    def test_explicit_sample_size_cannot_replace_the_duration_of_a_trial(self):
        c = {"方法":"模拟", "局数":3, "样本量":80}
        point = case(3, .02, metric="收益差", conditions=c)
        error = dict(point, metric="标准误差", value=.07)
        def project(conditions, **settings):
            rows = [dict(r, conditions=conditions) for r in (point, error)]
            ref = dict(point, conditions={"方法":"穷举", **settings}, value=0)
            return case_details([executed(*rows, ref)]).estimate()
        self.assertEqual(project(c, 局数=3).exact, 0)
        for estimate in (project(c), project(c, 局数=4)):
            self.assertIsNone(estimate.exact)
            self.assertNotIn("穷举", estimate.note)
        ambiguous = project({"方法":"抽样", "局数":80})
        self.assertIsNone(ambiguous.exact)
        self.assertIn("未注明局数", ambiguous.note)
        question = "三局算一次，先看标准误，选哪个更稳？"
        for cautious in ("不能说选右边更稳。", "没有显著优势。", "谁更稳还要看投入。",
                         "不建议选甲。", "可以选甲，也可以选乙。", "无法判定谁更稳。"):
            note, first = project(c, 局数=3).delivery(question, cautious)
            self.assertFalse(first, cautious)
            self.assertIn("标准误差 0.07", note)

    def test_named_preview_keeps_its_own_error_and_respects_prior_disputes(self):
        point = case(20, 3.125, metric="每局收益")
        error = dict(point, metric="每局收益的标准误", value=.83)
        other = dict(point, metric="尾部均值", value=1.5)
        batch = executed(point, error, other)
        body = batch[1]["result"]
        body["initial"] = dict(point, conditions="试算", omitted="刷新成本", next="交叉验证")
        value = initial_value(batch[1])
        for part in ("每局收益 3.125", "标准误 0.83", "刷新成本", "交叉验证"):
            self.assertIn(part, value)
        self.assertNotIn("尾部均值", value)
        self.assertFalse(initial_value(batch[1], previous=[executed(dict(error, value=.79))]))
        body["initial"].update(metric=other["metric"], value=other["value"])
        self.assertNotIn("标准误", initial_value(batch[1]))

    def test_error_requires_matching_unit_metric_conditions_and_undisputed_sample(self):
        c = {"方法": "配对抽样", "样本量": 400, "预算": 7}
        diff = case(1, -0.3, conditions=c, metric="收益差")
        err = dict(diff, metric="收益差的标准误", value=0.45)
        reference = dict(diff, conditions={"方法":"精确枚举", "预算":7}, value=0)
        rows = [executed(diff, err), executed(reference)]
        estimate = case_details(rows).estimate()
        self.assertIn("收益差 -0.3 点", estimate.note)
        self.assertIn("收益差的标准误 0.45 点", estimate.note)
        self.assertIn("精确枚举", estimate.note)
        self.assertIn(estimate.note, comparison_preview(rows))
        for other in (dict(err, value=-1), dict(err, unit="次"), dict(err, metric="胜率标准误"),
                      dict(err, conditions=dict(c, 预算=8)), dict(err, conditions=dict(c, 样本量=200))):
            self.assertIsNone(case_details([executed(diff, other)]).estimate())
        for more in (executed(dict(err, value=.46)), executed(dict(diff, metric="均值标准误")),
                     executed(dict(diff, conditions={"账号":1})), ("run_battle_experiment", {})):
            self.assertIsNone(case_details([*rows, more]).estimate())
        for other in (dict(reference, conditions={"方法":"精确枚举","预算":8}),
                      dict(reference, metric="甲的收益"), dict(reference, unit="次")):
            self.assertIsNone(case_details([rows[0], executed(other)]).estimate().exact)
        unrelated = dict(diff, metric="余额")
        self.assertIsNone(case_details([executed(diff, unrelated, dict(err, metric="标准误"))]).estimate())
        self.assertIsNotNone(case_details([executed(diff, unrelated, err)]).estimate())

    def test_partial_and_final_keep_error_with_the_point_estimate(self):
        c = {"方法": "配对模拟", "种子": 91, "样本量": 500}
        diff = case(1, 0.8, conditions=c, metric="净收益差")
        err = dict(diff, metric="配对标准误", value=1.2541)
        exact = dict(diff, conditions={"方法":"全枚举"}, value=0)
        cases = [executed(case(2, 3), case(3, 6), diff, err, case(4, 9), case(5, 11)), executed(exact)]
        estimate = case_details(cases).estimate()
        self.assertIn(estimate.note, partial_analysis_text("超时", cases))
        q = "哪种更稳？要给误差"
        missing, first = estimate.delivery(q, "右边多了0.8点，选右边更稳。")
        self.assertTrue(first)
        self.assertIn(estimate.note, missing)
        for question, answer in [(q, "配对标准误约1.25点，全枚举相同。"),
                                 (q, "这次抽样有误，结果作废。"), ("只说方向", "选右边。")]:
            self.assertEqual(estimate.delivery(question, answer), ("", False))

    def test_rounding_never_turns_a_near_hit_into_a_guarantee_or_a_tie(self):
        from math import nextafter
        from stronghold.case_details import trial_number
        self.assertEqual(trial_number(100*(1-4/5)), "20")
        for boundary in (1., 100.):
            self.assertLess(float(trial_number(nextafter(boundary, 0))), boundary)
            self.assertEqual(trial_number(boundary), str(int(boundary)))
        for n in (21, 35, 48):
            p = (1 - .5**n) * 100
            row = case(n, p, metric="成功率", unit="%")
            first = executed(row)
            first[1]["result"]["initial"] = dict(row, conditions="试算", omitted="库存", next="查库存")
            details = case_details([first])
            self.assertIn("99.999", initial_value(first[1]))
            self.assertIn("99.999", details.missing_result("成功率是多少？", "按独立抽取试算。"))
            self.assertIn("99.999", details.summary())
            self.assertLess(float(details.table()["rows"][0][-1]), 100)
            self.assertIn("99.999", comparison_preview([executed(row, dict(row, conditions={"次数":1,"方案":"甲"}, value=50))]))
        values = [50 - 1e-10, 50., 50 + 1e-10, 100, 1000001]
        rows = case_details([executed(*(case(i, v) for i,v in enumerate(values)))]).table()["rows"]
        self.assertEqual([float(row[-1]) for row in rows], values)

    def test_single_scenario_can_supply_omitted_values_but_not_choose_a_method(self):
        q = "预算 27 点，能换几张，还剩多少？"
        a = case(1, 4, metric="可换", unit="张")
        b = case(1, 3, metric="剩余")
        details = case_details([executed(a, b)])
        note = details.missing_result(q, "27 点按整张计算。")
        self.assertIn("可换 4 张，剩余 3 点", note)
        for answer in ("能换4张。", "能换四张。", "换算后还有 300 分。", "计算有误。", "已撤回。", ""):
            self.assertFalse(details.missing_result(q, answer), answer)
        for question in ("能换满吗？只说能不能。", "哪个更划算？", "几张？不要列明细。"):
            self.assertFalse(details.missing_result(question, "可以。"))
        for rows in ((a, case(2, 3)), (a, dict(a, value=5)), (a, {"value":1})):
            self.assertFalse(case_details([executed(*rows)]).missing_result(q, "按整张换。"))

    def test_full_sweep_keeps_the_preview_setting_when_comparing_two_methods(self):
        rows = [case(n, n * cost, conditions={"队伍": plan, "人数": n}, metric="开支")
                for plan, cost in [("不含补贴", 18), ("含补贴", 15)] for n in (8, 3, 5, 10)]
        first = executed(rows[2])
        first[1]["result"]["initial"] = dict(rows[2], conditions="估算", omitted="补贴", next="核对")
        preview = initial_value(first[1])
        def compare(batch):
            results = [first, executed(*batch)]
            return initial_comparison(results, case_details(results), preview)
        for batch in (rows, rows[::-1], rows[::2] + rows[1::2]):
            change = compare(batch)
            self.assertEqual((change.initial, change.later), (90, 75))
            self.assertIn("人数 5", change.note)
            self.assertIn("低 15 点", change.note)
            partial = partial_analysis_text("超时", [first, executed(*batch)], initial_preview=preview)
            self.assertIn(change.note, partial)
        for invalid in (rows[:-1], rows + [dict(rows[4], value=999)],
                        [*rows[:4], *[dict(r, unit="件") for r in rows[4:]]],
                        rows + [dict(rows[0], conditions={"队伍": "临时", "人数": 5})]):
            self.assertIsNone(compare(invalid))

    def test_only_a_unique_comparable_reference_between_the_two_values_changes_order(self):
        def timing(route, start, seconds, volume=10):
            return case(0, seconds, conditions={"路线": route, "起步": start, "数量": volume},
                        metric="耗时", unit="秒")
        early, late = timing("甲", "理想", 18), timing("甲", "含等待", 23)
        item = executed(early)
        item[1]["result"]["initial"] = dict(early, conditions="理想", omitted="排队", next="补算")
        def check(*extra):
            results = [item, executed(late, *extra)]
            return initial_comparison(results, case_details(results), initial_value(item[1]))
        other = timing("乙", "固定", 20)
        change = check(other)
        self.assertIn("路线 乙，起步 固定", change.note)
        self.assertIn("介于初算和补算之间", change.note)
        self.assertNotIn("推荐", change.note)
        self.assertEqual(change.delivery("甲只需 18 秒。"), (change.note, True))
        self.assertEqual(change.delivery("甲要 23 秒。"), (change.note, False))
        self.assertEqual(change.delivery("从 18 秒到 23 秒。"), ("", False))
        for extra in [(dict(other, unit="次"),), (dict(other, metric="费用"),),
                      (timing("甲", "固定", 20, 15),), (timing("乙", "固定", 20, 25),),
                      (timing("乙", "固定", 23),), (timing("乙", "固定", 23.7),),
                      (other, timing("丙", "固定", 19))]:
            self.assertFalse(check(*extra).crossed)

    def test_compare_the_actual_initial_row_only_with_one_later_change(self):
        def row(method, value, n=4, unit="%"):
            return case(n, value, conditions={"数量": n, "方法": method}, metric="成功率", unit=unit)
        first = row("近似", 31.25)
        second = row("枚举", 32.12345)
        initial = dict(first, conditions="另一个条件", omitted="库存", next="逐项计算")
        source = executed(first)
        source[1]["result"]["initial"] = initial
        preview = initial_value(source[1])
        def compare(*later, answer="", before=(), shown=preview):
            results = [*before, source, *later]
            item = initial_comparison(results, case_details(results), shown)
            return item.delivery(answer)[0] if item else ""
        note = compare(executed(second))
        self.assertIn("数量 4", note)
        self.assertIn("近似）为 31.25%", note)
        self.assertIn("高 0.87345 个百分点", note)
        self.assertNotIn("另一个条件", note)
        self.assertFalse(compare(executed(second), answer="近似 31.25％，逐项约 32.12%。"))
        self.assertTrue(compare(executed(second), answer="先算得 31.25%。"))
        self.assertTrue(compare(executed(row("枚举", 31.4)), answer="约为 31%。"))
        self.assertIn("两次结果相同", compare(executed(row("枚举", 31.25))))
        for invalid in [executed(second, complete=False), executed(row("枚举", 90, n=5)),
                        executed(row("枚举", 88, unit="点")), executed(row("近似", 32)),
                        executed(second, row("模拟", 60)), executed(second, partial_sources=["未完成"])]:
            self.assertFalse(compare(invalid))
        self.assertFalse(compare(executed(second), before=[executed(second)]))
        self.assertFalse(compare(executed(second), shown="旧试算"))
        self.assertFalse(compare(executed(second), shown=""))

    def test_disputed_cell_identifies_only_the_safe_conditions_and_metric(self):
        good = executed(case(2, 37))
        a, b = executed(case(4, 175)), executed(case(4, 238))
        self.assertFalse(case_details([a, a, good]).dispute)
        self.assertFalse(case_details([a, executed(case(4, 238, unit="件"))]).dispute)
        self.assertFalse(case_details([a, executed(case(4, 238), complete=False)]).dispute)
        self.assertFalse(case_details([a, executed(case(4, 238, conditions={"账号": 4}))]).dispute)
        details = case_details([a, b, good])
        self.assertIn("次数 4，方案 甲", details.dispute)
        self.assertIn("期望收益", details.dispute)
        self.assertFalse(details.initial_disputed)
        self.assertEqual(len(details.rows), 1)
        self.assertNotIn("175", details.summary())
        self.assertNotIn("238", details.summary())

    def test_only_one_complete_later_refinement_can_explain_a_disputed_trial(self):
        one, two = executed(case(4, 18)), executed(case(4, 23))
        def trial(n, v, key="补贴", **extra):
            return case(4, v, conditions={"次数": 4, "方案": "甲", key: n}, **extra)
        x, y = trial(0, 18), trial(5, 23)
        rerun = executed(y, x)
        corrected = case_details([one, two, rerun])
        self.assertFalse(corrected.dispute)
        self.assertIn("补贴", corrected.refinement)
        self.assertIn(corrected.refinement, corrected.table()["note"])
        self.assertEqual([r[2] for r in corrected.rows], [23, 18])
        self.assertIn("补贴", corrected.numeric_keys)
        self.assertTrue(plots(corrected, limit=1, max_series=3)[0])
        split = case_details([one, two, executed(y), executed(x)])
        self.assertEqual(split, corrected)
        for before, after in [
            ([rerun, one, two], []), ([one, two], [executed(x)]),
            ([one, executed(x), two], [executed(y)]),
            ([one, two], [executed(x), executed(trial(5, 23, key="手续费"))]),
            ([one, two], [executed(x, trial(5, 23, unit="件"))]),
            ([one, two], [executed(x, trial(5, 22.999999))]),
            ([one, two], [executed(x, trial(5, 23, key="赠品"))]),
            ([one, two], [executed(x, y, complete=False)]),
            ([one, two], [executed(x, y, partial_sources=["未测"])]),
            ([one, two], [rerun, executed(trial(5, 27))]),
            ([one, two], [rerun, one]),
            ([one, two], [rerun, executed(trial(0,18,key="手续费"),trial(1,23,key="手续费"))]),
        ]:
            details = case_details(before + after)
            self.assertTrue(details.dispute, (before, after))
            self.assertFalse(details.refinement)
        other = case_details([one, two, executed(case(7, 18),case(7, 23)), rerun])
        self.assertIn("次数 7", other.dispute)
        self.assertIn("补贴", other.refinement)

    def test_single_reversal_only_compares_paired_observations_in_axis_order(self):
        rows = [case(x, x * rate + fee, conditions={"路线": route, "货量": x, "天气": "晴"},
                     metric="运输开支", unit="点")
                for route, rate, fee in (("直达", 3, 0), ("换乘", 1, 10)) for x in (11, 2, 8, 4)]
        details = case_details([executed(*rows)])
        note, sample = details.reversal()
        self.assertEqual(note, "货量 4 时，直达比换乘低 2 点。货量 8 时，直达比换乘高 6 点。")
        self.assertEqual([r[2] for r in sample], [12, 14, 24, 18])
        self.assertIn(note, details.summary())
        self.assertNotIn("货量 11", details.summary())
        chart, = plots(details, limit=1, max_series=2)[0]
        self.assertIn(note, chart.note)
        self.assertIn("天气 晴", chart.note)
        self.assertNotIn("货量 5", chart.note)
        self.assertEqual(len(details.table()["rows"]), 8)

    def test_paired_metrics_keep_separate_units_and_chart_notes_at_timeout(self):
        rows = [case(x, y, conditions={"天气": "雨", "里程": x, "线路": route}, metric=metric, unit=unit)
                for x in (9, 3, 7)
                for route, fee, risk in (("直达", 4*x, x+3), ("换乘", x+12, 3))
                for metric, unit, y in (("车费", "元", fee), ("延误率", "%", risk))]
        results = [executed(*rows)]
        details = case_details(results)
        self.assertIsNone(details.reversal())
        for text in (details.summary(), comparison_preview(results), partial_analysis_text("待整理", results)):
            for phrase in ("天气 雨", "车费", "里程 3 时，直达比换乘低 3 元",
                           "里程 7 时，直达比换乘高 9 元", "延误率", "3 至 9 个百分点"):
                self.assertIn(phrase, text)
        a, b = plots(details, limit=2, max_series=2)[0]
        self.assertIn("低 3 元", a.note)
        self.assertNotIn("低 3 元", b.note)
        table = details.table()
        self.assertEqual(table["headers"], ["天气", "里程", "线路", "车费（元）", "延误率（%）"])
        self.assertEqual(len(table["rows"]) * 2, len(rows))
        self.assertIn(["雨", "7", "直达", "28", "10"], table["rows"])
        for changed in (rows[:-1], rows[2:], [*rows, dict(rows[0], value=-1)], [*rows, {}],
                        [dict(row, metric="车费") for row in rows],
                        [dict(r, conditions=dict(r["conditions"], 天气="晴")) if r["unit"] == "%" else r for r in rows]):
            self.assertFalse(case_details([executed(*changed)]).metric_summary())

    def test_a_claim_about_every_point_needs_a_counterexample_on_the_same_metric(self):
        rows = [case(x, y, conditions={"风力": x, "选择": name}, metric=metric, unit=unit)
                for x in (3, 6, 2)
                for name, fee, chance in (("拼船", 3*x, 70), ("包船", 14, 90))
                for metric, unit, y in (("票价", "元", fee), ("准点率", "%", chance))]
        details = case_details([executed(*rows)])
        for claim, point in (("拼船的票价每一档都更低。", "风力 6"),
                             ("包船每档票价都比拼船低。", "风力 2"),
                             ("拼船的准点率各档都更高。", "70%")):
            self.assertIn(point, details.direction_conflict(claim))
        for text in ("小于4级时拼船的票价每一档都更低。", "包船的准点率各档都更高。",
                     "拼船的票价未必每档都更低。", "拼船的票价每一档都更低，这种说法不对。",
                     "拼船的票价每一档都更高吗？", "拼船每档都更高。", "包船的准点率有时更低。"):
            self.assertFalse(details.direction_conflict(text), text)
        for invalid in (rows[:-2], rows + [dict(rows[0], value=-35)], rows + [{}]):
            self.assertFalse(case_details([executed(*invalid)]).direction_conflict("拼船的票价每档都更低。"))

    def test_reversal_withholds_incomplete_ambiguous_or_inconsistent_measurements(self):
        rows = [case(n, y, conditions={"批数": n, "方式": plan}, metric="命中率", unit="%")
                for plan, ys in (("甲", [1, 2, 3, 4]), ("乙", [2, 2.01, 2.99, 3.5]))
                for n, y in enumerate(ys)]
        self.assertIn("甲比乙高 0.01 个百分点", case_details([executed(*rows)]).summary())
        for invalid in (rows[:-1], rows + [dict(rows[0], value=5)], rows + [{}],
                        [dict(rows[0], unit="点"), *rows[1:]], [dict(rows[0], metric="命中"), *rows[1:]],
                        *([dict(rows[0], value=value), *rows[1:]] for value in (2, 2.0000001, 3)),
                        rows + [case(8, 4, conditions={"批数": 8, "方式": "丙"})]):
            self.assertIsNone(case_details([executed(*invalid)]).reversal())
        numbered = executed(*(dict(r, conditions={"批数": i % 4, "人数": 1 + i // 4})
                              for i, r in enumerate(rows)))
        self.assertIsNone(case_details([numbered]).reversal())
        numbered[1]["result"]["x_axis"] = "批数"
        self.assertIn("人数 1比人数 2", case_details([numbered]).summary())

    def test_equivalent_numeric_settings_do_not_form_a_comparison_or_hide_a_dispute(self):
        for a, b in [(4, 12/3), (0, -0.0)]:
            one = executed(case(a, 2))
            rows = [one, executed(case(b, 2))]
            self.assertEqual(len(case_details(rows).rows), 1)
            self.assertFalse(comparison_preview(rows))
            rows = [one, executed(case(b, 3))]
            self.assertFalse(case_details(rows).rows)
            self.assertIn("同一条件", case_details(rows).notice)
            self.assertFalse(comparison_preview(rows))
        small = case_details([executed(case(4, 2), case(4.000001, 3))])
        self.assertEqual([row[0]["次数"] for row in small.rows], ["4", "4.000001"])
        fig, = plots(small, limit=1, max_series=1)[0]
        self.assertEqual(fig.series[0].points, ((4, 2), (4.000001, 3)))

    def test_preview_pairs_one_setting_and_does_not_supersede_explicit_estimates(self):
        rows = [case(n, n // cost, conditions={"预算": n, "方案": plan}, metric="兑换数量", unit="件")
                for plan, cost in (("单买", 3), ("组队", 2)) for n in (8, 10)]
        result = executed(*rows)
        preview = comparison_preview([result])
        for value in ("预算 8", "兑换数量", "单买 为 2件", "组队 为 4件"):
            self.assertIn(value, preview)
        for invalid in ([result, executed(dict(rows[0], value=6))], [executed(rows[0], rows[3])],
                        [executed(rows[0], dict(rows[2], unit="点"))], [executed(*rows, partial_sources=["漏测"])],
                        [result, ("run_battle_experiment", {})], [executed(*rows, complete=False)],
                        [executed(*rows, error="失败")], [executed(*rows, execution="other")],
                        [executed(rows[0], dict(rows[2], conditions={"账号": 2}))]):
            self.assertFalse(comparison_preview(invalid))
        result[1]["result"]["initial"] = {"value": -1}
        self.assertFalse(comparison_preview([result]))

    def test_player_axis_overrides_program_hint_only_for_an_exact_numeric_field(self):
        result = executed(*(case(n, n // price, conditions={"兑换次数": n, "次数": price, "模式": "合成"})
                            for price in [2, 3] for n in [3, 6, 9]))
        details = case_details([result])
        for q in ("横轴用兑换次数，画张图", "画图，以兑换次数为横坐标", "请把兑换次数设为横轴",
                  "Ｘ轴：兑换次数", "画一张以兑换次数为横轴的图", "用“兑换次数”作横轴"):
            with self.subTest(q=q):
                with capture_charts() as charts:
                    update_case_charts([result], question=q)
                    self.assertEqual([c.x_label for c in charts], ["兑换次数"])
                    self.assertEqual([s.label for s in charts[0].series], ["次数 2", "次数 3"])
        self.assertFalse(plots(details, limit=3, max_series=4)[0])
        result[1]["result"]["x_axis"] = "次数"
        with capture_charts() as charts:
            update_case_charts([result], question="兑换次数作横轴，画一张图")
            self.assertEqual(charts[0].x_label, "兑换次数")
            for q in ("以模式为横轴", "横轴用未计算的次数", "横轴用次数，横轴用兑换次数"):
                self.assertIn("指定横轴", update_case_charts([result], question=q))
                self.assertFalse(charts)
            update_case_charts([result], question="给个折线图")
            self.assertEqual(charts[0].x_label, "次数")

    def test_requested_figures_keep_metrics_apart_and_align_missing_samples(self):
        rows = [case(cost, cost * price, metric=metric, unit=unit,
                     conditions={"策略": choice, "总钱数": cost, "单价": price, "模式": "试算"})
                for metric, unit in (("购买量", "件"), ("余量", "点"))
                for price, choice in ((3, "甲"), (4, "乙"))
                for cost in (5, 3, 4) if (choice, cost) != ("乙", 4)]
        result = executed(*rows)
        self.assertFalse(plots(case_details([result]), limit=3, max_series=4)[0])
        result[1]["result"]["x_axis"] = "总钱数"
        with capture_charts() as charts:
            self.assertIn("已按试算表生成", update_case_charts([result, result]))
            self.assertEqual(len(charts), 2)
            self.assertEqual([c.y_label for c in charts], ["购买量（件）", "余量（点）"])
            for chart in charts:
                self.assertEqual(chart.x_label, "总钱数")
                self.assertIn("模式 试算", chart.note)
                self.assertIn("策略 甲", chart.series[0].label)
                self.assertIn("单价 4", chart.series[1].label)
                self.assertEqual(chart.series[0].points, ((3, 9), (4, 12), (5, 15)))
                self.assertEqual(chart.series[1].points, ((3, 12), (4, None), (5, 20)))

    def test_close_lines_disclose_the_scale_and_keep_every_point(self):
        def generate(values, question="画曲线"):
            rows = [case(x, y, conditions={"档数": x, "补给": name}) for name, ys in zip(("甲", "乙"), values)
                    for x, y in enumerate(ys) if y is not None]
            chart, = plots(case_details([executed(*rows)]), limit=1, max_series=2, question=question)[0]
            return chart

        values = ((9700, 9440, 9380, 9100), (9400, 9400, 9400, 9400))
        focused = generate(values)
        self.assertIn("纵轴局部放大", focused.note)
        self.assertIn("未从零开始", focused.note)
        lo, hi = focused.y_limits
        self.assertTrue(0 < lo < 9100 and hi > 9700)
        self.assertGreaterEqual(hi - lo, 970)
        for query in ("纵轴从0开始", "两图同一刻度", "Y轴别放大"):
            full = generate(values, query)
            self.assertIsNone(full.y_limits)
            self.assertNotIn("局部放大", full.note)
            self.assertEqual(full.series, focused.series)
        self.assertIsNone(generate(((0, 1), (2, 2))).y_limits)
        self.assertIsNone(generate(((300, 300), (300, 300))).y_limits)
        gap = generate(((100, None, 107), (105, 112, 103)))
        self.assertIsNone(gap.series[0].points[1][1])

    def test_late_conflict_or_a_battle_removes_the_prior_case_figure(self):
        good = executed(case(1, 0), case(2, 4))
        with capture_charts() as charts:
            update_case_charts([good])
            self.assertEqual(len(current_case_charts()), 1)
            self.assertEqual(charts[0].series[0].points[0], (1, 0))
            self.assertIn("冲突", update_case_charts([good, executed(case(2, 7))]))
            self.assertFalse(charts)
            update_case_charts([good])
            update_case_charts([good, ("run_battle_experiment", {"error": "未通过"})])
            self.assertFalse(charts)

    def test_no_chart_for_invalid_axes_private_fields_or_truncated_series(self):
        for result in (executed(case("1", 10), case("2", 12)), executed(case(True, 3), case(False, 7)),
                       executed(case(1, 10), case(2, 1e17)), executed(case(1, 7), case(2, 9, metric="账号")),
                       executed(case(1, 10), case(2, 12, conditions={"起始": 2})),
                       executed(case(1, 10), case(2, 12), partial_sources=["未测"]),
                       executed(*(case(n, n) for n in range(129))),
                       executed(*(case(n, n, conditions={"次数": n, "组别": k})
                                  for k in "甲乙丙丁戊" for n in (1, 2)))):
            with self.subTest(result=str(result)[:100]):
                self.assertFalse(plots(case_details([result]), limit=3, max_series=4)[0])
        bad = executed(case(1, 10), case(2, 12))
        bad[1]["result"]["x_axis"] = {"path": "/private"}
        self.assertFalse(plots(case_details([bad]), limit=3, max_series=4)[0])

    def test_appendix_and_text_keep_distinct_conditions_even_for_equal_values(self):
        results = [executed(case(1, 0), case(2, 0)), executed(case(2, 0), case(3, -1.25))]
        with capture_report(True) as report:
            record_case_details(results)
        table = report.components[TABLE_ID]
        self.assertEqual(table["headers"], ["次数", "方案", "期望收益（点）"])
        self.assertEqual(table["rows"], [["1", "甲", "0"], ["2", "甲", "0"], ["3", "甲", "-1.25"]])
        sections = compose_report(report, "测试", "看条件", [])[2]
        self.assertNotIn(table, report_sections(sections, False))
        self.assertIn(table, report_sections(sections, True))
        self.assertNotIn("-1.25", text_report(report, "看条件"))
        self.assertIn("-1.25", text_report(report, "看条件", details=True))
        text = partial_analysis_text("未完成", results)
        self.assertIn("次数 1", text)
        self.assertIn("次数 2", text)
        self.assertIn("-1.25 点", text)

    def test_different_units_and_disputed_retries_do_not_overwrite_each_other(self):
        results = [executed(case(1, 32), case(2, 64), case(2, 5, metric="触发数", unit="次/场")),
                   executed(case(1, 45, conditions={"方案": "甲", "次数": 1}))]
        table = case_details(results).table()
        self.assertEqual(table["rows"], [["次数 2，方案 甲", "期望收益", "64", "点"],
                                         ["次数 2，方案 甲", "触发数", "5", "次/场"]])
        self.assertIn("不同结果", table["note"])
        text = partial_analysis_text("未完成", results)
        for value in ("32", "45"):
            self.assertNotIn(value, text)

    def test_untrusted_fields_and_failed_experiments_cannot_publish_numbers(self):
        bad = [case(1, 773, conditions={}), case(2, True), case(3, float("inf")),
               case(4, 773, unit=""), case(5, 773, metric="[CQ:at,qq=all]"),
               case(6, 773, conditions={"group_id": 123}), case(7, 773, conditions={"来源": "/data/local"}),
               case(8, 773, conditions={"配置": {"key": "secret"}}), case(9, 773, unit="sk-fakefakefake")]
        invalid = [executed(*bad), executed(case(1, 773), error="错误"),
                   executed(case(2, 773), complete=False), executed(case(3, 773), partial_sources=["未测"])]
        self.assertFalse(case_details(invalid).rows)
        self.assertNotIn("773", partial_analysis_text("未完成", invalid))
        for changes in ({"execution": "other"}, {"execution": None}):
            self.assertFalse(case_details([executed(case(1, 773), **changes)]).rows)
        active = [executed(case(1, 773), case(2, 774))]
        rejected = ("run_battle_experiment", {"complete": True, "_partial_verified": False})
        with capture_report(True) as report:
            record_case_details(active + [rejected])
        self.assertNotIn(TABLE_ID, report.components)
        self.assertNotIn("773", partial_analysis_text("未完成", active + [rejected]))
        self.assertNotIn("773", partial_analysis_text("未完成", active, include_damage_values=False))

    def test_large_table_has_an_explicit_bound_and_a_simple_answer_stays_simple(self):
        with capture_report(True) as report:
            record_case_details([executed(case(1, 4))])
            self.assertFalse(report.components)
            record_case_details([executed(*(case(n, n / 8) for n in range(140)))])
        self.assertEqual(len(report.components[TABLE_ID]["rows"]), 128)
        self.assertIn("140", report.components[TABLE_ID]["note"])
        rest, = report.components[TABLE_ID]["more_pages"]
        self.assertEqual([int(row[0]) for row in rest["rows"]], list(range(128, 140)))
        self.assertIn("129–140", rest["note"])

    def test_all_pages_apply_sanitizing_and_dispute_filters_before_splitting(self):
        rows = [case(i, i, conditions={"序号":i, "对象":"分组"*18, "方法":"试算"*18}) for i in range(310)]
        more = [dict(rows[170], value=45), case(1, 999, conditions={"账号":1131})]
        table = case_details([executed(*rows), executed(*more)]).table()
        pages = [table, *table["more_pages"]]
        self.assertGreater(len(pages), 4)
        actual = []
        for page in pages:
            self.assertLessEqual(len(page["rows"]), 128)
            self.assertLessEqual(sum(len(" / ".join(r)) + 1 for r in page["rows"]), 4800)
            self.assertIn("暂不列入", page["note"])
            self.assertIn("无法安全展示", page["note"])
            actual.extend(int(row[0]) for row in page["rows"])
        self.assertEqual(actual, [i for i in range(310) if i != 170])

    def test_metric_columns_join_by_inputs_and_preserve_whole_observations_across_pages(self):
        rows = [case(n, n*scale, conditions={"层数": n, "阶段": "开场"} if scale != 2 else {"阶段":"开场", "层数":n},
                     metric=metric, unit=u)
                for metric, u, scale in (("扣血", "点", 1), ("攻速", "点", 2), ("持续", "秒", 3))
                for n in (range(100) if scale != 2 else reversed(range(100)))]
        table = case_details([executed(*rows)]).table()
        pages = [table, *table["more_pages"]]
        self.assertEqual(len(pages), 3)
        self.assertIn("253–300", pages[-1]["note"])
        self.assertEqual([r for page in pages for r in page["rows"]],
                         [[str(n), "开场", str(n), str(2*n), str(3*n)] for n in range(100)])
        for unaligned in (rows[:-1], rows + [dict(rows[1], value=-1)], rows + [{}],
                          [dict(row, metric="扣血") if row["unit"] == "秒" else row for row in rows]):
            details = case_details([executed(*unaligned)])
            self.assertFalse(details.aligned_metrics())
            self.assertEqual(details.table()["headers"], ["试算条件", "指标", "结果", "单位"])


class CalculationInGroup(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    @patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": ""})
    async def test_per_hit_python_repair_survives_group_restart_and_page_changes(self):
        from pathlib import Path
        from stronghold.battle_engine import BattleEngine
        from tests.test_damage_goal import route

        question = ("固定靶0防，单次分两段，第一段物理20万，第二段真伤13.5万，每层加基础值的25%。"
                    "0、2层分别算开启和关闭30万限伤的每段实伤和合计。")
        code = """rows=[]
for x in (0, 2):
    for enabled in (False, True):
        for i, base in ((1, 200000), (2, 135000)):
            c=dict(label='第'+str(i)+'段',attack=base,layers=x,hit_limit=enabled)
            raw=base*(4+x)//4
            hp=0 if enabled and raw>=300000 else raw
            rows.append(dict(conditions=c,metric='hit',unit='伤害',value=hp))
result=dict(cases=rows)"""
        model = TracingProvider([
            call("calculate_python", code=code.replace(">=", ">")), reply("达到30万也能扣血。"),
            call("calculate_python", code=code), reply("2层时第一段恰好被取消。"),
        ])
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            route("battle", compare=True, objectives=["battle_damage"])]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True, battle_engine=BattleEngine(Path("."), Path("node")))
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post("/ask " + question)
            self.assertIn("2层时第一段恰好被取消", self.last())
            self.assertNotIn("达到30万也能扣血", self.last())
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            for page, expected in [(1, "第1段 / 2 / 300,000 / 0"), (2, "开启限伤 / 2 / 202,500"),
                                   (1, "第2段 / 2 / 202,500 / 202,500")]:
                await self.post(f"/appendix -task T1 -v 1 -p {page}", user=durable.MEMBER + 1)
                self.assertIn(expected, self.last())
                self.assertNotIn("第1段 / 2 / 300,000 / 300,000", self.last())
        self.assertEqual(len(model.requests), 4)

    async def test_timeout_keeps_the_original_limit_state_separate_from_the_repair(self):
        from pathlib import Path
        from stronghold import static_hits
        from stronghold.battle_engine import BattleEngine
        from tests.test_damage_goal import route, scan

        args = dict(defense=22000, cases=[dict(label="单段物理", kind="physical", attack=321999)])
        results = [(static_hits.NAME, static_hits.calculate(**args, hit_limit=v)) for v in (True, False)]
        text = partial_analysis_text("待整理", results)
        self.assertIn("开启限伤", text)
        self.assertIn("关闭限伤", text)
        self.assertEqual(text.count("299,999"), 2)
        model = TracingProvider([scan(**args, hit_limit=False), TimeoutError(),
                                 scan(**args, hit_limit=True), reply("两组均为299999。")])
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            route("battle", compare=True, objectives=["battle_damage"])] * 2))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), router=router, public_search=False, group_memory=self.db,
                        require_numeric_workflow=True, battle_engine=BattleEngine(Path("."), Path("node")))
        async with self.service(bot.answer, research=True, memory=bot, render_images=True):
            await self.post("/ask 面板321999打22000防御，单段物理开和关30万限伤，分别实际扣血多少？")
            self.assertEqual(self.store.get(1).stage, "partial")
            self.assertIn("尚未核实开启限伤", self.last())
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            with patch.object(static_hits, "calculate", wraps=static_hits.calculate) as calculate:
                await self.post("/resume -task T1")
                self.assertEqual(calculate.call_count, 1)
            self.assertEqual(self.store.get(1).stage, "complete")
            with patch("stronghold.qq._render_reply", side_effect=ValueError("模拟排版失败")):
                for version in (1, 2, 1):
                    await self.post(f"/appendix -task T1 -v {version}", user=durable.MEMBER+1)
                    self.assertIn("299,999", self.last())
                    self.assertEqual("原题未完成" in self.last(), version == 1)
                    self.assertEqual("单段物理（限伤）" in self.last(), version == 2)
        self.assertEqual(len(model.requests), 4)

    # This mock bridge expects an inline PDF even if another module loaded the deployment settings.
    @patch.dict("os.environ", {"LUCKYLILLIA_CONTAINER_IMAGE": ""})
    async def test_appendix_text_fallback_requires_definite_failure_and_only_sends_requested_rows(self):
        durable.DurableQQTest.pdf_bridge(self, [1, None, 0])
        code = """result=dict(cases=[dict(conditions={'预算':n},metric='剩余',value=n%7,unit='点')
                                     for n in range(1,264)])"""
        draft = json.dumps(dict(title="兑换", completion="answered", conclusion="263点剩4点。", blocks=[]),
                           ensure_ascii=False)
        model = TracingProvider([call("calculate_python", code=code), reply(draft)])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, router=router, public_search=False,
                        group_memory=self.db, require_numeric_workflow=True)
        image = durable._ReplyImages([b"preview"])
        pdf = durable._ReplyImages([], b"%PDF-example")
        command = "/appendix -task T1 -v 1 -p 2"
        with patch("stronghold.qq._render_reply", side_effect=[image, ValueError("排版失败"), pdf, pdf, pdf]):
            async with self.service(bot.answer, research=True, memory=bot, render_images=True):
                await self.post("/ask 卫戍协议假设每7点换一张，列出1到263点的余额。")
                for _ in range(2):
                    await self.post(command, user=durable.MEMBER+1)
                    for field in ("试算第 2/3 份", "仅列试算表", "129 / 3", "256 / 4", "-p 3"):
                        self.assertIn(field, self.last())
                    self.assertNotIn("128 / 2", self.last())
                    self.assertNotIn("257 / 5", self.last())
                count = len(self.sent)
                await self.post(command, user=durable.MEMBER+1)
                self.assertIn("未确认送达", self.last())
                self.assertNotIn("129 / 3", self.last())
                await self.post(command, user=durable.MEMBER+1)
                self.assertEqual(len(self.sent), count+1)
        self.assertEqual(len(self.uploads), 3)
        self.assertEqual(len(model.requests), 2)

    async def test_later_page_by_reply_uses_the_quoted_edition_after_resume(self):
        code = """result=dict(cases=[dict(conditions={'单价':i},metric='可兑换',value=990//i,unit='张') for i in range(1,133)])"""
        extra = """result=dict(cases=[dict(conditions={'单价':133},metric='可兑换',value=990//133,unit='张')])"""
        model = TracingProvider([call("calculate_python", code=code), TimeoutError(),
                                 call("calculate_python", code=extra), reply("单价133点时能换7张。")])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"])]*2))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, router=router, public_search=False,
                        group_memory=self.db, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post("/ask 卫戍协议假设预算990，单价从1到133分别能换几张？")
            old = 100 + len(self.sent)
            self.assertIn("-p 2", self.last())
            await self.post("/resume -task T1")
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post("/appendix -p 2", user=durable.MEMBER+1, quote=old)
            for part in ("第 1 版", "部分试算", "第 2/2 份", "129–132", "132 / 7"):
                self.assertIn(part, self.last())
            self.assertNotIn("133 / 7", self.last())
            await self.post("/appendix -task T1 -v 2 -p 2", user=durable.MEMBER+1)
            self.assertIn("133 / 7", self.last())
            self.assertNotIn("128 / 7", self.last())
            await self.post("/appendix -task T1 -v 1 -p 3", user=durable.MEMBER+1)
            self.assertIn("没有第 3 份", self.last())
            await self.post("/appendix -task T1 -v 1", user=durable.MEMBER+1)
            self.assertIn("/appendix -task T1 -v 1 -p 2", self.last())
            self.assertNotIn("132 / 7", self.last())
            appendix = 100 + len(self.sent)
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post("/appendix -p 2", user=durable.MEMBER+2, quote=appendix)
            self.assertIn("第 1 版", self.last())
            self.assertIn("132 / 7", self.last())
            self.assertNotIn("133 / 7", self.last())
            await self.post("/appendix -v 2 -p 2", user=durable.MEMBER+2, quote=appendix)
            self.assertIn("133 / 7", self.last())
        self.assertEqual(len(model.requests), 4)

    async def test_report_and_read_only_appendix_keep_the_sample_and_exact_check(self):
        sample = """d=[1,0,0,0]
c={'方法':'抽样','样本量':len(d)}
avg=sum(d)/len(d)
se=(sum((x-avg)**2 for x in d)/(len(d)-1)/len(d))**.5
result=dict(cases=[dict(conditions=c,metric=k,value=v,unit='点') for k,v in [('差值',avg),('标准误',se)]])"""
        exact = """d=[-1,1,0,0]
result=dict(cases=[dict(conditions={'方法':'精确枚举'},metric='差值',value=sum(d)/len(d),unit='点')])"""
        draft = json.dumps(dict(title="比较返还", completion="answered", conclusion="选甲更稳。", blocks=[]),
                           ensure_ascii=False)
        model = TracingProvider([call("calculate_python", code=sample), call("calculate_python", code=exact), reply(draft)])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, router=router, public_search=False,
                        group_memory=self.db, require_numeric_workflow=True)
        with patch("stronghold.qq._render_reply", return_value=durable._ReplyImages([b"img"])):
            async with self.service(bot.answer, research=True, memory=bot, render_images=True):
                await self.post("/ask 卫戍协议同价返还，四个等可能结果分别差-1、1、0、0点。抽四次给标准误，再枚举。")
                snap = self.store.report(self.store.get(1))["snapshot"]
                report, _ = load_report(snap["report"])
                for text in ("差值 0.25 点", "标准误 0.25 点", "精确枚举", "差值 0 点"):
                    self.assertIn(text, report.conclusion)
                self.assertIn("待核对的判断", snap["answer"])
                self.assertEqual(len(report.components[TABLE_ID]["rows"]), 3)
                await self.post("/appendix -task T1 -v 1", user=durable.MEMBER + 1)
                self.assertEqual(len(model.requests), 3)

    async def test_short_trial_visible_without_a_separate_table_or_an_extra_call(self):
        code = "result=dict(cases=[dict(conditions={'本金':31,'单价':7},metric='可换数量',value=31//7,unit='张')])"
        query = "/ask 卫戍协议假定手里31点，7点换一张券，最多换几张？"
        model = TracingProvider([call("calculate_python", code=code), reply("用31点除以7点，舍去余数。")])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, router=router, public_search=False,
                        group_memory=self.db, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post(query)
            brief = self.last()
            self.assertIn("可换数量 4 张", brief)
            self.assertNotIn("/appendix", brief)
            await self.post("/appendix -task T1 -v 1")
            self.assertIn("第 1 版没有单独保存", self.last())
            self.assertNotIn("已包含", self.last())
            await self.post("/resend -task T1")
            self.assertEqual(brief, self.last())
        self.assertEqual(len(model.requests), 2)

    async def test_report_uses_visible_numbers_and_honors_an_alternative_method(self):
        code = """result=dict(cases=[dict(conditions={'轮数':5,'单轮':'20%'},metric='成功率',
                          value=100*(1-.8**5),unit='%')])"""
        def draft(**fields):
            data = dict(title="五轮成功率", conclusion="可以从全部失败的概率倒推。", completion="answered",
                        blocks=[{"id":"sample-7","note":"假设每轮独立。"}])
            return reply(json.dumps(dict(data, **fields), ensure_ascii=False))
        ask = "/ask 卫戍协议假设每轮独立，单轮成功率20%，5轮至少成功一次的概率是多少？"
        program = call("calculate_python", code=code)
        model = TracingProvider([program, draft(), program, draft(alternative="按另一组独立推导作答。")])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"])]*2))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, router=router, public_search=False,
                        group_memory=self.db, require_numeric_workflow=True)
        with patch("stronghold.qq._render_reply", return_value=durable._ReplyImages([b"img"])):
            async with self.service(bot.answer, research=True, memory=bot, render_images=True):
                await self.post(ask)
                await self.post(ask)
        first, second = [self.store.report(self.store.get(n))["snapshot"] for n in (1,2)]
        self.assertIn("成功率 67.232%", load_report(first["report"])[0].conclusion)
        self.assertNotIn("67.232", second["answer"])
        self.assertEqual(len(model.requests), 4)

    async def test_short_shop_answer_retains_the_original_observations_for_another_member(self):
        from stronghold.shop_probability import SHOP_NAME
        model = TracingProvider([
            call(SHOP_NAME, operator="空弦", level=4, rows=30, banned_covenants=[],
                 missed_by_level={"3": 11, "4": 5}),
            reply("3本11排、4本5排没见空弦，按满库存、禁用未知，在4本再看30排至少一张的概率为39.59%。")])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["shop"])]))
        self.addAsyncCleanup(router.aclose)
        store = SampleStore()
        store.operator_names = lambda: ["空弦"]
        bot = Assistant(model, store, router=router, group_memory=self.db,
                        require_numeric_workflow=True, public_search=False)
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post("/ask 三本前十一排没见空弦，升四本刷五排没出，再看三十排至少一张概率？")
            brief = self.last()
            self.assertEqual(brief.count("39.59%"), 1, brief)
            self.assertIn("/appendix -task T1 -v 1", brief)
            self.assertNotIn("留池概率", brief)
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post("/appendix -task T1 -v 1", user=durable.MEMBER+1)
            for label in ("3 本 11 排、4 本 5 排", "留池概率", "39.59%", "95.89%", "未重新计算"):
                self.assertIn(label, self.last())
            await self.post("/resend -task T1")
            self.assertEqual(brief, self.last())
        self.assertEqual(len(model.requests), 2)

    async def test_direct_synthesis_preserves_a_measured_change_and_the_original_table(self):
        first = """r = dict(conditions={'方案':'甲','条件':'原价'}, metric='消耗',value=37,unit='点')
result = dict(cases=[r],initial=dict(r,conditions='原价',omitted='折扣',next='算一次折后价格'))"""
        second = """result = dict(cases=[dict(conditions={'方案':p,'条件':c},metric='消耗',unit='点',value=v)
for p,c,v in [('甲','折后',27),('乙','固定',30)]])"""
        model = TracingProvider([call("calculate_python", code=first), call("calculate_python", code=second),
                                 call("choose_paths", paths=["direct"]), reply("选甲，折后只花 27 点。")])
        route = response(paths=["calculation"], depth="深入研究")
        router = TopicRouter(mode="model", model_primary=TracingProvider([route]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post("/ask 卫戍协议假定甲原价37点能减10点，乙固定30点。考虑折扣后哪个省？")
            payload = json.loads(model.requests[-1]["history"][0]["content"])
            self.assertIn("比初算低 10 点", payload["试算核对"])
            self.assertFalse(model.requests[-1]["tools"])
            self.assertIn("介于初算和补算之间", self.last())
            self.assertIn("/appendix -task T1 -v 1", self.last())
            await self.post("/appendix -task T1 -v 1")
            for row in ("甲 / 原价 / 37", "甲 / 折后 / 27", "乙 / 固定 / 30"):
                self.assertIn(row, self.last())
        self.assertEqual(len(model.requests), 4)

    async def test_disputed_initial_is_flagged_before_delivery_without_an_extra_request(self):
        first = """r = dict(conditions={'玩法':'换购','预算':20},metric='可换数量',unit='个',value=5)
result = dict(cases=[r],initial=dict(r,conditions='预算20',omitted='手续费',next='再算含手续费的一份'))"""
        second = """result = dict(cases=[dict(conditions={'玩法':k,'预算':20},metric='可换数量',unit='个',value=v)
for k,v in [('换购',4),('直购',3)]])"""
        model = TracingProvider([call("calculate_python", code=first), call("calculate_python", code=second),
                                 reply("换购可以换五个。")])
        route = response(paths=["calculation"], depth="深入研究")
        router = TopicRouter(mode="model", model_primary=TracingProvider([route]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot, render_images=False):
            await self.post("/ask 卫戍协议里假设有 20 点，比较换购和直购能换几个，要考虑手续费。")
            self.assertIn("试算核对", model.requests[2]["history"][-1]["output"])
            text = self.last()
            self.assertLess(text.index("试算待核对"), text.index("换购可以换五个"))
            self.assertIn("/appendix -task T1 -v 1", text)
            await self.post("/appendix -task T1 -v 1")
            self.assertIn("直购 / 20 / 3", self.last())
            self.assertIn("同一条件", self.last())
            self.assertNotIn("换购 / 20", self.last())
        self.assertEqual(len(model.requests), 3)

    async def check_plain_archive(self, fail):
        program = """result={'cases':[dict(conditions={'预算':n,'规则':'固定库存每次等概率抽取一项不含额外奖励'},
                   metric='可换次数',value=n//4,unit='次') for n in range(1,121)]}"""
        final = reply("每四点换一次，预算 120 点可以换 30 次。")
        model = TracingProvider([call("calculate_python", code=program), TimeoutError() if fail else final, final])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"])]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True)
        with patch("stronghold.qq._render_reply") as render:
            async with self.service(bot.answer, research=True, memory=bot, render_images=False):
                await self.post("/ask 卫戍协议假定每次兑换用4点，预算1到120点各能换几次？")
                brief = self.last()
                self.assertIn("/appendix -task T1 -v 1", brief)
                self.assertNotIn("预算 / 规则", brief)
                saved = self.store.report(self.store.get(1))
                self.assertEqual(saved["snapshot"]["partial_details"], fail)
                self.assertTrue(saved["snapshot"]["plain_details"])
            calls = len(model.requests)
            async with self.service(bot.answer, research=True, memory=bot, render_images=False):
                with patch("stronghold.assistant.calculate_python", side_effect=AssertionError("无需重算")):
                    start = len(self.sent)
                    await self.post("/appendix -task T1 -v 1", user=durable.MEMBER+1)
                    pages = [msg[0]["data"]["text"] for msg in self.sent[start:]]
                    self.assertGreater(len(pages), 1)
                    for i, page in enumerate(pages, 1):
                        self.assertIn(f"{i}/{len(pages)}", page)
                        self.assertIn("预算 / 规则 / 可换次数（次）", page)
                        self.assertEqual("原题未完成" in page, fail)
                        self.assertLessEqual(len(page), 3000)
                    full = "".join(pages)
                    for n in range(1,121):
                        self.assertIn(f"\n{n} / 固定库存每次等概率抽取一项不含额外奖励 / {n//4}\n", full)
                    await self.post("/resend -task T1")
                    self.assertEqual(self.last(), brief)
                self.assertEqual(len(model.requests), calls)
            render.assert_not_called()

    async def test_plain_archive_after_restart(self):
        await self.check_plain_archive(False)

    async def test_plain_partial_archive_after_restart(self):
        await self.check_plain_archive(True)

    async def check_delivery(self, fail, plot=False):
        # Alternative route, then a real isolated calculation. Equal outputs
        # from different inputs must remain separate on a failed final turn.
        program = """result={'cases':[dict(conditions={'初始点数':n,'单价':4},metric='可换次数',
                       value=n//4,unit='次') for n in (7,8,9,10,11,12)]}"""
        final = reply(json.dumps(dict(title="兑换次数", conclusion="每次消耗 4 点，8 至 11 点都能换两次。",
                                     completion="answered", conditions=["不额外回复点数"], blocks=[])))
        model = TracingProvider([call("choose_paths", paths=["calculation"]),
                                 call("calculate_python", code=program), TimeoutError() if fail else final, final])
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["lookup"])]))
        self.addAsyncCleanup(router.aclose)
        bot = Assistant(model, SampleStore(), allow_python=True, public_search=False, router=router,
                        group_memory=self.db, require_numeric_workflow=True)
        with patch("stronghold.qq._render_reply", return_value=durable._ReplyImages([b"image"])) as render:
            async with self.service(bot.answer, research=True, memory=bot, render_images=True):
                await self.post("/ask 卫戍协议里假定每次兑换要4点，7到12点各能换几次？请列明细"
                                + ("，画一张折线图。" if plot else ""))
                saved = self.store.report(self.store.get(1))
                snap = saved["snapshot"]
                self.assertEqual(bool(saved["complete"]), not fail)
                self.assertEqual(snap["partial_details"], fail)
                self.assertFalse(snap["verified_tables"])
                self.assertIn("/appendix -task T1 -v 1", snap["footer"])
                if fail:
                    self.assertIn("初始点数 7", snap["answer"])
                    self.assertIn("初始点数 12", snap["answer"])
                    self.assertIn("/resume", snap["answer"])
                    self.assertFalse(render.called)
                report, charts = load_report(snap["report"])
                self.assertEqual(len(charts), int(plot))
                if plot:
                    self.assertEqual(charts[0].series[0].points, tuple((n, n // 4) for n in range(7, 13)))
                    self.assertIn("试算图", model.requests[2]["history"][-1]["output"])
                expected = [[str(n), "4", str(n//4)] for n in range(7,13)]
                self.assertEqual(report.components[TABLE_ID]["rows"], expected)
            calls = len(model.requests)
            async with self.service(bot.answer, research=True, memory=bot, render_images=True):
                with patch("stronghold.assistant.calculate_python", side_effect=AssertionError("不应重算")):
                    await self.post("/appendix -task T1 -v 1", user=durable.MEMBER+1)
                self.assertTrue(render.call_args.kwargs["details"])
                self.assertEqual("原题未完成" in render.call_args.kwargs["edition"], fail)
                self.assertEqual(render.call_args.args[0].components[TABLE_ID]["rows"], expected)
                self.assertEqual(render.call_args.args[3], charts)
                self.assertEqual(len(model.requests), calls)

    async def test_success(self):
        await self.check_delivery(False)

    async def test_timeout(self):
        await self.check_delivery(True)

    async def test_requested_chart(self):
        await self.check_delivery(False, plot=True)

    async def test_requested_chart_survives_timeout(self):
        await self.check_delivery(True, plot=True)
