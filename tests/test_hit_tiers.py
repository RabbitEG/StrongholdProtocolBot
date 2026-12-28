import tempfile
from pathlib import Path
import unittest

from stronghold.group_memory import GroupMemory
from stronghold.tasks import TaskStore
from stronghold import static_hits as hits
from stronghold.report_math import packet_working
from stronghold.question_edits import linked_question
from tests.test_task_store import job
from tests.test_math_reports import scenario

FIRST = "六维改为三维，伤害降低多少百分比"
NEXT = "若把现在的三卡改成六卡，相比六维三卡的时候，又总伤怎么变化"


def payload(*, wrong=False):
    args = scenario()
    args["inspiration"]["deployments"] = 10
    args["inspiration"]["bonus_parts"] += [dict(name="模组",pct=8)]
    cases = []
    for cold in (True,False):
        for tier, name in ((6,"六维三卡"),(6 if wrong else 3,"六维六卡" if wrong else "三维六卡")):
            group = name + ("寒冷" if cold else "未寒冷")
            for c in args["cases"]:
                cases.append(dict(c,cold=cold, label=group+"｜"+c["label"],strike=group,
                                  transfer_loadout=dict(c["transfer_loadout"],victoria_members=tier)))
    return dict(args,cases=cases)


def comparison(**kw):
    return hits.calculate(**payload(**kw))


class LiveFollowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.memory = GroupMemory(Path(temp.name)/"test.sqlite3")
        self.store = TaskStore(self.memory,"account","group")
        self.memory.add_exchange("group",1,"alice","stronghold","先按六维","旧回答")
        item = job(1,question=FIRST)
        item.command.context_mode="follow"
        self.parent = self.store.begin(self.store.admit(item).id, {})

    def follow(self, mid, text=NEXT, author="alice", quote=None):
        item=job(mid,author,question=text)
        item.command.context_mode="follow"
        item.reply_message_id=quote
        return self.store.admit(item)

    def test_follow_pins_own_pending_question_even_after_restart(self):
        self.store.admit(job(2,"bob","别人的问题"))
        child = self.follow(4)
        self.store.update(self.parent.id,stage="complete")
        saved = TaskStore(self.memory,"account","group").inherited(child)
        self.assertIn(FIRST,saved)
        self.assertNotIn("别人的问题",saved)
        self.assertNotIn("旧回答",saved)

    def test_no_cross_author_or_override_of_explicit_references(self):
        self.assertFalse(self.store.inherited(self.follow(5,author="bob")))
        self.assertFalse(self.store.inherited(self.follow(6,quote="13")))
        self.assertFalse(self.store.inherited(self.follow(7,"答复 #1 还有呢")))
        self.assertFalse(self.store.inherited(self.follow(8,"T1 还有呢")))


class TierProofTests(unittest.TestCase):
    def test_comparison_main_body_follows_changed_tier(self):
        scope=hits.ComparisonScope.requested(NEXT,set(),{},previous=(FIRST,))
        components,chart=packet_working([comparison()],tiers=scope.tiers)
        by_id = {c["id"]:c for c in components}
        self.assertIsNone(chart)
        self.assertIn("三维", by_id["working-hit"]["title"])
        self.assertIn("12,934.8274", str(by_id["working-hit"]))
        self.assertNotIn("六人维多利亚",str(by_id["working-hit"]))
        self.assertIn("360,009.87",str(by_id["working-change"]))
        self.assertIn("294,992.28",str(by_id["working-change"]))
        self.assertIn("+22.04%",str(by_id["working-totals"]))
        self.assertIn("-39.66%",str(by_id["working-totals"]))

    def test_wrong_tiers_cannot_be_verified_by_other_segments(self):
        scope=hits.ComparisonScope.requested(linked_question("先按六维；"+FIRST,NEXT),set(),{})
        result=comparison(wrong=True)
        scope.observe(hits.NAME,result,"hit",set())
        self.assertIn("3维",scope.missing_text())
        scope.observe(hits.NAME,comparison(),"hit",set())
        self.assertFalse(scope.missing_text())


class HitFollowReplay(unittest.IsolatedAsyncioTestCase):
    async def test_inflight_then_wrong_submission_then_corrected(self):
        import json
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.assistant import Assistant
        from stronghold.battle_engine import BattleEngine
        from stronghold.providers import ModelTurn, ToolCall
        from stronghold.report_data import capture_charts
        from stronghold.report_layout import capture_report
        from stronghold.routing import Work
        from stronghold.task_context import task_context
        from tests.test_assistant import SampleStore, TracingProvider
        from tests.test_static_hits import ProposeBattle

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = GroupMemory(Path(temp.name)/"test.sqlite3")
        store = TaskStore(db, "account", "group")
        db.add_exchange("group", 1, "alice", "stronghold", "先按六维", "旧答案")
        first = store.begin(store.admit(job(1,question=FIRST)).id,{})
        store.update(first.id,plan=json.dumps({"analysis":"先按六维；"+FIRST}))
        item=job(2,question=NEXT)
        item.command.context_mode="follow"
        child=store.begin(store.admit(item).id,{})
        def call(wrong):
            return ModelTurn("",[ToolCall(hits.NAME,json.dumps(payload(wrong=wrong)),str(wrong))],[])
        def done(text):
            return ModelTurn(json.dumps(dict(title="档位对照",completion="answered",conclusion=text,
                                             blocks=[dict(id="working-hit")])),[],[])
        provider=TracingProvider([call(True),done("六维不变。"),call(False),done("三维六卡，寒冷时伤害增加。")])
        assistant=Assistant(provider,SampleStore(),router=ProposeBattle(Work.HIT),public_search=False,
                            group_memory=db,require_numeric_workflow=True,battle_engine=BattleEngine(Path("."),Path("node")))
        with task_context(store,child),capture_answer_receipt() as receipt,capture_report(True) as report,capture_charts():
            reply=await assistant.answer(NEXT,"group","alice",context_mode="follow")
            self.assertIn("三维六卡",reply)
            self.assertIn("3维＋6卡",str(provider.requests[0]))
            self.assertIn("三维六卡",report.components["working-hit"]["title"])
            self.assertNotIn("六维六卡",str(report.components["working-change"]))
            self.assertIn("verified_answer",{e["stage"] for e in receipt.trace})


class TierEdgeTests(unittest.TestCase):
    def test_reference_is_not_the_new_build_and_order_can_reverse(self):
        from stronghold.hit_tiers import Comparison
        t=Comparison.requested("3维改为6维，单击多多少？")
        self.assertEqual(t.target,{"维多利亚":6})
        result=comparison()
        result["cases"].reverse()
        components,_=packet_working([result],tiers=t)
        self.assertIn("六维", next(c for c in components if c["id"]=="working-hit")["title"])
        self.assertIsNone(Comparison.requested("136维变成236维"))
        self.assertIsNone(Comparison.requested("三卡池换成六卡池"))

    def test_mislabelled_input_cannot_satisfy_target(self):
        from stronghold.hit_tiers import Comparison
        t=Comparison.requested(NEXT,[FIRST])
        args=payload()
        for c in args["cases"]:
            c["transfer_loadout"]["victoria_members"]=6
        self.assertIn("3维", t.gap([hits.calculate(**args)]))

    def test_unmatched_states_are_not_paired(self):
        from stronghold.hit_tiers import Comparison
        t=Comparison.requested(NEXT,[FIRST])
        r=comparison()
        r["cases"]=r["cases"][:2]+r["cases"][6:]
        self.assertTrue(t.gap([r]))
        self.assertEqual(packet_working([r],tiers=t),([],None))

    def test_panel_and_unfixed_target_explain_the_changed_build(self):
        from stronghold.hit_tiers import Comparison
        t=Comparison.requested(FIRST)
        for kind in ("panel","physical"):
            result=hits.calculate(cases=[dict(kind=kind,attack=5000,label="方案",victoria_transfer=f"{n}进阶")
                                         for n in (3,6)])
            c,_=packet_working([result],tiers=t)
            self.assertIn("25%",str(c))
            self.assertNotIn("145%",str(c))
