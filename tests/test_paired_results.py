"""Numerical statements use the actual comparator, stratum and seed pairs."""
import unittest
from stronghold.paired_results import PairedResults, range_conflict


class PairedResultTests(unittest.TestCase):
    def example(self):
        targets = {str(i): dict(boss_id=str(min(5,i)), label=f'状态{i}') for i in range(7)}
        def rows(values):
            return {str(i):dict(focus=dict(leader_damage=n), seed_values=[0, 2*n])
                    for i,n in enumerate(values)}
        experiment = dict(seeds=[1,2], metric='leader_damage', targets=targets)
        a, b = rows([130,110,120,120,115,50,60]), rows([100]*7)
        return PairedResults.measure(('甲方','乙方'), 100, experiment, [a,b], rows([50]*7))

    def test_correct_baseline_exceptions_and_equal_leaders(self):
        p = self.example()
        self.assertEqual(p.total, 7)
        self.assertEqual(list(map(len,p.wins)), [5,2])
        self.assertEqual(p.errors, (10,50))
        self.assertEqual(p.means,(50, 650/6,100))
        self.assertIn("比乙方高10.00% 至 30.00%", p.summary())
        self.assertIn("状态5、状态6", p.summary())
        self.assertIn("配对标准误为10.00点 至 50.00点",p.summary())
        self.assertAlmostEqual(p.gains[0][0],0)
        self.assertAlmostEqual(p.gains[0][1],160)

    def test_wrong_denominator_and_se_are_caught_together(self):
        p = self.example()
        bad = '100层时，7个领袖状态有5个是甲方更高（高9.1%～23.1%）。配对标准误约20点～50点。'
        issue = range_conflict(bad,[p])
        self.assertIn("分母取乙方",issue)
        self.assertIn("配对标准误",issue)
        self.assertIn("同时领先",range_conflict("甲方和乙方领先的只有最后两种状态。",[p]))
        for answer in ('100层时7个状态有5个是甲方更高（高10%～30%）。',
                       '相对不转，甲方和乙方领先的只有最后两个状态。',
                       '100层时甲方比乙方高10.0%至30.0%。配对标准误约10～50点。',
                       '只看两个状态，甲方比乙方高 10%～20%。',
                       '200层时甲方比乙方高 2%～4%。',
                       '仅在部分状态甲方比乙方高15%～30%。'):
            with self.subTest(answer=answer):
                self.assertFalse(range_conflict(answer,[p]))

    def test_zero_baseline_and_single_seed_are_not_fabricated(self):
        one = {'a':dict(focus=dict(leader_damage=1), seed_values=[1])}
        zero = {'a':dict(focus=dict(leader_damage=0), seed_values=[0])}
        r = PairedResults.measure(('甲','乙'),None,dict(targets={'a':{}},metric='leader_damage',seeds=[2]),
                                  (one,zero),zero)
        self.assertFalse(r.means)
        self.assertFalse(r.errors)
        self.assertFalse(r.leads[0])
        self.assertNotIn('标准误',r.summary())
        self.assertNotIn('%',r.summary())
