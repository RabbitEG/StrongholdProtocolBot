"""Per-hit stages checked against pinned engine formulas and hand calculations."""

import unittest

from stronghold.static_hits import calculate, checked_cases, NAME


def damage(result):
    return result["cases"][0]["rows"][0][2]


class HitMitigationTest(unittest.TestCase):
    def test_logos_post_scale_flat_and_same_hit_res_cut(self):
        # Pinned engine op-logos T2 and test/content/op_logos.test.js:
        # first hit applies RES -10 and +165 before the arts mitigation.
        for scale in (0.5, 1, 1.5):
            with self.subTest(scale=scale):
                result = calculate(
                    resistance=50,
                    cases=[
                        dict(
                            label="逻各斯S2",
                            kind="arts",
                            attack=1000,
                            scale=scale,
                            target_flat_reduction=10,
                            pre_mitigation_flat=165,
                        )
                    ],
                )
                self.assertEqual(damage(result), (1000 * scale + 165) * 0.6)
                row = result["cases"][0]
                self.assertEqual(row["raw_after_pre_mitigation_flat"], 1000 * scale + 165)
                self.assertEqual(
                    row["mitigation_by_target"]["指定目标"],
                    {"base": 50, "after_target_reduction": 40, "after_attacker_penetration": 40},
                )
        # final_flat is panel addition, so it must not be conflated with +165 after scale.
        panel_add = calculate(
            resistance=50,
            cases=[
                dict(label="错位对照", kind="arts", attack=1000, scale=0.5, ignore_flat=10, final_flat=165)
            ],
        )
        self.assertEqual(damage(panel_add), 349.5)

    def test_defense_reduction_is_separate_from_attacker_penetration(self):
        # Engine units.js target stats: (1200 - 160) * .75 = 780.
        # Engine mitigate: max(0,780 - 100) * .5 = 340; dealt 1000 - 340.
        result = calculate(
            defense=1200,
            cases=[
                dict(
                    label="受减防目标",
                    kind="physical",
                    attack=1000,
                    target_flat_reduction=160,
                    target_pct_reduction=25,
                    ignore_flat=100,
                    ignore_pct=50,
                )
            ],
        )
        self.assertEqual(damage(result), 660)
        self.assertEqual(
            result["cases"][0]["mitigation_by_target"]["指定目标"],
            {"base": 1200, "after_target_reduction": 780, "after_attacker_penetration": 340},
        )
        wrong = calculate(
            defense=1200,
            cases=[
                dict(label="误合并减防穿透", kind="physical", attack=1000, ignore_flat=260, ignore_pct=75)
            ],
        )
        self.assertNotEqual(damage(wrong), damage(result))

    def test_arts_mixed_stages_and_floor(self):
        r = calculate(
            resistance=50,
            cases=[
                dict(
                    label="混合效果",
                    kind="arts",
                    attack=1000,
                    scale=0.5,
                    target_flat_reduction=10,
                    target_pct_reduction=25,
                    ignore_flat=5,
                    ignore_pct=20,
                    pre_mitigation_flat=165,
                )
            ],
        )
        self.assertEqual(damage(r), 532)
        self.assertEqual(r["cases"][0]["mitigation_by_target"]["指定目标"]["after_attacker_penetration"], 20)
        r = calculate(
            defense=10000,
            cases=[dict(label="保底", kind="physical", attack=1000, scale=0.5, pre_mitigation_flat=100)],
        )
        self.assertEqual(damage(r), 30)

    def test_cap_scan_checks_extra_value_at_each_layer(self):
        r = calculate(
            max_x=3,
            points=[0, 1, 3],
            defense=0,
            cases=[
                dict(label="限伤", kind="physical", attack=299800, attack_step=50, pre_mitigation_flat=165)
            ],
        )
        self.assertEqual(
            r["cases"][0]["samples_x_after_pre_mitigation_flat"], [[0, 299965], [1, 300015], [3, 300115]]
        )
        self.assertEqual(r["cases"][0]["rows"][0][1:], [1, 299965, 300015])
        self.assertEqual(r["cases"][0]["raw_after_pre_mitigation_flat_end"], 300115)

    def test_old_identity_and_validation(self):
        r = calculate(
            defense=100,
            cases=[
                dict(label="老结果", kind="physical", attack=1000),
                dict(
                    label="显式零",
                    kind="physical",
                    attack=1000,
                    target_flat_reduction=0,
                    target_pct_reduction=0,
                    pre_mitigation_flat=0,
                ),
            ],
        )
        self.assertEqual(r["cases"][0]["calculation_inputs"], r["cases"][1]["calculation_inputs"])
        self.assertEqual(len(checked_cases("hit", NAME, r, set())), 1)
        for case in (
            dict(kind="panel", target_flat_reduction=1),
            dict(kind="true", target_pct_reduction=1),
            dict(kind="panel", pre_mitigation_flat=1),
            dict(kind="arts", target_pct_reduction=101),
        ):
            with self.subTest(case=case), self.assertRaises(ValueError):
                calculate(defense=100, resistance=30, cases=[dict(label="非法", attack=1000, **case)])
        with self.assertRaises(ValueError):
            calculate(
                resistance=300,
                cases=[dict(label="异常法抗", kind="arts", attack=1000, target_flat_reduction=10)],
            )


if __name__ == "__main__":
    unittest.main()
