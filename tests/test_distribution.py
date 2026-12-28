"""Coverage comes from actual inventory, not the wording/order of the plans."""
from copy import deepcopy
import json
import os
import unittest

from stronghold.battle_delivery import Ranking
from stronghold.distribution import Distribution
from stronghold.report_layout import (capture_report,compose_report,record_measured_tables,text_report)
from tests.test_damage_consistency import fixture


def stock():
    return Distribution(("甲","乙"), ("a","b"), {
        "a":{"name":"样本","isGolden":False}, "b":{"name":"样本","isGolden":True}},
        {}, "leader_damage", False, True, False)


def data():
    r=fixture()
    r.update(_partial_verified=True, battle_result_id=1)
    r["targets"]["a"]={"label":"目标"}
    r["plans"]=[]
    for i,(left,right,score) in enumerate(((("b","a"),(),5), ((),("a","b"),9),
                                            (("b",),("a",),7), (("a",),("b",),8))):
        p=fixture(score)["plans"][0]
        p["label"]="手写方案"+str(4-i)
        p["roster"]=[dict(uid=s,name=n,items=list(items),chessId=s,skillIndex=0)
                     for n,s,items in zip(("甲","乙"),("u","v"),(left,right))]
        point=p["points"][0]
        point["bonds"]={}
        f=point["fights"][0]
        f["units"]["u"]["first_deploy_s"]=0
        f["units"]["v"]=dict(leader_damage=0,seed_values=[0,0],first_deploy_s=0)
        f["panels_first_seed"]={s:dict(skill={"number":1}) for s in ("u","v")}
        r["plans"].append(p)
    return r


class AllocationClaims(unittest.TestCase):
    def test_group_winner_and_other_best_denominator(self):
        r=data()
        t,err=stock().evaluate([r],"L1")
        self.assertFalse(err)
        self.assertIn("乙带",t.lead)
        self.assertIn("12.50%",t.lead)
        self.assertEqual(t.tables[1]["rows"][0][3:],["集中","12.50%"])
        self.assertTrue(t.conflict("分开在1个状态中胜出"))
        self.assertFalse(t.conflict("集中在1个状态中胜出"))
        other=deepcopy(r)
        other["plans"].reverse()
        self.assertEqual(stock().evaluate([other],"L1")[0].tables,t.tables)

    def test_duplicate_missing_skill_mismatch_and_changed_control(self):
        for mutation in ("copy","missing","skill","other","seed"):
            r=data()
            if mutation=="copy":
                r["plans"][0]=deepcopy(r["plans"][1])
            if mutation=="missing":
                r["plans"].pop()
            if mutation=="skill":
                r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["v"]["skill"]["number"]=2
            if mutation=="other":
                r["plans"][0]["roster"][1]["potential"]=1
            if mutation=="seed":
                a,b=(dict(r,plans=r["plans"][part]) for part in (slice(0,1),slice(1,None)))
                self.assertFalse(stock().evaluate([a,b],"L1")[1])
                a["seeds"]=[5,6]
                self.assertIsNone(stock().evaluate([a,b],"L1")[0])
                continue
            with self.subTest(mutation=mutation):
                self.assertIsNone(stock().evaluate([r],"L1")[0])

    def test_zero_and_ties_never_divide_by_zero(self):
        a=stock()
        a.show_all=True
        choices=[(("a","b"),()),((),("a","b")),(("a",),("b",)),(("b",),("a",))]
        group={v:({"a":(0,[])},1) for v in choices}
        t,_=a._tables(data(),group)
        self.assertEqual(t.tables[1]["rows"][0][3:],["持平","0%"])
        self.assertIn("1、2", t.tables[1]["rows"][0][1])
        group[choices[3]]=({"a":(1,[])},1)
        t,_=a._tables(data(),group)
        self.assertEqual(t.tables[1]["rows"][0][3:],["分开","基准为零"])
        self.assertTrue(t.tables[2]["id"].startswith("measured-amounts-"))

    def test_only_one_identifier_system_even_if_model_selected_raw_grid(self):
        t,_=stock().evaluate([data()],"L1")
        with capture_report(True) as report:
            report.components["battle-targets-1"]=dict(kind="table",title="内部顺序",experiment=1,
                                                         headers=["A0001"],rows=[["2"]])
            report.layout=[("battle-targets-1","额外说明")]
            record_measured_tables(t)
            sections=compose_report(report,"题面","结论",[])[2]
            self.assertIn("额外说明",str(sections))
            self.assertNotIn("A0001",str(sections))
            self.assertNotIn("A0001",text_report(report,"结论"))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"),"需本地引擎")
class RealStock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from stronghold.settings import load_config
        from stronghold.battle_engine import BattleEngine
        load_config()
        cls.engine=BattleEngine.configured()

    def test_unseen_equipment_and_different_actors(self):
        from stronghold.battle_engine import BATTLE_NAME
        actors=("逻各斯","卡达")
        q="一件进阶可靠怀表加一件进阶迅捷作战粮，分给逻各斯和卡达，集中还是分开？全队满练，比较两人合计领袖伤害。"
        spec=Distribution.parse(q,actors,self.engine.root)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(Distribution.parse(q+"重新分配，所有分法都测。",actors,self.engine.root))
        self.assertIsNone(Distribution.parse(q+"最多挪一件。",actors,self.engine.root))
        self.assertFalse(spec.all_team)
        self.assertIsNone(Distribution.parse("只比较两人的攻击力",actors,self.engine.root))
        args=dict(plans=[dict(label="模板",focus=list(actors),units=[dict(name=n,skill=2) for n in actors])],
                  target=dict(kind="fixed"),matrix=dict(allocation=dict(slots=list(actors),
                  items=["进阶可靠怀表","进阶迅捷作战粮"])),time_s=12,trials=1,model='L1')
        r=self.engine.run(BATTLE_NAME,args)
        self.assertTrue(r.get("complete"),r.get("error"))
        r.update(_partial_verified=True,battle_result_id=1)
        table,err=spec.evaluate([r],"L1")
        self.assertFalse(err)
        self.assertEqual(len(table.tables[0]["rows"]),4)

    def test_consumable_removed_once_in_real_pool(self):
        from stronghold.battle_engine import BATTLE_NAME
        args=dict(plans=[dict(label="样本",focus=["卡达"],units=[dict(name="卡达",skill=2)])],
                  target=dict(kind="fixed"),matrix=dict(equipment=dict(slot="卡达",choose=1,
                  pool=["精准狙击镜","盟约之币"])),time_s=10,trials=1,model='L1')
        r=self.engine.run(BATTLE_NAME,args)
        self.assertTrue(r.get("complete"),r.get("error"))
        self.assertFalse(Ranking(1,1,False).gap(r))
        self.assertEqual(len(r["plans"]),1)
