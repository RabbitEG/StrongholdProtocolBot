"""Replay a narrow catalog search followed by a confident, incomplete list."""
import json
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider


class Lookup:
    async def route(self, *args, **kwargs):
        return RouteResult(Topic.STRONGHOLD, AnalysisProfile.LOOKUP,
                           AnalysisIntent(Work.LOOKUP, "L1", False, False, False, False,
                                          False, False, False, False, None))


BAD = "能直接叠奇迹的只有安洁莉娜、维娜·维多利亚和遥。阿米娅可以额外加层。"
GOOD = ("云迹、安洁莉娜、维娜·维多利亚和遥能直接叠。镜匠给附加盟约加层。"
        "夏栎和星源要求奇迹当前层数最高。阿米娅能增幅战斗中的叠层。")


class ContextChecks(unittest.TestCase):
    def test_related_traits_distinguish_copy_recipient_and_holder(self):
        from stronghold.lessons import related_traits
        store = KnowledgeStore()
        if not store.status().get("available"):
            self.skipTest("需本地资料库")
        rows = related_traits(store, "复制叠层", {"塞雷娅"}, ["坚守"])["休整结束可复制的加层来源"]
        sources = {r["干员"]: r for r in rows}
        self.assertIn("坚守", sources["罗比菈塔"]["盟约"])
        self.assertNotIn("坚守", sources["帕拉斯"]["盟约"])
        self.assertNotIn("W", sources)
        self.assertEqual(related_traits(store, "面板多少", {"塞雷娅"}, ["坚守"]), {})
        skills = related_traits(store, "开技叠精准", {"雪猎"}, ["精准"])
        self.assertIn("华法琳", [r["干员"] for r in skills["能授予开技效果的干员，未确认上场"]])
        unit, = skills["开技者的资格，未计装备或队友"]
        self.assertEqual(unit["不属于该干员的所问盟约"], [])
        case = related_traits(store, "叠层", {"塞雷娅"}, ["坚守"])
        self.assertEqual(case["复制者的取得限制"]["只靠基础收入能升至对应本数的最早轮次"], 8)
        self.assertEqual(case["复制者的取得限制"]["能买下的最早条件轮次"], 9)
        self.assertEqual(case["同一假设下的终局示例"]["从零计算的合计贡献"], 448)
        self.assertEqual(len(case["同一假设下的终局示例"]["仅比较上列点名普通人口上界"]), 2)
        self.assertEqual(case["复制者的取得限制"]["当轮手刷见到后买下还差"], 4)
        self.assertIn(["精锐涤火杰西卡", 64, 128, 256],
                      case["复制的结算口径"]["条件成立后剩余一二四次时两人贡献的理论层数"])
        income = related_traits(store, "省钱吗", set(), ["叙拉古"])
        self.assertTrue({"奥斯塔", "安洁莉娜", "铃兰"} <= {r["干员"] for r in next(iter(income.values()))})

    def test_copy_adds_each_wearer_and_checks_which_row_they_are_on(self):
        from stronghold.lessons import _copy_limits
        rows = [{"干员":"甲", "特质":["<休整期结束时>同一行每有1名干员，使已激活的【坚守】层数+3"]},
                {"干员":"乙", "特质":["<休整期结束时>使自身已激活的盟约层数+15"]}]
        [limit] = _copy_limits(rows, ["坚守"])["点名加层"]
        self.assertEqual(limit["常规人数下两人每次合计的算术上界"], 48)
        self.assertIn("各自", limit["原持有者与复制者合计乘数"])
        self.assertFalse(_copy_limits(rows, ["维多利亚"])["点名加层"])

    def test_layer_slope_and_damage_depend_on_scope(self):
        from stronghold.lessons import layer_comparison
        bonds = ["谢拉格", "维多利亚"]
        self.assertIsNone(layer_comparison("哪些人", bonds))
        result = layer_comparison("增伤临界", bonds)
        self.assertEqual([p[-1] for p in result["依次为权重_截距_斜率_首次严格领先层数"]],
                         [1, 17, 151, None, None])
        rows = layer_comparison("叠层差", ["奥术", "乌萨斯"])["列为奥术层数_阻挡主跳增量_奥术附跳增量"]
        self.assertAlmostEqual(rows[1][1], 1.3575*50.25-1.35*50)
        self.assertAlmostEqual(rows[1][2], .0075*36)
        self.assertIsNone(layer_comparison("叠层差", ["乌萨斯"]))

    def test_refresh_estimate_uses_the_requested_span_and_does_not_assert_a_lineup(self):
        from stronghold.refresh_income import interval_reference
        members = {"奥斯塔", "铃兰", "安洁莉娜"}
        for q in ("第十一轮到十二轮经济", "11-12回合收益"):
            v = interval_reference(q, members)
            self.assertEqual(v["区间含首尾"], [11, 12])
            self.assertEqual(v["基础资金合计"], 22)
            rows = v["依次是方案、合计省费、末尾余次、含基础收入的总等价经济"]
            self.assertEqual(rows[0][1:], [6, 0, 28])
            self.assertEqual(rows[-1][1:], [0, 6, 22])
            self.assertGreater(rows[2][1], rows[1][1])
        self.assertIsNone(interval_reference("10-12轮收益", {"铃兰"}))
        for q in ("10-16轮收益", "10-12轮和13到15轮经济", "12至10轮经济", "第十轮经济", "1-2轮阵容"):
            self.assertIsNone(interval_reference(q, members))

    def test_consumable_slots_and_deployment_counter_are_scoped(self):
        from stronghold.equipment_rules import consumed_on_equip
        self.assertEqual(consumed_on_equip("先装盟约之币再用驮兽储蓄罐"), ["盟约之币", "驮兽储蓄罐"])
        self.assertEqual(consumed_on_equip("博士投影和乌萨斯呼吸器"), [])
        from stronghold.operator_aliases import OperatorAliases
        store = KnowledgeStore()
        if not store.status().get("available"):
            self.skipTest("需本地资料库")
        bot = Assistant(TracingProvider([]), store)
        aliases = OperatorAliases()
        coin = bot._search("盟约之币", 3, core=True, aliases=aliases)
        self.assertIn("不持续占位", coin["consume_slots"]["装备时销毁"])
        mask = bot._search("乌萨斯呼吸器", 3, core=True, aliases=aliases)
        self.assertIn("部署序号", mask["equipment_stack_rule"]["计数"])
        self.assertNotIn("consume_slots", mask)

    def test_context_does_not_treat_cold_targets_as_a_shop_lock(self):
        from stronghold.model_paths import decision_checks
        self.assertNotIn("商店", decision_checks("只打冻结目标，增伤多少？"))
        self.assertIn("解除冻结", decision_checks("有免费刷，能保住原牌吗"))
        self.assertIn("触发", decision_checks("开技给谁加层"))
        self.assertIn("差分", decision_checks("叠层新增的部分"))
        self.assertIn("原图", decision_checks("上次这场怎么这么高"))

class LessonReplay(unittest.IsolatedAsyncioTestCase):
    async def replay(self, last):
        store = KnowledgeStore()
        if not store.status().get("available"):
            self.skipTest("需本地资料库")
        query = {"query":{"catalog":{"stacking":True,"trait_contains":["奇迹"]}}}
        provider = TracingProvider([
            ModelTurn("", [ToolCall("lookup_ban_pool", json.dumps(query), "literal"),
                           ToolCall("search_reference", json.dumps({"query":"奇迹"}), "search")], []),
            ModelTurn(last, [], [])])
        assistant = Assistant(provider, store, router=Lookup(), public_search=False, require_numeric_workflow=True)
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer("哪些人可以叠奇迹", "g", "u")
        return reply, provider.requests, receipt.trace

    async def test_stack_sources_available_before_synthesis(self):
        reply, requests, trace = await self.replay(GOOD)
        self.assertIn("云迹", reply)
        self.assertIn("云迹", requests[0]["history"][-1]["content"])
        self.assertIn("自身", requests[0]["instructions"])
        self.assertEqual(len(requests),2)
        self.assertIn("verified_answer", [e["stage"] for e in trace])
        self.assertNotIn("lesson_gap", [e["stage"] for e in trace])

    async def test_no_posthoc_insertion_of_stack_sources(self):
        reply, _, trace = await self.replay(BAD)
        self.assertEqual(reply,BAD)
        self.assertNotIn("lesson_gap", [e["stage"] for e in trace])


class LessonRules(unittest.TestCase):
    def test_examples_are_discoverable_but_never_injected(self):
        from stronghold import lessons
        book = lessons.notebook()
        entries = book["lessons"]
        self.assertEqual(len(entries), len({r["id"] for r in entries}))
        for r in entries:
            matches = lessons.match(r["example"], book)
            self.assertIn(r, matches)
            self.assertNotIn(r["example"], lessons.reminders(matches))
            self.assertNotIn(r["miss"], lessons.reminders(matches))
        self.assertFalse(lessons.match("哪些人能叠奇迹", dict(book, patch="2.0")))
        self.assertFalse(lessons.match("技能消耗多少技力", book))
        self.assertLessEqual(len(lessons.match("哪些人叠层，如何提升全队占比，配装怎么反超", book)), 2)

    def test_trigger_instances_use_versioned_rule_without_picking_the_actor(self):
        from stronghold import lessons
        ref = lessons.notebook()
        cases = [("多只都能触发么", True), ("同名会不会给两次层数", True),
                 ("对着同一个目标能加层吗", True), ("手牌两张该买谁", False)]
        for query, expected in cases:
            matched = lessons.match(query, ref)
            self.assertEqual(any(x["id"] == "trait-trigger-count" for x in matched), expected)
            if expected:
                self.assertIn("逐枚", lessons.reminders(matched))
                self.assertNotIn("铃兰", lessons.reminders(matched))
            self.assertFalse(lessons.match(query, dict(ref, calculator_baseline_matches=False)))

    def test_limited_questions_do_not_require_the_full_pool(self):
        from stronghold.lessons import listing_request
        for q in ["谁能叠奇迹","奇迹的叠层干员有哪些？","哪些人能给奇迹加层","哪些干员可以叠奇迹"]:
            self.assertEqual(listing_request(q), "奇迹")
        for q in ["只看二本，谁能叠奇迹","谁叠奇迹最快","哪些人能叠奥术和奇迹",
                  "云迹可以叠奇迹吗","哪些人不能叠奇迹","哪些人叠奇迹时会加技力","哪些人可以叠奇迹，限开技"]:
            self.assertIsNone(listing_request(q), q)

    def test_recipient_roles_and_all_known_indirect_names(self):
        from stronghold.lessons import stack_sources, required_names, listing_gap
        store = KnowledgeStore()
        if not store.status().get("available"):
            self.skipTest("需本地资料库")
        result = stack_sources(store,"奇迹")
        self.assertEqual(result["常驻已查"],142)
        self.assertFalse(result["缺资料"])
        rows = {r["干员"]:r["途径"] for r in result["来源"]}
        for name, role in [("云迹","自身所属"),("镜匠","全类"),("星源","最高层"),("空弦","邻格"),
                           ("华法琳","授予"),("阿米娅","增幅"),("Mon3tr","提高上限"),("遥","点名")]:
            self.assertIn(role, rows[name])
        for name in ("复奏","怒潮凛冬","星极","魔王"):
            self.assertNotIn(name, rows)
        self.assertTrue(listing_gap(result, BAD))
        self.assertFalse(listing_gap(result, GOOD))
        self.assertTrue(listing_gap(dict(result, 缺资料=["甲"]), GOOD))
        # Native membership grants missed by a literal description search across 19 bonds.
        expected = {
            "哈洛德":"维多利亚 谢拉格", "云迹":"灵巧 奇迹", "渡桥":"远见", "旅骨":"伊比利亚 精准",
            "瑕光":"卡西米尔 突袭", "忍冬":"叙拉古 迅捷", "空弦":"精准 远见", "青枳":"坚守 迅捷",
            "余":"炎", "霍尔海雅":"奥术 精准", "夜莺":"聚合", "佩佩":"萨尔贡 灵巧", "隐德来希":"灵巧 不屈",
            "锏":"卡西米尔 谢拉格 莱塔尼亚", "帕拉斯":"灵巧 助力",
        }
        for name, bonds in expected.items():
            for bond in bonds.split():
                self.assertIn(name,required_names(stack_sources(store,bond)),bond)
        syn = stack_sources(store,"叙拉古")
        self.assertIn("拉普兰德",listing_gap(syn, "、".join(n for n in required_names(syn) if n!="拉普兰德")))
        for c in ("独行","绝技","协防干员","调和"):
            self.assertFalse(stack_sources(store,c)["可叠层"])
        self.assertIn("镜匠",required_names(stack_sources(store,"投资人")))
        for c in ("萨尔贡","不屈"):
            self.assertIn("森蚺",required_names(stack_sources(store,c)))
        hidden = json.dumps({"conclusion": BAD, "blocks": [{"id":"云迹", "note":"星源、夏栎和镜匠另计。"}]})
        self.assertIn("云迹",listing_gap(result, hidden))
