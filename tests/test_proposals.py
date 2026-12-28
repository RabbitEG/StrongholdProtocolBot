"""Private, versioned research notes and review decisions in an isolated store."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stronghold.group_memory import GroupMemory
from stronghold.proposals import guidance, review, submit
from stronghold.research import Research
from stronghold.task_context import TaskRun
from stronghold.task_evidence import EvidenceStore
from stronghold.tasks import TaskStore, encode
from tests.test_task_store import job


class ProposalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.memory = GroupMemory(Path(folder.name) / "memory.db")
        self.store = TaskStore(self.memory, "local", "synthetic")

    def begin(self, message, version="rev-initial", *, store=None, member="a", resume=None):
        store = store or self.store
        if resume:
            store.update(resume, stage="interrupted")
            ticket = store.schedule(resume, message, "answer", (0,0))
        else:
            ticket = store.admit(job(message, member, "两种启动时机的对照"))
        ticket = store.begin(ticket.id, {})
        run = TaskRun(store, ticket)
        store.update(ticket.id, version=version, plan=encode({"condition":version}))
        run.evidence = EvidenceStore(store.root / "evidence", ticket.id, version)
        run.research = Research(run, None, None)
        return run

    async def offer(self, run, text="两次启动差一帧，待核实。"):
        args = encode(dict(action="proposal", depth="代表性研究", text=text))
        return await run.research.note(args, None, None, [])

    async def test_review_dates_measurements_and_exposes_an_error_after_the_excerpt_cutoff(self):
        from unittest.mock import patch
        run = self.begin(1)
        rows = [dict(conditions={"轮数":n},metric="买到数量",value=n//3,unit="件") for n in range(150)]
        rows += [dict(conditions={"种子":33,"样本量":150},metric=m,value=v,unit=u)
                 for m,v,u in [("成功率",51,"%"),("标准误",3.71825,"个百分点")]]
        with patch("stronghold.task_evidence.time_ns", side_effect=[1_000_000_000, 3_000_000_000]):
            run.save("calculate_python", '{"code":"example"}', dict(execution="isolated_python", result=dict(cases=rows)))
            with patch("stronghold.proposals.time", return_value=2):
                await self.offer(run)
            run.save("calculate_python", '{"code":"compare"}', dict(execution="isolated_python", result=dict(value=50)))
        data = review(self.store, 1)
        self.assertNotIn("3.71825", data["measurements"])
        early, late = data["evidence_timeline"]
        self.assertEqual((early["timing"], late["timing"]), ("提交前保存", "提交后保存"))
        self.assertEqual(early["case_count"], 152)
        self.assertEqual(early["estimate"]["standard_error"], 3.71825)
        self.assertEqual(early["estimate"]["error_unit"], "个百分点")
        self.assertEqual(early["estimate"]["unit"], "%")
        original = review(self.store, 1, record=early["record"])
        self.assertEqual(original["arguments"], {"code":"example"})
        self.assertEqual(original["result"]["result"]["cases"], rows)
        self.assertNotIn("estimate", late)
        self.assertNotEqual(early["record"], late["record"])
        self.assertFalse(guidance(run, "启动"))
        review(self.store, 1, "reject", "例子数量不足。")
        self.assertFalse(guidance(run, "启动"))

    async def test_inspection_is_read_only_and_bound_to_the_proposal_scope_and_original_values(self):
        run = self.begin(1)
        args = '{"code":"unused example"}'
        def save(target, n):
            target.save("calculate_python", args, dict(execution="isolated_python", result={"wins":n}))
        save(run, 3)
        await self.offer(run)
        token = review(self.store, 1)["evidence_timeline"][0]["record"]
        save(run, 6)
        other = self.begin(2)
        save(other, 6)
        await self.offer(other)
        revised = self.begin(3, "rev-different", resume=run.ticket.id)
        save(revised, 10)
        await self.offer(revised)
        m = review(self.store, 1, record=token)
        self.assertEqual(m["result"]["result"], {"wins":3})
        self.assertEqual(m["version"], "rev-initial")
        for ident in (None, 2, 3):
            with self.assertRaises(ValueError):
                review(self.store, ident, record=token)
        for store in (TaskStore(self.memory, "another", "synthetic"), TaskStore(self.memory, "local", "other")):
            with self.assertRaises(ValueError):
                review(store, 1, record=token)
        for invalid in ("", "../record", "d"*63, "a"*64, None):
            with self.assertRaises(ValueError):
                run.evidence.inspect_record(invalid)
        with self.assertRaises(ValueError):
            review(self.store, 1, "reject", "不执行", record=token)
        self.assertEqual(review(self.store, 1)["history"], [])

    async def test_original_record_ids_survive_replacement_and_lookups_never_substitute_new_results(self):
        from unittest.mock import patch
        run = self.begin(1)
        run.save("count", '{"rows":3}', {"value":7})
        for v in (13, 19):
            run.save("calculate_python", "{}", dict(execution="isolated_python", result={"value":v}))
        with patch.object(EvidenceStore, "_checked_records", side_effect=AssertionError("群内提交无需重读")):
            await self.offer(run)
        submit(self.store, 1, "核查", "另核样本。")
        before = review(self.store, 1)
        self.assertEqual(before["snapshot"], {"condition":"rev-initial"})
        previous = before["evidence_timeline"]
        self.assertEqual(len(previous), 3)
        self.assertTrue(all(r["listed_at_submission"] for r in previous))
        run.save("count", '{"rows":3}', {"value":11})
        run.save("count", '{"rows":4}', {"value":16})
        for n in (1, 2):
            data = review(self.store, n)
            self.assertEqual(data["unavailable_records"], [{"tool":"count","record":previous[0]["record"]}])
            self.assertEqual([r["listed_at_submission"] for r in data["evidence_timeline"]],
                             [True, True, False, False])
            with self.assertRaises(ValueError):
                review(self.store, n, record=previous[0]["record"])
        # A historical proposal without a reference list stays explicitly unknown.
        with self.store.write() as db:
            db.execute("UPDATE research_proposals SET snapshot='{}' WHERE id=2")
        legacy = review(self.store, 2)
        self.assertNotIn("unavailable_records", legacy)
        self.assertIn("未登记", legacy["evidence_scope"])
        self.assertFalse(any("listed_at_submission" in r for r in legacy["evidence_timeline"]))

    async def test_repeated_proposal_observes_existing_decisions_even_across_resume(self):
        run = self.begin(1)
        responses = await asyncio.gather(*(self.offer(run) for _ in range(6)))
        self.assertEqual(sum("已交本机待审" in s for s in responses),1)
        self.assertTrue(all("#1" in s for s in responses))
        for action, status in (("return","已退回"),("merge","已合并"),("rollback","已撤回"),
                               ("reopen","待审"),("reject","已拒绝")):
            review(self.store,1,action,"观察对应帧。","启动")
            reply = await self.offer(run)
            self.assertIn(status,reply)
            self.assertNotIn("已交本机待审",reply)
        again = self.begin(2,resume=run.ticket.id)
        self.assertIn("已拒绝",await self.offer(again))
        self.assertEqual(len(review(self.store)),1)
        self.assertEqual(len(review(self.store,1)["history"]),5)
        self.assertIn("#2",await self.offer(again,"另测了同条件两个种子，差距消失。"))
        changed = self.begin(3,"rev-new",resume=run.ticket.id)
        self.assertIn("#3",await self.offer(changed))
        self.assertEqual(review(self.store,3)["snapshot"],{"condition":"rev-new"})

    async def test_old_attempt_cannot_write_into_another_attempt_or_version(self):
        old = self.begin(1)
        new = self.begin(2,resume=old.ticket.id)
        self.assertIn("未提交",await self.offer(old))
        self.store.update(new.ticket.id,version="new-data")
        self.assertIn("未提交",await self.offer(new))
        self.store.update(new.ticket.id,stage="complete")
        self.assertIn("未提交",await self.offer(new))
        self.assertFalse(review(self.store))
        self.assertIn("待审",submit(self.store,new.ticket.id,"复查","维护者补充。"))
        self.assertIn("未归档",submit(self.store,new.ticket.id,"复查","长"*1201))
        self.assertEqual(len(review(self.store)),1)

    async def test_personal_note_is_scoped_and_only_reviewed_words_can_return(self):
        self.store.discussion("a",True)
        run = self.begin(1)
        await self.offer(run)
        self.assertFalse(guidance(run,"启动"))
        review(self.store,1,"merge","核对开始帧。","启动")
        resumed = self.begin(2,"rev-other")
        self.assertIn("核对开始帧",guidance(resumed,"启动"))
        self.assertNotIn("差一帧",guidance(resumed,"启动"))
        self.store.discussion("a",False)
        for other in (self.begin(3), self.begin(4,member="b"),
                      self.begin(1,store=TaskStore(self.memory,"local","elsewhere")),
                      self.begin(1,store=TaskStore(self.memory,"another","synthetic"))):
            self.assertFalse(guidance(other,"启动"))
        review(self.store,1,"rollback","边界需补充复测。")
        self.assertFalse(guidance(resumed,"启动"))

    async def test_editor_can_distinguish_no_experiment_failure_and_later_measurements(self):
        run = self.begin(1)
        await self.offer(run)
        self.assertFalse(review(self.store,1)["diagnostics"])
        name = "run_battle_experiment"
        run.evidence.save(name,'{"trials":0}',{"error":"场次必须大于零"})
        failed = review(self.store,1)
        self.assertFalse(failed["measurements"])
        self.assertEqual(failed["diagnostics"][0]["parameters"],{"trials":0})
        run.evidence.save(name,'{"trials":1}',{"complete":True,"simulations":1})
        repaired = review(self.store,1)
        self.assertIn("补测",repaired["evidence_scope"])
        self.assertIn("simulations",repaired["measurements"])
        self.assertNotIn("场次必须",repaired["measurements"])
        self.assertEqual(failed["diagnostics"],repaired["diagnostics"])
        self.assertFalse(guidance(run,"启动"))

    async def test_progress_and_proposal_count_only_reusable_statistics(self):
        run = self.begin(1)
        await self.offer(run)
        run.save("run_battle_experiment", '{"trials":1}', {"complete": False})
        run.save("calculate_python", '{"code":"private_program","battle_result_ids":[1]}',
                 dict(execution="isolated_python", result={"均值": 172}, partial_sources=[{"usable": ["a"]}]))
        self.assertEqual(run.saved, 0)
        partial = review(self.store, 1)
        self.assertFalse(partial["measurements"])
        self.assertEqual(len(partial["diagnostics"]), 2)
        self.assertNotIn("private_program", str(partial["diagnostics"]))
        run.save("calculate_python", '{"code":"complete_program"}',
                 dict(execution="isolated_python", result={"均值": 345}))
        self.assertEqual(run.saved, 1)
        summary = review(self.store, 1)["measurements"]
        self.assertIn("345", summary)
        self.assertNotIn("172", summary)
