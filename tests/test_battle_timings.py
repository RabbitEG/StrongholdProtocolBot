import unittest
import copy
from stronghold.battle_timings import opening_facts


def result(starts=(10, 12), seen=(1, 1), seeds=(42,), average=(10, 12)):
    names=('甲', '乙')
    units={name: {'first_start_s': avg, 'starts_seen': n,
                  'times_first_seed': {'start': [] if time is None else [time]}}
           for name, time, n, avg in zip(names, starts, seen, average)}
    return {'_partial_verified':True, 'complete':True, 'window_s':60, 'seeds':list(seeds),
            'plans':[{'label':'对照', 'roster':[{'name':name, 'uid':name} for name in names],
                      'points':[{'x':None, 'fights':[{'target':'fixed','units':units}]}]}]}


class BattleTimingsTest(unittest.TestCase):
    def facts(self, r, q='甲和乙首次开技时间和伤害各是多少？', names=('甲','乙')):
        return opening_facts([r], q, names)

    def test_explicit_timing_and_observed_values(self):
        facts = self.facts(result())
        self.assertIn('甲 首种子首开 10 秒', facts.summary)
        self.assertIn('乙 首种子首开 12 秒', facts.summary)
        self.assertFalse(facts.conflict('甲首次开技为10秒。'))
        self.assertTrue(facts.conflict('甲首次开技为20秒。'))
        self.assertTrue(facts.conflict('乙12秒首次开技，甲20秒首开。'))

    def test_other_timing_metrics_are_not_first_activation(self):
        for q in ('甲和乙的技能覆盖多少秒？', '甲和乙技能循环多少秒？', '甲技力多少？', '甲技能持续时间？'):
            with self.subTest(question=q):
                self.assertIsNone(self.facts(result(),q))

    def test_only_questioned_person_must_be_present(self):
        r=result()
        del r['plans'][0]['points'][0]['fights'][0]['units']['乙']
        self.assertIsNone(self.facts(r))
        self.assertIsNotNone(self.facts(r, '乙辅助甲，甲首次开技几秒？'))

    def test_multiple_seeds_are_not_assumed_to_have_identical_opening(self):
        facts=self.facts(result(starts=(10, 12), seen=(2, 2), seeds=(1,2), average=(10,13)))
        self.assertIn('2/2 个样本开技', facts.summary)
        self.assertIn('已开技样本首开均值 13 秒', facts.summary)
        self.assertFalse(facts.conflict('乙首开20秒'))
        self.assertTrue(facts.conflict('首种子中乙首开20秒'))
        self.assertFalse(facts.conflict('首种子中乙首开12秒'))
        self.assertTrue(facts.conflict('平均情况下乙首开20秒'))
        self.assertFalse(facts.conflict('平均情况下乙首开13秒'))

    def test_never_started_is_described_as_missing_not_zero(self):
        facts=self.facts(result(starts=(None,12),seen=(0,1),average=(None,12)))
        self.assertIn('甲 首种子观察窗内未开技', facts.summary)
        self.assertIn('全部样本均未开技', facts.summary)
        self.assertTrue(facts.conflict('甲首开0秒。'))

    def test_unsafe_or_incomplete_results_are_not_evidence(self):
        for r in (dict(result(), _partial_verified=False), dict(result(), complete=False),
                  result(starts=(None,12)), result(starts=(10,12), average=(11,12))):
            with self.subTest(result=r):
                self.assertIsNone(self.facts(r))
        r=result()
        r['plans'][0]['points'][0]['fights'][0]['warnings']=['部署失败']
        self.assertIsNone(self.facts(r))

    def test_result_needs_one_single_experiment_for_all_subjects(self):
        a=result(); b=result()
        del a['plans'][0]['points'][0]['fights'][0]['units']['甲']
        del b['plans'][0]['points'][0]['fights'][0]['units']['乙']
        self.assertIsNone(opening_facts([a,b], '甲乙分别首次开技？', ('甲','乙')))

    def with_skills(self, r, skills=(1, 3)):
        plan=r['plans'][0]
        for unit, skill in zip(plan['roster'], skills):
            unit['skillIndex']=skill-1
        fight=plan['points'][0]['fights'][0]
        fight['panels_first_seed']={unit['uid']:{'skill':{'number':skill}}
                                    for unit, skill in zip(plan['roster'], skills)}
        return r

    def test_skill_tagged_claims_use_measured_skill_not_another_skill(self):
        facts=self.facts(self.with_skills(result()))
        self.assertIn('甲 S1 首种子首开 10 秒',facts.summary)
        self.assertTrue(facts.conflict('甲 S1 首开 20 秒。'))
        self.assertTrue(facts.conflict('甲的 S1 首开 20 秒。'))
        self.assertFalse(facts.conflict('甲 S1 首开 10 秒。'))
        self.assertTrue(facts.conflict('乙S3首开为20秒。'))
        self.assertTrue(facts.conflict('乙S3第20秒首次开技。'))
        self.assertFalse(facts.conflict('甲S3首开20秒。'))  # S3 was not observed.
        unknown=self.facts(result())
        self.assertFalse(unknown.conflict('甲S1首开20秒。'))  # No verified skill identity.

    def test_skills_in_different_scenarios_have_separate_observations(self):
        r=self.with_skills(result())
        second=copy.deepcopy(r['plans'][0])
        second['roster'][0]['skillIndex']=2
        fight=second['points'][0]['fights'][0]
        fight['panels_first_seed']['甲']['skill']['number']=3
        fight['units']['甲']['times_first_seed']['start']=[15]
        fight['units']['甲']['first_start_s']=15
        r['plans'].append(second)
        facts=self.facts(r)
        self.assertFalse(facts.conflict('甲首开20秒。'))  # Unqualified scenario is ambiguous.
        self.assertFalse(facts.conflict('甲S1首开10秒，甲S3首开15秒。'))
        self.assertTrue(facts.conflict('甲S1首开20秒。'))
        self.assertTrue(facts.conflict('甲S3首开20秒。'))

    def test_multiple_seeds_skill_and_other_operator_are_not_confused(self):
        r=self.with_skills(result(starts=(10,12),seen=(2,2),seeds=(1,2),average=(11,13)))
        facts=self.facts(r)
        self.assertFalse(facts.conflict('甲和乙S3首开12秒。'))
        self.assertFalse(facts.conflict('甲S1首开20秒。'))  # no seed or averaging qualification
        self.assertTrue(facts.conflict('首种子中甲S1首开20秒。'))
        self.assertFalse(facts.conflict('首种子中甲S1首开10秒。'))
        self.assertTrue(facts.conflict('平均情况下乙S3首开20秒。'))
        self.assertFalse(facts.conflict('首种子甲S1首开10秒，平均乙S3首开13秒。'))
        self.assertFalse(facts.conflict('种子2甲S1首开20秒。'))  # Seed 2's time is not recorded.


if __name__ == '__main__':
    unittest.main()
