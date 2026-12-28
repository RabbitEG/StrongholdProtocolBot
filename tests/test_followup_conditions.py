"""User-turn ancestry overrides and cancels battle conditions."""

import unittest

from stronghold.battle_conditions import requested_battle_conditions
from stronghold.roster_constraints import roster_gap
from stronghold.requested_items import requested_items_gap, requested_items_hint
from tests.test_roster_constraints import result


class FollowupConditions(unittest.TestCase):
    def distance(self, q, previous=()):
        return requested_battle_conditions(q, {"塔露拉"}, None, previous=previous).outside_distance

    def test_distance_change_and_cancellation(self):
        old = ("塔露拉站在2格外打固定靶。",)
        self.assertEqual(self.distance("距离改成4格外。", old), 4)
        self.assertEqual(self.distance("其余不变，法抗改65。", old), 2)
        self.assertEqual(self.distance("其余不变，不限制距离。", old), 0)
        self.assertEqual(self.distance("距离改成4格外。", old + ("不限制距离。",)), 4)
        self.assertEqual(self.distance("距离从2格外改成4格外。", old), 4)
        self.assertEqual(self.distance("其余不变，距离不限。", ("稳定输出3格外固定靶。",)), 0)

    def test_distance_comparison_does_not_collapse_to_a_single_value(self):
        old = ("塔露拉站在2格外打固定靶。",)
        self.assertEqual(self.distance("距离改成3格外还是4格外，分别测试。", old), 0)
        self.assertEqual(self.distance("不用站在3格外。", old), 0)

    def test_only_distance_changes_leave_aura_untouched(self):
        old = ("塔露拉吃40灵巧，站在2格外。",)
        condition = requested_battle_conditions("其余不变，距离改成4格外。", {"塔露拉"}, None, previous=old)
        self.assertEqual(condition.agility, "塔露拉")
        self.assertEqual(condition.outside_distance, 4)
        condition = requested_battle_conditions("不再要求灵巧覆盖。", {"塔露拉"}, None, previous=old)
        self.assertFalse(condition.agility)
        self.assertEqual(condition.outside_distance, 2)

    def test_team_cancellation_retains_other_flags(self):
        r = result()
        r["plans"][0]["roster"][0]["items"] = ["任意装备"]
        previous = ("全员无装备、满潜。",)
        self.assertTrue(roster_gap("其余不变，法抗改65。", r, previous=previous))
        self.assertFalse(roster_gap("其他不变，现在不要求全员无装备。", r, previous=previous))
        r["plans"][0]["roster"][1]["potential"] = 1
        self.assertTrue(roster_gap("现在不要求全员无装备。", r, previous=previous))
        self.assertFalse(roster_gap("现在不要求全员满潜。", r, previous=previous + ("全员可以带装备。",)))
        # A comparison of equipment or cancellation of distance is unrelated
        # to an explicit team-wide potential requirement in the same clause.
        self.assertTrue(roster_gap("全员满潜并取消距离限制。", r))
        self.assertTrue(roster_gap("全员满潜比较普通装备和金装。", r))

    def test_zero_layers_cancellation_and_inherited_allowed_names(self):
        r = result()
        r["plans"][0]["layers"]["victoriaShip"] = 50
        old = ("六叙400层，两奥125层，其他层数锁0。",)
        self.assertTrue(roster_gap("其余不变。", r, previous=old))
        self.assertFalse(roster_gap("其他层数不再限制。", r, previous=old))

    def test_all_team_does_not_leak_to_single_actor_equipment(self):
        root = "data/engine-research/upstreams/Stronghold-Protocol"
        r = result()
        r["plans"][0]["roster"][0]["items"] = ["chess_item_3_02_e_a"]
        old = ("全员无装备。",)
        q = "其他不变，不要求全员无装备。"
        self.assertFalse(requested_items_hint(q, {"甲"}, root, previous=old))
        self.assertFalse(requested_items_gap(q, {"甲"}, r, root, previous=old))


if __name__ == "__main__":
    unittest.main()
