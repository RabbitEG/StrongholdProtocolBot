import copy
import unittest

from stronghold.battle_outcomes import team_shares
from stronghold.battle_shares import ShareBasis, undefined_share
from tests.test_measurement_integrity import multiunit


def experiment():
    r = multiunit()
    r['_partial_verified'] = True
    r['matrix'] = {'layers': {'奥术': [0, 100, 200]}}
    r['layer_names'] = {'a': '奥术', 's': '叙拉古'}
    r['targets']['a']['label'] = '首状态'
    r['targets']['b'] = {'label': '次状态'}
    base = r['plans'][0]
    base['roster'] = [{'uid':'u','name':'甲','skillIndex':0}, {'uid':'v','name':'乙','skillIndex':1}]
    base['focus'] = ['u','v']
    f = base['points'][0]['fights'][0]
    f['focus']['leader_damage'] = 7
    f['focus']['leader_types'] = {'true':7}
    f['seed_values'] = [0,14]
    f['focus_share'] = .7
    f['window_dps'] = .7
    f['timeline'][-1]['leader_damage'] = 7
    base['points'][0]['target_values']['a']['value'] = 7
    base['points'][0]['bonds'] = {'a':{'count':2,'layers':0},'s':{'count':6,'layers':300}}
    f['units']['u']['first_deploy_s'] = f['units']['v']['first_deploy_s'] = 0
    other = copy.deepcopy(f)
    other['target'] = 'b'
    base['points'][0]['fights'].append(other)
    base['points'][0]['target_values']['b'] = {'value':7}
    plans = []
    for level in (0,100,200):
        p=copy.deepcopy(base)
        p['label'] = f'奥术{level}'
        p['layers'] = {'a':level,'s':300}
        p['points'][0]['bonds']['a']['layers'] = level
        plans.append(p)
    r['plans']=plans
    return r


Q = '甲和乙各档同队伤害占比分别多少？'


class TeamSharesTests(unittest.TestCase):
    def test_zero_trial_retains_small_damage_without_imputing_ratios(self):
        from stronghold.research import measured_preview
        from stronghold.battle_engine import BATTLE_NAME
        from stronghold.report_components import _share_tables
        r = experiment()
        r.update(_share_names=("甲", "乙"), _share_bases=[[False, True]])
        self.assertIn("2 场中有 1 场全队伤害为零",
                      undefined_share([r], r["_share_names"], (ShareBasis(per_fight=True),)))
        self.assertFalse(undefined_share([r], r["_share_names"], (ShareBasis(),)))
        self.assertEqual(_share_tables(r)[0]["rows"][0][1:], ["1 场分母为零", "3.000", "4.000"])
        text = measured_preview(BATTLE_NAME, r)
        self.assertIn("分母有零值", text)
        self.assertIn("甲 3点", text)
        self.assertNotIn("0.00万", text)
        r["_share_bases"] = [[True, False]]
        self.assertIn("42.86%", measured_preview(BATTLE_NAME, r))

    def test_requested_names_and_denominators_follow_each_target(self):
        r = experiment()
        facts = team_shares([r], Q, subjects=("甲", "乙"), bases=(ShareBasis(), ShareBasis(True)))
        self.assertEqual(facts.entries, 24)
        self.assertIn("甲 30.00%", facts.overview)
        self.assertIn("乙 57.14%", facts.overview)
        self.assertIn("所列 2 人", facts.summary)
        self.assertIsNone(team_shares([r], Q, subjects=("甲", "丙")))
        self.assertIsNone(team_shares([r], Q, bases=()))

    def test_multiple_levels_and_targets_with_same_denominator(self):
        output = team_shares([experiment()], Q).summary
        self.assertIn('甲 3.000（30.00%）', output)
        self.assertIn('乙 4.000（40.00%）', output)
        self.assertIn('领先 乙', output)
        self.assertIn('奥术 0→200', output)
        self.assertIn('增量最大 甲、乙', output)
        self.assertIn('首状态', output)
        self.assertIn('次状态', output)

    def test_summary_uses_full_range_and_measured_defenses(self):
        r = experiment()
        for target in r['targets'].values():
            target['stats'] = {"def": 900, "res": 30}
        facts = team_shares([r], Q)
        self.assertEqual(facts.entries, 12)
        self.assertEqual(facts.gap, (1, 1))
        self.assertIn('摘要范围', facts.conflict('各档差距约2到3点。'))
        self.assertFalse(facts.conflict('差距约1到1点。'))
        self.assertFalse(facts.conflict('占比差距约10%至20%。'))
        self.assertFalse(facts.conflict('只看低血阶段，差距为2至3点。'))
        self.assertIn('法抗一致', facts.conflict('差异来自闪避与防抗变化。'))
        self.assertFalse(facts.conflict('差异并非来自防抗变化。'))
        r['targets']['b']['stats']['res'] = 0
        self.assertFalse(team_shares([r], Q).conflict('差异来自防抗变化。'))

    def test_require_exact_matching_validated_input(self):
        r = experiment()
        self.assertFalse(team_shares([r], '甲和乙伤害多少？'))
        self.assertFalse(team_shares([r], '甲和丙各档同队伤害占比？'))
        self.assertFalse(team_shares([r,r], Q))
        r['_partial_verified'] = False
        self.assertFalse(team_shares([r], Q))

    def test_incomplete_cells_and_corrupt_denominator_rejected(self):
        r=experiment()
        r['plans'].pop()
        self.assertFalse(team_shares([r], Q))
        r=experiment()
        r['plans'][0]['points'][0]['fights'][0]['units']['v']['team_share']=.9
        self.assertFalse(team_shares([r], Q))
        r=experiment()
        r['plans'][0]['points'][0]['fights'][0]['warnings']=['无效']
        self.assertFalse(team_shares([r], Q))

    def test_changed_roster_or_other_bond_cannot_be_reported_as_axis_effect(self):
        r=experiment()
        r['plans'][2]['points'][0]['bonds']['s']['layers']=500
        self.assertFalse(team_shares([r], Q))
        r=experiment()
        r['plans'][1]['roster'][0]['skillIndex']=2
        self.assertFalse(team_shares([r], Q))

    def test_one_target_one_level_is_not_multistate_report(self):
        r=experiment()
        r['matrix']={}
        r['plans']=r['plans'][:1]
        r['targets'].pop('b')
        r['plans'][0]['points'][0]['fights'].pop()
        r['plans'][0]['points'][0]['target_values'].pop('b')
        self.assertFalse(team_shares([r], Q))

    def test_large_results_bounded(self):
        r=experiment()
        for n in range(20):
            r['targets'][str(n)]={'label':str(n)}
            for p in r['plans']:
                f=copy.deepcopy(p['points'][0]['fights'][0])
                f['target']=str(n)
                p['points'][0]['fights'].append(f)
                p['points'][0]['target_values'][str(n)]={'value':7}
        self.assertFalse(team_shares([r], Q))

    def test_sweep_points_use_same_target_and_roster(self):
        r=experiment()
        combined=copy.deepcopy(r['plans'][0])
        combined['label']='固定队伍'
        combined['points']=[]
        for p,level in zip(r['plans'], (0,100,200)):
            point=p['points'][0]
            point['x']=level
            combined['points'].append(point)
        r['plans']=[combined]
        r['matrix']={}
        r['sweep']={'id':'a','name':'奥术','points':[0,100,200]}
        output=team_shares([r],Q).summary
        self.assertIn('奥术 0→200',output)
        self.assertEqual(output.count('领先 乙'),6)

if __name__ == '__main__':
    unittest.main()
