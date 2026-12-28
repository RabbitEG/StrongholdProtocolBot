import unittest
from stronghold.experiment_matrix import _rank


def measured(n=32):
    gear = dict(
        slot="A",
        variants={f"P{i}": [str(i)] for i in range(n)},
        names={str(i): f"装备{i:02d}" for i in range(n)},
        top=5,
        pool_size=n,
        all_items=True,
        excluded={},
        equivalent={},
        tolerance_pct=0,
        scopes=[],
    )
    targets = {f"B{i}": {"label": f"状态{i}"} for i in range(8)}
    plans = [
        dict(
            label=label,
            roster=[dict(name="甲", uid="A", skillIndex=0, items=[str(i)])],
            focus=["A"],
            layers={},
            points=[dict(target_values={k: dict(value=(i + j) % n + 1) for j, k in enumerate(targets)})],
        )
        for i, label in enumerate(gear["variants"])
    ]
    result = dict(
        complete=True,
        _partial_verified=True,
        model="L1",
        window_s=60,
        metric="leader_damage",
        seeds=[1, 2],
        battle_result_id=1,
        targets=targets,
        plans=plans,
        matrix={"equipment": gear},
    )
    result["matrix"]["rankings"] = _rank(result)
    return result


class BattleDeliveryTest(unittest.TestCase):
    def test_excluded_items_already_removed_from_wearable_pool(self):
        from stronghold.battle_delivery import Ranking

        r = measured(3)
        gear = r["matrix"]["equipment"]
        gear["excluded"] = {"消耗品":1, "穿戴限制":2}
        spec = Ranking(3, 1, True)
        self.assertFalse(spec.gap(r))
        gear["excluded_combinations"] = {}
        self.assertFalse(spec.gap(r))
        r["plans"][1]["roster"][0]["items"] = ["2"]
        self.assertIn("佩戴", spec.gap(r))
        gear["variants"]["P1"] = ["2"]
        self.assertIn("组合", spec.gap(r))

    def test_legacy_combination_exclusions_still_count(self):
        from stronghold.battle_delivery import Ranking

        r = measured(2)
        gear = r["matrix"]["equipment"]
        gear.update(pool_size=3, excluded={"消耗品": 2, "超出单件库存": 1})
        gear["names"]["2"] = "第三件"
        self.assertFalse(Ranking(2, 1, True).gap(r))
        gear["excluded_combinations"] = {"超出单件库存": 0}
        self.assertTrue(Ranking(2, 1, True).gap(r))

    def test_full_rank_rebuilt_without_simulation(self):
        from stronghold.battle_delivery import Ranking
        from stronghold.report_components import build_components

        r = measured()
        spec = Ranking.parse("所有装备逐件测，每个领袖给前30名")
        self.assertEqual(spec.top, 30)
        self.assertFalse(spec.gap(r))
        tables = build_components("run_battle_experiment", r)
        self.assertEqual(sum(len(t["rows"]) for t in tables), 240)
        self.assertTrue(all("甲" in t["title"] for t in tables))
        r["matrix"]["equipment"]["all_items"] = False
        self.assertIn("全部", spec.gap(r))

    def test_incomplete_pool_and_negated_rank(self):
        from stronghold.battle_delivery import Ranking

        self.assertFalse(Ranking.parse("装备只看前30秒输出，不用排名"))
        self.assertFalse(Ranking.parse("比较这两套装备，不要前30名"))
        spec = Ranking.parse("双装备组合排名前十")
        self.assertEqual(spec.top, 10)
        r = measured()
        self.assertIn("件", spec.gap(r))
        spec = Ranking.parse("装备排名前十")
        r["plans"].pop()
        self.assertTrue(spec.gap(r))

    def test_limited_pool_differs_from_entire_catalog(self):
        from stronghold.battle_delivery import Ranking

        spec = Ranking.parse("候选装备限定甲乙丙。必须带两件，穷举合法组合，逐状态列前三")
        self.assertFalse(spec.all_items)
        self.assertEqual(spec.choose, 2)
        self.assertFalse(Ranking.parse("前30秒装备收益如何"))

    def test_equipment_rank_does_not_confuse_windows_or_event_counts(self):
        from stronghold.battle_delivery import Ranking

        question = ("精锐仇白单人打固定靶，普通回合，种子42，不带装备不开盟约，持续有敌人，能开就开。"
                    "只问S3在前100战斗秒内的每次启动、结束时刻和总覆盖秒数，别算伤害。")
        self.assertIsNone(Ranking.parse(question))
        for suffix in ("战斗秒", "现实秒", "秒", "分钟", "回合", "轮", "波", "次", "发", "次普攻",
                       "次攻击", "帧", "层", "级"):
            with self.subTest(suffix=suffix):
                self.assertIsNone(Ranking.parse(f"比较装备在前100{suffix}的效果"))
        for question in ("全装备逐状态给出前30名",
                         "前100战斗秒的全装备伤害，列前30",
                         "不带其他装备，逐领袖列前30的装备组合",
                         "两件装备排行前十",
                         "装备组合取TOP10"):
            with self.subTest(question=question):
                self.assertIsNotNone(Ranking.parse(question))
        self.assertEqual(Ranking.parse("前100战斗秒的全装备伤害，列前30").top,30)
        self.assertEqual(Ranking.parse("装备排行前二十五名").top,25)
        self.assertEqual(Ranking.parse("装备排行前十五名").top,15)
        self.assertIsNone(Ranking.parse("装备前二十五回合的效果"))
