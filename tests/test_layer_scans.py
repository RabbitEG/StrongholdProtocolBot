"""Multi-variable measurements must survive delivery without special-case questions."""
from copy import deepcopy
from itertools import product
import unittest

from stronghold.battle_engine import battle_evidence_gap
from stronghold.battle_scope import sweep_view


def grid():
    b=dict(complete=True,engine_commit="rev",model="L1",metric="leader_damage",seeds=[13],window_s=60,
           times=[0,60], targets={"fixed":{"name":"假想敌"}}, layer_names={"a":"甲约","b":"乙约","c":"丙约"},
           matrix={"layers":{"甲约":[10,20],"乙约":[0,50],"丙约":[100]}},plans=[],comparisons=[])
    for a,y in product([10,20],[0,50]):
        layers=dict(a=a,b=y,c=100)
        row=dict(complete=True,bonds={k:dict(active=True,count=3,layers=v) for k,v in layers.items()},
                 value=a+y,fights=[dict(target="fixed",units={"p":dict(leader_damage=a+y)})])
        b["plans"].append(dict(label=f"{a}/{y}",focus=["p"],layers=layers,points=[row],
                              roster=[dict(name="干员",uid="p",skillIndex=1)]))
    return b


class LayerScans(unittest.TestCase):
    def gap(self,b,**kw):
        return battle_evidence_gap(b,compare=False,sweep=True,require_six=False,**kw)

    def test_scan_is_a_measurement_not_a_field(self):
        b=grid()
        copy=deepcopy(b)
        self.assertFalse(self.gap(b))
        del b["matrix"]
        self.assertFalse(self.gap(b))
        self.assertEqual(b["plans"],copy["plans"])
        self.assertTrue(battle_evidence_gap(b,compare=True,sweep=True,require_six=False))

    def test_compare_different_templates_at_matched_layers(self):
        b = grid()
        for plan in b["plans"]:
            plan["roster"][0].update(row=None, col=None, chessId="actor")
        other = deepcopy(b["plans"])
        for plan in other:
            plan["label"] += " 另一组"
            plan["roster"][0]["skillIndex"] = 2
        b["plans"].extend(other)
        check = lambda: battle_evidence_gap(b,compare=True,sweep=True,require_six=False)
        self.assertFalse(check())
        b["plans"].pop()
        self.assertTrue(check())
        for plan in other:
            plan["roster"][0]["skillIndex"] = 1
        b["plans"].append(other[-1])
        self.assertTrue(check())

    def test_bad_cells_do_not_create_a_surface(self):
        for case in ("missing","inactive","wrong_value","same_point","different_skill","empty","wrong_count"):
            b=grid()
            plan=b["plans"][-1]
            pt=plan["points"][0]
            if case=="missing":b["plans"].pop()
            if case=="inactive":pt["bonds"]["a"]["active"]=False
            if case=="wrong_value":pt["bonds"]["b"]["layers"]=25
            if case=="same_point":b["plans"][-1]=deepcopy(b["plans"][0])
            if case=="different_skill":plan["roster"][0]["skillIndex"]=0
            if case=="empty":pt["fights"]=[]
            if case=="wrong_count":pt["bonds"]["c"]["count"]=2
            self.assertTrue(self.gap(b),case)

    def test_axes_not_inferred_from_fixed_layers(self):
        b=grid()
        self.assertIs(sweep_view(b,"c"),b)
        self.assertEqual(sweep_view(b,"b")["sweep"]["points"],[0,50])

    def test_both_explicit_variables_are_required(self):
        from stronghold.battle_scope import observed_scan, variable_bonds
        b = grid()
        for query in ("甲是x乙是y，求DPS函数","x代表甲约，y代表乙约，拟合曲面","甲约层数为X，乙约为Y，求函数"):
            self.assertEqual(variable_bonds(query,b["layer_names"]),("a","b"))
        self.assertEqual(variable_bonds("甲约装备 S1 和 S2 哪个好", b["layer_names"]),())
        self.assertIn("丙约",observed_scan(b,("a","c"))[1])
        b["plans"].pop()
        self.assertTrue(observed_scan(b,("a","b"))[1])

    def test_real_per_operator_window_dps_not_percentages(self):
        from stronghold.report_components import build_components
        from stronghold.report_data import capture_charts,record_calculation
        b = dict(sweep_view(grid(),"a"),_partial_verified=True,_window_dps_scan=True)
        with capture_charts() as charts:
            record_calculation("run_battle_experiment",b)
            self.assertEqual(len(charts),2)
            self.assertEqual(charts[0].series[0].points,((10,10/60),(20,20/60)))
            self.assertIn("DPS",charts[0].y_label)
        tables = build_components("run_battle_experiment",b)
        self.assertEqual(len(tables),2)
        self.assertEqual(tables[0]["rows"][0],["10","0.17"])
        self.assertIn("干员 S2", tables[0]["headers"])
        self.assertTrue(all(t["appendix"] for t in tables))

    def test_personal_curves_require_every_subject(self):
        from stronghold.battle_scope import BattleScope
        scope=BattleScope({},individuals=("干员","另一位"))
        b=sweep_view(grid(),"a")
        self.assertFalse(scope.measured_together(b))
        for p in b["plans"]:
            p["roster"].append(dict(uid="q",name="另一位"))
            p["focus"].append("q")
            for pt in p["points"]:
                units=pt["fights"][0]["units"]
                units["p"]["first_deploy_s"]=0
                units["q"]=dict(first_deploy_s=0,leader_damage=0)
        self.assertTrue(scope.measured_together(b))
        del b["plans"][-1]["points"][0]["fights"][0]["units"]["q"]["leader_damage"]
        self.assertFalse(scope.measured_together(b))
