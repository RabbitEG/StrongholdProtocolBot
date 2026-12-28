"""Pairing uses observed seed identities and one experiment's conditions."""
import unittest

from stronghold.battle_methods import compare
from stronghold.battle_archive import battle_rows
from stronghold.battle_methods import summarize


def row(plan, seeds, values, **updates):
    result = dict(id=1, metric="leader_damage", window_s=120, model="L1",
                  comparison_scope=dict(target="fixed", effective_output_s=120),
                  plan=plan, target="fixed", x=None, seeds=seeds,
                  focus_value=sum(values) / len(values), focus_seeds=values)
    result.update(updates)
    return result


class PairingTests(unittest.TestCase):
    def calculate(self, a, b):
        return compare([a, b], 'paired_plans', {'plans': ['A', 'B']})['series'][0]

    def test_reversed_order_matches_seed_not_position(self):
        a = row('A', [1, 2], [1, 100])
        b = row('B', [2, 1], [100, 1])
        report = self.calculate(a, b)
        self.assertEqual(report['rows'][0][5], 0)
        self.assertEqual(report['paired_left_win_tie_right_win'], [[None, 0, 2, 0]])

    def test_disjoint_or_duplicate_seeds_cannot_pair(self):
        a = row('A', [1, 2], [1, 100])
        for seeds in ([3, 4], [1, 1], [1], []):
            with self.subTest(seeds=seeds), self.assertRaises(ValueError):
                self.calculate(a, row('B', seeds, [1, 100]))

    def test_experiment_and_measurement_conditions_are_required(self):
        a = row('A', [1, 2], [1, 100])
        with self.assertRaises(ValueError):
            self.calculate(dict(a, comparison_scope=None),dict(a, plan='B', comparison_scope=None))
        for updates in (dict(id=2), dict(id=None), dict(metric='damage'),
                        dict(window_s=60), dict(model='L2')):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.calculate(a, row('B', [1, 2], [1, 100], **updates))

    def test_different_observation_windows_are_rejected(self):
        common = dict(target={'stats': {'def': 800, 'res': 30}},
                      rules={'disable_bonds': True}, clock={'fps': 20},
                      engine_commit='one', rules_revision='r1',
                      effective_output_s=120, warmup_s=None, output_windows_s=None)
        a = row('A', [1, 2], [1, 100], comparison_scope=common)
        for changed in ({'effective_output_s': 30}, {'target': {'stats': {'def': 0, 'res': 30}}},
                        {'rules_revision': 'r2'}, {'output_windows_s': [[0, 30]]}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.calculate(a, row('B', [1, 2], [1, 100], comparison_scope={**common, **changed}))

    def test_real_rows_keep_each_plans_observation_window(self):
        def plan(label, windows):
            fight = dict(target='fixed', focus={'leader_damage': 100}, team={'leader_damage': 100},
                         seed_values=[100], team_seed_values=[100], units={})
            return dict(label=label, layers={}, output_windows_s=windows,
                        points=[dict(x=None, fights=[fight])])
        result = dict(battle_result_id=1, metric='leader_damage', model='L1', window_s=120,
                      seeds=[1], targets={'fixed': {'stats': {'def': 800, 'res': 30}}},
                      plans=[plan('A', None), plan('B', [[0, 30]])])
        rows = list(battle_rows([result]))
        self.assertEqual(rows[0]['comparison_scope']['target']['stats']['def'], 800)
        with self.assertRaisesRegex(ValueError, '不能直接配对'):
            summarize(dict(method='paired_plans', parameters={'plans': ['A', 'B']}, battle_rows=rows))


if __name__ == '__main__':
    unittest.main()
