"""Same-team scans must keep the observed comparison and shared denominator."""
import unittest

from stronghold.report_components import peer_lead_observation, _first_peer_lead, battle_peer_sweeps, _battle_targets, _share_tables
from stronghold.report_data import capture_charts, record_calculation


def samples(rows):
    return [(x, {'a':a, 'b':b}) for x,a,b in rows]


def scenario(rows, *, missing=(), denominator=1000):
    points=[]
    for x,a,b in rows:
        fight=dict(target='fixed',team={'leader_damage':denominator},
                   units={'a':{'leader_damage':a,'team_share':round(a/denominator,3) if denominator else None},
                          'b':{'leader_damage':b,'team_share':round(b/denominator,3) if denominator else None}},
                   warnings=['测量失败'] if x in missing else [])
        points.append(dict(x=x,complete=True,fights=[fight],bonds={'arcaneShip':{'count':3}}))
    return dict(complete=True, metric='leader_damage', model='L1', window_s=90, seeds=[42],
                clock={'battle_s':90,'real_s':60,'speed':1.5,'fps':20},
                targets={'fixed':{'name':'固定靶'}}, sweep={'id':'arcaneShip','name':'奥术'},
                layer_names={},plans=[dict(label='同队',layers={},focus=['a','b'],
                  roster=[{'uid':'a','name':'甲','skillIndex':0}, {'uid':'b','name':'乙','skillIndex':1}],points=points)])


class PeerSweepReportTest(unittest.TestCase):
    def test_named_people_can_share_one_focus_with_two_denominators(self):
        r = scenario([(0, 60, 40), (10, 20, 40)])
        plan = r["plans"][0]
        plan["focus"] = ["a"]
        for p in plan["points"]:
            for unit in p["fights"][0]["units"].values():
                unit["first_deploy_s"] = 0
        r.update(_partial_verified=True, _share_names=["甲", "乙"], _share_bases=[[False, False], [True, False]])
        with capture_charts() as charts:
            record_calculation('run_battle_experiment', r)
        self.assertEqual(len(charts), 2)
        self.assertIn("全队", charts[0].y_label)
        self.assertIn("所列 2 人", charts[1].y_label)
        self.assertEqual(charts[0].series[0].points[0], (0, 6))
        self.assertEqual(charts[1].series[0].points[0], (0, 60))
        self.assertEqual(plan["focus"], ["a"])
        whole, subset = _share_tables(r)
        self.assertNotEqual(whole["id"], subset["id"])
        self.assertTrue(whole["appendix"])
        self.assertEqual(whole["rows"][0], ["0 层", "1000.000", "60.000 （6.00%）", "40.000 （4.00%）"])
        self.assertEqual(subset["rows"][0], ["0 层", "100.000", "60.000 （60.00%）", "40.000 （40.00%）"])
        self.assertEqual(_share_tables(dict(r, _partial_verified=False)), [])
        self.assertEqual(_share_tables(dict(r, _share_names=["甲", "丙"])), [])

    def test_per_fight_ranking_can_reverse_and_zero_seed_breaks_curve(self):
        r = scenario([(0, 90, 50), (10, 90, 50), (20, 90, 50)], denominator=140)
        r.update(seeds=[1, 2], _share_names=["甲", "乙"], _share_bases=[[False, True]])
        for p in r["plans"][0]["points"]:
            fight = p["fights"][0]
            empty = p["x"] == 10
            fight["team_seed_values"] = [0, 280] if empty else [20, 260]
            fight["units"]["a"].update(first_deploy_s=0, seed_values=[0, 180])
            fight["units"]["b"].update(first_deploy_s=0, seed_values=[0, 100] if empty else [20, 80])
        with capture_charts() as charts:
            record_calculation("run_battle_experiment", r)
        self.assertLess(charts[0].series[0].points[0][1], 50)
        self.assertIsNone(charts[0].series[0].points[1][1])
        self.assertIn("落后", _battle_targets(r)[0]["rows"][0][1])

    def test_sampled_ties_and_multiple_lead_changes(self):
        points=samples([(0,.1,.2),(50,.2,.2),(75,.3,.2),(100,.1,.2),(150,.2,.2),(200,.4,.2)])
        data=peer_lead_observation(points,'a','b')
        self.assertEqual((data['initial'], data['first_lead'], data['missing']),('behind',75,[]))
        self.assertEqual([(e['from'],e['to'],e['before'],e['after']) for e in data['changes']],
                         [(0,50,'behind','tied'),(50,75,'tied','leading'),(75,100,'leading','behind'),
                          (100,150,'behind','tied'),(150,200,'tied','leading')])
        result=_first_peer_lead(points,'a','b')
        self.assertIn('平',result)
        self.assertIn('75 → 100',result)
        self.assertIn('150 → 200',result)

    def test_first_point_leading_is_not_crossover(self):
        points=samples([(12.3456789,.3,.1),(20,.4,.1)])
        data=peer_lead_observation(points,'a','b')
        self.assertEqual((data['initial'],data['first_lead'],data['changes']),('leading',12.3456789,[]))
        self.assertIn('起点 12.3456789 已领先',_first_peer_lead(points,'a','b'))
        self.assertNotIn('反超',_first_peer_lead(points,'a','b'))

    def test_tie_without_lead_and_missing_breaks_continuity(self):
        tie=samples([(0,.2,.2),(10,.2,.2)])
        self.assertIsNone(peer_lead_observation(tie,'a','b')['first_lead'])
        self.assertIn('平',_first_peer_lead(tie,'a','b'))
        gap=samples([(0,.1,.2),(10,None,None),(20,.3,.2)])
        result=peer_lead_observation(gap,'a','b')
        self.assertEqual(result['missing'],[10])
        self.assertEqual(result['changes'],[])
        self.assertIn('数据不全',_first_peer_lead(gap,'a','b'))
        self.assertNotIn('0 → 20',_first_peer_lead(gap,'a','b'))

    def test_compare_raw_damage_shared_denominator_not_rounded_share(self):
        r=scenario([(0,100,100.4),(10,100.4,100)])
        _,_,_,states=next(battle_peer_sweeps(r))
        measured=states['fixed']
        self.assertLess(measured[0][1]['a'],measured[0][1]['b'])
        self.assertGreater(measured[1][1]['a'],measured[1][1]['b'])
        self.assertEqual(peer_lead_observation(measured,'a','b')['first_lead'],10)
        table=_battle_targets(r)[0]
        self.assertIn('甲',table['title'])
        self.assertIn('乙',table['headers'][1])
        self.assertIn('0 → 10',table['rows'][0][1])
        self.assertIn('同场',table['note'])

    def test_actual_damage_breaks_tie_even_if_float_shares_round_identically(self):
        from math import nextafter, inf
        a=1_000_000_000.0
        b=nextafter(a, inf)
        self.assertEqual(a/1e12,b/1e12)
        r=scenario([(0,a,b),(10,b,a)],denominator=1e12)
        _,_,_,states=next(battle_peer_sweeps(r))
        measured=states['fixed']
        self.assertEqual(measured[0][1]['a'],measured[0][1]['b'])
        result=peer_lead_observation(measured,'a','b')
        self.assertEqual((result['initial'],result['first_lead']),('behind',10))

    def test_zero_and_failed_results_never_create_zero_share_or_join_gap(self):
        r=scenario([(0,100,120),(10,100,120),(20,120,100)],missing=[10])
        _,_,_,states=next(battle_peer_sweeps(r))
        self.assertEqual(states['fixed'][1][1],{'a':None,'b':None})
        with capture_charts() as charts:
            record_calculation('run_battle_experiment',r)
        self.assertEqual(charts[0].series[0].points[1],(10,None))
        zero=scenario([(0,0,0),(10,0,0)],denominator=0)
        self.assertEqual(list(battle_peer_sweeps(zero)),[])

if __name__=='__main__':unittest.main()
