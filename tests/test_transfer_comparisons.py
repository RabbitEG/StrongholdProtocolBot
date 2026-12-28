import copy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from stronghold.battle_inputs import BattleInputs
from stronghold.transfer_comparisons import requested_destinations, transfer_comparison
from tests.test_damage_consistency import fixture


class TransferComparisonTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name);p=self.root/'data/versions/act3autochess-v3_1_1';p.mkdir(parents=True)
        self.items={'m':{'category':'BOND_GRANT','name':'同构体'},
                    'x':{'giveBondId':'x','name':'谢拉格装备','isGolden':False},
                    'x2':{'giveBondId':'x','name':'另一件谢拉格装备','isGolden':True},
                    'y':{'giveBondId':'y','name':'维多利亚装备','isGolden':True},
                    'z':{'giveBondId':None,'name':'其他装备'}}
        self.bonds={'s':{'name':'叙拉古','thresholds':[3,6]},
                    'x':{'name':'谢拉格','thresholds':[3,6]},'y':{'name':'维多利亚','thresholds':[3,6]}}
        (p/'items.json').write_text(json.dumps(self.items,ensure_ascii=False))
        (p/'bonds.json').write_text(json.dumps(self.bonds,ensure_ascii=False))
        (p/'chess.json').write_text(json.dumps({'c':{'name':'甲','bonds':['s']}},ensure_ascii=False))

    def samples(self):
        r=fixture()
        r.update(_partial_verified=True,engine_commit='commit',battle_result_id=1,layer_names={'s':'叙拉古'},
                 rules={},clock={'fps':20},lock_layers=True)
        base=r['plans'][0]
        base['label']='不转';base['roster']=[{'uid':'u','name':'甲','chessId':'c','skillIndex':0,'items':[],'bonds':['s']}]
        base['layers']={'s':400}
        base['points'][0]['bonds']={'s':{'count':6,'layers':400,'active':True},
                                    'x':{'count':1,'layers':0,'active':False},
                                    'y':{'count':1,'layers':0,'active':False}}
        base['points'][0]['fights'][0]['units']['u']['first_deploy_s']=0
        base['points'][0]['fights'][0]['panels_first_seed']={'u':{'skill':{'number':1}}}
        plans=[base]
        for key,value in (('x',6),('y',9)):
            p=copy.deepcopy(base);p['label']='转'+self.bonds[key]['name'];p['layers'][key]=100
            p['roster'][0]['items']=['m',key];p['roster'][0]['bonds'].append(key)
            point=p['points'][0];point['bonds'][key]={'count':3,'layers':100,'active':True}
            f=point['fights'][0]
            for side in ('focus','team'):f[side]={'leader_damage':value,'leader_types':{'true':value}}
            f['seed_values']=f['team_seed_values']=[0,value*2];f['focus_share']=1;f['window_dps']=value/10
            f['timeline'][-1]['leader_damage']=f['timeline'][-1]['team_leader_damage']=value
            f['units']['u'].update(leader_damage=value,seed_values=[0,value*2],team_share=1)
            point['target_values']['a']['value']=value
            plans.append(p)
        r['plans']=plans
        return r

    def test_actual_pair_and_destination_bond(self):
        f=transfer_comparison([self.samples()], '甲转谢还是转维？', self.root)
        self.assertIsNotNone(f)
        self.assertTrue(f.complete);self.assertEqual(f.gap,'')
        self.assertIn('转谢拉格，实际 3 人、100 层已激活', f.summary)
        self.assertIn('甲：维多利亚装备（进阶）', f.summary)
        self.assertIn('+100.00%', f.tables.tables[0]['rows'][0][2])
        self.assertIn('+200.00%', f.tables.tables[0]['rows'][0][3])
        self.assertIn('机会成本', f.summary)
        self.assertTrue(f.conflict("转谢拉格3人合计6点伤害。"))
        self.assertFalse(f.conflict("转谢拉格3人档的1人合计6点伤害。"))
        self.assertTrue(f.conflict('转谢比不转低50%。'))
        self.assertTrue(f.conflict('转谢比不转高20%。'))
        self.assertFalse(f.conflict('转谢比不转高100%。'))
        self.assertTrue(f.conflict('转谢比转维高10%。'))
        self.assertFalse(f.conflict('如果转谢比不转低50%，会怎么样？'))

    def test_requested_destinations_do_not_depend_on_answer_shape(self):
        for question in ('甲叙转谢还是转维？','甲转谢/维哪个好？',
                         '谢拉格和维多利亚转职方案哪个好？'):
            with self.subTest(question=question):
                self.assertEqual(requested_destinations(question,self.root),('谢拉格','维多利亚'))
        self.assertEqual(requested_destinations('甲不转谢，继续叙拉古。',self.root),())
        self.assertEqual(requested_destinations('叙拉古和谢拉格都300层。',self.root),())

    def test_partial_branch_disclosed_and_merge_disjoint_batches(self):
        a=self.samples();a['plans']=a['plans'][:2]
        f=transfer_comparison([a], '甲转谢还是转维？', self.root)
        self.assertFalse(f.complete);self.assertIn('维多利亚',f.gap)
        b=self.samples();b['plans']=b['plans'][2:];b['battle_result_id']=2
        f=transfer_comparison([a,b], '甲转谢还是转维？', self.root)
        self.assertTrue(f.complete);self.assertEqual(f.tables.experiments,{1,2})
        b['window_s']=99
        self.assertFalse(transfer_comparison([a,b], '甲转谢还是转维？', self.root).complete)

    def test_fixed_levels_apply_to_each_active_route_and_the_shared_primary(self):
        q = "六叙400层，三谢90层，三维80层，甲转谢还是转维？"
        result = self.samples()
        result["layer_names"] = {k: b["name"] for k, b in self.bonds.items()}
        tiers = {k: b["thresholds"] for k, b in self.bonds.items()}
        inputs = BattleInputs.parse(q)
        paths = replace(inputs, transfer_destinations=requested_destinations(q, self.root))
        self.assertIn("谢拉格激活时90层", paths.brief())
        self.assertTrue(paths.gap(result, thresholds=tiers))
        note = paths.measurement_note([result])
        self.assertIn("谢拉格 90 层", note)
        self.assertIn("维多利亚 80 层", note)
        self.assertNotIn(" 0 层", note)
        self.assertNotIn("叙拉古", note)
        for plan, key, value in zip(result["plans"][1:], ("x", "y"), (90, 80)):
            plan["layers"][key] = plan["points"][0]["bonds"][key]["layers"] = value
        self.assertTrue(inputs.gap(result, thresholds=tiers))
        self.assertFalse(paths.gap(result, thresholds=tiers))
        self.assertFalse(paths.measurement_note([result]))
        self.assertTrue(transfer_comparison([result], q, self.root).complete)
        partial = dict(result, plans=result["plans"][:2])
        self.assertFalse(paths.gap(partial, thresholds=tiers))
        self.assertFalse(transfer_comparison([partial], q, self.root).complete)
        for index, key, changes in ((0, "s", {"layers": 700}), (1, "x", {"count": 6}),
                                    (2, "y", {"layers": 100}), (1, "x", {"active": False})):
            bad = copy.deepcopy(result)
            bad["plans"][index]["points"][0]["bonds"][key].update(changes)
            self.assertTrue(paths.gap(bad, thresholds=tiers))

    def test_multi_level_branches_match_by_active_layers_instead_of_plan_order(self):
        result = self.samples()
        for key, source in (('y',2),('x',1)):
            plan = copy.deepcopy(result['plans'][source])
            plan['points'][0]['bonds'][key]['layers'] = 200
            plan['layers'][key] = 200
            plan['label'] = '第二轮' + key
            result['plans'].append(plan)
        pair = transfer_comparison([result], '甲转谢还是转维？', self.root)
        self.assertTrue(pair.complete)
        self.assertEqual([t['id'] for t in pair.tables.tables],
                         ['measured-transfer-100','measured-transfer-200'])
        self.assertEqual([p.level for p in pair.comparisons], [100,200])
        self.assertIn('共同激活：叙拉古 6 人 400 层',pair.tables.summary)
        self.assertIn('配对标准误为3.00点',pair.tables.summary)
        result['plans'].pop()
        gap = transfer_comparison([result], '甲转谢还是转维？', self.root)
        self.assertFalse(gap.complete)
        self.assertIn('200 层', gap.gap)

    def test_unmatched_followup_does_not_erase_a_complete_baseline(self):
        primary = self.samples()
        extra = copy.deepcopy(primary)
        extra["plans"] = [extra["plans"][1]]
        extra["plans"][0]["roster"].append(dict(uid='added', name='助手', items=[], bonds=[]))
        extra["battle_result_id"] = 2
        pair = transfer_comparison([primary, extra], '甲转谢还是转维？', self.root)
        self.assertTrue(pair.complete)
        self.assertEqual(pair.tables.experiments, {1})
        self.assertIn('同批次', pair.tables.summary)

    def test_no_morph_bad_partner_or_inactive_bond_is_rejected(self):
        for change in (
            lambda p:p['roster'][0].update(items=['x','y']),
            lambda p:p['roster'][0].update(items=['m','z']),
            lambda p:p['points'][0]['bonds']['x'].update(active=False),
            lambda p:p['points'][0]['bonds']['x'].update(count=2),
        ):
            r=self.samples();change(r['plans'][1]);r['plans']=r['plans'][:2]
            self.assertIsNone(transfer_comparison([r], '甲转谢？', self.root))

    def test_other_team_change_is_disclosed_and_violates_fixed_requirement(self):
        r=self.samples()
        r['plans'][1]['roster'].append({'uid':'other','name':'助手','skillIndex':1,'items':[],'bonds':[]})
        f=transfer_comparison([r], '甲转谢还是转维？别换队友。', self.root)
        self.assertIsNotNone(f);self.assertFalse(f.complete);self.assertIn('题设要求',f.gap)
        self.assertIn('不能把总差额归因',f.summary)

    def test_replaced_baseline_equipment_is_disclosed(self):
        r=self.samples();r['plans'][0]['roster'][0]['items']=['z']
        f=transfer_comparison([r], '甲转谢还是转维？', self.root)
        self.assertIn('已有装备被替换',f.summary)

    def test_unmatched_targets_seeds_or_core_levels_cannot_be_compared(self):
        r=self.samples();r['plans'][1]['points'][0]['bonds']['s']['layers']=500
        self.assertIsNone(transfer_comparison([r], '甲转谢还是转维？', self.root))
        a=self.samples();a['plans']=a['plans'][:1]
        b=self.samples();b['plans']=b['plans'][1:];b['seeds']=[20,21]
        self.assertIsNone(transfer_comparison([a,b], '甲转谢还是转维？', self.root))
        r=self.samples();r['plans'][1]['points'][0]['fights'][0]['panels_first_seed']['u']['skill']['number']=2
        self.assertIsNone(transfer_comparison([r], '甲转谢还是转维？', self.root))

    def test_explicit_destinations_levels_and_all_leaders_remain_unfinished(self):
        r=self.samples()
        f=transfer_comparison([r], '甲转谢还是转维？副约各按200层，逐领袖比较。',self.root)
        self.assertIsNotNone(f)
        self.assertFalse(f.complete)
        self.assertIn('六位领袖',f.gap)
        self.assertIn('200 层',f.gap)

    def test_pairing_uses_current_levels_instead_of_first_joint_value_in_history(self):
        first = "甲转谢还是转维？副约各按90层。"
        q = "两边副约改成100层。"
        inputs = BattleInputs.parse(q, previous_question=first, followup=True)
        self.assertEqual(inputs.layers, {"谢拉格": (100, None), "维多利亚": (100, None)})
        self.assertFalse(transfer_comparison([self.samples()], first, self.root).complete)
        self.assertTrue(transfer_comparison([self.samples()], first + q, self.root,
                                            requested_layers=inputs.layers).complete)

    def test_requested_wearers_are_checked_against_the_experiment(self):
        r=self.samples()
        for p in r['plans']:
            for uid,name in (('v','乙'),('w','丙')):
                p['roster'].append({'uid':uid,'name':name,'skillIndex':0,'items':[],'bonds':['s']})
                p['focus'].append(uid)
                p['points'][0]['fights'][0]['units'][uid]={'leader_damage':0,'seed_values':[0,0], 'first_deploy_s':0}
                p['points'][0]['fights'][0]['panels_first_seed'][uid]={'skill':{'number':1}}
        q='甲S1、乙S1、丙S1，前两人一起转，丙不转，转谢还是转维？'
        f=transfer_comparison([r],q,self.root)
        self.assertIsNotNone(f)
        self.assertFalse(f.complete)
        self.assertIn('前两人转职',f.gap)

    def alternative_partner(self):
        r=self.samples()
        r['battle_result_id']=2
        r['plans']=[r['plans'][1]]
        p=r['plans'][0]
        p['label']='谢的其他搭档'
        p['roster'][0]['items']=['m','x2']
        value=8
        f=p['points'][0]['fights'][0]
        for side in ('focus','team'):f[side]={'leader_damage':value,'leader_types':{'true':value}}
        f['seed_values']=f['team_seed_values']=[0,value*2]
        f['window_dps']=value/10
        f['timeline'][-1]['leader_damage']=f['timeline'][-1]['team_leader_damage']=value
        f['units']['u'].update(leader_damage=value,seed_values=[0,value*2])
        p['points'][0]['target_values']['a']['value']=value
        return r

    def test_additional_same_destination_partner_has_independent_table(self):
        primary=self.samples()
        extra=self.alternative_partner()
        f=transfer_comparison([primary,extra],'甲转谢还是转维？',self.root)
        self.assertTrue(f.complete)
        tables=[t for t in f.tables.tables if 'transfer-partner' in t['id']]
        self.assertEqual(len(tables),1)
        self.assertIn('谢拉格100层',tables[0]['title'])
        self.assertIn('甲',tables[0]['title'])
        self.assertIn('对领袖累计伤害',tables[0]['note'])
        self.assertEqual(tables[0]['rows'][0],['a','6.00','8.00','+33.33%'])
        self.assertIn('领先 1 个状态',f.summary)
        self.assertIn('+33.33%',f.summary)
        self.assertTrue(any('transfer-0' in t['id'] for t in f.tables.tables))

    def test_unpaired_additional_test_does_not_destroy_main_comparison(self):
        primary=self.samples()
        for mutate in (
            lambda r:r.update(seeds=[8,9]),
            lambda r:r['plans'][0]['points'][0]['bonds']['s'].update(layers=500),
            lambda r:r['plans'][0]['roster'][0].update(skillIndex=2),
            lambda r:r['plans'][0]['points'][0]['fights'][0]['units']['u'].update(first_deploy_s=None),
        ):
            extra=self.alternative_partner()
            mutate(extra)
            f=transfer_comparison([primary,extra],'甲转谢还是转维？',self.root)
            self.assertIsNotNone(f)
            self.assertTrue(f.complete)
            self.assertFalse(any('transfer-partner' in t['id'] for t in f.tables.tables))
            self.assertTrue(any('transfer-0' in t['id'] for t in f.tables.tables))

    def test_partner_exception_states_are_named(self):
        primary=self.samples()
        extra=self.alternative_partner()
        for result in (primary,extra):
            result['targets']['a']['label']='首状态'
            result['targets']['b']={'label':'次状态'}
            for plan in result['plans']:
                point=plan['points'][0]
                fight=copy.deepcopy(point['fights'][0])
                fight['target']='b'
                point['fights'].append(fight)
                point['target_values']['b']=copy.deepcopy(point['target_values']['a'])
        fight=extra['plans'][0]['points'][0]['fights'][1]
        for side in ('focus','team'):fight[side]={'leader_damage':4,'leader_types':{'true':4}}
        fight['seed_values']=fight['team_seed_values']=[0,8]
        fight['window_dps']=.4
        fight['timeline'][-1]['leader_damage']=fight['timeline'][-1]['team_leader_damage']=4
        fight['units']['u'].update(leader_damage=4,seed_values=[0,8])
        extra['plans'][0]['points'][0]['target_values']['b']['value']=4
        f=transfer_comparison([primary,extra],'甲转谢还是转维？',self.root)
        self.assertIn('前者领先的状态：次状态',f.summary)
        self.assertIn('后者领先的状态：首状态',f.summary)

class TransferIntentChecks(TransferComparisonTests):
    def team(self, *, damage=0, focus_team=True):
        r=self.samples()
        for p in r['plans']:
            p['roster'].append({'uid':'v','name':'乙','skillIndex':0,'items':[],'bonds':['s']})
            f=p['points'][0]['fights'][0]
            f['units']['v']={'leader_damage':damage,'seed_values':[0,damage*2], 'first_deploy_s':0}
            f['panels_first_seed']['v']={'skill':{'number':1}}
            if focus_team:
                p['focus'].append('v')
            if damage:
                base=f['focus']['leader_damage']
                f['team']={'leader_damage':base+damage,'leader_types':{'true':base+damage}}
                f['team_seed_values']=[0,(base+damage)*2]
                f['timeline'][-1]['team_leader_damage']=base+damage
                f['focus_share']=base/(base+damage)
                f['units']['u']['team_share']=base/(base+damage)
                f['units']['v']['team_share']=damage/(base+damage)
        from stronghold.battle_delivery import measurement_gap
        self.assertFalse(measurement_gap(r))
        return r

    def test_wearers_must_match_explicit_player_selection(self):
        r=self.team()
        for q in ('甲和乙同队，只让乙转谢还是转维？比较全队伤害。',
                  '甲和乙同队，两人都转谢还是转维？比较全队伤害。',
                  '甲和乙一起转谢还是转维？比较全队伤害。'):
            with self.subTest(q=q):
                result=transfer_comparison([r],q,self.root)
                self.assertIsNotNone(result)
                self.assertFalse(result.complete,result.summary)
                self.assertIn('转职者',result.gap)
        good=transfer_comparison([r],'甲和乙同队，只让甲转谢还是转维？比较全队伤害。',self.root)
        self.assertTrue(good.complete,good.gap)
        # Choosing whose damage to inspect does not constrain who equips a conversion.
        good=transfer_comparison([r],'甲和乙同队，转谢还是转维？只看甲输出。',self.root)
        self.assertTrue(good.complete,good.gap)

    def test_both_wearers_real_equipment_satisfy_both_request(self):
        r=self.team()
        for p in r['plans'][1:]:
            p['roster'][1]['items']=list(p['roster'][0]['items'])
            p['roster'][1]['bonds']=list(p['roster'][0]['bonds'])
        result=transfer_comparison([r],'甲和乙同队，两人都转谢还是转维？比较全队的领袖伤害。',self.root)
        self.assertTrue(result.complete,result.gap)
        self.assertIn('输出范围：全队伤害',result.summary)

    def test_missing_requested_wearer_or_wrong_count_is_not_complete(self):
        r=self.samples()
        for question in ('只让乙转谢还是转维？', '甲和乙两人都转谢还是转维？'):
            with self.subTest(question=question):
                result=transfer_comparison([r],question,self.root)
                self.assertFalse(result.complete,result.summary)
                self.assertTrue(result.gap)

    def test_team_total_uses_team_and_paired_seed_samples(self):
        r=self.team(damage=2,focus_team=False)
        result=transfer_comparison([r],'甲和乙同队，甲转谢还是转维？比较全队领袖伤害。',self.root)
        self.assertTrue(result.complete,result.gap)
        table=next(t for t in result.tables.tables if t['id']=='measured-transfer-0')
        self.assertEqual(table['rows'][0][1:4],['5.00','8.00 / +60.00%','11.00 / +120.00%'])
        self.assertIn('全队',table['title'])
        self.assertIn('全队',table['note'])
        self.assertTrue(result.comparisons)
        self.assertEqual(result.comparisons[0].errors, (3.0,3.0))

    def test_explicit_nonwearer_item_must_remain(self):
        r=self.team()
        r['plans'][1]['roster'][-1]['items']=['z']
        result=transfer_comparison([r],'甲和乙同队，甲转谢还是转维？乙的装备保持不变。',self.root)
        self.assertFalse(result.complete,result.summary)

    def test_named_wearer_retention_and_generic_other_gear(self):
        r=self.team()
        r['plans'][0]['roster'][0]['items']=['z']
        generic=transfer_comparison([r],'甲转谢还是转维？其他装备不变。',self.root)
        self.assertTrue(generic.complete,generic.gap)
        explicit=transfer_comparison([r],'甲转谢还是转维？甲的其他装备不变。',self.root)
        self.assertFalse(explicit.complete,explicit.summary)
        self.assertIn('保留的装备',explicit.summary)
        self.assertIn('保留的装备',explicit.gap)

    def test_only_observed_actor_does_not_mean_only_wearer(self):
        r=self.team(focus_team=False)
        result=transfer_comparison([r],'甲和乙同队，只看甲输出，只让乙转谢还是转维？',self.root)
        self.assertFalse(result.complete,result.summary)
        result=transfer_comparison([r],'甲和乙同队，转谢还是转维？只看甲输出。',self.root)
        self.assertTrue(result.complete,result.gap)

    def test_team_partner_table_uses_same_team_scope(self):
        primary=self.team(damage=2,focus_team=False)
        extra=copy.deepcopy(primary)
        extra['battle_result_id']=2
        extra['plans']=[extra['plans'][1]]
        extra['plans'][0]['roster'][0]['items']=['m','x2']
        fight=extra['plans'][0]['points'][0]['fights'][0]
        fight['focus']={'leader_damage':8,'leader_types':{'true':8}}
        fight['team']={'leader_damage':10,'leader_types':{'true':10}}
        fight['seed_values']=[0,16]
        fight['team_seed_values']=[0,20]
        fight['window_dps']=0.8
        fight['timeline'][-1]['leader_damage']=8
        fight['timeline'][-1]['team_leader_damage']=10
        fight['units']['u'].update(leader_damage=8,seed_values=[0,16],team_share=.8)
        fight['units']['v']['team_share']=.2
        fight['focus_share']=.8
        extra['plans'][0]['points'][0]['target_values']['a']['value']=8
        result=transfer_comparison([primary,extra],'甲转谢还是转维？比较全队伤害。',self.root)
        self.assertTrue(result.complete,result.gap)
        tables=[t for t in result.tables.tables if 'transfer-partner' in t['id']]
        self.assertEqual(len(tables),1)
        self.assertEqual(tables[0]['rows'][0],['a','8.00','10.00','+25.00%'])
        self.assertIn('全队',tables[0]['note'])


if __name__=='__main__':unittest.main()
