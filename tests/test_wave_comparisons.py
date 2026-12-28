import copy
import unittest

from stronghold.wave_comparisons import paired_gap, wave_comparison
from tests.test_damage_consistency import fixture


def results():
    result=[]
    for model in ('L1','L2'):
        r=fixture()
        r.update(_partial_verified=True,model=model,rules_revision='local',engine_commit='commit',
                 target_kind='fixed',clock={'fps':20},rules={} if model=='L1' else {'wave_side':'paired','add_duration_s':5})
        plans=[]
        for skill in (1,3):
            p=copy.deepcopy(r['plans'][0])
            p['label']=f'S{skill}'
            p['roster']=[{'uid':'u','name':'甲','skillIndex':skill-1}]
            p['layers']={'a':100}
            f=p['points'][0]['fights'][0]
            f['units']['u']['first_deploy_s']=0
            leader={('L1',1):10,('L1',3):20,('L2',1):20,('L2',3):40}[(model,skill)]
            damage=leader*(1.5 if model=='L2' else 1)
            for side in ('focus','team'):
                f[side]={'leader_damage':leader,'damage':damage,'leader_types':{'arts':leader},'types':{'arts':damage}}
            f['units']['u'].update(leader_damage=leader,damage=damage,leader_types={'arts':leader},types={'arts':damage},
                                   seed_values=[0,leader*2],team_share=1)
            f['seed_values']=f['team_seed_values']=[0,leader*2]
            f['focus_share']=1
            f['window_dps']=leader/10
            f['timeline'][-1].update(leader_damage=leader,team_leader_damage=leader,damage=damage,team_damage=damage)
            f['timeline'][0].update(damage=0,team_damage=0)
            p['points'][0]['target_values']['a']['value']=leader
            p['points'][0]['bonds']={'a':{'layers':100,'count':3}}
            plans.append(p)
        r['plans']=plans
        result.append(r)
    return result


Q='甲S1换S3在杂兵波次加入后会反转吗？对照L1和L2，各列个人领袖伤害和全敌伤害以及伤害类型和变化率。'


class WaveComparisonTests(unittest.TestCase):
    def test_explicit_pair_and_add_duration(self):
        rs=results()
        q=Q+'10战斗秒，每批杂兵可打5战斗秒，双人单侧。'
        self.assertTrue(wave_comparison(rs,q))
        self.assertFalse(paired_gap(rs,q))
        self.assertIn('L2',paired_gap(rs[:1],q))
        self.assertIn('L1',paired_gap(rs[1:],q))
        self.assertIn('L2',paired_gap(rs,q.replace('5战斗秒','2战斗秒')))
        self.assertIn('L2',paired_gap(rs,q.replace('双人单侧','单人单侧')))
        self.assertIsNone(wave_comparison(rs,q.replace('10战斗秒','30战斗秒')))
        rs[1]['plans'].pop()
        self.assertIn('技能',paired_gap(rs,q))

    def test_compare_four_scenarios_correctly(self):
        w=wave_comparison(results(),Q)
        self.assertIsNotNone(w)
        self.assertIn('L1 S1，领袖伤害 10.000，全敌伤害 10.000',w.summary)
        self.assertIn('L2 S1，领袖伤害 20.000，全敌伤害 30.000',w.summary)
        self.assertIn('L2 S3，领袖伤害 40.000，全敌伤害 60.000',w.summary)
        self.assertIn('法术 40.000',w.summary)
        self.assertIn('S1 从 L1 到 L2 的领袖伤害变化 +100.00%',w.summary)
        self.assertIn('未反转',w.summary)
        self.assertTrue(w.conflict('杂兵出现后领袖伤害发生反转。'))
        self.assertFalse(w.conflict('杂兵出现后是否发生反转？'))
        self.assertTrue(w.conflict('L2 S1领袖伤害 40。'))
        self.assertTrue(w.conflict('S1加杂兵后领袖伤害提升50%。'))
        self.assertFalse(w.conflict('S1加杂兵后领袖伤害提升100%。'))
        self.assertEqual(len(w.tables.tables),3)
        damage=w.tables.tables[0]
        self.assertEqual(damage['headers'],['模型','技能','领袖伤害','全敌伤害'])
        self.assertEqual(damage['rows'][2],['L2','S1','20.00','30.00'])

    def test_exact_duplicate_experiment_ids_are_deduplicated(self):
        rs=results()
        rs[0]['battle_result_id']=1
        rs[1]['battle_result_id']=2
        duplicate=copy.deepcopy(rs[0])
        duplicate['battle_result_id']=3
        w=wave_comparison([*rs,duplicate],Q)
        self.assertIsNotNone(w)
        self.assertEqual(w.tables.experiments,{1,2,3})
        duplicate['window_s']=11
        self.assertIsNone(wave_comparison([*rs,duplicate],Q))

    def test_conditions_must_match_across_models(self):
        for change in (
            lambda rs: rs[1].update(seeds=[42,43]),
            lambda rs: rs[1]['targets']['a'].update(label='other'),
            lambda rs: rs[1]['plans'][0]['roster'][0].update(skillIndex=2),
            lambda rs: rs[1]['plans'][0].update(placements={'a':{'u':[8,9]}}),
            lambda rs: rs[1]['plans'][0]['points'][0]['fights'][0].update(panels_first_seed={'u':{'skill':{'number':2}}}),
            lambda rs: rs[1]['plans'][0]['points'][0]['bonds']['a'].update(layers=200),
            lambda rs: rs[1]['rules'].update(manual_cooldown_s=9),
        ):
            rs=results();change(rs)
            self.assertIsNone(wave_comparison(rs,Q))

    def test_incomplete_and_unverified_never_count(self):
        rs=results();rs[0]['_partial_verified']=False
        self.assertIsNone(wave_comparison(rs,Q))
        rs=results();rs[1]['plans'].pop()
        self.assertIsNone(wave_comparison(rs,Q))
        rs=results();rs[1]['plans'][0]['points'][0]['fights'][0]['warnings']=['bad']
        self.assertIsNone(wave_comparison(rs,Q))
        rs=results();rs[1]['plans'][0]['points'][0]['fights'][0]['units']['u']['types']={'arts':999}
        self.assertIsNone(wave_comparison(rs,Q))

    def test_same_skills_across_models_still_need_same_team_for_skill_comparison(self):
        rs=results()
        for r in rs:
            r['plans'][1]['roster'].append({'uid':'other','name':'助手','skillIndex':1})
        self.assertIsNone(wave_comparison(rs,Q))

    def test_no_wave_or_unrelated_actor_does_not_trigger(self):
        rs=results()
        self.assertIsNone(wave_comparison(rs,'甲S1和S3伤害对比'))
        self.assertIsNone(wave_comparison(rs,'甲S1和别的干员S3，L1和L2杂兵波次比较。'))

if __name__ == '__main__':
    unittest.main()
