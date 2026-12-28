"""Exercise request preparation and evidence, without sending model requests."""
from pathlib import Path
import unittest

from stronghold import static_hits as hits
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BattleEngine
from stronghold.decision_flow import (
    conversion_ratio, is_battle_damage_comparison, is_secondary_conversion_comparison,
    open_build_choice, requires_event_experiment,
)
from stronghold.conversion_analysis import compare_secondary_conversion
from stronghold.packet_evidence import measured_tables, paired_scans
from stronghold.report_components import build_components
from stronghold.routing import Topic, TopicRouter
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider
from tests.test_route_paths import response


PACKET = "打胄的一段真伤，面板是6220加上每层40，之后乘8，按领袖规则有没有限伤？781、782、783层实际扣血多少？"
BOTH = "保持同样三档和同一领袖，开关限伤各算一次，表里同时放判定伤害和实扣。"
TRADE = ("六叙380层，转谢后3谢90层，转维后3维80层且已装备。只比盟约伤害倍率，"
         "寒冷时打出的基准伤害占一半，哪个高？占多少时打平？")


class ScopeTest(unittest.TestCase):
    def test_two_settings_require_all_original_samples_in_both_scans(self):
        scope = hits.ComparisonScope.requested(BOTH, (), {}, previous=[PACKET])
        self.assertEqual(scope.grid.layers, (781, 782, 783))
        self.assertEqual(scope.grid.limits, (False, True))
        self.assertEqual(len(scope.grid.expected()), 6)
        args = dict(cases=[dict(label="真伤", kind="true", attack=6220, attack_step=40, scale=8)])
        on = hits.calculate(**args, points=[781,782,783], hit_limit=True)
        short = hits.calculate(**args, points=[781,783], hit_limit=False)
        off = hits.calculate(**args, points=[781,782,783], hit_limit=False)
        for item in (on, short):
            scope.observe(hits.NAME, item, "hit", set())
        self.assertIn("782层", scope.missing_text())
        scope.observe(hits.NAME, off, "hit", set())
        self.assertFalse(scope.missing_text())
        trials = paired_scans([on, off], list(scope.grids.values()))
        table, = measured_tables(trials, scope.grid, "hit").tables
        self.assertEqual(table["headers"], ["伤害段与目标", "层数", "判定伤害", "关闭实扣", "开启实扣"])
        self.assertIn("判定伤害", table["note"])
        self.assertEqual(table["rows"], [
            ["真伤 · 胄", "781", "299,680", "299,680", "299,680"],
            ["真伤 · 胄", "782", "300,000", "300,000", "0"],
            ["真伤 · 胄", "783", "300,320", "300,320", "0"]])

    def test_retains_segments_only_when_reusing_the_same_hit(self):
        first = "第一段物理和第二段法术，0、80层的单段实伤各是多少？求合计。"
        for q in ("开启和关闭限伤各算一次。", "限伤开关都测。", "那就分别开限伤和关限伤。",
                  "同一个领袖，开关限伤各算一次。", "开关限伤都算，别的都一样。",
                  "每段开关限伤各算一次。", "原样开和关限伤都算。"):
            scope = hits.ComparisonScope.requested(q, (), {}, previous=[first])
            self.assertEqual(len(scope.grid.expected()), 8, q)
            self.assertTrue(scope.grid.total)
        for q in ("新问题，开关限伤各算一次。", "换成锏对胄，开关限伤各算一次。",
                  "只算第二段，开启和关闭限伤各算一次。", "上份报告有没有关限伤？",
                  "改为整场输出，开关限伤都算。"):
            scope = hits.ComparisonScope.requested(q, (), {}, previous=[first])
            self.assertFalse(scope.grid.layers, q)
        changed = hits.ComparisonScope.requested("改算10、20层，限伤开关都算。", (), {}, previous=[first])
        self.assertEqual(changed.grid.layers, (10, 20))
        for history in ([], ["限伤规则是什么？"], [first, "三本手里4块能买谁？"],
                        ["想算前10秒的总伤害，限伤怎么设置？"]):
            scope = hits.ComparisonScope.requested(BOTH, (), {}, previous=history)
            self.assertFalse(scope.grid.layers)

    def test_same_packet_type_and_all_named_attackers_are_preserved(self):
        q = "同一段真伤，开关限伤各算一次，列出每段实际伤害。"
        self.assertTrue(hits.repeat_packet(q, [PACKET]))
        self.assertFalse(hits.repeat_packet(q.replace("真伤", "物理"), [PACKET]))
        first = "锏和逻各斯分别在100、200层打出的一段真伤，实际扣血各多少？"
        scope = hits.ComparisonScope.requested(q, ["锏", "逻各斯"], {}, previous=[first])
        self.assertEqual(set(scope.grids), {"锏", "逻各斯"})
        self.assertEqual(scope.grid.layers, (100, 200))
        self.assertEqual(sum(len(g.expected()) for g in scope.grids.values()), 8)

    def test_only_conditional_multipliers_do_not_require_a_battle(self):
        for q in (TRADE, "转维和转谢，寒冷覆盖率多少时两边增伤打平？",
                  "转职谢拉格或维多利亚，纯倍率哪边高？"):
            self.assertTrue(is_secondary_conversion_comparison(q), q)
            self.assertFalse(is_battle_damage_comparison(q), q)
        for q in ("转谢或转维，全场总伤害多少层打平？", "六叙转谢后总伤害多久超过转维？",
                  "谢拉格和维多利亚谁的伤害先超过对方？"):
            self.assertTrue(is_battle_damage_comparison(q), q)
        for q in ("谢拉格和维多利亚的触发条件是什么？", "转谢和转维共用一颗球合法吗？",
                  "转谢后同一人每段的伤害是多少？"):
            self.assertFalse(is_secondary_conversion_comparison(q), q)

    def test_table_identifies_damage_share_and_reports_when_no_tie_exists(self):
        def note(**changes):
            args = dict(primary_layers=380, kjerag_layers=90, victoria_layers=80,
                        cold_damage_share=0.5, victoria_output_multiplier=1)
            result = compare_secondary_conversion(**(args | changes))
            return build_components("compare_secondary_conversion", result)[0]["note"]

        self.assertIn("可受益基准伤害", note())
        self.assertIn("伤害占比达到 64.00%", note())
        self.assertIn("转维多利亚始终更高", note(kjerag_members=2))
        self.assertIn("转谢拉格始终更高", note(victoria_equipped=False))
        self.assertIn("所有占比", note(kjerag_members=2, victoria_equipped=False))
        self.assertNotIn("始终更高", note(kjerag_members=2, baseline_damage=0))

    def test_given_damage_share_can_be_compared_without_event_simulation(self):
        for q in (TRADE, "转维还是转谢，寒冷覆盖多少时两边增伤打平？",
                  "转谢和转维，纯倍率哪个高？", "转维还是转谢，寒冷基准伤害占比多少时追平？"):
            with self.subTest(q=q):
                self.assertTrue(conversion_ratio(q))
                self.assertFalse(requires_event_experiment(q))
                self.assertFalse(open_build_choice(q))
        for q in ("转谢还是转维，寒冷覆盖50%，打领袖哪个强？",
                  "转谢还是转维，考虑技能倍率和实际输出。",
                  "转谢还是转维，100秒累计伤害里寒冷伤害占比有多少？",
                  "转谢还是转维，比较盟约倍率和整场输出。"):
            with self.subTest(q=q):
                self.assertFalse(conversion_ratio(q))
                self.assertTrue(requires_event_experiment(q))


class Prepared(BaseException):
    pass


class Capture(TracingProvider):
    async def request(self, instructions, history, tools, **kw):
        self.requests.append((instructions, [t["name"] for t in tools], history))
        raise Prepared


class EntryTest(unittest.IsolatedAsyncioTestCase):
    async def prepare(self, question, previous=None, path=None, *, fresh=False, engine=False):
        provider = Capture([])
        router = None
        if path:
            proposal = response(paths=path.split("+"), followup=False)
            router = TopicRouter(mode="model", model_primary=TracingProvider([proposal]))
            self.addAsyncCleanup(router.aclose)
        bot = Assistant(provider, KnowledgeStore(), router=router, require_numeric_workflow=True,
                        allow_python=True, public_search=False,
                        battle_engine=BattleEngine(Path('.'), Path('node')) if engine else None)
        if previous:
            conversation = bot._conversation(("local", "test"))
            conversation.exchanges.append((Topic.STRONGHOLD, previous, ""))
            conversation.local_questions = (previous,)
        with capture_answer_receipt() as receipt, self.assertRaises(Prepared):
            await bot.answer(question, "local", "test", context_mode="fresh" if fresh else "auto")
        (instructions, names, history), = provider.requests
        self.assertEqual(len(set(names)), len(names))
        return instructions, names, history, receipt

    async def test_limit_request_reaches_scan_with_its_prior_question(self):
        for path in (None, "hit", "calculation", "calculation+hit"):
            with self.subTest(path=path):
                prompt, names, history, receipt = await self.prepare(BOTH, PACKET, path)
                self.assertIn(hits.NAME, names)
                self.assertIn("6220", str(history))
                self.assertIn("points=[781, 782, 783]", prompt)
                self.assertIn("hit_limit=false", prompt)
                self.assertNotIn("不传 max_x 或步长", prompt)
                if path:
                    route = next(e for e in receipt.trace if e["stage"] == "route")
                    self.assertEqual(route["paths"], path.split("+"))
        for q, fresh in (("开关限伤各算一次。", True), ("另问，开关限伤各算一次。", False)):
            prompt, _, history, _ = await self.prepare(q, PACKET, "hit", fresh=fresh)
            self.assertNotIn("6220", str(history))
            self.assertNotIn("points=[781, 782, 783]", prompt)

    async def test_engine_can_be_available_without_turning_a_ratio_into_a_fight(self):
        for q in (TRADE, "转维还是转谢，寒冷时基准伤害占比多少能追平？"):
            with self.subTest(q=q):
                prompt, names, _, receipt = await self.prepare(q, engine=True)
                self.assertIn("compare_secondary_conversion", names)
                self.assertIn("基准伤害占比", prompt)
                plan = next(e for e in receipt.trace if e["stage"] == "plan")
                self.assertNotEqual(plan["goal"], "battle")

    async def test_conversion_and_packet_are_not_confused_with_the_whole_fight(self):
        for path in (None, "conversion", "calculation", "lookup"):
            with self.subTest(path=path):
                prompt, names, _, receipt = await self.prepare(TRADE, path=path)
                self.assertIn("compare_secondary_conversion", names)
                self.assertIn("基准伤害占比", prompt)
                if path:
                    self.assertEqual(next(e for e in receipt.trace if e["stage"] == "route")["paths"], [path])
        prompt, _, _, _ = await self.prepare("转谢后整场伤害几层能打平转维？", path="battle")
        self.assertNotIn("仅比较盟约倍率", prompt)
