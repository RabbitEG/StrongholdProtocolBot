"""Acceptance of named subjects and every cell in a same-team sweep."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from stronghold.battle_scope import requested_battle_scope
from stronghold.operator_aliases import OperatorAliases
from stronghold.skill_selection import player_skill_choices


class ScopeAxes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.question=json.loads(Path('tests/luna_complex.json').read_text())['tiers']
        cls.names=('荒芜拉普兰德','贝洛内','斥罪','忍冬','伺夜','铃兰','卡达','逻各斯')
        aliases=OperatorAliases(cls.names)
        cls.skills=player_skill_choices(cls.question,aliases)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        version=self.root/'data/versions/act3autochess-v3_1_1';version.mkdir(parents=True)
        (version/'bonds.json').write_text(json.dumps({'s':{'name':'叙拉古','thresholds':[3,6]},
                                                     'a':{'name':'奥术','thresholds':[2,3]}}),encoding='utf8')

    def scope(self,q=None):
        return requested_battle_scope(q or self.question,self.root,set(self.names),self.skills)

    def result(self,s,a,*, states=('base','evade'), seeds=(42,43), support='逻各斯'):
        names=list(self.names);names[-1]=support
        roster=[dict(name=n,uid=n,skillIndex=(self.skills.get(n,(3,))[0]-1),items=[]) for n in names]
        fights=[]
        for state in states:
            units={n:{'first_deploy_s':0,'leader_damage':float(i+10)} for i,n in enumerate(names)}
            panels={n:{'skill':{'number':self.skills.get(n,(3,))[0]}} for n in names}
            fights.append(dict(target=state,units=units,panels_first_seed=panels,team={'leader_damage':1000}))
        point=dict(complete=True,bonds={'s':{'layers':s,'count':6,'active':True},
                                        'a':{'layers':a,'count':3,'active':True}},fights=fights)
        return dict(complete=True,seeds=list(seeds),targets={x:{'name':x} for x in states},metric='leader_damage',
                    model='L1',window_s=60,plans=[dict(label='队伍',roster=roster,
                    focus=list(names[:3]),layers={'s':s,'a':a},points=[point])])

    def test_original_has_15_cells_and_correct_requested_subjects(self):
        scope=self.scope()
        self.assertEqual(len(scope.cells),15)
        self.assertEqual(set(scope.subjects),set(self.names))
        self.assertEqual(set(scope.individuals),set(self.names[:3]))
        self.assertTrue(scope.same_team)
        self.assertEqual(scope.min_seeds,2)
        self.assertTrue(scope.discrete_levels_only(self.question))

    def test_single_context_point_does_not_replace_full_grid(self):
        scope=self.scope()
        scope.observe(self.result(400,500))
        self.assertEqual(len(scope.pending()),14)
        for s in (300,400,500):
            for a in (0,125,250,375,500):
                if (s,a)!=(400,500):scope.observe(self.result(s,a))
        self.assertFalse(scope.pending())

    def test_missing_seed_or_mismatched_state_or_roster_cannot_fill_cell(self):
        scope=self.scope()
        for s in (300,400,500):
            for a in (0,125,250,375,500):
                if (s,a)!=(400,500):scope.observe(self.result(s,a))
        self.assertEqual(len(scope.pending()),1)
        scope.observe(self.result(400,500,seeds=(42,)))
        scope.observe(self.result(400,500,seeds=(42,44)))
        scope.observe(self.result(400,500,states=('base',)))
        scope.observe(self.result(400,500,support='替换队友'))
        self.assertEqual(len(scope.pending()),1)
        scope.observe(self.result(400,500))
        self.assertFalse(scope.pending())

    def test_ambiguous_short_name_does_not_guess(self):
        names=set(self.names)|{'拉普兰德'}
        scope=requested_battle_scope(self.question,self.root,names,self.skills)
        self.assertTrue(set(self.names) <= set(scope.individuals))

    def test_additional_named_or_all_member_output_is_not_dropped(self):
        for extra in ('另外计算忍冬伤害。','另外逐人列出全队每人的伤害。'):
            scope=self.scope(self.question + extra)
            self.assertTrue(set(self.names) <= set(scope.individuals),extra)

    def test_support_skill_must_match_observed_panel(self):
        scope=self.scope()
        for s in (300,400,500):
            for a in (0,125,250,375,500):
                r=self.result(s,a)
                if (s,a)==(400,500):
                    for fight in r['plans'][0]['points'][0]['fights']:
                        fight['panels_first_seed']['忍冬']['skill']['number']=1
                scope.observe(r)
        self.assertEqual(len(scope.pending()),1)
        scope.observe(self.result(400,500))
        self.assertFalse(scope.pending())

    def test_explicit_same_field_individual_damage_is_same_team_even_without_share(self):
        question='六叙300、400层，荒芜拉普兰德S2和贝洛内S1同队，逐档列两人同场个人领袖伤害。'
        scope=self.scope(question)
        self.assertTrue(scope.same_team)
        self.assertEqual(set(scope.individuals),{'荒芜拉普兰德','贝洛内'})
        missing=self.result(300,0)
        for fight in missing['plans'][0]['points'][0]['fights']:
            del fight['units']['贝洛内']
        scope.observe(missing)
        self.assertEqual(len(scope.pending()),2)

if __name__=='__main__':unittest.main()
