import unittest

from stronghold.metric_evidence import Measurements, PYTHON, SP


class MetricValidationTests(unittest.TestCase):
    def test_unrelated_people_do_not_complete_named_union(self):
        m = Measurements({'union'}, question='红蒂和魔王辅助克莱门莎', operators={'浊心斯卡蒂', '魔王', '克莱门莎'})
        rows = [{'conditions': {'示例': v}, 'metric': 'union', 'value': 1, 'unit': '秒',
                 'active_s': 10, 'sources': ['甲', '乙']} for v in ('a', 'b')]
        m.observe(PYTHON, {'result': {'cases': rows}}, {'a', 'b'})
        self.assertEqual(m.pending(2), {'union': 0})

    def test_relevant_union_and_generic_question(self):
        row = {'conditions': {'window': 40}, 'metric': 'union', 'value': 8, 'unit': '秒',
               'active_s': 10, 'sources': ['浊心斯卡蒂', '魔王']}
        for m in (Measurements({'union'}, operators={'浊心斯卡蒂', '魔王', '克莱门莎'}),
                  Measurements({'union'})):
            m.observe(PYTHON, {'result': {'cases': [row]}}, {'a'})
            self.assertEqual(m.pending(1), {})

    def test_real_event_count_and_answer(self):
        m = Measurements({'event_count'}, question='空弦还差30技力')
        m.observe(SP, {'qualified_events_needed': 30}, {'case'})
        self.assertTrue(m.answer_gap('还需要1次攻击。'))
        self.assertEqual(m.answer_gap('还需要30次攻击。'), '')
        self.assertEqual(m.answer_gap('无法判断具体次数。'), '')

    def test_multi_scenario_does_not_compare_to_single_count(self):
        m = Measurements({'event_count'})
        m.observe(SP, {'qualified_events_needed': 30}, {'case1'})
        m.observe(SP, {'qualified_events_needed': 20}, {'case2'})
        self.assertEqual(m.answer_gap('方案一需要30次，方案二需要20次。'), '')

    def test_alias_expansion_in_sources(self):
        class Aliases:
            def expand(self, s):
                return s.replace('红蒂', '浊心斯卡蒂')
        m = Measurements({'union'}, operators={'浊心斯卡蒂', '魔王'}, aliases=Aliases())
        row = {'conditions': {'window': 40}, 'metric': 'union', 'value': 8, 'unit': '秒',
               'active_s': 10, 'sources': ['红蒂', '魔王']}
        m.observe(PYTHON, {'result': {'cases': [row]}}, {'a'})
        self.assertEqual(m.pending(1), {})

if __name__ == '__main__':
    unittest.main()
