"""Measured agility/elite comparisons cannot silently change controls."""
import copy
import unittest

from stronghold.agility_comparisons import agility_comparison


QUESTION = "甲普通40灵、精锐无覆盖、精锐20灵分别伤害多少？吞噬相同。"


def sample(victims=4, result_id=1):
    target = "boss"
    plans = []
    lineup = [("普通40灵", False, True, 40, 150, 100),
              ("精锐无覆盖", True, False, 20, 100, 130),
              ("精锐20灵", True, True, 20, 130, 150)]
    for i, (label, elite, covered, layers, speed, amount) in enumerate(lineup):
        devoured = [{"name": f"成员{n}", "attack": 100} for n in range(victims)]
        panel = {"elite": elite, "agility_covered": covered,
                 "opening": {"attack_speed": speed, "attack": 1000},
                 "devour": {"atkFinal": victims*100, "blockCnt": victims},
                 "devour_targets": devoured}
        fight = {"target":target, "warnings":[], "focus":{"leader_damage":amount},
                 "team":{"leader_damage":amount}, "seed_values":[amount], "team_seed_values":[amount],
                 "units":{"甲":{"leader_damage":amount, "seed_values":[amount]}},
                 "panels_first_seed":{"甲":panel}}
        roster = [{"uid":"甲", "name":"甲", "chessId":"e" if elite else "n",
                   "bonds":["egirShip"], "skillIndex":2, "items":[], "row":10, "col":7},
                  {"uid":"乙", "name":"乙", "chessId":"k", "bonds":["skillfulShip"],
                   "skillIndex":0, "items":[], "row":9+i%2, "col":6}]
        point = {"x":None, "complete":True, "bonds":{
                    "skillfulShip":{"active":True, "count":2, "tier":1, "layers":layers},
                    "suntShip":{"active":True, "count":8 if elite else 7, "tier":2, "layers":0}},
                 "target_values":{target:{"value":amount}}, "value":amount, "fights":[fight]}
        plans.append({"label":label, "focus":["甲"], "roster":roster, "layers":{"skillfulShip":layers},
                      "effective_output_s":120, "points":[point],
                      "placements":{target:{"甲":[10,7,"RIGHT"], "乙":[9+i%2,6,"RIGHT"]}}})
    return {"_partial_verified":True, "battle_result_id":result_id, "engine_commit":"test",
            "rules_revision":"test", "model":"L1", "clock":{"fps":20}, "window_s":120,
            "seeds":[42], "rules":{}, "targets":{target:{"label":"领袖·常态"}}, "target_kind":"fixed",
            "lock_layers":True, "stage":"test", "metric":"leader_damage",
            "complete":True, "warnings":[], "plans":plans}


class AgilityTests(unittest.TestCase):
    def test_unrelated_eligibility_questions_are_not_intercepted(self):
        for q in ("全精锐40灵巧时甲乙谁更强？",
                  "甲带精锐精准狙击镜和灵巧时伤害是多少？",
                  "甲精锐不变，比较灵巧20和40层。",
                  "甲精锐40灵或20灵哪个好？",
                  "甲的普通精准狙击镜还是精锐精准狙击镜适合40灵巧？"):
            self.assertIsNone(agility_comparison([sample()], q), q)
        for q in ("甲先追精锐还是40灵？", "甲优先精锐还是40灵巧？", "甲40灵还是精锐？"):
            self.assertIsNotNone(agility_comparison([sample()], q), q)

    def test_three_measured_configs_and_actual_victims(self):
        finding = agility_comparison([sample()], QUESTION)
        self.assertFalse(finding.reason)
        self.assertEqual(len(finding.tables.tables), 2)
        self.assertIn("成员0", finding.tables.summary)
        self.assertIn("400", finding.tables.summary)
        self.assertIn("50", finding.tables.summary)  # 40层灵巧的攻速
        self.assertIn("30", finding.tables.summary)  # 20层灵巧的攻速
        no_coverage = finding.tables.tables[0]["rows"][1]
        self.assertEqual(no_coverage[4:7], ["无", "0", "100"])
        self.assertTrue(finding.conflict("这些方案都吞噬5人。"))
        self.assertTrue(finding.conflict("这些方案都吞五人。"))
        self.assertFalse(finding.conflict("这些方案都吞噬4人。"))
        self.assertFalse(finding.conflict("假设吞噬5人。"))
        self.assertTrue(finding.conflict("普通40灵比精锐20灵高。"))
        self.assertFalse(finding.conflict("普通40灵比精锐20灵低。"))
        self.assertFalse(finding.conflict("假设普通40灵比精锐20灵高。"))
        self.assertIn("无法证明全程覆盖", finding.tables.summary)

    def test_missing_coverage_is_not_accepted(self):
        r = sample()
        r["plans"][2]["points"][0]["fights"][0]["panels_first_seed"]["甲"]["agility_covered"] = False
        self.assertIsNone(agility_comparison([r],QUESTION).tables)

    def test_one_target_without_coverage_cannot_borrow_another_target(self):
        r = sample()
        r["targets"]["boss2"] = {"label": "领袖·另一状态"}
        for p in r["plans"]:
            point = p["points"][0]
            other = copy.deepcopy(point["fights"][0])
            other["target"] = "boss2"
            point["fights"].append(other)
            point["target_values"]["boss2"] = copy.deepcopy(point["target_values"]["boss"])
            p["placements"]["boss2"] = copy.deepcopy(p["placements"]["boss"])
        r["plans"][0]["points"][0]["fights"][1]["panels_first_seed"]["甲"]["agility_covered"] = False
        self.assertIsNone(agility_comparison([r], QUESTION).tables)

    def test_requested_normal_and_elite_cannot_be_swapped(self):
        r = sample()
        r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["甲"]["elite"] = True
        self.assertIsNone(agility_comparison([r], QUESTION).tables)

    def test_needs_both_ranks_on_each_target_even_without_named_rank_layer(self):
        r = sample()
        r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["甲"]["elite"] = True
        self.assertIsNone(agility_comparison([r], "甲先追精锐还是40灵？").tables)
        r = sample()
        r["plans"][1]["points"][0]["fights"][0]["panels_first_seed"]["甲"]["elite"] = False
        r["plans"][2]["points"][0]["fights"][0]["panels_first_seed"]["甲"]["elite"] = False
        self.assertIsNone(agility_comparison([r], "甲先追精锐还是40灵？").tables)

    def test_victim_changes_cannot_be_called_controlled(self):
        r = sample()
        dev = r["plans"][2]["points"][0]["fights"][0]["panels_first_seed"]["甲"]["devour"]
        dev["atkFinal"] = 500
        self.assertIsNone(agility_comparison([r],QUESTION).tables)

    def test_unequal_valid_devour_groups_prefer_complete_five(self):
        f = agility_comparison([sample(victims=4),sample(victims=5,result_id=2)],QUESTION)
        self.assertFalse(f.reason)
        self.assertEqual(len(f.victims),5)
        self.assertEqual(f.tables.experiments,{2})
        self.assertIn("500", f.tables.summary)

    def test_incompatible_or_incomplete_old_runs_do_not_poison_valid_comparison(self):
        old = sample(result_id=2)
        old["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["甲"].pop("devour_targets")
        old["plans"] = old["plans"][:1]
        f = agility_comparison([old, sample(result_id=3)], QUESTION)
        self.assertFalse(f.reason)
        self.assertEqual(f.tables.experiments, {3})

    def test_same_verified_scenario_recorded_twice_does_not_block(self):
        f = agility_comparison([sample(result_id=2), sample(result_id=3)], QUESTION)
        self.assertFalse(f.reason)
        self.assertEqual(len(f.tables.tables[1]["headers"]), 4)

    def test_unrelated_or_invalid_inputs_do_not_generate_proof(self):
        self.assertIsNone(agility_comparison([sample()],"甲的灵巧层数是多少？"))
        r = sample()
        r["warnings"] = ["bad"]
        self.assertIsNone(agility_comparison([r],QUESTION).tables)
        r = sample()
        r["plans"][0]["roster"][0]["skillIndex"] = 1
        self.assertIsNone(agility_comparison([r],QUESTION).tables)
        self.assertIsNone(agility_comparison([sample()],QUESTION.replace("甲","其他人")).tables)


if __name__ == "__main__":
    unittest.main()
