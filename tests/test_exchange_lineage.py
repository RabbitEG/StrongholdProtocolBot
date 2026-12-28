import sqlite3
import tempfile
import unittest
from pathlib import Path

from stronghold.group_memory import GroupMemory


class ExchangeLineageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'memory.sqlite3'
        self.memory = GroupMemory(self.path)

    def add(self, q, *, group='g', context=1, author='a', topic='stronghold', parent=None):
        return self.memory.add_exchange(group, context, author, topic, q, '私有答复', parent_id=parent)

    def test_explicit_cross_author_chain_and_reply_content_is_never_returned(self):
        first = self.add('完整问题', author='a')
        second = self.add('精锐如何', author='b', parent=first)
        third = self.add('再考虑装备', author='b', parent=second)
        self.add('群友的无关问题', author='c')
        self.assertEqual(self.memory.parent_questions('g', 1, third), ('完整问题', '精锐如何', '再考虑装备'))
        self.assertEqual(self.memory.parent_questions('g', 1, second), ('完整问题', '精锐如何'))

    def test_old_unlinked_records_are_independent_even_for_same_author(self):
        self.add('旧问题')
        later = self.add('无明确引用的新问题')
        self.assertEqual(self.memory.parent_questions('g', 1, later), ('无明确引用的新问题',))

    def test_parent_validation_is_atomic_and_checks_scope_and_topic(self):
        a = self.add('其他群', group='other')
        b = self.add('其他会话', context=2)
        c = self.add('其他主题', topic='other')
        for bad in (a, b, c, 99999, True, 0, -1):
            with self.subTest(parent=bad), self.assertRaises(ValueError):
                self.add('禁止关联', parent=bad)
        self.assertEqual([row.question for row in self.memory.recent_exchanges('g', 1)], ['其他主题'])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM exchange_lineage').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM exchange_search').fetchone()[0], 3)

    def test_read_scope_and_exclusive_cutoff(self):
        a = self.add('初始题')
        b = self.add('后续题', parent=a)
        self.assertEqual(self.memory.parent_questions('g', 1, b, before_id=b), ())
        self.assertEqual(self.memory.parent_questions('g', 1, b, before_id=b + 1), ('初始题', '后续题'))
        self.assertEqual(self.memory.parent_questions('other', 1, b), ())
        self.assertEqual(self.memory.parent_questions('g', 2, b), ())
        self.assertEqual(self.memory.parent_questions('g', 1, True), ())
        self.assertEqual(self.memory.parent_questions('g', 1, b, before_id=0), ())

    def test_malformed_or_cross_scope_links_fail_closed(self):
        a = self.add('甲')
        b = self.add('乙', parent=a)
        foreign = self.add('其他群题', group='other')
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE exchange_lineage SET parent_id=? WHERE exchange_id=?', (foreign, b))
        self.assertEqual(self.memory.parent_questions('g', 1, b), ())
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE exchange_lineage SET parent_id=? WHERE exchange_id=?', (b, b))
        self.assertEqual(self.memory.parent_questions('g', 1, b), ())
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE exchange_lineage SET parent_id=? WHERE exchange_id=?', (a, b))
            db.execute('UPDATE exchanges SET topic=? WHERE id=?', ('other', a))
        self.assertEqual(self.memory.parent_questions('g', 1, b), ())

    def test_existing_database_gets_table_without_changing_existing_exchange(self):
        original = self.add('旧题')
        with sqlite3.connect(self.path) as db:
            before = db.execute('SELECT * FROM exchanges WHERE id=?', (original,)).fetchone()
            db.execute('DROP TABLE exchange_lineage')
        memory = GroupMemory(self.path)
        self.assertEqual(memory.parent_questions('g', 1, original), ('旧题',))
        follow = memory.add_exchange('g', 1, 'other', 'stronghold', '追问', '答', parent_id=original)
        self.assertEqual(memory.parent_questions('g', 1, follow), ('旧题', '追问'))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT * FROM exchanges WHERE id=?', (original,)).fetchone(), before)
            self.assertEqual(db.execute('SELECT count(*) FROM exchange_search').fetchone()[0], 2)

    def test_long_chain_keeps_newest_questions_without_unbounded_reads(self):
        parent = None
        for n in range(80):
            parent = self.add(f'问题{n}', parent=parent)
        questions = self.memory.parent_questions('g', 1, parent)
        self.assertEqual(len(questions), 64)
        self.assertEqual((questions[0], questions[-1]), ('问题16', '问题79'))

    def test_long_older_question_keeps_recent_complete_questions(self):
        older = self.add('大' * 48000)
        middle = self.add('近期', parent=older)
        newest = self.add('当前', parent=middle)
        self.assertEqual(self.memory.parent_questions('g', 1, newest), ('近期', '当前'))
        too_large = self.add('大' * 48001)
        self.assertEqual(self.memory.parent_questions('g', 1, too_large), ())


if __name__ == '__main__':
    unittest.main()
