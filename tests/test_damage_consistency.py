"""Independently cross-check engine aggregates, including true zeroes and slim matrices."""
import unittest

from stronghold.battle_delivery import measurement_gap


def fixture(value=3.0):
    seeds = [0, value * 2]
    unit = dict(leader_damage=value, seed_values=seeds.copy(), team_share=1 if value else None)
    fight = dict(target="a", seed_values=seeds.copy(), team_seed_values=seeds.copy(),
                 focus=dict(leader_damage=value, leader_types={"true": value}),
                 team=dict(leader_damage=value, leader_types={"true": value}),
                 focus_share=1 if value else None, window_dps=value/10, units={"u":unit},
                 timeline=[{"leader_damage":0,"team_leader_damage":0},
                           {"leader_damage":value,"team_leader_damage":value}])
    point = dict(complete=True, x=None, target_values={"a":{"value":value}}, fights=[fight])
    return dict(complete=True, rules_revision="local", model="L1", seeds=[1,2], targets={"a":{}},
                metric="leader_damage", window_s=10, plans=[dict(focus=["u"], points=[point])])


class DamageConsistency(unittest.TestCase):
    def test_accepts_complete_zero_and_compact_data(self):
        for value in (0,3):
            r=fixture(value)
            self.assertFalse(measurement_gap(r))
            f=r["plans"][0]["points"][0]["fights"][0]
            del f["timeline"], f["focus"]["leader_types"], f["team"]["leader_types"]
            f["timeline_length"]=2
            self.assertFalse(measurement_gap(r))

    def test_invalid_summary_never_proves_completion(self):
        for header in ({"window_s": 0}, {"metric": None}):
            self.assertTrue(measurement_gap({**fixture(), **header}))
        for name, change in [
            ("missing team samples",lambda f:f.update(team_seed_values=None)),
            ("invalid type breakdown",lambda f:f["focus"].update(leader_types=None)),
            ("missing target",lambda f:f.update(target="b")),
            ("invalid seed",lambda f:f.update(seed_values=[0,float("nan")])),
            ("wrong attribution",lambda f:f["units"]["u"].update(seed_values=[6,0])),
            ("wrong denominator",lambda f:f.update(focus_share=.85)),
            ("wrong metric",lambda f:f["focus"].update(leader_damage=33)),
            ("wrong type sum",lambda f:f["focus"].update(leader_types={"true":11})),
            ("wrong endpoint",lambda f:f["timeline"][-1].update(leader_damage=2)),
            ("wrong window",lambda f:f.update(window_dps=3)),
        ]:
            with self.subTest(name=name):
                r=fixture()
                change(r["plans"][0]["points"][0]["fights"][0])
                self.assertTrue(measurement_gap(r),name)
