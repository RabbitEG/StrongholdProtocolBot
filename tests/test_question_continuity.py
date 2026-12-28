"""Repeated prompts and follow-ups keep the right experiment without sharing answers."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.group_memory import GroupMemory
from stronghold.providers import ModelTurn
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider
from tests.test_battle_findings import RecordedEngine
from tests.test_requested_battle import Router, Store, experiment, request


class ChainedQuestions(unittest.IsolatedAsyncioTestCase):
    root = "三奥术200层，逻各斯 S1 和 S3 对固定靶防御1200、法抗35，打90战斗秒，种子51，比较两种方案累计伤害。"
    resistance = "其余条件不变，只把法抗改成65。"
    defense = "其余条件不变，改成1500防御。"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/"memory.sqlite3"
        self.db = GroupMemory(self.path)

    async def ask(self, question, *runs, follow=True, user="user", group="group", reply_to=None, tag=""):
        report = ModelTurn("S3累计伤害200，S1累计伤害100，提升100%。" + tag, [], [])
        turns = []
        for index, args in enumerate(runs):
            turns.extend([ModelTurn("", [experiment(args, str(index))], []), report])
        model = TracingProvider(turns+[report]*3)
        engine = RecordedEngine()
        # Exercise a fresh Assistant and database connection after every turn.
        app = Assistant(model, Store(), router=Router(follow), battle_engine=engine,
                        require_numeric_workflow=True, public_search=False, group_memory=GroupMemory(self.path))
        with patch("stronghold.assistant.project_experiment", return_value={}), \
             patch("stronghold.assistant.compact_tool_result",
                   side_effect=lambda key, value, **k: value if key == "initial_evidence" else {}), \
             capture_answer_receipt() as receipt:
            reply = await app.answer(question, group, user, reply_message_id=reply_to)
        self.assertIsNotNone(receipt.exchange_id, (reply, receipt.trace))
        payload = json.loads(model.requests[0]["history"][-1]["content"].split("：\n",1)[1].split("\n当前提问：\n",1)[0])
        return receipt, payload, len(engine.requests), str(model.requests[0]["history"])

    def lineage(self, receipt, session=1):
        return self.db.parent_questions("group",session,receipt.exchange_id)

    async def test_three_rounds_reject_wrong_data_then_repair(self):
        first, *_ = await self.ask(self.root,request(seconds=90,defense=1200,resist=35,seed=51),follow=False)
        self.assertFalse(first.failure)
        second, *_ = await self.ask(self.resistance,request(seconds=90,defense=1200,resist=65,seed=51))
        self.assertFalse(second.failure)
        self.db.add_exchange("group",1,"other","stronghold","固定靶500层奥术，300战斗秒，种子3", "群友回答。")
        bad = request(defense=1500,resist=65,layers=500)
        good = request(seconds=90,defense=1500,resist=65,seed=51)
        third, payload, count, _ = await self.ask(self.defense,bad,good)
        self.assertFalse(third.failure,third.trace)
        self.assertEqual(count,2)
        self.assertEqual(self.lineage(third),(self.root,self.resistance,self.defense))
        self.assertEqual(payload["玩家明确指定的技能"],{"逻各斯":[1,3]})
        self.assertEqual(payload["主实验需满足的题设"],"固定靶，90战斗秒，防御1500，法抗65，3奥术200层，种子51")
        self.assertNotIn("300战斗秒",payload["沿用的玩家题干（从早到晚）"])

    async def test_cross_member_quote_forks_and_repeating_followup_recomputes(self):
        root = self.db.add_exchange("group",1,"author","stronghold",self.root,"旧假设打360秒。")
        self.db.bind_reply("group",root,"23700")
        self.db.add_exchange("group",1,"user","stronghold","固定靶法抗99，种子888。","我的其他问题。")
        second, *_ = await self.ask(self.resistance,request(seconds=90,defense=1200,resist=65,seed=51),
                                    reply_to="23700",follow=False)
        self.assertEqual(self.lineage(second),(self.root,self.resistance))
        args = request(seconds=90,defense=1500,resist=65,seed=51)
        third, *_ = await self.ask(self.defense,args,tag="禁止复用的旧答复。")
        repeated, payload, count, history = await self.ask(self.defense,args)
        self.assertEqual(count,1)
        self.assertNotIn("禁止复用的旧答复",history)
        self.assertEqual(self.lineage(repeated), self.lineage(third))
        self.assertIn("90战斗秒",payload["主实验需满足的题设"])
        fork, payload, *_ = await self.ask(self.defense,request(seconds=90,defense=1500,resist=35,seed=51),
                                          reply_to="23700")
        self.assertEqual(self.lineage(fork),(self.root,self.defense))
        self.assertIn("法抗35",payload["主实验需满足的题设"])

    async def test_new_question_session_and_resume(self):
        self.db.add_exchange("group",1,"user","stronghold",self.root,"旧答案。")
        self.db.start_context("group","user")
        new, payload, *_ = await self.ask(self.resistance,request(resist=65))
        self.assertNotIn("沿用的玩家题干（从早到晚）",payload)
        self.assertEqual(self.lineage(new,2),(self.resistance,))
        self.db.resume_context("group",1)
        resumed, payload, *_ = await self.ask(self.resistance,request(seconds=90,defense=1200,resist=65,seed=51))
        self.assertEqual(self.lineage(resumed),(self.root,self.resistance))
        other, *_ = await self.ask("逻各斯两种技能打固定靶100秒各多少伤害？",request(),follow=False)
        self.assertEqual(len(self.lineage(other)),1)

    async def test_explicit_reset_breaks_a_false_model_continuation(self):
        self.db.add_exchange("group",1,"user","stronghold",self.root,"旧条件。")
        new, payload, *_ = await self.ask("另开一题，不沿用上题条件。逻各斯 S1 和 S3 打固定靶100秒。", request())
        self.assertNotIn("本轮承接的问答",payload)
        self.assertEqual(len(self.lineage(new)),1)
        self.assertIsNone(new.failure)

    async def test_roster_followup_survives_prior_turn_window(self):
        store=KnowledgeStore()
        if store.status().get("patch") != "1.0.1" or not store.roster():
            self.skipTest("需要当前版本的干员名册")
        questions=("ban炎灵奥不屈乌萨斯谢叙莱坚守助力，四本还剩谁","那五阶呢","那三阶呢","那四阶呢","那五本呢")
        for q in questions:
            app=Assistant(object(),store,public_search=False,group_memory=GroupMemory(self.path))
            with capture_answer_receipt() as rec:
                answer=await app.answer(q,"group","user")
            self.assertIsNone(rec.failure)
        self.assertIn("5 阶常驻调配池剩 15 / 25 人",answer)
        self.assertEqual(self.lineage(rec),questions)
