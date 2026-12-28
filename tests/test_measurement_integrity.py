import copy
import unittest

from stronghold.battle_delivery import measurement_gap
from tests.test_damage_consistency import fixture


def multiunit():
    r = fixture()
    fight = r['plans'][0]['points'][0]['fights'][0]
    fight['team'] = {'leader_damage': 10, 'leader_types': {'true': 10}}
    fight['team_seed_values'] = [0, 20]
    fight['focus_share'] = .3
    fight['units']['u']['team_share'] = .3
    fight['units']['v'] = {'leader_damage': 4, 'seed_values': [0, 8], 'team_share': .4,
                           'leader_types': {'true': 4}}
    fight['timeline'][-1]['team_leader_damage'] = 10
    return r


def weighted():
    r = multiunit()
    p = r['plans'][0]['points'][0]
    other = copy.deepcopy(p['fights'][0])
    other['target'] = 'b'
    other['focus']['leader_damage'] = 6
    other['focus']['leader_types']['true'] = 6
    other['team']['leader_damage'] = 20
    other['team']['leader_types']['true'] = 20
    other['seed_values'] = [0, 12]
    other['team_seed_values'] = [0, 40]
    other['window_dps'] = .6
    other['timeline'][-1]['leader_damage'] = 6
    other['timeline'][-1]['team_leader_damage'] = 20
    for unit in other['units'].values():
        unit['leader_damage'] *= 2
        unit['seed_values'] = [value * 2 for value in unit['seed_values']]
        if 'leader_types' in unit:
            unit['leader_types'] = {k: v * 2 for k, v in unit['leader_types'].items()}
    r['targets']['b'] = {}
    p['fights'].append(other)
    p['target_values']['b'] = {'value': 6.0}
    r['aggregation'] = {'weights': {'a': .25, 'b': .75}}
    p['value'] = 5.25
    return r


class MeasurementIntegrityTests(unittest.TestCase):
    def test_valid_unattributed_team_damage(self):
        self.assertEqual(measurement_gap(multiunit()), '')
        self.assertEqual(measurement_gap(weighted()), '')

    def test_reject_wrong_nonfocus_units(self):
        for change in (
            lambda f: f['units']['v'].update(team_share=.9),
            lambda f: f['units']['v'].update(leader_damage=9),
            lambda f: f['units']['v'].update(seed_values=[0, 80]),
            lambda f: f['units']['v'].update(leader_types={'true': 5}),
        ):
            r = multiunit()
            change(r['plans'][0]['points'][0]['fights'][0])
            self.assertTrue(measurement_gap(r))

    def test_reject_sum_above_team_even_when_individual_values_are_valid(self):
        r = multiunit()
        f = r['plans'][0]['points'][0]['fights'][0]
        f['units']['v'] = {'leader_damage': 8, 'seed_values': [0, 16], 'team_share': .8}
        self.assertIn('之和超过', measurement_gap(r))

    def test_reject_broken_aggregation(self):
        for change in (
            lambda r: r['aggregation']['weights'].update(a=.5),
            lambda r: r['aggregation']['weights'].pop('b'),
            lambda r: r['plans'][0]['points'][0].update(value=99),
        ):
            r = weighted()
            change(r)
            self.assertTrue(measurement_gap(r))

    def test_target_curve_and_single_target_summary(self):
        r = multiunit()
        p = r['plans'][0]['points'][0]
        p['value'] = 3
        p['target_values']['a']['timeline'] = [0, 3]
        p['timeline'] = [0, 3]
        self.assertFalse(measurement_gap(r))
        p['timeline'][-1] = 99
        self.assertTrue(measurement_gap(r))
        p['timeline'][-1] = 3
        p['target_values']['a']['timeline'][-1] = 99
        self.assertTrue(measurement_gap(r))
        p['target_values']['a']['timeline'][-1] = 3
        p['value'] = 99
        self.assertTrue(measurement_gap(r))

    def test_optional_nonfocus_fields_may_be_absent_for_old_records(self):
        r = multiunit()
        u = r['plans'][0]['points'][0]['fights'][0]['units']['v']
        del u['seed_values'], u['team_share']
        self.assertFalse(measurement_gap(r))

    def test_wrong_nonfocus_mean_rejected_without_optional_columns(self):
        r = multiunit()
        unit = r['plans'][0]['points'][0]['fights'][0]['units']['v']
        del unit['seed_values'], unit['team_share']
        unit.update(leader_damage=30, leader_types={'true':30})
        self.assertTrue(measurement_gap(r))

    def test_types_must_correspond_to_focus_and_team(self):
        r = multiunit()
        fight = r['plans'][0]['points'][0]['fights'][0]
        fight['units']['u']['leader_types']={'phys':3}
        self.assertTrue(measurement_gap(r))
        fight['units']['u']['leader_types']={'true':3}
        self.assertFalse(measurement_gap(r))
        fight['units']['v']['leader_types']={'phys':4}
        self.assertTrue(measurement_gap(r))

    def test_partial_type_records_remain_compatible_and_bound_team(self):
        r=multiunit()
        fight=r['plans'][0]['points'][0]['fights'][0]
        # Missing unit categories are legal, but a known category must fit
        # within the same category of the team total.
        del fight['units']['v']['seed_values'], fight['units']['v']['team_share']
        self.assertFalse(measurement_gap(r))
        fight['units']['v']['leader_types']={'phys':4}
        self.assertTrue(measurement_gap(r))

    def test_all_enemy_and_leader_totals_cannot_contradict(self):
        r=multiunit()
        fight=r['plans'][0]['points'][0]['fights'][0]
        fight['focus'].update(damage=4, types={'true':4})
        fight['team'].update(damage=12, types={'true':12})
        fight['timeline'][0].update(damage=0,team_damage=0)
        fight['timeline'][-1].update(damage=4,team_damage=12)
        fight['units']['u'].update(damage=4,types={'true':4},leader_types={'true':3})
        fight['units']['v'].update(damage=5,types={'true':5})
        self.assertFalse(measurement_gap(r))
        fight['units']['v']['damage']=15; fight['units']['v']['types']={'true':15}
        self.assertTrue(measurement_gap(r))

    def test_all_enemy_metric_checks_same_attribution(self):
        r=multiunit();r['metric']='damage'
        fight=r['plans'][0]['points'][0]['fights'][0]
        for group in (fight['focus'],fight['team'],*fight['units'].values()):
            group['damage']=group['leader_damage']
            if 'leader_types' in group:
                group['types']=dict(group['leader_types'])
        fight['units']['u']['types']={'true':3}
        for row in fight['timeline']:
            row['damage']=row['leader_damage'];row['team_damage']=row['team_leader_damage']
        self.assertFalse(measurement_gap(r))
        fight['units']['u']['types']={'arts':3}
        self.assertTrue(measurement_gap(r))

    def test_rounding_tolerance_for_partial_unit_mean(self):
        r=multiunit();unit=r['plans'][0]['points'][0]['fights'][0]['units']['v']
        unit.clear();unit['leader_damage']=7.001
        self.assertFalse(measurement_gap(r))
        unit['leader_damage']=7.002
        self.assertTrue(measurement_gap(r))

    def test_seed_range_is_not_allowed_to_disagree_with_raw_values(self):
        r = multiunit()
        fight = r['plans'][0]['points'][0]['fights'][0]
        fight['range'] = [0, 6]
        self.assertFalse(measurement_gap(r))
        fight['range'] = [0, 60]
        self.assertTrue(measurement_gap(r))

if __name__ == '__main__':
    unittest.main()
