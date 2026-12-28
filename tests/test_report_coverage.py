"""Safety of replacing a raw experiment grid by independently verified tables."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from stronghold.report_coverage import covered_transfer_tables


def fixture():
    targets = {"a": {"name": "甲"}, "b": {"name": "乙"}}
    roster = [dict(uid="C", name="主力", chessId="c", skillIndex=1, moduleId=None,
                   potential=6, cultivate=3, items=[])]
    plans = []
    def plan(label, layers, values):
        fights = [dict(target=k, warnings=[], actual_span_s=[90, 90],
                       focus=dict(leader_damage=v), units={"C": {}})
                  for k,v in values.items()]
        bonds = {k:dict(active=True, layers=v) for k,v in layers.items() if k != "core"}
        return dict(label=label, focus=["C"], roster=copy.deepcopy(roster), layers=layers,
                    effective_output_s=90, warmup_s=None, output_windows_s=None,
                    points=[dict(complete=True, bonds=bonds, fights=fights,
                                 target_values={k:dict(value=v) for k,v in values.items()})])
    plans.append(plan("不转", {"core": 300}, {"a":100, "b":200}))
    for level in (80,100):
        for name, key, delta in (("谢拉格","k",10), ("维多利亚","v",20)):
            v=plan(name+str(level), {"core":300,key:level}, {"a":100+level+delta,"b":200+level+delta})
            v["roster"][0]["items"]=["morph",key]
            plans.append(v)
    tables=[]
    for level in (80,100):
        tables.append(dict(id=f"measured-transfer-{level}",kind="table",
            headers=["目标状态","不转伤害","转谢拉格伤害 / 相对不转","转维多利亚伤害 / 相对不转","转职方案较高"],
            rows=[["甲","100.00",f"{100+level+10:.2f} / +90%",f"{100+level+20:.2f} / +100%","维多利亚"],
                  ["乙","200.00",f"{200+level+10:.2f} / +45%",f"{200+level+20:.2f} / +50%","维多利亚"]],
            note="主力 S2"))
    investment=SimpleNamespace(complete=True,missing=(),gap="",destinations=("谢拉格","维多利亚"),
                               tables=SimpleNamespace(experiments={1},tables=tables))
    result=dict(battle_result_id=1,_partial_verified=True,complete=True,warnings=[],model="L1",
                metric="leader_damage",sweep=None,rules={},targets=targets,seeds=[1,2],window_s=90,
                layer_names={"core":"叙拉古","k":"谢拉格","v":"维多利亚"},plans=plans)
    return investment,result


class CoverageTests(unittest.TestCase):
    def run_proof(self, investment, result):
        with patch("stronghold.report_coverage.build_components",
                   return_value=[{"id":"battle-targets-real","kind":"table"}]):
            return covered_transfer_tables(investment,[result])

    def test_all_plans_and_targets_are_covered(self):
        investment,result=fixture()
        self.assertEqual(self.run_proof(investment,result),frozenset({"battle-targets-real"}))

    def test_incomplete_or_unrelated_data_does_not_cover(self):
        for change in ("value","one_state","other_focus","other_gear","other_window","l2",
                       "extra_plan","wrong_experiment","bad_bond","not_verified","missing_clock"):
            with self.subTest(change=change):
                a,r=fixture()
                if change=="value": a.tables.tables[0]["rows"][0][2]="999.00 / +90%"
                elif change=="one_state": a.tables.tables[0]["rows"].pop()
                elif change=="other_focus": r["plans"][1]["roster"][0]["name"]="别人"
                elif change=="other_gear": r["plans"][3]["roster"][0]["items"]=["morph","other"]
                elif change=="other_window": r["plans"][0]["effective_output_s"]=45
                elif change=="l2": r["model"]="L2"
                elif change=="extra_plan": r["plans"].append(copy.deepcopy(r["plans"][-1]))
                elif change=="wrong_experiment": a.tables.experiments={2}
                elif change=="bad_bond": r["plans"][1]["points"][0]["bonds"]["k"]["active"]=False
                elif change=="not_verified": r["_partial_verified"]=False
                elif change=="missing_clock": r["plans"][0]["points"][0]["fights"][0]["actual_span_s"]=[80,90]
                self.assertEqual(self.run_proof(a,r),frozenset())

    def test_no_rewrite_if_scenario_cannot_be_rendered(self):
        a,r=fixture()
        with patch("stronghold.report_coverage.build_components",return_value=[
            {"id":"battle-targets-one"},{"id":"battle-targets-two"}]):
            self.assertEqual(covered_transfer_tables(a,[r]),frozenset())
