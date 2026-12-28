from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from stronghold.group_memory import FEEDBACK_CONTEXT_HOURS, MAX_FEEDBACK_INPUT, GroupMemory


class AnswerFeedbackTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "memory.sqlite3"
        self.memory = GroupMemory(self.path)

    def exchange(self, group="1", author="101", context=1, question="贝洛内", answer="叙拉古", topic="stronghold"):
        return self.memory.add_exchange(group, context, author, topic, question, answer)

    def test_targets_latest_own_answer_or_explicit_archived_answer(self):
        self.exchange()
        mine = self.exchange(question="同一人的第二条")
        other = self.exchange(author="102")
        feedback = self.memory.add_feedback("1", "101", "这条计算遗漏了装备")
        self.assertEqual(feedback.exchange_id, mine)
        self.assertEqual(feedback.question, "同一人的第二条")
        self.memory.start_context("1", "101")
        with self.assertRaisesRegex(ValueError, "当前讨论"):
            self.memory.add_feedback("1", "101", "新讨论里的评价")
        archived = self.memory.add_feedback("1", "101", "补充旧答复", exchange_id=other)
        self.assertEqual((archived.exchange_id, archived.context_number), (other, 1))
        with self.assertRaisesRegex(ValueError, "本群"):
            self.memory.add_feedback("2", "101", "不能评价另一个群", exchange_id=other)

    def test_qq_reply_mapping_is_exact_group_scoped_and_never_reassigned(self):
        old = self.exchange()
        latest = self.exchange()
        elsewhere = self.exchange(group="2")
        self.memory.bind_reply("1", old, "-017")
        self.memory.bind_reply("1", old, "-17")
        with self.assertRaisesRegex(ValueError, "另一个答复"):
            self.memory.bind_reply("1", latest, "-17")
        with self.assertRaisesRegex(ValueError, "本群"):
            self.memory.bind_reply("1", elsewhere, "19")
        with self.assertRaisesRegex(ValueError, "没有对应"):
            self.memory.add_feedback("1", "101", "不能偷偷绑定到最新", reply_message_id="19")
        with self.assertRaisesRegex(ValueError, "没有对应"):
            self.memory.add_feedback("2", "101", "另一群也不能偷偷绑定", reply_message_id="-17")
        self.memory.bind_reply("2", elsewhere, "-17")
        feedback = self.memory.add_feedback("1", "102", "引用旧回答", reply_message_id="-17")
        self.assertEqual(feedback.exchange_id, old)
        explicit = self.memory.add_feedback("1", "102", "显式指定优先", exchange_id=latest, reply_message_id="-17")
        self.assertEqual(explicit.exchange_id, latest)
        with self.assertRaisesRegex(ValueError, "无法识别"):
            self.memory.add_feedback("1", "101", "空编号也不能偷偷绑定", reply_message_id="")

    def test_pending_context_is_relevant_current_and_recent_and_omits_member_metadata(self):
        match = self.exchange(question="叙拉古裂隙机制", answer="叙拉古")
        match_other_topic = self.exchange(question="叙拉古", topic="arknights_numeric")
        match_other_group = self.exchange(group="2", question="叙拉古")
        latest = self.exchange(question="装备栏位")
        long_feedback = "根据原版录像需要重新核对" * 55
        target = self.memory.add_feedback("1", "101", long_feedback, exchange_id=match)
        correction = self.memory.add_feedback("1", "101", "别漏转职装备", exchange_id=latest)
        self.memory.add_feedback("1", "101", "普通关卡计算不同", exchange_id=match_other_topic)
        self.memory.add_feedback("2", "101", "另一群细节", exchange_id=match_other_group)

        self.assertEqual(self.memory.context_feedback("1", 1, "叙拉古", topic="stronghold"), [target])
        self.assertEqual(self.memory.context_feedback("1", 1, "铁御", topic="stronghold"), [])
        self.assertEqual(
            self.memory.context_feedback("1", 1, "", topic="stronghold", followup_ids=(latest, match_other_group)),
            [correction],
        )
        new_context = self.memory.start_context("1", "101")
        self.assertEqual(self.memory.context_feedback("1", new_context, "叙拉古", followup_ids=(match,)), [])
        self.assertTrue(self.memory.resume_context("1", 1))
        self.assertEqual(self.memory.context_feedback("1", 1, "", followup_ids=(match,)), [target])
        self.assertEqual(target.prompt_data(), {
            "反馈编号": target.id, "答复编号": match, "原问题": "叙拉古裂隙机制", "待人工核验的反馈": long_feedback[:500],
        })

        expired = (datetime.now(timezone.utc) - timedelta(hours=FEEDBACK_CONTEXT_HOURS + 1)).isoformat(timespec="seconds")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("UPDATE answer_feedback SET created_at = ? WHERE id = ?", (expired, target.id))
        self.assertEqual(self.memory.context_feedback("1", 1, "叙拉古", topic="stronghold", followup_ids=(match,)), [])
        self.assertEqual(self.memory.get_feedback(target.id).status, "pending")

    def test_followup_uses_nearest_pending_feedback_without_filling_from_other_threads(self):
        q = "固定靶打到40秒，蕾缪安带哪件装备"
        root = self.exchange(question=q)
        child = self.exchange(question="只改法抗")
        current = self.memory.add_feedback("1","101","指的是法抗55",exchange_id=child)
        older = self.memory.add_feedback("1","101","起手技力应减半",exchange_id=root)
        for name in ("另一位", "不同练度", "不同距离"):
            another = self.exchange(question=q+name)
            self.memory.add_feedback("1","101",name,exchange_id=another)
        def read(ids, limit=2):
            return self.memory.context_feedback("1",1,q,topic="stronghold",followup_ids=ids,limit=limit)
        self.assertEqual(read((child,root)),[current,older])
        self.assertEqual(read((child,root),1),[current])
        self.assertEqual(read((),1),[older])
        self.assertFalse(read((-1,)))
        self.memory.review_feedback(current.id,"resolved")
        self.assertFalse(read((child,)))
        self.assertEqual(read((child,root)),[older])
        self.memory.review_feedback(older.id,"dismissed")
        self.assertFalse(read((child,root)))
        self.assertEqual(len(read(())),2)

    def test_context_feedback_does_not_match_generic_skill_words_or_answer_mentions(self):
        entry = self.exchange(question="克莱门莎技能伤害怎么计算", answer="红蒂技能的影响也得看")
        feedback = self.memory.add_feedback("1", "101", "要把首轮技力算进去", exchange_id=entry)
        self.assertEqual(self.memory.context_feedback("1", 1, "红蒂技能伤害怎么计算"), [])
        self.assertEqual(self.memory.context_feedback("1", 1, "克莱门沙技能输出"), [feedback])

    def test_queue_deduplicates_concurrent_submissions_and_manual_review_stays_separate(self):
        entry = self.exchange(question="装备机会成本", answer="参考回复")

        def add_feedback(index):
            return self.memory.add_feedback("1", "101", f"  补充装备机会成本{' ' * index}", exchange_id=entry)

        with ThreadPoolExecutor(max_workers=4) as pool:
            stored = list(pool.map(add_feedback, range(8)))
        self.assertEqual(len(set(stored)), 1)
        first = stored[0]
        second = self.memory.add_feedback("1", "102", "覆盖率也要扫描", exchange_id=entry)
        self.assertEqual(self.memory.list_feedback(limit=1), [second])
        self.assertEqual(self.memory.list_feedback(before=second.id), [first])
        self.assertEqual(self.memory.list_feedback(status="resolved"), [])
        result = self.memory.review_feedback(first.id, "resolved", " 已补到独立回归用例 ")
        self.assertEqual(result.status, "resolved")
        self.assertIsNotNone(result.reviewed_at)
        self.assertEqual(result.review_note, "已补到独立回归用例")
        self.assertEqual(result.answer, "参考回复")
        self.assertEqual(self.memory.review_feedback(first.id, "resolved", "重试"), result)
        with self.assertRaisesRegex(ValueError, "其他审核结果"):
            self.memory.review_feedback(first.id, "dismissed")
        self.assertEqual(self.memory.add_feedback("1", "101", first.text, exchange_id=entry), result)
        self.assertEqual(self.memory.context_feedback("1", 1, "", followup_ids=(entry,)), [second])
        self.assertEqual(self.memory.list_feedback(status=None), [second, result])
        self.assertIsNone(self.memory.get_feedback(second.id + 10))
        self.assertIsNone(self.memory.review_feedback(second.id + 10, "dismissed"))
        self.assertEqual(self.memory.notes("1"), [])

    def test_upgrade_preserves_existing_dialogue_and_validates_feedback_input(self):
        entry = self.exchange()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("DROP TABLE exchange_replies")
            connection.execute("DROP TABLE answer_feedback")
        migrated = GroupMemory(self.path)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        migrated.bind_reply("1", entry, "17")
        full = migrated.add_feedback("1", "101", "文" * MAX_FEEDBACK_INPUT, reply_message_id="17")
        self.assertEqual(full.question, "贝洛内")
        self.assertEqual(full.answer, "叙拉古")
        for invalid in ("   ", "文" * (MAX_FEEDBACK_INPUT + 1)):
            with self.subTest(invalid=invalid[:10]), self.assertRaises(ValueError):
                migrated.add_feedback("1", "101", invalid)


if __name__ == "__main__":
    unittest.main()
