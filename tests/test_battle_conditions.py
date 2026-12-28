"""Check the conditions that change a lineup's measured or attainable outcome."""

import unittest

from stronghold.battle_conditions import requested_battle_conditions
from stronghold.battle_engine import BattleEngine, BATTLE_NAME
from stronghold.battle_scope import requested_battle_scope
from stronghold.settings import load_config


class FixedDistanceConditionsTest(unittest.TestCase):
    def test_explicit_distance_checks_every_selected_operator_in_every_state(self):
        condition = requested_battle_conditions("两个人都能稳定打3格以外，各带一个金精准镜", {"贝洛内", "斥罪"}, None)
        self.assertIn("严格大于 3 格", condition.description)
        battle = {"targets": {"a": {"position": [10, 8]}, "b": {"position": [10, 8]}},
                  "plans": [{"label": "对照", "focus": ["D", "P"], "placements": {
                      "a": {"D": [11, 5, "RIGHT"], "P": [9, 8, "UP"]},
                      "b": {"D": [11, 5, "RIGHT"], "P": [10, 5, "RIGHT"]},
                  }}]}
        self.assertEqual(condition.distance_mismatches(battle), [
            {"plan": "对照", "target": "a", "slot": "P", "distance": 1.0},
            {"plan": "对照", "target": "b", "slot": "P", "distance": 3.0},
        ])
        for positions in battle["plans"][0]["placements"].values():
            positions["P"] = [11, 5, "RIGHT"]
        self.assertEqual(condition.distance_mismatches(battle), [])
        self.assertFalse(requested_battle_conditions("三格外能不能触发精准镜？", set(), None).description)

    def test_common_explicit_distance_wording_and_negation(self):
        for question in ("两人始终距离boss超过3格", "两人都在3格外输出", "贝洛内和斥罪攻击距离大于3格"):
            with self.subTest(question=question):
                self.assertEqual(requested_battle_conditions(question, set(), None).outside_distance, 3)
        for question in ("两人不在3格外", "距离不超过3格"):
            with self.subTest(question=question):
                self.assertEqual(requested_battle_conditions(question, set(), None).outside_distance, 0)


class BattleConditionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        if cls.engine is None:
            raise unittest.SkipTest("需要本地战斗引擎测试数据")
        cls.query = ("烛煌六炎300层，吃200精准/150奥术/229+迅捷/100维/150灵巧，比较所有组合。"
                     "假设不叠维就没有灼燃锤子，叠了就有且给到烛煌。")
        cls.scope = requested_battle_scope(cls.query, cls.engine.root, {"烛煌"})
        cls.conditions = requested_battle_conditions(cls.query, {"烛煌"}, cls.engine.root)

    def test_harmony_witnesses_and_player_exclusion(self):
        self.assertEqual((len(self.scope.witnesses), len(self.scope.impossible)), (19, 13))
        self.assertIn("魔王", self.scope.witnesses["奥术＋维多利亚"])
        restricted = requested_battle_scope(self.query + "无转职，不带魔王", self.engine.root, {"烛煌", "魔王"})
        self.assertEqual(len(restricted.witnesses), 14)
        self.assertIn("奥术＋维多利亚", restricted.impossible)
        self.assertNotIn("魔王", restricted.subjects)

    def test_aura_and_hammer_checked_on_actual_recipient(self):
        label = "奥术＋维多利亚＋灵巧"
        units = [{"name": name} for name in self.scope.witnesses[label]]
        units[0].update(skill=3, items=["灼燃维式重锤"])
        layers = self.scope.cells[label]
        plan = {"label": label, "units": units, "focus": ["烛煌"], "layers": layers,
                "require_bonds": {k: n for k, n in self.scope.counts.items() if layers[k]}}
        args = self.conditions.prepare({"plans": [plan], "target": {"kind": "fixed"},
                                        "time_s": 12, "trials": 1})
        self.assertEqual(args["plans"][0]["agility_recipients"], ["烛煌"])
        data = self.engine.run(BATTLE_NAME, args)
        self.assertNotIn("error", data)
        measured = data["plans"][0]
        point = measured["points"][0]
        self.assertTrue(self.conditions.matches(measured, point))
        self.assertEqual(point["bonds"]["yanShip"]["count"], 6)
        self.assertEqual(point["bonds"]["victoriaShip"]["count"], 3)
        unit, other = measured["roster"][:2]
        unit["items"], other["items"] = other["items"], unit["items"]
        self.assertFalse(self.conditions.matches(measured, point))
        unit["items"], other["items"] = other["items"], unit["items"]
        point["fights"][0]["panels_first_seed"]["烛煌"]["agility_covered"] = False
        self.assertFalse(self.conditions.matches(measured, point))

    def test_incidental_and_negative_mentions_do_not_force_aura_or_equipment(self):
        for question in ("烛煌算300炎，另外查下灵巧的机制", "烛煌不吃灵巧", "烛煌能不能吃灵巧",
                         "烛煌有灼燃重锤，先查它的属性"):
            conditions = requested_battle_conditions(question, {"烛煌"}, self.engine.root)
            self.assertFalse(conditions.description, question)
            args = {"plans": [{"label": "基准", "layers": {"灵巧": 40}}]}
            self.assertIs(conditions.prepare(args), args)
