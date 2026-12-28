"""Evidence checks for simulation sample and randomness claims."""
import copy
import unittest

from stronghold.sample_claims import conflict


def battle(seeds=(42,), *, label="A", defense=800, x=300, complete=True):
    return {
        "complete": complete, "model": "L1", "metric": "leader_damage", "window_s": 120,
        "seeds": list(seeds), "targets": {"fixed": {"def": defense}},
        "plans": [{"label": label, "focus": ["C"], "roster": [{"uid": "C", "skillIndex": 2}],
                   "placements": {"fixed": {"C": [10, 5, "RIGHT"]}},
                   "points": [{"x": x, "bonds": {"egirShip": {"layers": x}},
                               "complete": True, "fights": [{"target": "fixed", "warnings": [],
                               "seed_values": [100] * len(seeds)}]}]}],
    }


class SampleClaimsTests(unittest.TestCase):
    def test_one_seed_cannot_prove_random_behavior(self):
        result = battle()
        for statement in ("种子42单场；单场无随机波动，样本仅1场。", "结果没有随机性。",
                          "不同种子均稳定反超。", "随机波动范围为±5%。", "标准差为3。"):
            with self.subTest(statement=statement):
                self.assertTrue(conflict(statement, [result]))

    def test_unproven_and_hypothetical_statements_are_not_blocked(self):
        for statement in ("本次只跑一次，无法判断随机波动。", "尚不能证明没有随机波动。",
                          "假设没有随机性，可得到解析结果。", "如采用100个种子可验证。",
                          "零防御时由公式确定，没有计算仿真。", "实际结果种子42，单场。"):
            with self.subTest(statement=statement):
                self.assertFalse(conflict(statement, [battle()]))

    def test_unsupported_repetitions_are_rejected(self):
        for statement in ("每组测试100次仿真。", "使用100个不同种子。", "样本量为100。",
                          "各方案运行5个随机种子。"):
            with self.subTest(statement=statement):
                self.assertTrue(conflict(statement, [battle()]))
        self.assertFalse(conflict("使用1个随机种子。", [battle()]))
        self.assertFalse(conflict("本次有100场不同配置。", [battle()]))

    def test_multiple_scenarios_are_not_repeated_trials(self):
        first = battle(label="A")
        second = battle(label="B", defense=1200)
        second["plans"][0]["roster"][0]["skillIndex"] = 0
        self.assertTrue(conflict("每组运行2个随机种子。", [first, second]))
        self.assertTrue(conflict("没有随机性。", [first, second]))

    def test_same_scene_different_seeds_can_be_combined(self):
        first, second = battle((7,)), battle((8,))
        self.assertFalse(conflict("每组使用2个随机种子。", [first, second]))
        self.assertTrue(conflict("每组使用3个随机种子。", [first, second]))
        self.assertFalse(conflict("随机波动范围为±3%。", [first, second]))

    def test_same_seed_repeated_is_not_independent(self):
        self.assertTrue(conflict("每组使用2个随机种子。", [battle(), battle()]))
        self.assertTrue(conflict("没有随机波动。", [battle(), battle()]))

    def test_seed_identifier_requires_an_observed_run(self):
        self.assertTrue(conflict("种子43单场。", [battle()]))
        self.assertFalse(conflict("种子42单场。", [battle()]))
        self.assertFalse(conflict("假设种子43单场可能反超。", [battle()]))
        self.assertFalse(conflict("种子42/43分别计算。", [battle(), battle((43,))]))

    def test_bad_or_partial_data_does_not_become_evidence(self):
        self.assertFalse(conflict("没有随机性。", []))
        failed = battle(complete=False)
        self.assertFalse(conflict("没有随机性。", [failed]))
        failed["_partial_verified"] = True
        self.assertTrue(conflict("没有随机性。", [failed]))
        failed["plans"][0]["points"][0]["fights"][0]["warnings"] = ["错误"]
        self.assertFalse(conflict("没有随机性。", [failed]))

    def test_seed_values_must_cover_every_seed(self):
        result = battle((7, 8))
        result["plans"][0]["points"][0]["fights"][0]["seed_values"] = [100]
        self.assertFalse(conflict("没有随机性。", [result]))
        self.assertTrue(conflict("没有随机性。", [result, battle()]))

    def test_changed_rules_do_not_combine(self):
        first = battle()
        second = copy.deepcopy(first)
        second["seeds"] = [43]
        second["rules"] = {"disable_bonds": True}
        self.assertTrue(conflict("每组使用2个随机种子。", [first, second]))


if __name__ == "__main__":
    unittest.main()
