"""Equipment waiting distributions, from executed pool queries to durable QQ reports."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.appendix import report_sections
from stronghold.assistant import Assistant
from stronghold.ban_codes import match_scope
from stronghold.ban_pool import lookup_ban_pool
from stronghold.decision_context import compact_tool_result
from stronghold.equipment_shop import _wait, with_plot
from stronghold.group_memory import GroupMemory
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_data import capture_charts, record_calculation
from stronghold.report_html import report_html_pages
from stronghold.report_layout import capture_report, compose_report, text_report
from stronghold.report_snapshot import dump_report, load_report
from stronghold.routing import Work, is_chart_followup
from tests.test_assistant import TracingProvider
from tests.test_pool_delivery import LocalPool, Router
from tests import test_task_qq as durable


TOOL = "lookup_ban_pool"


def query(level=3, target="电话", **options):
    return {"query": {"equipment_shop": dict(target=target, level=level, **options)}}


def lookup(level=3, target="电话", *, plot="cdf", **options):
    return lookup_ban_pool(LocalPool(), **query(level, target, plot=plot, **options))


def turns(*requests):
    return [ModelTurn("", [ToolCall(TOOL, json.dumps(args), str(i)) for i, args in enumerate(requests)], []),
            ModelTurn(json.dumps({"title": "商店等待时间", "conclusion": "按固定库存估算，平均刷数不保底。",
                                  "completion": "answered", "blocks": []}, ensure_ascii=False), [], [])]


class WaitReportTests(unittest.TestCase):
    def test_exact_mass_tiny_probabilities_and_endpoints(self):
        for p, k, n in [(.5, 1, 60), (.001, 6, 6), (.07, 8, 8), (.2, 2, 200), (.03, 3, 8), (1, 2, 2), (0, 2, 2)]:
            with self.subTest(p=p, k=k, n=n):
                [r] = _wait({p: 1}, 0, k, [n])["rows"]
                expected = math.comb(n-1, k-1) * p**k * (1-p)**(n-k)
                cumulative = math.fsum(math.comb(n, j)*p**j*(1-p)**(n-j) for j in range(k, n+1))
                self.assertTrue(math.isclose(r["pmf"], expected, rel_tol=1e-12))
                self.assertTrue(math.isclose(r["cdf"], cumulative, rel_tol=1e-12))

    def test_mixture_and_misses_at_every_plotted_point(self):
        rates = {.05: 2, .25: 3, .7: 1}
        result = _wait(rates, 4, 2, [0, 13, 40], plot=True)
        weights = {p: w*(1-p)**4 for p, w in rates.items()}
        for r in result["plot_rows"] + result["rows"]:
            n = r["n"]
            expected = sum(w * (1 - (1-p)**n - n*p*(1-p)**(n-1)) for p,w in weights.items())
            exact = sum(w * (n-1)*p*p*(1-p)**(n-2) for p,w in weights.items()) if n >= 2 else 0
            self.assertAlmostEqual(r["cdf"], expected / sum(weights.values()), places=12)
            self.assertAlmostEqual(r["pmf"], exact / sum(weights.values()), places=12)

    def test_single_point_is_not_interpolated_or_billed_as_model_input(self):
        result = lookup(2, copies=2, p_override=.2, rows=[4], plot="both")
        view = compact_tool_result(TOOL, result)["equipment_shop"]
        self.assertEqual([row["n"] for row in view["rows"]], [4])
        self.assertNotIn("plot_rows", view)
        with capture_charts() as charts, capture_report(True) as report:
            record_calculation(TOOL, result)
        cdf, pmf = charts
        self.assertIn("累计", cdf.y_label)
        self.assertIn("该次", pmf.y_label)
        self.assertIn("还需 2 件", pmf.title)
        self.assertIn("第 2 次出现", pmf.title)
        self.assertIn("至少 2 次", cdf.title)
        for metric, chart in (("pmf", pmf), ("cdf", cdf)):
            self.assertEqual(report.components["shop-wait-1-" + metric]["title"], chart.title)
            self.assertIn("未核购买预算", chart.note)
            self.assertNotIn("买齐", chart.y_label)
        self.assertIn("题设单刷概率", pmf.note)
        self.assertGreater(len(cdf.series[0].points), 4)
        for n, pct in pmf.series[0].points:
            self.assertAlmostEqual(pct, 100*(n-1)*.04*.8**(n-2) if n >= 2 else 0)
        self.assertAlmostEqual(dict(cdf.series[0].points)[4], 18.08)
        self.assertEqual(report.components["shop-wait-1-pmf"]["rows"], [["4", "7.68%"]])
        self.assertEqual(load_report(dump_report(report, charts)), (report, charts))

    def test_first_sighting_does_not_promise_a_purchase(self):
        with capture_charts() as charts, capture_report(True) as report:
            record_calculation(TOOL, lookup(plot="both", rows=[1, 3]))
        self.assertIn("首次出现", charts[1].title)
        self.assertIn("累计出现概率", charts[0].title)
        self.assertNotIn("买齐", str(report.components))
        self.assertIn("未核购买预算", report.components["shop-wait-1"]["note"])

    def test_group_by_actual_conditions_merge_retries_and_do_not_fill_missing_with_zero(self):
        with capture_charts() as charts, capture_report(True) as report:
            for args in [dict(level=5, rows=[5, 12]), dict(level=3, rows=[3, 10]),
                         dict(level=3, rows=[3, 9]), dict(level=3, rows=[3, 9])]:
                record_calculation(TOOL, lookup(p_override=.2, **args))
            record_calculation(TOOL, lookup(3, p_override=.2, missed_rows=5))
            record_calculation(TOOL, lookup(3, p_override=.1))
        self.assertEqual(len(charts), 3)
        self.assertIn("5 刷未出", charts[1].note)
        self.assertIn("10.00%", charts[2].note)
        self.assertEqual([s.label for s in charts[0].series], ["3 本", "5 本"])
        xs = [x for x, _ in charts[0].series[0].points]
        self.assertEqual(xs, sorted(set(xs)))
        self.assertTrue({3, 9, 10} <= set(xs))
        self.assertEqual(report.components["shop-wait-1-cdf"]["rows"][-1][1], "未计算")

    def test_stock_bans_and_impossible_level(self):
        with capture_charts() as charts, capture_report(True) as report:
            with match_scope("AAAA"):
                for level in [1, 2, 3]:
                    record_calculation(TOOL, lookup(level))
                record_calculation(TOOL, lookup(3, item_taken={"电话": 2}))
            record_calculation(TOOL, lookup(3))
        self.assertEqual(len(charts), 3)
        self.assertIn("禁用", charts[0].note)
        self.assertIn("简易通讯机×2", charts[1].note)
        self.assertIn("禁用未知", charts[2].note)
        self.assertEqual([s.label for s in charts[0].series], ["2 本", "3 本"])
        first = report.components["shop-wait-1"]
        self.assertEqual(first["rows"][0][2:], ["无有限值", "不可达", "不可达"])
        self.assertIn("当前只有1本", first["note"])
        self.assertIn("50%", text_report(report, "结论"))

    def test_stock_shortage_is_not_a_zero_per_roll_probability(self):
        with capture_charts() as charts, capture_report(True) as report:
            record_calculation(TOOL, lookup(item_taken={"电话":4}, copies=2))
        self.assertFalse(charts)
        table = report.components["shop-wait-1"]
        self.assertEqual(table["rows"][0][1], "—")
        self.assertIn("只剩1件", table["note"])

    def test_first_occurrence_distribution_distinguishes_worlds_from_refreshes(self):
        for wording, metric in (("它第一次是第几刷出？看看分布", "pmf"),
                                ("第几次才首次出？累计分布也要", "both")):
            shop = json.loads(with_plot(json.dumps(query()), wording))["query"]["equipment_shop"]
            self.assertEqual(shop["plot"], metric)
        result = lookup(4, plot="off")["equipment_shop"]
        self.assertIn("不同可行禁用局", result["p_range_scope"])
        self.assertIn("空刷不扣库存", result["assumptions"])
        self.assertNotIn("买走", result["assumptions"])
        self.assertNotIn("p_range_scope", lookup(4, p_override=.25)["equipment_shop"])

    def test_cumulative_and_last_success_have_distinct_plots_and_tables(self):
        q = "三回内和最后一回才拿够，画出来"
        args = json.loads(with_plot(json.dumps(query(plot="cdf", table="both")), q))
        self.assertEqual(args["query"]["equipment_shop"]["plot"], "both")
        only = json.loads(with_plot(json.dumps(query(table="pmf")), q + "。不用图，只看表"))
        self.assertEqual(only["query"]["equipment_shop"]["plot"], "off")
        self.assertEqual(only["query"]["equipment_shop"]["table"], "both")
        with capture_charts() as charts, capture_report(True) as report:
            record_calculation(TOOL, lookup(4, plot="cdf", table="both", rows=[2, 4]))
        self.assertEqual(len(charts), 1)
        self.assertTrue(report.components["shop-wait-1-pmf"]["wait_distribution"])
        self.assertFalse(report.components["shop-wait-1-cdf"]["wait_distribution"])

    def test_selected_table_without_chart_reaches_image_and_plain_fallback(self):
        with capture_charts() as charts, capture_report(True) as report:
            record_calculation(TOOL, lookup(3, rows=[1, 3, 7], plot="off", table="both"))
            record_calculation(TOOL, lookup(4, rows=[2, 5], plot="off", table="cdf"))
        report.conclusion = "看首次出现。"
        report.layout = [("shop-wait-1-pmf", "按刷新次数列出。")]
        _, _, sections = compose_report(report, "分布", "", charts)
        visible = {s.get("id") for s in sections if not s.get("appendix")}
        self.assertIn("shop-wait-1-pmf", visible)
        self.assertNotIn("shop-wait-1-cdf", visible)
        self.assertNotIn("shop-wait-2-cdf", visible)
        self.assertIn("恰好在该刷首次出现", text_report(report, "简答"))
        self.assertNotIn("｜累计出现概率", text_report(report, "简答"))
        self.assertIn("｜累计出现概率", text_report(report, "简答", details=True))
        self.assertTrue(report.components["shop-wait-1-pmf"]["appendix"])

    def test_selected_detail_with_plot_does_not_duplicate_the_chart(self):
        with capture_charts() as charts, capture_report(True) as report:
            record_calculation(TOOL, lookup(3, rows=[1, 3, 7], plot="pmf"))
        report.layout = [("shop-wait-1-pmf", "")]
        sections = compose_report(report, "绘图", "简答", charts)[2]
        self.assertTrue(any(s["kind"] == "chart" and not s.get("appendix") for s in sections))
        self.assertFalse(any(s.get("id") == "shop-wait-1-pmf" and not s.get("appendix") for s in sections))

    def test_optional_presentation_and_scope(self):
        for question, plot in [("请补一张等待分布图", "cdf"), ("概率曲线呢", "cdf"),
                               ("画恰好第几次出货的图", "pmf"), ("恰好和累计分布都画", "both"),
                               ("大概多少次？", None), ("不需要曲线，只看均值", "off"),
                               ("给张图对比", "cdf"), ("图就不用了", "off"), ("两条线画到一起", "cdf"),
                               ("上一张图画错了，重新算一下", None), ("不用动画，给折线图", "cdf"),
                               ("给折线图，算了，只看表", "off")]:
            args = json.loads(with_plot(json.dumps(query()), question))
            self.assertEqual(args["query"]["equipment_shop"].get("plot"), plot, question)
        self.assertTrue(is_chart_followup("再补一张分布图"))
        self.assertFalse(is_chart_followup("换成其他装备画张图"))
        self.assertEqual(json.loads(with_plot(json.dumps(query(plot="cdf")), "别出图"))["query"]["equipment_shop"]["plot"], "off")
        with self.assertRaises(ValueError):
            lookup(plot="guess")
        with capture_charts() as charts, capture_report(True) as report:
            record_calculation(TOOL, lookup(plot="off"))
            record_calculation(TOOL, {"item_draw": {"hit": .5}})
            record_calculation(TOOL, {"error": "无合法组合"})
        self.assertFalse(charts or report.components)

    def test_table_only_is_explicit_no_plot_samples_and_preserves_stock_scope(self):
        for q, table in [("只要表格", "cdf"), ("列表比较，别画曲线", "cdf"),
                         ("恰好第几刷，给张表", "pmf"), ("表格即可，累计和恰好都要", "both"),
                         ("列表，算了只要期望", None), ("不需要再列表", None),
                         ("只问均值，别画图", None)]:
            args = json.loads(with_plot(json.dumps(query()), q))
            self.assertEqual(args["query"]["equipment_shop"].get("table"), table, q)
        with self.assertRaises(ValueError):
            lookup(table="maybe")
        with capture_charts() as charts, capture_report(True) as report:
            for taken in (2, 4):
                result = lookup(copies=2, item_taken={"电话": taken}, rows=[5, 10], table="cdf", plot="off")
                self.assertNotIn("plot_rows", result["equipment_shop"])
                record_calculation(TOOL, result)
            self.assertFalse(charts)
            self.assertIn("简易通讯机×2", report.components["shop-wait-1"]["note"])
            self.assertIn("只剩1件", report.components["shop-wait-2"]["note"])
            self.assertIn("不可达", report.components["shop-wait-2"]["rows"][0])
            self.assertIn("5 / ", text_report(report, "结论", details=True))


class WaitConversation(unittest.IsolatedAsyncioTestCase):
    async def test_followup_recomputes_different_budgets_and_new_request_is_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = GroupMemory(Path(tmp) / "db")
            model = TracingProvider([*turns(query(2)), *turns(query(3), query(4)), *turns(query(4, plot="cdf"))])
            bot = Assistant(model, LocalPool(), router=Router(Work.POOL), group_memory=memory,
                            public_search=False, require_numeric_workflow=True)
            for question, mode, count in [("二本刷到简易通讯机平均几次？", "auto", 0),
                                          ("换成三本、四本，画一张分布图", "follow", 1),
                                          ("只看四本刷电话的均值，别画图", "fresh", 0)]:
                with capture_charts() as charts, capture_report(True) as report, capture_answer_receipt() as receipt:
                    reply = await bot.answer(question, "group", "player", context_mode=mode)
                self.assertFalse(receipt.failure, reply)
                self.assertEqual(len(charts), count)
                if count:
                    self.assertEqual([s.label for s in charts[0].series], ["3 本", "4 本"])
                    self.assertIn("简易通讯机", charts[0].title)
                    self.assertIn("shop-wait-1", model.requests[-1]["instructions"])
                    sections = compose_report(report, question, reply, charts)[2]
                    self.assertEqual(sum(s["kind"] == "table" for s in report_sections(sections, False)), 1)
                    self.assertEqual(sum(s["kind"] == "table" for s in report_sections(sections, True)), 2)
                else:
                    self.assertFalse(report.components)
            self.assertEqual(len(model.requests), 6)


class WaitDelivery(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge

    async def test_table_only_durable_probabilities_override_default_chart(self):
        model = TracingProvider(turns(*[query(i, "电话", rows=[4], p_override=.2, copies=2, plot="both")
                                       for i in (3, 4)]))
        bot = Assistant(model, LocalPool(), router=Router(Work.POOL), group_memory=self.db,
                        public_search=False, require_numeric_workflow=True)
        with patch("stronghold.qq._render_reply", return_value=durable._ReplyImages([b"image"])) as render:
            async with self.service(bot.answer, research=True, render_images=True):
                await self.post("/ask 三四本刷电话，每刷20%，第二件恰好第四刷和前四刷累计买到的概率都列成表，不要图")
                saved = self.store.report(self.store.get(1))["snapshot"]
                report, charts = load_report(saved["report"])
                self.assertFalse(charts)
                self.assertTrue(saved["separate"])
                self.assertIn("题设单刷概率 20.00%", report.components["shop-wait-1"]["note"])
                self.assertEqual(report.components["shop-wait-1-cdf"]["rows"], [["4", "18.08%", "18.08%"]])
                self.assertEqual(report.components["shop-wait-1-pmf"]["rows"], [["4", "7.68%", "7.68%"]])
                self.assertIn("shop-wait-1", model.requests[-1]["instructions"])
                await self.post("/appendix -task T1 -v 1")
                self.assertTrue(render.call_args.kwargs["details"])
                self.assertFalse(render.call_args.args[3])
                self.assertEqual(len(model.requests), 2)

    async def test_qq_archives_chart_and_numbers_resend_and_appendix_do_not_recalculate(self):
        model = TracingProvider(turns(*[query(i, "奥术法阵") for i in (6, 3, 5, 4)]))
        bot = Assistant(model, LocalPool(), router=Router(Work.POOL), group_memory=self.db,
                        public_search=False, require_numeric_workflow=True)
        with patch("stronghold.qq._render_reply", return_value=durable._ReplyImages([b"image"])) as render:
            async with self.service(bot.answer, research=True, render_images=True):
                await self.post("/ask 三到六本找奥术法阵，刷多少次？给个分布图")
                saved = self.store.report(self.store.get(1))["snapshot"]
                self.assertTrue(saved["separate"])
                report, charts = load_report(saved["report"])
                self.assertEqual(len(charts), 1)
                self.assertEqual([s.label for s in charts[0].series], [f"{i} 本" for i in range(3,7)])
                self.assertEqual([r[2] for r in report.components["shop-wait-1"]["rows"]],
                                 ["32.37","45.48","52.00","55.77"])
                self.assertEqual(render.call_args.args[3], charts)
                await self.post("/resend -task T1")
                self.assertEqual(render.call_count, 1)
                await self.post("/appendix -task T1 -v 1")
                self.assertTrue(render.call_args.kwargs["details"])
                self.assertEqual(render.call_args.args[3], charts)
                self.assertEqual(len(model.requests), 2)
        title, lead, sections = compose_report(report, "合成提问", saved["answer"], charts)
        html = "".join(report_html_pages(title, lead, report_sections(sections, False), ""))
        self.assertIn("累计出现概率", html)
        self.assertIn("32.37", html)
        self.assertNotIn("买齐", html)
