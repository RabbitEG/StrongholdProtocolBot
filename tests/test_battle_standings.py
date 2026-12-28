"""Hand-computed crossed comparisons. These do not require the engine or the live database."""
import copy
import json
import unittest

from stronghold.battle_delivery import measurement_gap
from stronghold.battle_engine import normalize_plan_fields
from stronghold.battle_scope import BattleScope
from stronghold.battle_standings import lead_tables
from stronghold.report_layout import capture_report, compose_report, record_measured_tables, text_report
from tests.test_team_shares import experiment


QUESTION = "甲、乙、丙、丁同队，逐档给甲同时超过乙和丙的状态数，逐状态首次领先的迅捷档位。另报甲靶高血量在100炎50迅的伤害及占全队比例。"


def crossed():
    r = experiment()
    r['requested_states'] = ['a', 'b']
    r['targets'] = {k: dict(name='甲靶', label='甲靶 · ' + s, state=s)
                    for k,s in [('a', '生命 ≥50%'), ('b', '生命 <50%')]}
    r['battle_result_id'] = 2
    r['matrix'] = {'layers': {'炎': [100, 200], '迅捷': [0, 50, 100]}}
    r['layer_names'] = {'y':'炎','x':'迅捷'}
    r['metric'] = 'leader_damage'
    base = r['plans'][0]
    r['plans'] = []
    wanted = {}
    for y in (100, 200):
        for x in (0, 50, 100):
            plan = copy.deepcopy(base)
            plan.update(label=f'{y}-{x}', layers={'y':y, 'x':x},
                        roster=[dict(uid=n,name=n,skillIndex=0) for n in '甲乙丙丁'], focus=['甲'])
            point = plan['points'][0]
            point['bonds'] = {k: dict(layers=v,active=True,count=3) for k,v in plan['layers'].items()}
            wanted[plan['label']] = plan['layers']
            for fight in point['fights']:
                # y=100, state a: tie at 0, first strict win at 50, loss at 100.
                # y=200, state a: initial win. In b one peer is always ahead.
                peer = (7 if x==0 else 6 if x==50 else 8) if y==100 else 5
                vals = (7, 3, peer if fight['target']=='a' else 9, 11)
                fight['units'] = {n:dict(first_deploy_s=0,leader_damage=v,seed_values=[0,v*2])
                                  for n,v in zip('甲乙丙丁',vals)}
                fight['team'] = dict(leader_damage=40,leader_types={'true':40})
                fight['team_seed_values'] = [0,80]
                fight['focus_share'] = 7/40
                fight['timeline'][-1]['team_leader_damage'] = 40
            r['plans'].append(plan)
    scope = BattleScope(r['layer_names'], cells=wanted, subjects=tuple('甲乙丙丁'), individuals=tuple('甲乙丙'),
                        same_team=True, sampled=set(wanted))
    return r, scope


class StandingsTest(unittest.TestCase):
    def test_summary_uses_measured_runner_up_and_keeps_analysis(self):
        r, scope = crossed()
        # At 50 both tiers have one win, the 200 tier has wins at other
        # points too. Make the peak unique in each tier.
        for plan in r['plans']:
            if plan['layers']['y'] == 200 and plan['layers']['x'] != 50:
                plan['points'][0]['fights'][0]['units']['丙'].update(leader_damage=9,seed_values=[0,18])
        facts = lead_tables([r], QUESTION, scope)
        self.assertIn("迅捷50层", facts.lead)
        self.assertIn("最多 0/2", facts.lead)
        row = "各状态首次领先的档位：\n甲靶高血量：50 / 50\n甲靶低血量：无 / 未领先"
        fields = dict(title='甲的收益', conditions=['短窗'], conclusion='同时领先最多 2/2，其余档位最多 1/2。',
                      blocks=[dict(note=row+'\n勿外推到其他战斗时长。'),dict(id='chart-1')])
        checked = json.loads(facts.review_draft(json.dumps(fields), fields))
        self.assertEqual(checked['conclusion'],facts.lead)
        self.assertEqual(checked['blocks'],[dict(note='勿外推到其他战斗时长。'),dict(id='chart-1')])
        self.assertEqual(checked['conditions'],['短窗'])
        self.assertTrue(facts.review_draft('领先 2/2。另计算了伤害构成。',{}).endswith('另计算了伤害构成。'))
        self.assertEqual(facts.review_draft('同时领先最多 2/2。\n'+row,{}),facts.lead)
        self.assertEqual(facts.review_draft('两次攻击的时间：5 / 6\n另一个条件：3 / 4',{}),
                         '两次攻击的时间：5 / 6\n另一个条件：3 / 4')
        baseline, scope = crossed()
        self.assertNotIn('其余已测',lead_tables([baseline], QUESTION, scope).lead)

    def test_ties_initial_lead_and_later_reversal(self):
        r, scope = crossed()
        self.assertFalse(measurement_gap(r))
        facts = lead_tables([r], QUESTION, scope)
        counts, first, example = facts.tables
        self.assertEqual(counts['rows'], [['炎 100','0','1','0'],['炎 200','1','1','1']])
        self.assertEqual(first['rows'], [['甲靶 · 生命 ≥50%','50','0'],['甲靶 · 生命 <50%','未领先','未领先']])
        self.assertEqual(example['rows'][0],['甲','7.000','17.50%'])
        self.assertTrue(facts.conflict('状态｜炎100｜炎200\n甲靶｜无｜0'))
        self.assertTrue(facts.conflict('迅捷叠到100层时，两档分别领先1、1个状态。'))
        self.assertFalse(facts.conflict('迅捷叠到100层时，两档分别领先0、1个状态。'))
        self.assertFalse(facts.conflict('其他盟约100层时，两档分别领先1、1个状态。'))
        self.assertFalse(facts.conflict('两档的首次领先分别在50层和0层。'))

    def test_missing_and_noncomparable_batches(self):
        r, scope = crossed()
        a,b = (dict(r,plans=r['plans'][part]) for part in (slice(3),slice(3,None)))
        self.assertEqual(lead_tables([a,b],QUESTION,scope).tables,lead_tables([r],QUESTION,scope).tables)
        self.assertIsNone(lead_tables([a],QUESTION,scope))
        self.assertIsNone(lead_tables([a,dict(b,seeds=[7,8])],QUESTION,scope))
        self.assertIsNone(lead_tables([r],QUESTION.replace('同时超过','分别超过'),scope))
        self.assertTrue(measurement_gap(dict(r,requested_states=['a','b','c'])))
        self.assertTrue(measurement_gap(dict(r,requested_states=['a','a'])))

    def test_both_text_and_report_skip_unselected_duplicate_totals(self):
        r,scope = crossed()
        facts = lead_tables([r],QUESTION,scope)
        with capture_report(True) as report:
            report.components['battle-grid-1'] = dict(kind='table',title='总伤原表',experiment=2,
                                                       headers=['a'],rows=[['2']],appendix=True)
            report.components['battle-targets-3'] = dict(kind='table',title='其他实验',experiment=3,
                                                         headers=['b'],rows=[['3']])
            record_measured_tables(facts)
            text = text_report(report,'结论')
            tables = compose_report(report,QUESTION,'结论',[])[2]
            self.assertEqual(len(tables),4)
            self.assertIn('17.50%',text)
            self.assertNotIn('总伤原表',text)
            self.assertIn('其他实验',text)

    def test_single_template_only_and_no_silent_overwrite(self):
        args = dict(plans=[{'label':'A'}],focus=['a'],require_bonds={'炎':6},layers={'炎':0})
        normalized = normalize_plan_fields(args)
        self.assertEqual(normalized['plans'][0]['focus'],['a'])
        self.assertNotIn('focus',normalized)
        self.assertEqual(args['plans'],[{'label':'A'}])
        with self.assertRaises(ValueError):
            normalize_plan_fields(dict(args,plans=[{},{}]))
        with self.assertRaises(ValueError):
            normalize_plan_fields(dict(args,plans=[dict(focus=['b'])]))
