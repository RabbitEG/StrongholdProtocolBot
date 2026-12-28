import copy
import unittest

from stronghold.hit_claims import conflict
from stronghold.static_hits import calculate


class HitClaimsTests(unittest.TestCase):
    def test_rounding_cannot_change_the_side_of_an_active_limit(self):
        def hit(amount, enabled=True):
            return calculate(cases=[dict(kind="true", label="追击", attack=amount)],
                             defense=0, hit_limit=enabled)
        for amount in (299999, 299999.9999):
            result = hit(amount)
            for claim in ("判定伤害30万", "实际扣血300,000", "盟约生效时判定伤害恰好30万",
                          "判定伤害300500", "副盟约生效时判定伤害300500"):
                self.assertTrue(conflict([result], claim, "hit"), claim)
            for claim in ("判定伤害约30万", "判定伤害30万左右", "实际扣血不到30万", "判定伤害<300,000"):
                self.assertFalse(conflict([result], claim, "hit"), claim)
        self.assertTrue(conflict([hit(300000)], "追击判定伤害299999。", "hit"))
        self.assertFalse(conflict([hit(300000)], "判定伤害恰好30万，实伤0。", "hit"))
        self.assertFalse(conflict([hit(299999.9999, False)], "判定伤害300000。", "hit"))
        alternative = hit(299999)
        alternative["cases"][0]["rows"].append(["其他目标", 0, None, 310000])
        self.assertTrue(conflict([alternative], "判定伤害30万。", "hit"))
        self.assertFalse(conflict([alternative], "判定伤害31万。", "hit"))

    def test_hit_limit_claim_selects_only_the_matching_measured_state(self):
        cases = [dict(kind="physical", attack=340000, label="普攻")]
        results = [calculate(cases=cases, hit_limit=enabled, defense=40000) for enabled in (True, False)]
        for text in ("开启限伤时实际扣血300000。", "关闭限伤，实伤0。",
                     "限伤开启，普攻判定伤害0。", "关闭限伤扣血0，开启限伤扣血30万。",
                     "开启限伤时实伤300,000，关闭限伤时实伤0。"):
            self.assertTrue(conflict(results, text, "hit"), text)
        for text in ("开启限伤，普攻判定伤害30万，实伤0。关闭限伤实际扣血300,000。",
                     "关闭限伤多扣血300000。", "若换成另一套装备，开启限伤实际扣血100。",
                     "开启限伤时实伤0。实伤45000。", "普攻实际扣血1。"):
            self.assertFalse(conflict(results, text, "hit"), text)
        results.append(calculate(cases=cases, hit_limit=False, defense=60000))
        self.assertFalse(conflict(results, "关闭限伤时普攻实际扣血200000。", "hit"))
        self.assertTrue(conflict(results, "开启限伤时普攻实际扣血200000。", "hit"))

    def setUp(self):
        self.thresholds = calculate(
            max_x=999,
            cases=[
                {"kind": "true", "label": "普通段", "attack": 5000, "attack_step": 50},
                {"kind": "true", "label": "六倍段", "attack": 5000, "attack_step": 50, "scale": 6},
            ],
        )
        self.hit = calculate(
            defense=0,
            cases=[
                {"kind": "physical", "label": "普通段", "attack": 1000},
                {"kind": "physical", "label": "六倍段", "attack": 350000},
            ],
        )
        self.panel = calculate(cases=[{"kind": "panel", "label": "甲", "attack": 1000, "bonus_pct": 20}])

    def test_multi_segment_wrong_and_correct_thresholds(self):
        self.assertTrue(conflict([self.thresholds], "普通段100层触发限伤；六倍段100层触发限伤。", "cap"))
        self.assertFalse(
            conflict([self.thresholds], "普通段999层仍未触发限伤；六倍段900层起触发限伤。", "cap")
        )
        self.assertTrue(conflict([self.thresholds], "普通段999层已经达到限伤。", "cap"))
        self.assertTrue(
            conflict([self.thresholds], "六倍段900层以下都不触发限伤，胄999层仍未触发限伤。", "cap")
        )

    def test_target_specific_differences_and_uncertainty(self):
        self.assertFalse(conflict([self.thresholds], "六倍段械外甲999层依然未触发限伤。", "cap"))
        self.assertTrue(conflict([self.thresholds], "六倍段械外甲900层触发限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "六倍段900层触发限伤。", "cap"))
        self.assertTrue(conflict([self.thresholds], "六倍段胄100层触发限伤。", "cap"))
        # Outside the verified range a negative assertion cannot be disproved.
        self.assertFalse(conflict([self.thresholds], "普通段2000层触发限伤。", "cap"))

    def test_unqualified_earliest_and_approximation(self):
        self.assertTrue(conflict([self.thresholds], "六倍段胄从100层起触发限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "六倍段胄从约899层起触发限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "六倍段胄999层已经触发限伤。", "cap"))
        self.assertTrue(conflict([self.thresholds], "六倍段胄999层还没触发限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "六倍段胄900层以下未触发限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "六倍段胄900层没有超过限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "假设普通段100层触发限伤，仅作示例。", "cap"))

    def test_measured_raw_and_hp_damage_are_distinct(self):
        self.assertFalse(conflict([self.hit], "六倍段限伤判定伤害350000，实伤0。", "hit"))
        self.assertTrue(conflict([self.hit], "六倍段限伤判定伤害0。", "hit"))
        self.assertTrue(conflict([self.hit], "六倍段实际伤害350000。", "hit"))
        self.assertFalse(conflict([self.hit], "普通段判定伤害1000，实际伤害1000。", "hit"))
        self.assertTrue(conflict([self.hit], "普通段实际伤害2000。", "hit"))
        self.assertFalse(conflict([self.hit], "六倍段单段伤害350000。", "hit"))  # ambiguous raw or applied
        self.assertFalse(conflict([self.hit], "六倍段限伤判定伤害350,000。", "hit"))
        self.assertFalse(conflict([self.hit], "普通段实际伤害2000%。", "hit"))

    def test_panel_and_same_label_ambiguity(self):
        self.assertFalse(conflict([self.panel], "甲面板攻击力1200。", "panel"))
        self.assertTrue(conflict([self.panel], "甲面板攻击力1500。", "panel"))
        other = calculate(cases=[{"kind": "panel", "label": "甲", "attack": 1500}])
        self.assertFalse(conflict([self.panel, other], "甲面板攻击力1500。", "panel"))
        self.assertFalse(conflict([self.panel, other], "甲面板攻击力2000。", "panel"))

    def test_not_mix_multiple_labels_or_unmeasured_scenarios(self):
        self.assertFalse(conflict([self.thresholds], "普通段和六倍段分别100层和900层达到限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "另一段100层触发限伤。", "cap"))
        self.assertFalse(conflict([], "普通段100层触发限伤。", "cap"))
        ambiguous = copy.deepcopy(self.thresholds)
        ambiguous["cases"][0]["calculation_inputs"]["parameters"]["attack"] = "300000"
        ambiguous["cases"][0]["rows"] = [["胄/铳/管/械/茧/鳍", 0, None, 300000]]
        self.assertFalse(conflict([self.thresholds, ambiguous], "普通段100层触发限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "普通段没有达到限伤。另一段100层触发限伤。", "cap"))
        self.assertTrue(conflict([self.thresholds], "普通段：\n100层触发限伤。", "cap"))
        self.assertFalse(conflict([self.thresholds], "六倍段胄100,200层都未触发限伤。", "cap"))

    def test_real_scan_sample_threshold_and_nonfirst_statements(self):
        result = calculate(
            max_x=999,
            points=[0, 100, 200, 300],
            defense=1000,
            cases=[
                {
                    "label": "单段物理｜维多利亚3人档｜带装备｜50000面板×2倍率",
                    "kind": "physical",
                    "attack": 50000,
                    "scale": 2,
                    "factor": 1.25,
                    "factor_step": 0.008,
                    "amp": 1,
                }
            ],
        )
        self.assertEqual(result["cases"][0]["rows"][0][1], 223)
        for text in (
            "从结果看300层触发限伤。",
            "在开始计算后300层触发限伤。",
            "从0层开始算时300层触发限伤。",
            "222层未触发限伤。",
            "300层时达到限伤。",
            "300层取消。",
            "300层超过上限。",
            "0、100、200、300层的限伤状态。",
            "0/100/200/300层的限伤状态。",
            "0，100，200，300层未触发限伤。",
            "0,100,200,300层未触发限伤。",
        ):
            with self.subTest(text=text):
                self.assertFalse(conflict([result], text, "cap"))
        for text in (
            "从300层起首次触发限伤。",
            "首次限伤的层数为300层。",
            "300层开始触发限伤。",
            "100层已经触发限伤。",
            "300层未触发限伤。",
        ):
            with self.subTest(text=text):
                self.assertTrue(conflict([result], text, "cap"))
        self.assertFalse(conflict([result], "首次限伤的层数为223层。", "cap"))


if __name__ == "__main__":
    unittest.main()
