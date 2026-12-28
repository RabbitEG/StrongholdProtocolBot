"""A direct Ban answer must compute the event the player asked about."""
import unittest
from stronghold.ban_questions import ban_arguments, is_ban_query
from stronghold.ban_pool import describe_ban_pool, lookup_ban_pool
from types import SimpleNamespace


class DirectBanEventTests(unittest.TestCase):
    def test_negative_events_are_not_silently_complemented(self):
        for question in (
            '精准不会被ban的概率', '精准不会被ban', '精准不能被ban',
            '灵巧不会被禁用', '投资人不会被封禁', '精准、灵巧不会被ban的概率',
            '精准和灵巧不能被禁用吗',
        ):
            with self.subTest(question=question):
                self.assertIsNone(ban_arguments(question))

    def test_interrogative_positive_queries_remain_available(self):
        for question in ('精准会被ban的概率', '精准会不会被ban', '精准能不能被ban',
                         '精准是否会被ban', '精准被封禁的概率', '精准被ban的几率是多少'):
            with self.subTest(question=question):
                self.assertEqual(ban_arguments(question), {'covenants': ['精准']})
        result = lookup_ban_pool(SimpleNamespace(status=lambda: {'season':'卫戍协议·规程','sequence':'Ⅰ','patch':'1.0.1'}), covenants=['精准'])
        self.assertIn('45.45%', describe_ban_pool(result).conclusion)
        self.assertAlmostEqual(result['probabilities']['none'], 6/11)

    def test_compound_and_conditional_events_return_to_general_workflow(self):
        for question in ('精准、灵巧都被ban的概率', '精准和灵巧至少一个被ban',
                         '精准被ban后灵巧被ban的概率', '假设精准被ban灵巧是否被ban',
                         '精准和灵巧恰好一个被ban', '精准和灵巧都没有被ban的概率',
                         '灵巧没被ban时精准被ban的概率', '精准没被ban且灵巧被ban的概率'):
            with self.subTest(question=question):
                self.assertIsNone(ban_arguments(question))
        self.assertTrue(is_ban_query('精准被ban后灵巧被ban的概率'))

    def test_explicit_pool_and_mechanics_queries_still_work(self):
        self.assertEqual(ban_arguments('ban炎、维后四本还有谁'),
                         {'tier':4, 'banned_covenants':['炎、维']})
        self.assertEqual(ban_arguments('ban炎、维后四本五本还有谁'),
                         {'tiers':[4,5], 'banned_covenants':['炎、维']})
        self.assertEqual(ban_arguments('ban位怎么抽'), {})
        self.assertEqual(ban_arguments('哪些小盟约不能被ban'), {})


if __name__ == '__main__':
    unittest.main()
