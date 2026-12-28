import unittest

from stronghold.metric_evidence import Measurements, PYTHON, TIMING


def row(metric, scenario, value, unit, **extra):
    return dict(conditions={'scenario': scenario}, metric=metric, value=value, unit=unit, **extra)


def feed(m, *rows):
    m.observe(PYTHON, {'result': {'cases': list(rows)}}, set())


class JointObjectives(unittest.TestCase):
    def test_per_battle_event_means_do_not_accept_rates(self):
        m = Measurements({'event_count'})
        feed(m, row('event_count', 'A', 1085.5, '次/场（镜子判定命中）'),
             row('触发数', 'B', 56, '次 ／ 场'), row('触发数', 'C', 71, '次/秒'),
             row('event_count', 'D', 50, '次/分钟'), row('event_count', 'E', 17, '%'))
        self.assertEqual(m.pending(2), {})
        self.assertEqual(m.event_counts, {1085.5,56})

    def test_union_does_not_implicitly_prove_skill_start(self):
        m = Measurements({'skill_time', 'union', 'overlap', 'event_count'})
        feed(m, row('开技期间联合覆盖', 'A', 8, '秒', active_s=10, sources=['甲', '乙']),
             row('event_count', 'A', 5, '次'))
        self.assertEqual(m.pending(1), {'skill_time': 0})
        feed(m, row('skill_time', 'A', 12, '秒'))
        self.assertEqual(m.pending(1), {})

    def test_comparison_requires_same_scenario_for_each_requested_metric(self):
        m = Measurements({'skill_time', 'event_count'}, question='每组分别算首开与攻击次数')
        feed(m, row('skill_time', 'A', 12, '秒'), row('skill_time', 'B', 20, '秒'),
             row('event_count', 'C', 5, '次'), row('event_count', 'D', 9, '次'))
        self.assertEqual(m.pending(2), {'event_count': 0, 'skill_time': 0})
        self.assertIn('同一组条件', m.reminder(2))
        feed(m, row('event_count', 'A', 6, '次'), row('event_count', 'B', 9, '次'))
        self.assertEqual(m.pending(2), {})

    def test_distinct_scenarios_can_be_independent_without_each_qualifier(self):
        m = Measurements({'skill_time', 'event_count'}, question='什么时候开技能，要打多少次')
        feed(m, row('skill_time', 'A', 12, '秒'), row('event_count', 'B', 5, '次'))
        self.assertEqual(m.pending(1), {})

    def test_coverage_percent_can_satisfy_union_but_not_time(self):
        m = Measurements({'skill_time', 'union', 'overlap'})
        feed(m, row('联合覆盖率', 'A', 80, '%', active_s=10, sources=['甲', '乙']))
        self.assertEqual(m.pending(1), {'skill_time': 0})
        other = Measurements({'union'})
        feed(other, row('union', 'A', 101, '%', active_s=10, sources=['甲', '乙']))
        self.assertEqual(other.pending(1), {'union': 0})

    def test_timing_calculator_needs_real_first_ready_time(self):
        m = Measurements({'skill_time', 'overlap'})
        m.observe(TIMING, {'support': {'浊心斯卡蒂 S3': {'coverage_seconds_by_round': [5]}}}, {'case'})
        self.assertEqual(m.pending(1), {'skill_time': 0})
        m.observe(TIMING, {'support': {'浊心斯卡蒂 S3': {'first_ready_s': 10}}}, {'case'})
        self.assertEqual(m.pending(1), {})

    def test_unrelated_simulation_counts_are_not_attack_assertions(self):
        m = Measurements({'event_count'})
        feed(m, row('event_count', 'A', 10, '次'))
        self.assertEqual(m.answer_gap('需要 500 次模拟，实际还需要 10 次攻击。'), '')
        self.assertTrue(m.answer_gap('需要 500 次模拟，实际还需要 9 次攻击。'))


class JointRoutingRegression(unittest.IsolatedAsyncioTestCase):
    async def test_missing_opening_time_does_not_finish_full_answer(self):
        from tests.test_damage_goal import route
        from tests.test_metric_routing import MetricRouting, call, reply
        await MetricRouting.run_case(
            self, '开技几点、攻击几次、两位辅助至少一位覆盖多久？',
            route('timing', objectives=['skill_time', 'event_count', 'union']),
            call('calculate_python', code="""result={'cases':[
                {'conditions':{'scene':'A'},'metric':'开技期间联合覆盖','value':8,'unit':'秒',
                 'active_s':10,'sources':['甲','乙']},
                {'conditions':{'scene':'A'},'metric':'event_count','value':5,'unit':'次'}]}"""),
            reply('覆盖8秒，攻击5次。'))
        self.assertFalse(self.verified, self.trace)


if __name__ == '__main__':
    unittest.main()
