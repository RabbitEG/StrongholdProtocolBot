import json
import unittest
from types import SimpleNamespace

from stronghold.report_html import build_report_html
from stronghold.report_image import Chart, Series
from stronghold.appendix import report_sections
from stronghold.report_snapshot import dump_report, load_report
from stronghold.reply_citations import without_citations
from stronghold.report_layout import (
    Report, accept_report_answer, capture_report, citations_visible, compose_report, layout_instructions, text_report,
    record_measured_tables, selected_experiments,
    record_components,
)


class ReportLayoutTest(unittest.TestCase):
    def test_independent_shop_probes_do_not_become_route_steps(self):
        from stronghold.report_data import record_calculation

        def probe(cash):
            record_components("project_shop_actions", dict(
                round_no=3, funds=cash, source="样例", scope="独立首步",
                rows=[dict(action="买甲", funds=cash-2, level=1, reward=None, hand=["甲"])]))

        with capture_report(True) as report:
            probe(6)
            first, = report.components
            answer = accept_report_answer(json.dumps(dict(
                title="方案", conclusion="按给定来牌估算。", blocks=[dict(note="先留钱。")])), ())
            self.assertIn("买甲", text_report(report, answer))
            probe(9)
            second = next(key for key in report.components if key != first)
            record_calculation("lookup_ban_pool", dict(equipment_shop=dict(
                level=2, target="道具乙", copies=1, distribution="几何分布",
                per_refresh=.25, expected_refreshes=4)))
            saved, charts = load_report(dump_report(report, []))

        for choice in ([], [second], [first, second, "working-lookup_ban_pool"]):
            with self.subTest(choice=choice):
                saved.layout = [("", "先留钱。")] + [(key, "") for key in choice]
                sections = compose_report(saved, "怎样拿齐", answer, charts)[2]
                for details in (False, True):
                    expected = set(saved.components) if details else set(choice)
                    visible = report_sections(sections, details)
                    self.assertEqual({s["id"] for s in visible if "id" in s}, expected)
                    body = text_report(saved, answer, details=details)
                    self.assertIn("先留钱", body)
                    for key in saved.components:
                        self.assertEqual(body.count(saved.components[key]["title"]), int(key in expected))

    def test_split_condition_lists_preserve_text_and_visible_components(self):
        from stronghold.report_layout import parse_report_fields
        raw = ('{"title":"逐轮核对","conditions":["原文 ],[ 不改"], ["第二个条件"],'
               '"conclusion":"现金足够","blocks":[{"note":"可付"}]}')
        self.assertEqual(parse_report_fields(raw)["conditions"],["原文 ],[ 不改","第二个条件"])
        with capture_report(True) as report:
            visible = accept_report_answer(raw, [])
        self.assertNotIn('"conditions"',visible)
        self.assertIn("现金足够",visible)
        self.assertEqual(report.conclusion,"现金足够")
        for bad in [raw.replace('conditions','other'),raw.replace('"第二个条件"','42'),
                    raw.replace('"第二个条件"','{"id":"oops"}'),raw[:-2]]:
            self.assertEqual(parse_report_fields(bad),{})

    def test_round_probe_requires_selection_even_when_it_is_the_only_plan(self):
        for prefix in ("hidden-", "round-progress-", "assault-"):
            key = prefix+"abc"
            tables = {k: dict(id=k, kind="table", plan_group=key, title="辅助试算",
                              headers=["层数"], rows=[["123"]]) for k in (key, key+"-detail")}
            original = Report(components=tables, conclusion="这轮只看触发。", layout=[("", "已有条件")])
            report, _ = load_report(dump_report(original, []))
            def in_body():
                sections = compose_report(report, "本轮", report.conclusion, ())[2]
                return [s["id"] for s in report_sections(sections, False) if s["kind"] == "table"]
            self.assertEqual(in_body(), [])
            self.assertNotIn("辅助试算", text_report(report, ""))
            self.assertEqual(text_report(report, "", details=True).count("辅助试算"), 2)
            report.layout = []
            self.assertEqual(in_body(), [])
            report.layout = [(key, "选入本轮方案。")]
            self.assertEqual(set(in_body()), set(tables))
            self.assertEqual(text_report(report, "").count("辅助试算"), 2)

    def test_partial_text_includes_only_selected_plan_tables_once(self):
        from stronghold.shop_budget import plan_shop_budget
        with capture_report(True) as report:
            for budget in (10, 8):
                record_components("plan_shop_budget", plan_shop_budget(
                    alternatives=["极光", "初雪"], level=6, ban_code="MATK", budget=budget))
            chosen, other = report.components
            report.components["trial"] = dict(report.components[other], title="未确认的战斗测量", plan_group=None)
            raw = json.dumps(dict(title="算例", conclusion="还缺实际余额。", blocks=[
                dict(id=chosen, note="只看第一组。"), dict(id=chosen), dict(id="trial"), dict(id="bad")]))
            full = accept_report_answer(raw, ())
            self.assertNotIn("总预算", full)
            reply = accept_report_answer(raw, (), partial=True)
            self.assertEqual(reply.count("总预算"), 1)
            self.assertIn(" / ".join(map(str, report.components[chosen]["rows"][0])), reply)
            self.assertNotIn(" / ".join(map(str, report.components[other]["rows"][0])), reply)
            self.assertNotIn("未确认的战斗测量", reply)
            self.assertIn("只看第一组。", reply)

    def test_shop_trials_do_not_autofill_a_different_decision(self):
        from stronghold.shop_budget import plan_shop_budget
        with capture_report(True) as report:
            report.conclusion = "条件不同，分别讨论。"
            report.layout = [("", "先核条件。")]
            def evidence(details=False):
                sections = compose_report(report, "怎么选", report.conclusion, ())[2]
                return [s["id"] for s in report_sections(sections, details) if s["kind"] == "table"]
            for amount in (10, 8):
                record_components("plan_shop_budget", plan_shop_budget(
                    alternatives=["极光", "初雪"], level=6, ban_code="MATK", budget=amount))
                if amount == 10:
                    only, = evidence()
            self.assertEqual(evidence(), [])
            self.assertEqual(len(evidence(True)), 2)
            self.assertNotIn("总预算", text_report(report, "结论"))
            report.layout.append((only, ""))
            self.assertEqual(evidence(), [only])
            self.assertEqual(text_report(report, "结论").count("总预算"), 1)
            self.assertEqual(text_report(report, "结论", details=True).count("总预算"), 2)

    def test_plan_comparisons_keep_the_selected_steps_and_archive_other_trials(self):
        from stronghold.cash_items import plan_cash_items
        from stronghold.level_route import plan_level_route
        with capture_report(True) as report:
            record_components("plan_level_route", plan_level_route(level=2, round_no=3, budget=6, deadline=9))
            record_components("plan_cash_items", plan_cash_items(round_no=4, budget=2, spend=5,
                               items=["驮兽储蓄罐"], second_price=1))
        report.conclusion = "先用道具。"
        report.layout = [("", "有余钱再升级。")]
        def ids(details):
            sections = compose_report(report, "如何安排", "先用道具。", [])[2]
            return {r["id"] for r in report_sections(sections, details) if r["kind"]=="table"}
        all_tables = ids(True)
        cash = {k for k in all_tables if k.startswith("cash-")}
        self.assertEqual(len(cash), 2)
        self.assertGreater(len(all_tables), len(cash))
        self.assertFalse(ids(False))
        report.layout.append((next(iter(cash)), ""))
        self.assertEqual(ids(False), cash)
        self.assertEqual(ids(True), all_tables)
        self.assertNotIn("当前升本价", text_report(report, "结论"))
        self.assertIn("当前升本价", text_report(report, "结论", details=True))
        report.layout.clear()
        self.assertEqual(ids(False), all_tables if len(all_tables) <= 2 else set(list(report.components)[:2]))

    def test_verified_coverage_hides_only_matching_raw_table_and_preserves_notes(self):
        with capture_report(True) as report:
            def table(key, experiment, val):
                return dict(id=key, kind="table", title=key, experiment=experiment,
                            headers=["目标", "基准", "转谢", "转维"],
                            rows=[["甲", "100.00 万", val, "130.00 万"]],
                            note="原始表的战斗秒与现实秒换算。")
            report.components.update({
                "battle-targets-covered": table("battle-targets-covered", 1, "120.00 万"),
                "battle-targets-supplement": table("battle-targets-supplement", 1, "150.00 万"),
                "battle-targets-other": table("battle-targets-other", 2, "120.00 万"),
                "battle-peer-states-independent": table("battle-peer-states-independent", 1, "120.00 万"),
            })
            reply = accept_report_answer(json.dumps(dict(
                title="转职比较", conclusion="结论", blocks=[
                    {"id": "battle-targets-covered", "note": "这是有效的实际条件分析。"},
                    {"id": "battle-targets-supplement", "note": "补测保持可见。"},
                    {"id": "battle-targets-other"},
                    {"id": "battle-peer-states-independent"},
                ]), ensure_ascii=False), ())
            measured = SimpleNamespace(experiments={1}, tables=[
                dict(id="measured-transfer-100", kind="table", title="100层",
                     headers=["目标", "不转", "转谢", "转维"],
                     rows=[["甲", "1,000,000.00", "1,200,000.00", "1,300,000.00"]], note="实测")
            ], covered_raw_table_ids=frozenset({"battle-targets-covered", "battle-targets-other",
                                               "battle-peer-states-independent"}))
            record_measured_tables(measured)
            sections = compose_report(report, "问题", reply, ())[2]
            ids = [s.get("id") for s in sections]
            self.assertNotIn("battle-targets-covered", ids)
            self.assertIn("measured-transfer-100", ids)
            self.assertIn("battle-targets-supplement", ids)
            self.assertIn("battle-targets-other", ids)
            self.assertIn("battle-peer-states-independent", ids)
            self.assertIn("这是有效的实际条件分析。", [s.get("text") for s in sections])
            self.assertIn("原始表的战斗秒与现实秒换算。",
                          next(s["note"] for s in sections if s.get("id") == "measured-transfer-100"))
            self.assertEqual(selected_experiments(), {1, 2})
            output = text_report(report, reply)
            self.assertNotIn("battle-targets-covered", output)
            self.assertIn("battle-targets-supplement", output)

    def test_transfer_keeps_unselected_supplement_with_the_same_display_identity(self):
        with capture_report(True) as report:
            base = dict(kind="table", title="同样的显示标题", headers=["领袖", "方案"],
                        rows=[["胄", "100"]], note="同样的条件文字")
            report.components["battle-targets-a"] = dict(base, experiment=1, id="battle-targets-a")
            report.components["battle-targets-b"] = dict(base, experiment=2, id="battle-targets-b",
                                                         rows=[["胄", "200"]])
            report.layout.append(("battle-targets-a", "用户需要的比较"))
            record_measured_tables(SimpleNamespace(
                experiments={1}, covered_raw_table_ids=frozenset(),
                tables=[dict(id="measured-transfer-80", kind="table", title="80层",
                             headers=["目标", "结果"], rows=[["胄", "100"]])]))
            sections = compose_report(report, "问题", "结论", ())[2]
            self.assertIn("battle-targets-a", [s.get("id") for s in sections])
            self.assertIn("battle-targets-b", [s.get("id") for s in sections])

    def test_raw_table_stays_when_full_coverage_is_not_certified(self):
        for coverage in (frozenset(), frozenset({"some-other-table"})):
            with self.subTest(coverage=coverage), capture_report(True) as report:
                raw = dict(id="battle-targets-original", kind="table", title="原始数据", experiment=1,
                           headers=["目标", "甲", "乙"], rows=[["胄", "100", "200"]])
                report.components[raw["id"]] = raw
                report.layout.append((raw["id"], "留存条件"))
                record_measured_tables(SimpleNamespace(
                    experiments={1}, covered_raw_table_ids=coverage,
                    tables=[dict(id="measured-transfer-80",kind="table",title="80层",
                                 headers=["目标","甲"],rows=[["胄","100"]])]))
                sections = compose_report(report, "问题", "结论", ())[2]
                self.assertIn("battle-targets-original", [s.get("id") for s in sections])

    def test_short_conclusion_keeps_full_explanation(self):
        lead = "领袖寒冷时，转维最快222层。转叙的附伤最快689层。"
        rest = "其他条件会改变门槛。" * 12
        with capture_report(True) as report:
            answer = accept_report_answer(json.dumps(dict(title="限伤", conclusion=lead+rest, blocks=[])), [])
            self.assertEqual(report.conclusion, lead)
            self.assertIn(rest, answer)
            self.assertEqual(report.layout[0], ("",rest))
        _, title, sections = compose_report(Report(), "限伤", lead + rest, [])
        self.assertEqual(title, lead)
        self.assertEqual(sections[0]["text"], rest)

    def test_text_fallback_keeps_all_table_rows(self):
        rows = [[f"第{i}条", "x" * 80] for i in range(40)]
        report = Report(conclusion="结论", components={"table": {
            "kind": "table", "title": "结果", "headers": ["组合", "数值"], "rows": rows,
        }})
        rendered = text_report(report, "结论")
        for row in rows:
            self.assertIn(" / ".join(row), rendered)
        report.conclusion = ""
        self.assertIn(" / ".join(rows[-1]), text_report(report, "结论"))

    def test_large_layout_and_components_are_not_silently_discarded(self):
        with capture_report(True) as report:
            report.components.update({str(i): {"id": str(i), "kind": "table", "title": str(i),
                                               "headers": ["项"], "rows": [[str(i)]]}
                                      for i in range(140)})
            raw = json.dumps({"title": "结果", "conclusion": "结果", "blocks": [
                {"id": str(i), "note": f"说明{i}"} for i in range(60)
            ]}, ensure_ascii=False)
            answer = accept_report_answer(raw, ())
            _, _, sections = compose_report(report, "问题", answer, ())
        self.assertEqual(len(report.layout), 60)
        self.assertIn("说明59", answer)
        self.assertEqual(sum(section.get("kind") == "table" for section in sections), 140)
    def test_condition_review_is_visible_once_in_structured_reply(self):
        why = "用户指定了固定窗口和覆盖率，阈值取该区间的实测值。"
        for notes in ([], [{"note": why}]):
            with self.subTest(notes=notes), capture_report(True):
                raw = json.dumps({"title": "固定窗口", "conclusion": "给出该窗口的比较结果。",
                                  "condition_review": why, "blocks": notes})
                self.assertEqual(accept_report_answer(raw, ()).count(why), 1)

    def test_suppressed_citations_keep_model_values_and_hide_verified_source_sections(self):
        url = "https://prts.wiki/w/%E5%85%8B%E8%8E%B1%E9%97%A8%E8%8E%8E"
        source = {"id": "sources", "kind": "sources", "title": "数值资料",
                  "items": [{"label": "PRTS", "url": url}]}
        raw = json.dumps({
            "title": "克莱门莎伤害对照",
            "conclusion": f"按[固定窗口]({url})，首轮 93.99 万。\ue200cite\ue202turn0search1\ue201",
            "blocks": [
                {"id": "result", "note": f"仿真用种子 42。\n\n**资料来源：**\n- [PRTS]({url})"},
                {"id": "sources", "note": f"引用：{url}"},
            ],
        }, ensure_ascii=False)
        with capture_report(True, show_citations=False) as report:
            self.assertFalse(citations_visible())
            report.components.update({
                "sources": source,
                "references": {**source, "id": "references", "kind": "references"},
                "result": {"id": "result", "kind": "metrics", "title": "计时",
                           "items": [{"label": "首开", "value": "17 秒"}]},
            })
            layout = layout_instructions(())
            self.assertNotIn('"sources"', layout)
            self.assertNotIn('"references"', layout)
            answer = accept_report_answer(raw, ())
            title, conclusion, sections = compose_report(report, "问题", answer, ())
        self.assertTrue(citations_visible())
        self.assertEqual(conclusion, "按固定窗口，首轮 93.99 万。")
        self.assertEqual([section["kind"] for section in sections], ["metrics", "paragraph"])
        self.assertEqual(sections[-1]["text"], "仿真用种子 42。")
        html = build_report_html(title, conclusion, sections, "本次费用 US$0")
        self.assertNotIn(url, html)
        self.assertNotIn("资料来源", html)
        self.assertIn("17 秒", text_report(report, answer))

    def test_citation_flag_covers_text_fallback_and_restores_previous_scope(self):
        answer = "比较结果 120.5 万。\n\n参考资料：\nhttps://prts.wiki/index.php?oldid=453271"
        with capture_report(False, show_citations=False):
            self.assertFalse(citations_visible())
            self.assertEqual(accept_report_answer(answer, ()), "比较结果 120.5 万。")
            with capture_report(True) as report:
                self.assertTrue(citations_visible())
                self.assertEqual(accept_report_answer(answer, ()), answer)
                self.assertEqual(text_report(report, answer), answer)
            self.assertFalse(citations_visible())
        self.assertTrue(citations_visible())

    def test_plain_sanitizer_keeps_adjacent_punctuation_and_numerical_labels(self):
        raw = (
            "倍率看[固定窗口](https://example.org/Window_(math))，总伤 21.5 万。\n"
            "对照（https://example.org/%E5%85%8B），攻速 113。【16†Wiki】\n"
            "来源：队友的追加伤害 1234 点。\n"
            "剩余 3.2 秒[^a]。\n\n"
            "[^a]: https://prts.wiki/index.php?oldid=345"
        )
        self.assertEqual(without_citations(raw),
                         "倍率看固定窗口，总伤 21.5 万。\n对照，攻速 113。\n来源：队友的追加伤害 1234 点。\n剩余 3.2 秒。")

    def test_model_can_order_measured_components_but_cannot_assign_their_values(self):
        chart = Chart("300 层阿戈尔｜窗口伤害", "时间（秒）", "伤害（万）", (Series("A", ((0, 0), (60, 93.99))),))
        with capture_report(True) as report:
            report.components.update({
                "first-open": {"id": "first-open", "kind": "metrics", "title": "开技",
                               "items": [{"label": "普通", "value": "31 秒"}]},
                "comparison-300": {"id": "comparison-300", "kind": "table", "title": "300 层",
                                   "headers": ["配置", "累计"], "rows": [["普通", "93.99 万"]]},
            })
            self.assertIn("chart-300", layout_instructions((chart,)))
            reply = accept_report_answer(json.dumps({
                "title": "克莱门莎比较",
                "conclusion": "精锐短窗领先。",
                "blocks": [
                    {"id": "chart-300", "value": "999 秒", "note": "<img src='https://example.invalid/pixel'>"},
                    {"id": "invented-component", "value": "888 万"},
                    {"id": "comparison-300"},
                ],
            }, ensure_ascii=False), (chart,))
            title, conclusion, sections = compose_report(report, "问题", reply, (chart,))

        self.assertEqual([section.get("id") for section in sections],
                         ["chart-300", None, "comparison-300", "first-open"])
        self.assertTrue(reply.startswith("精锐短窗领先。"))
        self.assertNotIn("blocks", reply)
        html = build_report_html(title, conclusion, sections, "本次费用 US$0")
        self.assertIn("31 秒", html)
        self.assertIn("93.99 万", html)
        self.assertIn("&lt;img src", html)
        self.assertNotRegex(html, r"""<img\b[^>]*\bsrc=["']https?://""")
        self.assertNotIn("999 秒", html)
        self.assertNotIn("888 万", html)

    def test_plain_response_and_layout_outside_group_report_are_unchanged(self):
        raw = '{"title":"旧格式", "conclusion":"结果", "blocks":[]}'
        with capture_report(False):
            self.assertEqual(accept_report_answer(raw, ()), raw)
            self.assertEqual(layout_instructions(()), "")
        with capture_report(True) as report:
            accepted = accept_report_answer("结果。\n\n条件。", ())
            title, conclusion, sections = compose_report(report, "题目", accepted, ())
        self.assertEqual((title, conclusion, sections), ("题目", "结果。", [{"kind": "paragraph", "text": "条件。"}]))

    def test_multiple_fixed_trials_are_retrievable_without_becoming_the_lead(self):
        series = (Series("对照", ((0, 0), (5, 1))),)
        charts = [Chart(t, "时间", "伤害", series, fixed_timeline=True) for t in ("短窗", "长窗")]
        with capture_report(True) as report:
            reply = accept_report_answer(json.dumps({"title":"比较", "conclusion":"只算单段。", "blocks":[]}), charts)
        saved = dump_report(report, charts)
        restored, figures = load_report(saved)
        def titles(q, figures, details=False):
            sections = compose_report(restored, q, reply, figures)[2]
            return [s["title"] for s in report_sections(sections, details) if s["kind"] == "chart"]
        self.assertEqual(titles("每段增量", figures), [])
        self.assertEqual(titles("每段增量", figures, True), ["短窗", "长窗"])
        self.assertEqual(titles("画个对比图", figures), ["短窗", "长窗"])
        self.assertEqual(titles("每段增量", figures[:1]), ["短窗"])
        restored.layout = [("chart-extra-2","保留长窗说明")]
        self.assertEqual(titles("每段增量", figures), ["长窗"])
        for chart in saved["charts"]:
            del chart["fixed_timeline"]
        self.assertTrue(all(not c.fixed_timeline for c in load_report(saved)[1]))

    def test_round15_detail_stays_in_main_body_and_auxiliary_chart_in_appendix(self):
        series = (Series("A", ((0, 0), (60, 7))),)
        charts = (Chart("六头领袖等权均值｜300 层阿戈尔", "时间", "伤害", series),
                  Chart("附录｜辅助图", "时间", "伤害", series))
        with capture_report(True) as report:
            report.components.update({
                "round15-mean": {"id": "round15-mean", "kind": "table", "title": "六头领袖等权均值"},
                "round15-bosses-300": {"id": "round15-bosses-300", "kind": "table", "title": "逐领袖输出"},
            })
            reply = accept_report_answer(json.dumps({"title": "领袖比较", "conclusion": "按六头计算。", "blocks": [
                {"id": "chart-extra-2"}, {"id": "round15-bosses-300", "note": "逐头备注"},
                {"id": "round15-mean"}, {"id": "chart-extra-1"},
            ]}), charts)
            _, _, sections = compose_report(report, "题目", reply, charts)

        self.assertEqual([section.get("id") for section in sections],
                         ["round15-bosses-300", None, "round15-mean", "chart-extra-1", "chart-extra-2"])
        self.assertEqual(sections[1]["text"], "逐头备注")


class RedundantRankingTest(unittest.TestCase):
    def test_omit_exact_copy_but_keep_new_information(self):
        for note,keep in [("平均累计伤害前二：1. 甲 12.346；2. 乙 9.000。",False),
                          ("平均累计伤害前二：1. 甲 12.346；2. 乙 9.000。优势在前半程。",True),
                          ("平均累计伤害前二：1. 甲 12.346；2. 乙 9.100。",True)]:
            with self.subTest(note=note),capture_report(True) as report:
                report.components["r"]={"id":"r","kind":"table","title":"测试", "appendix":True,
                    "headers":["名次","组合","累计伤害"],"rows":[["1","甲","12.35"],["2","乙","9.00"]]}
                answer=accept_report_answer(json.dumps(dict(title="标题",conclusion="结论",blocks=[dict(id="r",note=note)])),[])
                sections=compose_report(report,"问题",answer,[])[2]
                self.assertEqual(len(sections),2 if keep else 1)
                self.assertEqual(note in answer,keep)
