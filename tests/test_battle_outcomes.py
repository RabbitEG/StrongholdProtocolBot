"""Winning target states are derived observations, not in-battle trigger counts."""
import unittest
from stronghold.battle_outcomes import state_counts, states_only


def experiment():
    plan = dict(label="样本", focus=["c", "b", "a"], roster=[
        dict(name=n, uid=k, skillIndex=i) for i,(n,k) in enumerate(zip("甲乙丙","abc"))], points=[])
    for x,left in ((0,[1,2,3]),(25,[2,3,4])):
        fights=[]
        for k,a in zip("XYZ",left):
            fights.append(dict(target=k,units={slot: dict(first_deploy_s=0,leader_damage=v)
                                               for slot,v in zip("abc",(a,2,9))}))
        plan["points"].append(dict(complete=True,x=x,fights=fights))
    return dict(_partial_verified=True,complete=True, model="L1",metric="leader_damage",seeds=[1,2],
                window_s=90,sweep=dict(name="速度"),targets={k:dict(label=k) for k in "XYZ"},plans=[plan])


class StateOutcomeTest(unittest.TestCase):
    question = "甲乙丙一起上，甲在哪几个状态能超过同队乙？"

    def test_distinguish_from_combat_events(self):
        self.assertTrue(states_only(self.question))
        self.assertFalse(states_only(self.question + "另外开技几次？"))
        self.assertFalse(states_only("各档有几次攻击触发真伤？"))
        self.assertFalse(states_only("甲乙哪个更强？"))

    def test_same_fights_per_target_and_sweep_point(self):
        facts = state_counts([experiment()],self.question)
        self.assertEqual((facts.left,facts.right),("甲 S1","乙 S2"))
        self.assertEqual([(x.left_wins,x.ties,x.right_wins) for x in facts.rows],[(1,1,1),(2,1,0)])
        self.assertEqual(facts.rows[1].example,(2,2))
        self.assertIn("速度 25 层",facts.summary)

    def test_dont_count_partial_or_mixed_trials(self):
        for mutation in ("warning","missing","duplicate","undeployed","mixed"):
            r=experiment()
            fights=r["plans"][0]["points"][0]["fights"]
            cases=[r]
            if mutation=="warning":fights[0]["warnings"]=["部署失败"]
            if mutation=="missing":fights.pop()
            if mutation=="duplicate":fights.append(fights[0])
            if mutation=="undeployed":fights[0]["units"]["a"]["first_deploy_s"]=None
            if mutation=="mixed":cases.append(experiment())
            self.assertIsNone(state_counts(cases,self.question),mutation)

    def test_three_slots_without_explicit_pair_are_ambiguous(self):
        self.assertIsNone(state_counts([experiment()],"三位主力分别领先几个状态？"))

    def test_direct_claim_in_conflict(self):
        r=experiment()
        r['plans'][0]['points'].pop()
        data = state_counts([r], self.question)
        self.assertTrue(data.conflict("甲在3个状态领先。"))
        self.assertFalse(data.conflict("甲在1个状态领先。"))
