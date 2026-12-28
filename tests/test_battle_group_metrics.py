"""Check compact, post-processing and final-answer views against the same measurements."""
import json
import unittest
from copy import deepcopy

from stronghold.battle_archive import battle_index, battle_rows, comparison_grid
from stronghold.battle_findings import Comparison
from stronghold.battle_sweeps import sweep_observations
from stronghold.report_layout import accept_report_answer, capture_report
from tests.test_battle_findings import result
from tests.test_peer_sweep_report import scenario


def aggregate():
    r = result()
    r.update(battle_result_id=10, target_kind="round15_profile",
             targets={"a": {"boss_id":"one","name":"假想敌：甲"}, "b": {"boss_id":"one","name":"假想敌：甲"},
                      "c": {"boss_id":"two","name":"假想敌：乙"}},
             aggregation={"method":"2 个领袖等权，同领袖所列状态等权","weights":{"a":.25,"b":.25,"c":.5}})
    for plan, vals in zip(r["plans"], ((50,50,200),(110,110,100)), strict=True):
        point = plan["points"][0]
        fight = point["fights"][0]
        point.update(fights=[], value=(vals[0]+vals[2])/2, target_values={})
        for key, val in zip(r["targets"], vals, strict=True):
            f = deepcopy(fight)
            f["target"] = key
            for obj in [f["focus"], f["team"], f["units"]["逻各斯"]]:
                obj.update(leader_damage=val, damage=val)
            point["fights"].append(f)
            point["target_values"][key] = dict(value=val)
    return r


def peers():
    r = result()
    r["plans"] = r["plans"][:1]
    r["comparisons"] = []
    plan = r["plans"][0]
    plan["focus"] = ["a"]
    plan["roster"] = [dict(uid=k, name=name, skillIndex=i) for i,(k,name) in enumerate(zip("abc","甲乙丙"))]
    fight = plan["points"][0]["fights"][0]
    fight.update(team=dict(leader_damage=1000),units={k:dict(leader_damage=v) for k,v in zip("abc",[300,500,200])})
    return r


class MetricsTest(unittest.TestCase):
    def test_weighting_reverses_direction_and_survives_compaction(self):
        r = aggregate()
        self.assertIsNone(Comparison.from_results([r],"L1"))
        pair = Comparison.from_results([r],"L1", aggregate=True)
        self.assertEqual([x.damage for x in pair.rows],[125,105])
        for view in (battle_index(r), comparison_grid(r, set())):
            self.assertEqual(view["aggregation"],r["aggregation"])
            self.assertEqual([p["weighted_focus"] for p in view["plans"]],[[125],[105]])
        rows = list(battle_rows([r]))
        self.assertEqual([row["boss_id"] for row in rows[:3]],["one","one","two"])
        self.assertEqual(sum(row["target_weight"]*row["focus_value"] for row in rows[:3]),125)
        self.assertIn("19.05%",pair.summary)
        for bad in ("S1 平均累计伤害 100，S3 平均累计伤害 106.67。","S3 总伤更高。"):
            self.assertTrue(pair.review(bad)[0])
        self.assertFalse(pair.review("甲的第二种状态，S3 为110，S1 为50。")[0])
        self.assertEqual(pair.review(pair.summary),("",pair.summary))
        r["plans"][0]["points"][0]["value"]=100
        self.assertIsNone(Comparison.from_results([r],"L1",aggregate=True))

    def test_no_weighted_damage_for_unfinished_grid(self):
        r = aggregate()
        r["complete"]=False
        self.assertNotIn("weighted_focus",comparison_grid(r,set())["plans"][0])
        self.assertNotIn("target_weight",next(battle_rows([r])))

    def test_team_denominator_includes_nonfocus_teammate(self):
        r = peers()
        pair = Comparison.from_results([r],"L1",team_names=("甲","乙"))
        self.assertEqual(pair.team,1000)
        self.assertEqual(pair.review(pair.summary),("",pair.summary))
        for text in ("甲占全队伤害37.5%。","甲占比37.5%。","乙 S2 全队占比 62.5%。","甲总伤更高。",
                     "甲 S1 打了300，占全队37.5%。","全队总伤800。","甲、乙分别占37.5%、62.5%。"):
            self.assertTrue(pair.review(text)[0],text)
        self.assertFalse(pair.review("甲、乙分别占30%、50%。")[0])
        self.assertFalse(pair.review("甲占两人合计伤害37.5%，占全队30%。")[0])
        wrong_note = json.dumps(dict(title="技能", conclusion="比较完毕。", blocks=[dict(note="乙占全队伤害62.5%。")]))
        self.assertTrue(pair.review(wrong_note)[0])
        with capture_report(True) as report:
            issue, text = pair.review(json.dumps(dict(title="同队",conclusion="乙占比50%。",blocks=[])))
            self.assertFalse(issue)
            accept_report_answer(text,[])
            self.assertIn("30.00%",report.conclusion)
            self.assertIn("50.00%",report.conclusion)

    def test_three_teammates_and_missing_denominator(self):
        r = peers()
        team = Comparison.from_results([r],"L1",team_names=("甲","乙","丙"))
        self.assertIn("丙 S3 占 20.00%",team.summary)
        self.assertTrue(team.review("丙占全队25%。")[0])
        self.assertFalse(team.review("乙占全队输出50%。")[0])
        r["plans"][0]["points"][0]["fights"][0]["team"]["leader_damage"]=0
        self.assertIsNone(Comparison.from_results([r],"L1",team_names=("甲","乙")))

    def test_named_shares_bind_order_and_only_count_visible_answers(self):
        r = peers()
        r["plans"][0]["roster"][0]["name"] = "和弦"
        team = Comparison.from_results([r], "L1", team_names=("和弦","乙","丙"))
        self.assertTrue(team.review("丙、和弦和乙分别占整队伤害的30%、20%、50%。")[0])
        self.assertFalse(team.review("丙、和弦和乙分别占整队伤害的20%、30%、50%。")[0])
        self.assertFalse(team.review("假如丙、和弦和乙分别占全队80%、10%、10%。")[0])
        self.assertFalse(team.review("丙、丙和乙分别占全队10%、10%、80%。")[0])
        self.assertTrue(team.missing_shares(json.dumps(
            dict(conclusion="乙最多。", blocks=[], metadata="和弦、乙和丙分别占30%、50%、20%。"))))
        self.assertFalse(team.missing_shares(json.dumps(
            dict(conclusion="乙最多。", blocks=[dict(note="和弦、乙和丙分别占30%、50%、20%。")]))))

    def test_observed_signs_are_not_inferred_from_rounded_rows(self):
        r = scenario([(0,99.9,100),(10,100,100),(20,100.1,100),(30,99.9,100)])
        obs = sweep_observations(r)["observations"][0]["groups"][0]
        self.assertEqual(obs["first_lead"],20)
        self.assertEqual(obs["changes"],[[0,10,"tied"],[10,20,"leading"],[20,30,"behind"]])
        r["plans"][0]["points"][1]["fights"][0]["warnings"]=["failed"]
        self.assertFalse(sweep_observations(r))

    def test_between_plan_sweep_ignores_legacy_tie_brackets(self):
        r=aggregate()
        r["sweep"]={"points":[0,10,20]}
        r["comparisons"]=[dict(left="S1",right="S3",brackets=[[0,0],[10,10]])]
        for p, values in zip(r["plans"],([101,100,99],[100,100,100])):
            p["points"]=[dict(x=i*10,value=n) for i,n in enumerate(values)]
        obs=sweep_observations(r)["observations"][0]["groups"][0]
        self.assertEqual(obs["first_lead"],0)
        self.assertEqual(obs["changes"],[[0,10,"tied"],[10,20,"behind"]])
