"""Equipment pool exclusions and combination counts use separate units."""
import unittest
import os

from stronghold.experiment_matrix import allocation_variants, expand


class CatalogEngine:
    def _invoke(self, payload):
        items = {
            "a": {"name":"测试装备甲", "display":"测试装备甲", "combine": None, "consumed":False, "forbidden":False},
            "b": {"name":"测试装备乙", "display":"测试装备乙", "combine": None, "consumed":False, "forbidden":False},
            "c": {"name":"盟约之币", "display":"盟约之币", "combine": None, "consumed":True, "forbidden":False},
            "d": {"name":"测试限制", "display":"测试限制", "combine": None, "consumed":False, "forbidden":True},
        }
        return {"items":items, "inventory":items, "index":0, "capacity":2, "fixed":[],
                "groups":[], "scope_items":[], "shop":{}}


class AllocationGenerationTest(unittest.TestCase):
    def test_two_different_items_have_four_legal_distributions(self):
        expected = [((), ("基础镜", "进阶镜")), (("基础镜",), ("进阶镜",)),
                    (("基础镜", "进阶镜"), ()), (("进阶镜",), ("基础镜",))]
        self.assertEqual(allocation_variants(["拉", "蕾"], ["基础镜", "进阶镜"], [2, 2]), expected)

    def test_duplicate_items_and_capacity(self):
        variants = allocation_variants(["a", "b", "c"], ["x", "x", "y"], [1, 1, 1])
        self.assertEqual(len(variants), 3)
        self.assertTrue(all(sum(map(len, row)) == 3 for row in variants))
        self.assertEqual(allocation_variants(["a", "b"], ["x", "y", "z"], [1, 1]), [])
        # Capacity comes from the actual unit. Some units have more than
        # two slots and must not be truncated to the default.
        wide = allocation_variants(["a", "b"], ["w", "x", "y", "z"], [4, 1])
        self.assertIn((("w", "x", "y", "z"), ()), wide)
        self.assertEqual(len(wide), 5)
        self.assertEqual(len(allocation_variants(["a", "b", "c"], ["w", "x", "y"], [2, 2, 2])), 24)
        for args in [(["a","a"], ["x","y"], [2,2]), (["a","b"], ["x","y"], [2,True])]:
            with self.assertRaises(ValueError):
                allocation_variants(*args)

    def test_item_exclusions_are_not_combination_exclusions(self):
        payload = {"input":{"plans":[{"label":"主力", "units":[{"name":"甲","items":[]}]}],
                    "matrix":{"equipment":{"slot":"甲","pool":["a","b","c","d"],"choose":2,"distinct":True}}}}
        plans, meta = expand(CatalogEngine(),payload)
        gear = meta["equipment"]
        self.assertEqual(len(plans),1)
        self.assertEqual(set(plans[0]["units"][0]["items"]),{"a","b"})
        self.assertEqual(gear["pool_size"],2)
        self.assertEqual(gear["excluded_items"],{"消耗品":1,"穿戴限制":1})
        self.assertEqual(gear["excluded_combinations"],{"超出单件库存":2})
        self.assertEqual(gear["excluded"],{"消耗品":1,"穿戴限制":1,"超出单件库存":2})

    def test_same_name_auto_merge_excluded_at_combination_level(self):
        class MergeEngine(CatalogEngine):
            def _invoke(self, payload):
                data = super()._invoke(payload)
                data["items"]["a"]["combine"] = 2
                return data
        payload = {"input":{"plans":[{"label":"主力","units":[{"name":"甲","items":[]}]}],
                    "matrix":{"equipment":{"slot":"甲","pool":["a","b","c","d"],"choose":2}}}}
        plans, meta = expand(MergeEngine(),payload)
        self.assertEqual(len(plans),2)
        self.assertEqual(meta["equipment"]["excluded_combinations"],{"同名自动升阶":1})


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class RealAllocationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from stronghold.settings import load_config
        from stronghold.battle_engine import BattleEngine
        load_config()
        cls.engine = BattleEngine.configured()

    @staticmethod
    def inputs(items=None):
        return {
            "plans": [{"label": "阵容", "focus": ["拉"], "units": [
                {"name": "荒芜拉普兰德", "slot": "拉", "skill": 2},
                {"name": "蕾缪安", "slot": "蕾", "skill": 3},
                {"name": "贝洛内", "slot": "贝", "skill": 1, "items": ["可靠怀表"]}]}],
            "matrix": {"allocation": {"slots": ["拉", "蕾"],
                       "items": items or ["精准狙击镜", "进阶精准狙击镜"]}},
            "target": {"kind": "fixed"}, "time_s": 10, "trials": 1,
        }

    def test_four_mirror_allocations_and_fixed_teammate(self):
        args = self.inputs()
        rows, meta = expand(self.engine, {"input": args})
        self.assertEqual(len(rows), 4)
        self.assertEqual(len({row["label"] for row in rows}), 4)
        self.assertEqual({tuple(len(u.get("items", [])) for u in row["units"][:2]) for row in rows},
                         {(0, 2), (1, 1), (2, 0)})
        self.assertTrue(all(row["units"][2]["items"] == ["可靠怀表"] for row in rows))
        self.assertTrue(all(row["focus"] == ["拉"] for row in rows))
        self.assertEqual(len(meta["allocation"]["variants"]), 4)
        self.assertNotIn("items", args["plans"][0]["units"][0])

    def test_automatic_fusion_consumable_and_occupied_wearer_rejected(self):
        for items in (["精准狙击镜", "精准狙击镜"], ["盟约之币", "精准狙击镜"],
                      ["不退者之盾", "不退者力场"]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                expand(self.engine, {"input": self.inputs(items)})
        args = self.inputs()
        args["plans"][0]["units"][0]["items"] = ["可靠怀表"]
        with self.assertRaises(ValueError):
            expand(self.engine, {"input": args})
        args = self.inputs()
        args["plans"][0]["units"][2]["items"] = ["精准狙击镜"]
        with self.assertRaises(ValueError):
            expand(self.engine, {"input": args})

    def test_end_to_end_battle_retains_rosters_and_view(self):
        from stronghold.battle_engine import BATTLE_NAME
        from stronghold.decision_context import compact_tool_result
        outcome = self.engine.run(BATTLE_NAME, self.inputs())
        self.assertTrue(outcome.get("complete"), outcome.get("error") or outcome.get("warnings"))
        self.assertEqual(len(outcome["plans"]), 4)
        self.assertEqual(len(outcome["matrix"]["allocation"]["variants"]), 4)
        view = compact_tool_result(BATTLE_NAME, dict(outcome, battle_result_id=1))
        self.assertEqual(len(view["allocation"]["variants"]), 4)
        self.assertEqual(len(view["rows"]), 4)
        for plan in outcome["plans"]:
            by_slot = {u["uid"]: u for u in plan["roster"]}
            self.assertEqual(len(by_slot["拉"]["items"]) + len(by_slot["蕾"]["items"]), 2)
            self.assertEqual(len(by_slot["贝"]["items"]), 1)


if __name__ == "__main__":
    unittest.main()
