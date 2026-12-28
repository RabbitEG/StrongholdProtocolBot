"""Multi-axis and same-team comparisons must cover actual requested cells."""
import json
import tempfile
import unittest
from pathlib import Path

from stronghold.battle_scope import requested_battle_scope


class MultiConditionScope(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        data = self.root / 'data/versions/act3autochess-v3_1_1'
        data.mkdir(parents=True)
        (data/'bonds.json').write_text(json.dumps({
            's': {'name':'叙拉古','isCore':True,'thresholds':[3,6]},
            'a': {'name':'奥术','isCore':False,'thresholds':[2,3]},
        }),encoding='utf8')
        self.skills={'甲':(1,3),'乙':(1,3)}
        q='六叙300/400层，三奥术100/200层，甲S1/S3和乙S1/S3同队占比，技能所有组合逐档比较。'
        self.scope=requested_battle_scope(q,self.root,set(self.skills),self.skills)
        self.assertTrue(self.scope.same_team)
        self.assertEqual(len(self.scope.cells),4)

    def result(self, siracusa, arcane, first, second, *, support='丙', item='装一'):
        roster=[dict(name='甲',uid='a',skillIndex=first-1,items=[]),
                dict(name='乙',uid='b',skillIndex=second-1,items=[]),
                dict(name=support,uid='c',skillIndex=0,items=[item])]
        fight=dict(units={'a':{'first_deploy_s':0,'leader_damage':100},
                          'b':{'first_deploy_s':0,'leader_damage':110}},
                   team={'leader_damage':250},
                   panels_first_seed={'a':{'skill':{'number':first}},'b':{'skill':{'number':second}}})
        point=dict(complete=True,bonds={'s':{'layers':siracusa,'count':6},
                                        'a':{'layers':arcane,'count':3}},fights=[fight])
        plan=dict(label='阵容',roster=roster,focus=['a','b'],layers={'s':siracusa,'a':arcane},points=[point])
        return dict(complete=True,seeds=[1],targets={'boss':{'name':'胄'}},metric='leader_damage',
                    model='L1',window_s=90,plans=[plan])

    def test_skill_combinations_cannot_be_inferred_from_individual_coverage(self):
        for s in (300,400):
            for a in (100,200):
                self.scope.observe(self.result(s,a,1,1))
                self.scope.observe(self.result(s,a,3,3))
        self.assertEqual(len(self.scope.pending()),4)
        for s in (300,400):
            for a in (100,200):
                self.scope.observe(self.result(s,a,1,3))
                self.scope.observe(self.result(s,a,3,1))
        self.assertFalse(self.scope.pending())

    def test_generic_all_combinations_includes_named_skill_axes(self):
        q='六叙300/400层，三奥术100/200层，甲S1/S3和乙S1/S3同队占比，所有组合逐档比较。'
        scope=requested_battle_scope(q,self.root,set(self.skills),self.skills)
        for s in (300,400):
            for a in (100,200):
                scope.observe(self.result(s,a,1,1))
                scope.observe(self.result(s,a,3,3))
        self.assertTrue(scope.pending())
        for s in (300,400):
            for a in (100,200):
                scope.observe(self.result(s,a,1,3))
                scope.observe(self.result(s,a,3,1))
        self.assertFalse(scope.pending())

    def test_different_support_or_equipment_cannot_fill_other_cells(self):
        # All four skills are run per cell, but other team members differ by axis.
        for s in (300,400):
            for a in (100,200):
                for one in (1,3):
                    for two in (1,3):
                        self.scope.observe(self.result(s,a,one,two,support='丁' if s==400 else '丙',
                                                       item='装二' if a==200 else '装一'))
        self.assertTrue(self.scope.pending())
        for s in (300,400):
            for a in (100,200):
                for one in (1,3):
                    for two in (1,3):
                        self.scope.observe(self.result(s,a,one,two))
        self.assertFalse(self.scope.pending())

    def test_complete_independent_team_configurations_can_coexist(self):
        for support,item in (('丙','装一'),('丁','装二')):
            for s in (300,400):
                for a in (100,200):
                    for one in (1,3):
                        for two in (1,3):
                            self.scope.observe(self.result(s,a,one,two,support=support,item=item))
        self.assertFalse(self.scope.pending())
        self.assertEqual(len(self.scope.observed),2)

    def test_every_skill_pair_when_some_skill_axes_unknown(self):
        q='六叙300/400层，三奥术100/200层，甲和乙同队占比，所有技能组合逐档比较。'
        scope=requested_battle_scope(q,self.root,{'甲','乙'},{})
        for s in (300,400):
            for a in (100,200):
                scope.observe(self.result(s,a,1,1))
        self.assertTrue(scope.pending())

    def test_all_skills_are_loaded_from_the_installed_roster(self):
        roster = {name:{'name':name,'skills':[{'index':0},{'index':2}]} for name in ('甲','乙')}
        file = self.root/'data/versions/act3autochess-v3_1_1/chess.json'
        file.write_text(json.dumps(roster),encoding='utf8')
        q='六叙300/400层，三奥术100/200层，甲和乙同队占比，所有技能组合逐档比较。'
        scope=requested_battle_scope(q,self.root,{'甲','乙'},{})
        self.assertEqual(scope.required_skills,{'甲':(1,3),'乙':(1,3)})
        self.assertFalse(scope.unresolved)
        for s in (300,400):
            for a in (100,200):
                for one in (1,3):
                    for two in (1,3):
                        scope.observe(self.result(s,a,one,two))
        self.assertFalse(scope.pending())

    def test_inactive_bond_never_satisfies_requested_activation(self):
        for s in (300,400):
            for a in (100,200):
                for one in (1,3):
                    for two in (1,3):
                        r=self.result(s,a,one,two)
                        r['plans'][0]['points'][0]['bonds']['a']['active']=False
                        self.scope.observe(r)
        self.assertEqual(len(self.scope.pending()),4)

if __name__ == '__main__': unittest.main()
