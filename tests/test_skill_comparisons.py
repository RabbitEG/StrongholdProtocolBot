import copy
import unittest

from stronghold.skill_comparisons import skill_comparison
from tests.test_damage_consistency import fixture


def experiment(zero=False):
    r=fixture()
    r['_partial_verified']=True
    r['matrix']={'layers': {'奥术':[0,100,200]}}
    r['layer_names']={'a':'奥术'}
    r['targets']={'open':{'label':'无盾','state':'无盾'}, 'shield':{'label':'有盾','state':'有盾'}}
    base=r['plans'][0]
    base['roster']=[{'uid':'u','name':'逻各斯','skillIndex':0}]
    plans=[]
    for skill in (1,3):
        for level in (0,100,200):
            p=copy.deepcopy(base)
            p['label']=f'S{skill} 奥术{level}'
            p['layers']={'a':level}
            p['roster'][0]['skillIndex']=skill-1
            point=p['points'][0]
            point['bonds']={'a': {'layers':level,'count':3,'active':True}}
            point['fights']=[]
            point['target_values']={}
            value=({0:10,100:20,200:30} if skill==1 else {0:20,100:50,200:100})[level]
            if zero and skill==1 and level==0:
                value=0
            for target,scale in (('open',1),('shield',.5)):
                v=value*scale
                f=copy.deepcopy(base['points'][0]['fights'][0])
                f['target']=target
                for k in ('focus','team'):
                    f[k]={'leader_damage':v,'leader_types':{'true':v}}
                f['seed_values']=f['team_seed_values']=[0,2*v]
                f['focus_share']=1 if v else None
                f['window_dps']=v/10
                f['units']['u'].update(leader_damage=v,seed_values=[0,2*v],team_share=1 if v else None,first_deploy_s=0)
                f['timeline'][-1].update(leader_damage=v,team_leader_damage=v)
                point['fights'].append(f)
                point['target_values'][target]={'value':v}
            plans.append(p)
    r['plans']=plans
    return r


Q='逻各斯分别用S1和S3，奥术0、100、200层，无盾和有盾两种状态，对比领袖伤害和首末档相对增幅。'


class SkillComparisonTests(unittest.TestCase):
    def test_summary_and_universal_wrong_direction(self):
        f=skill_comparison([experiment()],Q)
        self.assertIsNotNone(f)
        self.assertIn('S1 10',f.summary)
        self.assertIn('S3 100',f.summary)
        self.assertIn('S1 +200.00%',f.summary)
        self.assertIn('S3 +400.00%',f.summary)
        self.assertTrue(f.conflict('在两种状态下，三档奥术S3的伤害都比S1低90%。'))
        self.assertFalse(f.conflict('两种状态下各档S3比S1高。'))
        self.assertTrue(f.conflict('S1相对增幅比S3更大。'))
        self.assertFalse(f.conflict('S3相对增幅比S1更大。'))

    def test_cell_ratio_uses_the_right_baseline(self):
        f=skill_comparison([experiment()],Q)
        self.assertFalse(f.conflict('无盾奥术100层，S3比S1高150%。'))
        self.assertTrue(f.conflict('无盾奥术100层，S3比S1高60%。'))
        self.assertTrue(f.conflict('无盾奥术100层，S1比S3高10%。'))
        self.assertFalse(f.conflict('奥术范围不明，某个其他实验S3比S1高60%。'))
        self.assertFalse(f.conflict('无盾奥术100层，S1伤害为20。'))
        self.assertTrue(f.conflict('无盾奥术100层，S1伤害为21。'))

    def test_missing_comparison_cells_and_changed_team_are_rejected(self):
        r=experiment();r['plans'].pop()
        self.assertIsNone(skill_comparison([r],Q))
        r=experiment();r['plans'][1]['roster'].append({'uid':'other','name':'助手','skillIndex':0})
        self.assertIsNone(skill_comparison([r],Q))
        r=experiment();r['plans'][1]['points'][0]['bonds']['a']['count']=2
        self.assertIsNone(skill_comparison([r],Q))

    def test_explicit_actor_and_unverified_input(self):
        r=experiment()
        self.assertIsNone(skill_comparison([r], '逻各斯S1和别的干员S3伤害？'))
        self.assertIsNone(skill_comparison([r,r], Q))
        r['_partial_verified']=False
        self.assertIsNone(skill_comparison([r],Q))

    def test_zero_baseline_is_undefined_without_division_error(self):
        f=skill_comparison([experiment(zero=True)],Q)
        self.assertIsNotNone(f)
        self.assertIn('基准为零',f.summary)
        self.assertFalse(f.conflict('S3相对增幅比S1更大。'))

    def test_sweep_points_match_matrix_results(self):
        r=experiment()
        originals=r['plans']
        plans=[]
        for offset in (0,3):
            p=copy.deepcopy(originals[offset])
            p['points']=[]
            for source,level in zip(originals[offset:offset+3],(0,100,200)):
                point=copy.deepcopy(source['points'][0])
                point['x']=level
                p['points'].append(point)
            plans.append(p)
        r['plans']=plans
        r['matrix']={}
        r['sweep']={'id':'a','name':'奥术','points':[0,100,200]}
        f=skill_comparison([r],Q)
        self.assertIsNotNone(f)
        self.assertIn('S3 +400.00%',f.summary)


if __name__ == '__main__':
    unittest.main()
