import json
from unittest import TestCase

from stronghold.appendix import report_sections
from stronghold.decision_tree import from_prose
from stronghold.report_data import record_calculation
from stronghold.report_html import report_html_pages
from stronghold.report_layout import (
    accept_report_answer, capture_report, compose_report, record_components, text_report,
)
from stronghold.report_snapshot import dump_report, load_report
from tests.test_collection_search import experiment
from tests.test_equipment_wait_reports import lookup

FORK = dict(when="当前还有空位吗？", choices=[["有", "上场"], ["没有", "留在手里"]], after="再核对费用")


def response(*blocks, decisions=None):
    return json.dumps(dict(title="运营", conclusion="根据当前手牌选择。", conditions=[],
                           blocks=list(blocks), decisions=decisions), ensure_ascii=False)


class DecisionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paid = experiment(bounties=[dict(round_no=3, coin=2, outcomes=["自己", "自己"])])

    def test_openings_use_their_own_continuation(self):
        search = self.paid["search"]
        plain, paid = search["groups"]
        self.assertEqual(plain["on_offer"]["late"], [3, 4, 6, 8])
        self.assertEqual(paid["on_offer"]["early"], [2, 4, 5, 7])
        self.assertEqual(paid["on_offer"]["late"], [3, 4, 5, 7])
        opening, cash, reward, shop = search["policy"]["nodes"]
        self.assertIn("同名", opening["when"])
        self.assertIn("悬赏", opening["after"])
        self.assertEqual(cash["choices"], [["至少10块", "第5轮升四本，第7轮升五本"],
                                           ["不足10块", "第6轮升四本，第8轮升五本"]])
        self.assertIn("三选一", str(reward))
        self.assertIn("锁店", str(shop))

    def test_clear_loss_is_not_promoted(self):
        from copy import deepcopy
        from stronghold.decision_tree import recruitment
        from stronghold.pool_state import snapshot
        from types import SimpleNamespace
        groups = deepcopy(self.paid["search"]["groups"])
        groups[0]["on_offer"]["loss"] = 15
        market = SimpleNamespace(prices=snapshot()["ultimate_shop"]["upgrade_prices"])
        self.assertIsNone(recruitment(groups, [4, 0, 3] + [0]*11, "普通", market, True))

    def test_no_future_credit(self):
        result = experiment(bounties=[dict(round_no=3, coin=2, outcomes=["自己", "队友"])])
        self.assertNotIn("至少10块", str(result["search"]["policy"]))

    def test_brief_details_snapshot_and_text(self):
        with capture_report(True) as report:
            record_components("plan_collection", self.paid)
            key = next(iter(report.components))
            answer = accept_report_answer(response({"id": key}, decisions=[FORK]), [])
            saved, charts = load_report(dump_report(report, []))
        title, lead, sections = compose_report(saved, "运营", answer, charts)
        brief = report_sections(sections, False)
        self.assertEqual([s["kind"] for s in brief], ["decision_tree"])
        self.assertTrue(any(s["kind"] == "table" for s in report_sections(sections, True)))
        self.assertIn("早升和晚升的平均轮数", str(report_sections(sections, True)))
        self.assertEqual(text_report(saved, answer).count("\n有同名牌 →"), 1)
        self.assertNotIn("上场", str(brief))
        html = "".join(report_html_pages(title, lead, brief, ""))
        self.assertEqual(html.count('class="decision-node"'), 4)
        self.assertEqual(html.count('class="decision-arm"'), 8)

    def test_unselected_equipment_probe_stays_in_details_of_plan(self):
        with capture_report(True) as report:
            record_components("plan_collection", self.paid)
            plan = next(iter(report.components))
            record_calculation("lookup_ban_pool", lookup(4, "寻呼模块", plot="off", p_override=.2, rows=[10]))
            answer = accept_report_answer(response({"id": plan}), [])
            saved, charts = load_report(dump_report(report, []))
        sections = compose_report(saved, "逐轮拿齐", answer, charts)[2]
        self.assertNotIn("寻呼模块", str(report_sections(sections, False)))
        self.assertNotIn("寻呼模块", text_report(saved, answer))
        self.assertIn("寻呼模块", str(report_sections(sections, True)))
        self.assertIn("寻呼模块", text_report(saved, answer, details=True))
        saved.layout.append(("working-lookup_ban_pool", ""))
        selected = compose_report(saved, "同时看装备", answer, charts)[2]
        self.assertIn("寻呼模块", str(report_sections(selected, False)))
        self.assertIn("寻呼模块", text_report(saved, answer))

    def test_standalone_equipment_formula_survives_without_explicit_selection(self):
        with capture_report(True) as report:
            record_calculation("lookup_ban_pool", lookup(3, "电话", plot="off", p_override=.1, copies=2))
            answer = accept_report_answer(response(), [])
        self.assertIn("简易通讯机", text_report(report, answer))
        sections = compose_report(report, "几刷出两件电话", answer, [])[2]
        self.assertIn("简易通讯机", str(report_sections(sections, False)))

    def test_fixed_plan_must_not_inherit_another_tree(self):
        with capture_report(True) as report:
            record_components("plan_collection", experiment(search=False))
            key = next(iter(report.components))
            record_components("plan_collection", self.paid)
            answer = accept_report_answer(response({"id": key}), [])
            self.assertNotIn("至少10块", text_report(report, answer))
            self.assertNotIn("decision_tree", str(compose_report(report, "固定", answer, [])))

    def test_auxiliary_collection_search_does_not_override_the_chosen_route(self):
        from stronghold.level_route import plan_level_route
        with capture_report(True) as report:
            record_components("plan_collection", self.paid)
            record_components("plan_level_route", plan_level_route(
                round_no=2, level=2, budget=8, deadline=4, target=3))
            level = next(k for k in report.components if k.startswith("level-"))
            for block in ({"note": "合流后再买两张。"}, {"id": level}):
                with self.subTest(block=block):
                    answer = accept_report_answer(response(block), [])
                    saved, charts = load_report(dump_report(report, []))
                    sections = compose_report(saved, "路线", answer, charts)[2]
                    self.assertNotIn("decision_tree", [s["kind"] for s in report_sections(sections, False)])
                    self.assertNotIn("有同名牌", text_report(saved, answer))
                    self.assertIn("累计集齐率", text_report(saved, answer, details=True))
                    self.assertIn("累计集齐率", str(report_sections(sections, True)))
                    if "id" in block:
                        self.assertIn("当前升本价", text_report(saved, answer))

    def test_generic_tree_and_partial(self):
        with capture_report(True) as report:
            answer = accept_report_answer(response(decisions=[FORK]), [], partial=True)
            self.assertIn("没有 → 留在手里", answer)
            self.assertEqual(text_report(report, answer).count("有 → 上场"), 1)
            self.assertEqual(compose_report(report, "策略", answer, [])[2][0]["kind"], "decision_tree")

    def test_bounded_text_only_and_long_layout(self):
        for data in ([FORK]*5, [dict(FORK, when="<img>")], [dict(FORK, id="fake")],
                     [dict(FORK, choices=[["a", "ok"]])], [dict(FORK, after="字"*43)]):
            self.assertIsNone(from_prose(data, str.strip))
        tree = from_prose([dict(when="看"*26, choices=[["有"*14, "买"*38], ["无"*14, "等"*38]],
                                after="再"*42)]*4, str.strip)
        pages = report_html_pages("策略", "先看条件", [tree], "")
        self.assertGreater("".join(pages).count('class="decision-map"'), 1)
        for page in pages:
            self.assertEqual(page.count('class="decision-node"')*2, page.count('class="decision-arm"'))
