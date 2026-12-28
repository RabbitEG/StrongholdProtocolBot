import json
import unittest

from stronghold.assistant import run_local_tool
from stronghold.equipment_rules import _FUSIONS, evaluate_equipment
from stronghold.gear_picks import plan_equipment_picks as plan
from stronghold.report_components import build_components


HELMET = ["天马之盔"]
GOAL = [dict(name="角峰", equipped=HELMET), dict(name="锏", want=["天马之耀"])]


class GearPicks(unittest.TestCase):
    def test_spare_first_keeps_the_original_in_place(self):
        r = run_local_tool("plan_equipment_picks", dict(wearers=GOAL, offers=["天马之枪", "天马之盔"]))
        self.assertEqual(r["minimum_take"], 2)
        self.assertEqual(r["plan"]["indices"], [2,1])
        self.assertEqual(r["plan"]["equip_after"], {"锏": ["天马之耀"]})
        self.assertTrue(r["plan"]["steps"][1]["spare_first"])
        spear = r["choices"][0]
        self.assertEqual(spear["open"]["lost_by"], "角峰")
        self.assertEqual(spear["equip_after"], {"角峰": HELMET, "锏": ["天马之耀"]})
        self.assertEqual(spear["final"], r["plan"]["final"])
        table, = build_components("plan_equipment_picks", r)
        self.assertIn("角峰的天马之盔", table["rows"][0])
        self.assertIn("先用闲置", table["note"])

    def test_fixed_order_and_forced_picks(self):
        r = plan(wearers=GOAL, offers=["天马之枪", "天马之盔"], fixed_order=True)
        self.assertEqual(r["plan"]["indices"], [1,2])
        self.assertEqual(r["plan"]["equip_after"]["角峰"], HELMET)
        self.assertFalse(r["choices"][1]["feasible"])
        locked = plan(wearers=GOAL, offers=["天马之枪","天马之盔"], fixed_order=True, min_take=2)
        self.assertIn("reason", locked["choices"][1])
        self.assertFalse(plan(wearers=GOAL, offers=["天马之枪"], max_take=1)["feasible"])
        stored = plan(wearers=GOAL, offers=["天马之枪"], reserve=HELMET)
        self.assertTrue(stored["feasible"])
        self.assertEqual(stored["minimum_take"], 1)

    def test_pick_one_skip_and_ambiguous_holders(self):
        known = [dict(name="角峰", equipped=HELMET), dict(name="锏", equipped=["精准狙击镜"])]
        offers = ["天马之枪", "狙击镜", "奥术法阵"]
        r = plan(wearers=known, offers=offers, min_take=1, max_take=1)
        self.assertEqual(r["plan"]["take"], ["奥术法阵"])
        self.assertEqual([c["feasible"] for c in r["choices"]], [False, False, True])
        self.assertEqual(r["choices"][1]["open"]["product"], "金精准狙击镜")
        self.assertEqual(plan(wearers=known, offers=offers)["minimum_take"], 0)
        self.assertEqual(plan(wearers=known, offers=offers, max_take=0)["minimum_take"], 0)
        r = plan(wearers=[GOAL[0], dict(name="乙", equipped=HELMET)], offers=["天马之枪"], min_take=1)
        self.assertIsNone(r["feasible"])
        self.assertIsNone(r["choices"][0]["feasible"])
        self.assertNotIn("minimum_take", r)
        self.assertNotIn("reason", r)

    def test_two_basic_copies_cannot_be_split_between_wearers(self):
        gear = ["精准狙击镜"]
        base = dict(name="甲", equipped=gear)
        r = plan(wearers=[base, dict(name="乙", want=gear)], offers=gear*2)
        self.assertFalse(r["feasible"])
        r = plan(wearers=[base, dict(name="乙", want=["进阶狙击镜"])], offers=gear*2)
        self.assertEqual(r["minimum_take"], 2)
        self.assertEqual(r["plan"]["equip_after"], {"甲":gear, "乙":["金精准狙击镜"]})
        self.assertEqual(r["plan"]["steps"][0]["lost_by"], "甲")

    def test_no_borrowing_destruction_or_reusing_one_item(self):
        r = plan(wearers=[dict(name="甲", equipped=["奥术法阵","变形同构体"], want=HELMET)],
                 offers=HELMET, min_take=1)
        self.assertEqual(r["plan"]["short_slots"], {"甲":1})
        self.assertFalse(r["feasible"])
        r = plan(wearers=[dict(name="甲", equipped=HELMET, want=[]), dict(name="乙", want=HELMET)],
                 offers=["天马之枪"])
        self.assertFalse(r["feasible"])
        r = plan(wearers=[dict(name="甲", want=HELMET), dict(name="乙", want=HELMET)], offers=HELMET)
        self.assertFalse(r["feasible"])
        self.assertEqual(r["plan"]["missing"], HELMET)

    def test_every_recipe_matches_single_acquisition(self):
        for pair, result in _FUSIONS.items():
            for initial in pair:
                incoming, = pair-{initial}
                p = plan(wearers=[dict(name="甲", equipped=[initial], want=[result])], offers=[incoming])
                self.assertEqual(p["minimum_take"], 1)
                self.assertEqual(p["plan"]["equip_after"], {"甲":[result]})
                legacy = evaluate_equipment(equipped=[dict(name=initial)], acquired=[dict(name=incoming)])
                self.assertEqual(p["plan"]["steps"][0]["product"], legacy["acquisitions"][0]["product_in_reserve"]["name"])

    def test_worst_case_is_bounded_and_serializable(self):
        r = plan(wearers=GOAL, offers=["天马之枪", "天马之盔", "精准狙击镜", "炎国短刀", "天马之盔", "奥术法阵"])
        self.assertEqual(r["minimum_take"], 2)
        self.assertEqual(len(r["choices"]), 6)
        self.assertLess(len(json.dumps(r, ensure_ascii=False)), 10000)

    def test_invalid_states(self):
        for opts in [dict(offers=["未知装备"]), dict(offers=["金天马之枪"]), dict(offers=["信标"]),
                     dict(offers=["金蛋"]), dict(offers=["博士投影"]), dict(offers=["狙击镜"]*7),
                     dict(offers=[]), dict(reserve=["天马之枪"]), dict(reserve=["狙击镜","狙击镜"]),
                     dict(wearers=[GOAL[0],GOAL[0]]), dict(min_take=False), dict(max_take=2),
                     dict(wearers=[dict(name="甲", want=["蛋","蛋"])]), dict(fixed_order=1)]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                plan(**dict(dict(wearers=GOAL,offers=["天马之盔"]), **opts))
