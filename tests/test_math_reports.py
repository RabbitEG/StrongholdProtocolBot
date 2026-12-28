"""Real tool outputs, through snapshot/QQ report composition. No API requests."""
import json
from pathlib import Path
import unittest

from stronghold import static_hits
from stronghold.assistant import Assistant
from stronghold.battle_engine import BattleEngine
from stronghold.calculator import compare_skill_timing
from stronghold.combat_rules import calculate_attack_interval, calculate_combat_attribute, calculate_damage_packet
from stronghold.probability import calculate_draw_probability
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_data import capture_charts, current_charts, record_calculation, refresh_packet_report
from stronghold.report_layout import capture_report, compose_report, text_report
from stronghold.report_html import report_html_pages
from stronghold.report_math import calculator_working, experiment_summary, packet_working
from stronghold.report_snapshot import dump_report, load_report
from stronghold.routing import Work
from tests.test_assistant import SampleStore, TracingProvider
from tests.test_static_hits import ProposeBattle


def scenario():
    parts = [dict(name="莱塔尼亚",pct=182), dict(name="绝技",pct=30), dict(name="技能",pct=190)]
    gear = dict(wearer="暴躁铁皮", victoria_members=6, transfer_covenants=["维多利亚","奥术","谢拉格","莱塔尼亚"],
                equipped=[dict(name=n,quality="进阶") for n in ("维式重锤","奥术法阵","谢拉格不融冰","莱塔尼亚小鼓")]
                         + [dict(name="变形同构体"), dict(name="战栗维式重锤")])
    shared = dict(attack=2059.42, bonus_parts=parts, transfer_loadout=gear, strike="同次攻击",
                  kjerag_layers=205, cold=True, amp=1.4, factor=3.042)
    support = dict(name="魔王 S2", attack=412.5, rate_pct=80, deployments=8, kazimierz_layers=136,
                   bonus_parts=parts[:2])
    return dict(defense=800, resistance=30, inspiration=support, cases=[
        dict(shared, label="物理主段", kind="physical"),
        dict(shared, label="奥术附伤", kind="arts", scale=.984, target_flat_reduction=39.8)])


class MathReportTests(unittest.TestCase):
    def test_breakpoint_and_roundtrip(self):
        result = static_hits.calculate(**scenario())
        samples = result["deployment_series"][0]["samples"]
        self.assertEqual(samples[-1][0], 10)
        self.assertEqual(samples[7][1], 1491.6)
        self.assertEqual(samples[8][1], 1557.6)
        self.assertAlmostEqual(samples[7][3], 591543.9129490975)
        self.assertAlmostEqual(samples[8][3], 293367.630327408)
        self.assertEqual(samples[8][2][1], 0)
        with capture_report(True, show_citations=False) as rep, capture_charts():
            record_calculation(static_hits.NAME, result)
            refresh_packet_report([result])
            rep.conditions = ["固定条件"]
            rep.conclusion = "奥术段取消"
            rep, charts = load_report(dump_report(rep, list(current_charts())))
        self.assertEqual(len(charts), 1)
        self.assertEqual(len(charts[0].series), 3)
        self.assertTrue(charts[0].connect_points)
        self.assertEqual(charts[0].series[1].points[8], (8, 0))
        text = text_report(rep, rep.conclusion)
        for value in ("1,557.6", "847%", "21,060.3074", "14.47992", "300,072.34", "72.34", "实伤 0", "-50.41%"):
            self.assertIn(value, text)
        pages = report_html_pages(*compose_report(rep, "实伤变化", rep.conclusion, charts), "仅末页费用")
        self.assertIn("单次实伤变化", pages[0])
        self.assertIn("有效部署与实伤", pages[0])
        self.assertEqual("".join(pages).count("仅末页费用"), 1)
        self.assertIn("仅末页费用", pages[-1])
        self.assertTrue(all("ordinal" in page for page in pages if 'class="derivation"' in page))

    def test_no_silent_pooling_or_stale_series(self):
        args = scenario()
        args["cases"][0]["cold"] = False
        with self.assertRaisesRegex(ValueError, "同次命中"):
            static_hits.calculate(**args)
        args["cases"][0].pop("strike")
        result = static_hits.calculate(**args)
        self.assertEqual(result["deployment_series"][0]["indexes"], [1])
        with capture_report(True) as rep, capture_charts():
            record_calculation(static_hits.NAME, result, include_charts=False)
            self.assertFalse(current_charts())
            self.assertIn("working-hit", rep.components)
            refresh_packet_report([result])
            self.assertEqual(len(current_charts()), 1)
            refresh_packet_report([])
            self.assertFalse(rep.components)
            self.assertFalse(current_charts())

    def test_legacy_flat_no_speculation_and_conflicts(self):
        args = scenario()
        args.pop("inspiration")
        for c in args["cases"]:
            c["final_flat"] = 1557.6
        components, chart = packet_working([static_hits.calculate(**args)])
        self.assertIsNone(chart)
        self.assertNotIn("魔王", str(components))
        for key, val in (("final_flat",0), ("bonus_pct",0)):
            a = scenario()
            a["cases"][0][key] = val
            with self.assertRaises(ValueError):
                static_hits.calculate(**a)

    def test_exact_boundary_floor_and_disabled_limit(self):
        for attack, limited, lost in [(299999.999999,True,False),(300000,True,True),(300001,False,False)]:
            result = static_hits.calculate(cases=[dict(label="测试", kind="true", attack=attack)], hit_limit=limited)
            components, _ = packet_working([result])
            self.assertEqual("整段取消" in str(components), lost)
        floor = static_hits.calculate(defense=800, cases=[dict(label="低攻", kind="physical", attack=100)])
        self.assertIn("触发保底", str(packet_working([floor])))
        floor["cases"][0]["rows"][0][2] = 13
        with self.assertRaises(ValueError):
            packet_working([floor])

    def test_escaped_and_long_scan(self):
        value = static_hits.calculate(cases=[dict(label="<script>", kind="true", attack=100, attack_step=1)],
                                      max_x=10000000)
        components, chart = packet_working([value])
        points = dict(chart.series[1].points)
        self.assertLess(len(points), 70)
        self.assertEqual(points[299899],29.9999)
        self.assertEqual(points[299900],0)
        html = "".join(report_html_pages("演示", "结论", components, ""))
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)

    def test_general_tools(self):
        for tool, args, check in [
            (calculate_combat_attribute, dict(attribute="attack",base=100,direct_percent=[40],final_flat=[1]), "141"),
            (calculate_damage_packet, dict(attack=100,damage_type="physical",mitigation_stat=95), "max("),
            (calculate_attack_interval, dict(base_interval_seconds=1.2,attack_speed=750), "600"),
            (calculate_draw_probability, dict(population=11,targets=1,draws=5), "45.45%"),
            (compare_skill_timing, dict(ammo_duration_s=25), "重合")]:
            with self.subTest(name=tool.__name__):
                self.assertIn(check,str(calculator_working(tool.__name__,tool(**args),args)))
        shop = dict(equipment_shop=dict(target="示例", copies=1, level=4, distribution="几何分布",
                                       expected_refreshes=5, per_refresh=.2))
        self.assertIn("5.00 次",str(calculator_working("lookup_ban_pool", shop, {})))
        shop["equipment_shop"]["distribution"]="混合几何分布"
        self.assertIsNone(calculator_working("lookup_ban_pool", shop, {}))

    def test_ranking_has_own_target_and_ties(self):
        items = [{"label":"a","dps":20,"value":200},{"label":"b","dps":16,"value":160}]
        r = dict(complete=True, metric="damage", window_s=10, targets={"x":dict(label="测试目标")},
                 plans=[dict(focus=["u"], roster=[dict(uid="u",name="克莱门莎",skillIndex=2)])],
                 matrix=dict(equipment=dict(variants={"a":["one"]}, names={"one":"装备"}),
                             rankings={"x":dict(rows=items)}))
        table = experiment_summary(r)
        self.assertIn("克莱门莎 S3", table["title"])
        self.assertEqual(table["rows"][0][-1],"+25.00%")
        items[1]["value"]=200
        self.assertEqual(experiment_summary(r)["rows"][0][-1],"并列")
        self.assertIsNone(experiment_summary(dict(r,complete=False)))


class OfflineAnswerTests(unittest.IsolatedAsyncioTestCase):
    async def test_prompt_and_real_tool_path(self):
        args = dict(max_x=999, cases=[dict(kind="true",label=str(x),attack=5000,attack_step=50,scale=x)
                                     for x in (1,6)])
        answer = "普通段999层仍未限伤，六倍段900层达到300000。"
        provider = TracingProvider([ModelTurn("",[ToolCall(static_hits.NAME,json.dumps(args),"calc")],[]),
                                    ModelTurn(answer,[],[])])
        assistant = Assistant(provider,SampleStore(),router=ProposeBattle(Work.HIT_THRESHOLD), public_search=False,
                              require_numeric_workflow=True,battle_engine=BattleEngine(Path("."),Path("node")))
        with capture_report(True) as report, capture_charts():
            result = await assistant.answer("普通段和六倍段分别多少层达到限伤？","g","u")
            self.assertIn(answer,result)
            self.assertIn("working-hit",report.components)
            self.assertIn("working-hit",str(provider.requests[-1]))
            self.assertIn("inspiration",str(provider.requests[0]["tools"]))
            self.assertIn("300,000", text_report(report,result))


class ContinuationTests(unittest.TestCase):
    @staticmethod
    def steps(count):
        return dict(kind="derivation", title="奥术附伤",
                    steps=[[f"条件 {i}", f"{i} × 2 = {2*i}", False] for i in range(1, count+1)])

    def test_one_panel_for_multiple_fragments_on_one_page(self):
        pages = report_html_pages("标题", "结论", [self.steps(10)], "")
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].count('<section class="derivation">'), 1)
        self.assertEqual(pages[0].count("奥术附伤"), 1)
        self.assertNotIn("（续）", pages[0])

    def test_only_first_fragment_on_new_page_has_continuation(self):
        import re
        for compact in (False, True):
            pages = report_html_pages("标题", "结论", [self.steps(38)], "费用", compact=compact)
            self.assertGreater(len(pages), 1)
            for n, page in enumerate(pages):
                self.assertEqual(page.count('<section class="derivation">'), 1)
                self.assertEqual(page.count("奥术附伤"), 1)
                self.assertEqual(page.count("奥术附伤（续）"), int(n > 0))
                self.assertEqual("费用" in page, n == len(pages)-1)
            self.assertEqual(re.findall(r'class="ordinal">(\d+)<', "".join(pages)),
                             [f"{n:02d}" for n in range(1,39)])

    def test_independent_sections_with_identical_titles_stay_separate(self):
        from stronghold.report_html import build_report_html
        html = build_report_html("标题", "长结论。" * 350, [self.steps(10), self.steps(8)], "")
        self.assertEqual(html.count('<section class="derivation">'), 2)
        self.assertEqual(html.count("奥术附伤"), 2)
        self.assertEqual(html.count('<div class="conclusion">'), 1)
        self.assertNotIn("（续）", html)
        pages = report_html_pages("标题", "长结论。" * 350, [], "")
        self.assertGreater(len(pages), 1)
        for i, page in enumerate(pages):
            self.assertEqual(page.count('<div class="conclusion">'), 1)
            self.assertEqual(page.count("结论（续）"), int(i > 0))
