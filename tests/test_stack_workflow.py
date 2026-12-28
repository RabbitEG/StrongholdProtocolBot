"""Cross-check versioned roster evidence, model routing and player-visible answers."""
import json
import unittest

from stronghold import lessons, roster_identity
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.providers import ModelTurn
from stronghold.routing import AnalysisIntent, Work, checked_intent
from stronghold.report_components import build_components
from stronghold.skill_stacks import STACK_NAME, calculate_skill_stacks, placement_conflict
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider
from tests.test_lessons import GOOD, Lookup


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = KnowledgeStore()
        if not self.store.status().get("available"):
            self.skipTest("需要本地名册")

    async def answer(self, question, drafts):
        provider = TracingProvider([ModelTurn(draft, [], []) for draft in drafts])
        assistant = Assistant(provider, self.store, public_search=False, require_numeric_workflow=True, router=Lookup())
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer(question, "group", "user")
        return reply, receipt, provider.requests

    async def test_multi_match_recovers_from_single_result(self):
        wrong = "只有真理。"
        reply, receipt, _ = await self.answer("奥术和乌萨斯双盟约干员有哪些？几阶？", [wrong, wrong])
        self.assertFalse(receipt.failure, receipt.trace)
        self.assertIn("真理（2 阶）", reply)
        self.assertIn("塔露拉（6 阶）", reply)
        self.assertTrue(any(e["stage"] == "evidence_advisory" for e in receipt.trace))
        self.assertTrue(reply.startswith(wrong))

    async def test_claimed_tool_call_cannot_replace_grounded_lookup(self):
        bad = '<｜｜DSML｜｜ calls><｜｜DSML｜｜ invoke name="lookup_operator">'
        good = "两边都能加的是安洁莉娜，按刷新次数在休整期结束时结算。"
        reply, receipt, requests = await self.answer("谁能同时叠奇迹和叙拉古？", [bad, good])
        self.assertFalse(receipt.failure, receipt.trace)
        self.assertIn("安洁莉娜", reply)
        self.assertNotIn("DSML", str(requests[-1]["history"]))
        self.assertFalse(requests[-1]["tools"])

    async def test_listing_supplements_conditional_sources(self):
        q = "所有能叠奇迹的干员"
        self.assertEqual(lessons.listing_request(q), "奇迹")
        reply, receipt, _ = await self.answer(q, [GOOD])
        self.assertFalse(receipt.failure, receipt.trace)
        for name in ("华法琳", "塞雷娅", "淬羽赫默", "空弦", "云迹"):
            self.assertIn(name, reply)
        direct = lessons.stack_sources(self.store, "奇迹")
        names = "、".join(lessons.required_names(direct))
        self.assertTrue(lessons.listing_gap(direct, "只有" + names + "能叠奇迹"))
        self.assertTrue(lessons.listing_gap(direct, names + "。另有11名干员通过邻格、整备区或授予特质传导。"))
        self.assertFalse(lessons.listing_gap(direct, names + "。另有8名干员通过邻格、整备区或授予特质传导。"))

    def test_cross_bond_source_intersection(self):
        for bonds, targets in ((["奇迹", "叙拉古"], {"安洁莉娜"}), (["炎", "维多利亚"], {"烛煌", "魔王"})):
            result = lessons.source_evidence(self.store, "谁能同时叠", bonds)
            self.assertEqual(set(result["本体可分别增加所有所问盟约的候选"]), targets)
            self.assertNotIn("复奏", result["干员"])
            self.assertTrue(all(r["常驻已查"] == 142 for r in result["逐盟约"]))

    def test_no_elite_column_and_hypothetical_conversion(self):
        def case(name, bond, **kw):
            return dict(target=name, elite=True, covenant=bond, supports=[dict(name="华法琳",elite=False)],
                        coach=0, checkpoints=[5], **kw)
        outcomes = calculate_skill_stacks(store=self.store, cases=[
            case("奥斯塔", "叙拉古"), case("鸿雪","奇迹",conversion="奇迹"),
            case("鸿雪","灵巧",conversion="灵巧")])["cases"]
        self.assertEqual(next(p["stacks"] for p in outcomes[0]["checkpoints"] if p["casts"]==5),5)
        self.assertFalse(outcomes[1]["conversion_available"])
        self.assertIn("假设", "".join(outcomes[1]["warnings"]))
        self.assertTrue(outcomes[2]["conversion_available"])
        self.assertEqual(outcomes[2]["conversion_partners"],["灵巧涡轮手套"])
        self.assertEqual([x["name"] for x in outcomes[2]["sources"]],["普通华法琳"])

    def test_support_facing_comes_from_the_applied_trait(self):
        result = calculate_skill_stacks(store=self.store, cases=[dict(
            target="云迹", elite=True, covenant="奇迹", coach=0, checkpoints=[2],
            supports=[dict(name=n, elite=False) for n in ("阿米娅", "华法琳", "Mon3tr")])])
        self.assertEqual(result["cases"][0]["front_sources"], ["阿米娅", "华法琳"])
        tools = [(STACK_NAME, result)]
        self.assertIn("云迹在阿米娅身前一格", placement_conflict(tools, "普通阿米娅在云迹身前提供增益"))
        self.assertIn("华法琳须面向云迹", placement_conflict(tools, "华法琳站在精锐云迹的身前一格"))
        for text in ("云迹在阿米娅身前一格", "不是普通阿米娅在云迹身前", "华法琳在云迹身前无法触发",
                     "Mon3tr在云迹身前也可以"):
            self.assertFalse(placement_conflict(tools, text))
        self.assertIn("阿米娅、华法琳相邻并面向云迹", build_components(STACK_NAME, result)[0]["rows"][0][2])


class RouteTests(unittest.TestCase):
    def test_visible_names_in_identity_result(self):
        identity = roster_identity.RosterIdentity("莱叙", ("莱塔尼亚","叙拉古"), ("复奏",), None)
        self.assertTrue(roster_identity.gap(identity, json.dumps({"blocks":[{"id":"复奏"}],"conclusion":"未知"})))
        self.assertFalse(roster_identity.gap(identity, "对应复奏。"))

    def test_layer_questions_distinguished_from_battle_or_timing(self):
        question = "精锐鸿雪和精锐云迹各开技4次，精准和奇迹都已激活，分别能加多少层？"
        for work, goal in ((Work.EVENTS, "event_count"), (Work.BATTLE, "battle_damage")):
            wrong = AnalysisIntent(work,"L1",False,True,True,False,False,True,True,False,None,(goal,))
            intent = checked_intent(question, wrong)
            self.assertIs(intent.work, Work.CALCULATION)
            self.assertFalse(intent.objectives)
            for extra in ("再比较伤害","120秒实际能开几次技能", "这对下轮输出影响多大"):
                self.assertIs(checked_intent(question+extra,wrong).work,work)
