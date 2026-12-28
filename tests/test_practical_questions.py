"""Player-facing comparisons over actual measurements and controlled edge cases."""
import os
import unittest

from stronghold import methods
from stronghold.battle_archive import battle_rows, comparison_grid
from stronghold.battle_delivery import measurement_gap
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.battle_methods import compare, damage_risk, gear_budget, marginal_layers
from stronghold.decision_flow import requires_event_experiment
from stronghold.report_components import build_components
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore
from tests.test_experiment_matrix import gear_input
from tests.test_methods import V, TOOLS, ENGINE


class PlayerQuestions(unittest.TestCase):
    def test_suggestions(self):
        for question, key in [
            ("这队多久能打掉120万血？", "time_to_goal"),
            ("四块钱的装备和六块的比较，哪套性价比更高？", "gear_budget"),
            ("再叠灵巧，输出提升有多少？", "marginal_layers"),
            ("打领袖的伤害波动有多大？低 roll 还有几成把握？", "damage_risk"),
        ]:
            with self.subTest(question):
                self.assertTrue(requires_event_experiment(question))
                self.assertIn(key, [m.key for m in methods.recommend(question, V, TOOLS, ENGINE)])

    def test_nonmonotone_and_uneven_steps(self):
        rows = [dict(plan="A", target="管", x=x, focus_value=v)
                for x, v in [(40,100), (20,99), (0,0), (25,70)]]
        result = marginal_layers(rows, {})["series"][0]
        self.assertEqual(result["first_near_peak"], 20)
        self.assertEqual(result["later_below"], [25])
        self.assertEqual(result["peak_at"], [40])
        self.assertIsNone(result["steps"][0][-1])
        self.assertEqual(result["steps"][1][3], -58)
        for bad in [rows[:1], rows+rows[:1], [dict(rows[0], x=None), rows[1]]]:
            with self.assertRaises(ValueError):
                marginal_layers(bad, {})

    def test_cheaper_tie_unavailable_and_no_solution(self):
        rows = [dict(target="管", plan=k, equipment=[k], shop_cost=c, focus_value=v, x=None)
                for k,c,v in [("a",5,100), ("b",4,100), ("c",None,180), ("d",8,120)]]
        result = gear_budget(rows, dict(budgets=[8,2,6,4]))
        self.assertEqual(result["excluded_unpriced"], 1)
        self.assertEqual(result["by_target"]["管"], [
            [2,None,None,None,None,None], [4,4,("b",),100,None,None],
            [6,4,("b",),100,0,None], [8,8,("d",),120,20,5]])
        with self.assertRaises(ValueError):
            gear_budget(rows+[dict(rows[0],target="胄")],dict(budgets=[4]))

    def test_pairs_and_percentiles(self):
        a = dict(id=1, model="L1", metric="leader_damage", window_s=60,
                 comparison_scope=dict(target="管", effective_output_s=60),
                 target="管", plan="甲", x=None, seeds=[1,2,3,4], focus_value=25, focus_seeds=[10,30,20,40])
        b = dict(a, plan="乙", focus_value=30, focus_seeds=[20,30,40,30])
        series = compare([a,b], "paired_plans", {"plans":["甲","乙"]})["series"][0]
        self.assertEqual(series["paired_left_win_tie_right_win"], [[None,1,1,2]])
        stats = damage_risk([a], {})["rows"][0]
        self.assertEqual([stats[k] for k in ("p10","p50","p90")], [10,20,40])
        self.assertNotIn("rate", stats)
        with self.assertRaises(ValueError):
            damage_risk([dict(a, seeds=[1], focus_seeds=[10])], {})


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class PlayerSimulations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        cls.version = KnowledgeStore().status()

    def reduce(self, result, method, **params):
        self.assertFalse(measurement_gap(result))
        response = methods.run_program(dict(method=method,inputs=params), [result], self.version, self.engine)
        self.assertEqual(response.get("execution"), "isolated_python", response.get("error"))
        return response["result"]["experiments"][0]

    def test_time_is_event_based_and_misses_stay_in_denominator(self):
        args = dict(plans=[dict(label="测试", focus=["雪猎"], layers={"谢拉格":300},
                               units=[dict(name=n) for n in ["雪猎","角峰","耶拉"]])],
                    target=dict(kind="fixed",hp=100000000,defense=300), time_s=30, trials=16,
                    damage_goal=114000, sample_every_s=10)
        result = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(result.get("complete"),result.get("error"))
        result["battle_result_id"] = 1
        row, = battle_rows([result])
        main, team = row["goal"]["focus"], row["goal"]["team"]
        self.assertEqual(main["reached"], sum(v >= 114000 for v in row["focus_seeds"]))
        self.assertTrue(0 < main["reached"] < 8)
        self.assertIsNone(main["p50_s"])
        self.assertIsNone(main["p90_s"])
        self.assertEqual(team["reached"], 16)
        self.assertTrue(20 < team["p50_s"] < 30)
        summary = comparison_grid(result, {"雪猎"})["plans"][0]["goal_rows"][0][0]
        self.assertEqual(summary[0], [main["reached"], 16, None, None])
        self.assertEqual(summary[1], [16, 16, team["p50_s"], team["p90_s"]])
        for side in ("focus","team"):
            stats = self.reduce(result, "damage_risk", side=side)["rows"][0]
            self.assertEqual(stats["rate"],row["goal"][side]["reached"]/16)
            self.assertTrue(stats["wilson95"][0] <= stats["rate"] <= stats["wilson95"][1])
        tables = build_components(BATTLE_NAME, result)
        self.assertIn("未达", str(next(t for t in tables if "114,000" in t["title"])["rows"]))
        main["p50_s"] = 29.3
        self.assertIn("分位数", measurement_gap(result))

    def test_add_damage_cannot_clear_leader_goal(self):
        args = dict(plans=[dict(label="测试", focus=["雪猎"], layers={"谢拉格":300},
                               units=[dict(name=n) for n in ["雪猎","角峰","耶拉"]])],
                    target=dict(kind="round15_profile",state_ids=["boss_10:base"]),
                    time_s=60, trials=4, model="L2", metric="damage", damage_goal=250000)
        result = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(result.get("complete"),result.get("error"))
        fight = result["plans"][0]["points"][0]["fights"][0]
        self.assertGreater(min(fight["team_seed_values"]), 250000)
        self.assertLess(fight["team"]["leader_damage"], 250000)
        self.assertEqual(fight["goal"]["team"]["reached"], 0)

    def test_recipe_costs_in_sandbox(self):
        args = dict(gear_input(["精准狙击镜","进阶精准狙击镜","动能轰击弩","战栗维式重锤"]),
                    time_s=30,trials=2,target=dict(kind="fixed"), damage_goal=1000)
        result = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(result.get("complete"),result.get("error"))
        result["battle_result_id"] = 1
        prices = {tuple(r["equipment"]):r["shop_cost"] for r in battle_rows([result])}
        self.assertEqual(prices[("进阶精准狙击镜","进阶精准狙击镜")],8)
        self.assertEqual(prices[("精准狙击镜","动能轰击弩")],7)
        stats = self.reduce(result, "gear_budget", budgets=[2,6,8])
        self.assertIsNone(stats["by_target"]["fixed"][0][1])
        self.assertEqual(stats["unpriced_items"],["战栗维式重锤"])
        self.assertEqual(self.reduce(result, "damage_risk", side="team")["rows"][0]["leader_goal"],1000)
