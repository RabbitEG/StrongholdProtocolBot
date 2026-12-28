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


class LessonReplay(unittest.IsolatedAsyncioTestCase):
    async def replay(self, last):
        store = KnowledgeStore()
        if not store.status().get("available"):
            self.skipTest("需本地资料库")
        query = {"query":{"catalog":{"stacking":True,"trait_contains":["奇迹"]}}}
        provider = TracingProvider([
            ModelTurn("", [ToolCall("lookup_ban_pool", json.dumps(query), "literal"),
                           ToolCall("search_reference", json.dumps({"query":"奇迹"}), "search")], []),
            ModelTurn(BAD, [], []), *[ModelTurn(last, [], []) for _ in range(5)]])
        assistant = Assistant(provider, store, router=Lookup(), public_search=False, require_numeric_workflow=True)
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer("哪些人可以叠奇迹", "g", "u")
        return reply, provider.requests, receipt.trace

    async def test_narrow_catalog_does_not_pass(self):
        reply, requests, trace = await self.replay(GOOD)
        self.assertIn("云迹", reply)
        self.assertIn("云迹", requests[0]["history"][-1]["content"])
        self.assertIn("自身", requests[0]["instructions"])
        self.assertIn("云迹", requests[2]["instructions"])
        self.assertIn("verified_answer", [e["stage"] for e in trace])
        self.assertIn("lesson_gap", [e["stage"] for e in trace])

    async def test_persistent_omission_never_verified(self):
        reply, _, trace = await self.replay(BAD)
        self.assertNotIn("verified_answer", [e["stage"] for e in trace])
        self.assertIn("云迹", reply)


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
