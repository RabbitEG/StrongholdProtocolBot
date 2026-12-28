import unittest

from stronghold.conversion_analysis import (
    ConversionTrials, boundary_text, compare_secondary_conversion, requested_conversion_layers,
)
from stronghold.report_components import build_components
from stronghold.question_edits import revised_question


class ConversionAnalysisTests(unittest.TestCase):
    def test_ratio_trials_require_the_actual_share_and_equipment_assumptions(self):
        import json
        q = ("六叙380层，转谢后3谢90层，转维后3维80层且已装备。只比盟约伤害倍率，装备效果抵消，"
             "各段都能吃到。寒冷时打出的基准伤害占一半，哪边高？")
        for follow, share, count in (("",.5,3), ("转完一共只有两名谢拉格，其他不变。全程寒冷还能追平吗？",1,2)):
            trials = ConversionTrials(follow or q, (q,) if follow else ())
            args = json.loads(trials.bind("{}"))
            self.assertEqual([args[k] for k in ("primary_layers","kjerag_layers","victoria_layers")],[380,90,80])
            self.assertEqual((args["cold_damage_share"],args["kjerag_members"]),(share,count))
            self.assertEqual(args["victoria_output_multiplier"],1)
            for edit in (dict(cold_damage_share=.25), dict(cold_damage_share=None),
                         dict(victoria_output_multiplier=None),dict(victoria_output_multiplier=1.15),
                         dict(eligible_damage_share=.4),dict(victoria_equipped=False),dict(kjerag_member=False)):
                result = compare_secondary_conversion(**dict(args,**edit))
                self.assertFalse(trials.observe(result),edit)
                self.assertTrue(trials.note())
            primary = compare_secondary_conversion(**args)
            self.assertTrue(trials.observe(primary))
            self.assertFalse(trials.note())
            self.assertNotIn("worked_examples", primary)
            self.assertEqual(json.loads(trials.bind('{"cold_damage_share":0.1}'))["cold_damage_share"],.1)

    def test_ratio_correction_never_equates_time_or_hits_to_damage(self):
        q = "六叙300层，3谢70层，3维90层，转谢还是转维？只比盟约倍率，寒冷期间的基准伤害占六成。"
        for text, expected in (("",.6), ("寒冷期间的基准伤害改成42.5%，其余不变",.425),
                               ("全程都不冷呢？",0), ("全程冻结呢？",1),
                               ("改成寒冷时间占七成",None), ("寒冷时命中次数占四成呢？",None),
                               ("寒冷期间基准伤害占比未知",None), ("改成三成和五成各算一次",None)):
            trial = ConversionTrials(text or q, (q,) if text else ())
            self.assertEqual(trial.conditions.get("cold_damage_share"),expected,text)
        for text in ("新问题，改成三成呢？", "转谢和转维打领袖的整场伤害谁高？", "改成装备加攻也算进去"):
            self.assertFalse(ConversionTrials(text,(q,)).conditions, text)

    def test_conversion_chart_and_margin_use_the_supplied_damage_share(self):
        from stronghold.report_data import capture_charts,record_calculation
        for share, count, margin in ((.5,3,"8.00%"), (1,2,"89.00%"), (.64,3,"持平")):
            result=compare_secondary_conversion(primary_layers=380,kjerag_layers=90,victoria_layers=80,
                                                kjerag_members=count,victoria_output_multiplier=1,cold_damage_share=share)
            table=build_components("compare_secondary_conversion",result)[0]
            self.assertIn(margin,table["note"])
            with capture_charts() as charts:
                record_calculation("compare_secondary_conversion",result)
                self.assertIn("伤害占比",charts[0].x_label)
                self.assertNotIn("覆盖率",charts[0].x_label)
            self.assertIn(margin,boundary_text(result))

    def test_short_roster_corrections_and_new_topics(self):
        q = "六叙380层，转谢后3谢90层，转维后3维80层且已装备。只比盟约倍率，寒冷期间的基准伤害占一半。"
        for suffix in ("只有2谢，装备不变。","谢拉格只有两人，维还是80层。","转完只剩两名谢拉格，维仍是80层。"):
            args = ConversionTrials(suffix,(q,)).arguments()
            self.assertEqual((args["kjerag_members"],args["kjerag_layers"],args["victoria_layers"]),(2,90,80))
        for other in ("改成商店三本刷谁？","主C没加入谢拉格","两边改成主C都不是盟约成员",
                      "改成不同的阵容，3维80层重新跑整场"):
            self.assertFalse(ConversionTrials(other,(q,)).conditions)
        for ambiguous in ("如果不是全程寒冷呢？","改成30%的时间是寒冷","寒冷期间基准伤害占比未知",
                          "寒冷期间伤害占比三成和六成","改成命中次数占七成"):
            trial = ConversionTrials(ambiguous,(q,))
            self.assertNotIn("cold_damage_share",trial.conditions)
            if trial.conditions:
                self.assertFalse(trial.observe(compare_secondary_conversion(
                    primary_layers=380,kjerag_layers=90,victoria_layers=80,
                    cold_damage_share=.5,victoria_output_multiplier=1)))
        self.assertEqual(ConversionTrials("改成六成呢？",(q,)).arguments()["cold_damage_share"],.6)
        self.assertEqual(ConversionTrials("现在可受益伤害只有60%",(q,)).arguments()["eligible_damage_share"],.6)

    def test_multi_point_prompts_do_not_lock_one_ratio_or_roster(self):
        q = "六叙380层，转谢后3谢90层，转维后3维80层。纯倍率，寒冷期间基准伤害占五成，哪边高？"
        for text in ("已知两名谢拉格和三名谢拉格，哪种更好？","改为三成和五成各算一次",
                     "谢拉格两人和四人呢？","如果寒冷基准伤害占比在40%到60%之间呢？"):
            trials = ConversionTrials(text,(q,))
            self.assertFalse(trials.conditions, text)
            self.assertEqual(trials.bind("{}"),"{}")
        for text in ("寒冷期间基准伤害占比120%","寒冷时基准伤害占-30%"):
            self.assertNotIn("cold_damage_share", ConversionTrials(text,(q,)).conditions,text)

    def test_members_before_a_full_name_preserve_layers_and_validate_new_total(self):
        question = "六叙380层，转谢后3谢90层，转维后3维80层。寒冷按基准伤害的一半。"
        before = compare_secondary_conversion(primary_layers=380, kjerag_layers=90, victoria_layers=80)
        after = compare_secondary_conversion(primary_layers=380, kjerag_layers=90, victoria_layers=80,
                                             kjerag_members=2)
        for text in ("转完一共只有两名谢拉格，其他条件不变。", "谢拉格只剩2位。",
                     "改为两人谢拉格，其他层数照旧。", "谢拉格人数从三人改成两名。",
                     "那场上有两位谢拉格干员呢？"):
            with self.subTest(text=text):
                trial = ConversionTrials(text, (question,))
                self.assertEqual(trial.requested, {"叙拉古":380, "谢拉格":90, "维多利亚":80})
                self.assertFalse(trial.observe(before))
                self.assertIn("谢拉格 2 人", trial.note())
                self.assertTrue(trial.observe(after))
                self.assertEqual(trial.note(), "")
        for text in ("两名谢拉格还是三名谢拉格？", "谢拉格两人还是四人？", "谢拉格2名和4名各算一次"):
            self.assertNotIn("谢拉格", ConversionTrials(text, (question,)).members)

    def test_count_change_keeps_layers_and_distinguishes_exact_count_from_tier(self):
        first = "六叙400层，谢拉格90层，维多利亚80层。"
        def result(n):
            return compare_secondary_conversion(primary_layers=400, kjerag_members=n,
                                                kjerag_layers=90, victoria_layers=80)
        trials = ConversionTrials("谢拉格只有两人呢？", (first,))
        self.assertEqual(trials.requested, requested_conversion_layers(first))
        self.assertFalse(trials.observe(result(3)))
        self.assertIn("谢拉格 2 人", trials.note())
        self.assertTrue(trials.observe(result(2)))
        self.assertFalse(ConversionTrials("谢拉格恰好三人", (first,)).observe(result(4)))
        self.assertTrue(ConversionTrials("三谢，层数不变。", (first,)).observe(result(4)))
        self.assertFalse(ConversionTrials("三谢，层数不变。", (first,)).observe(result(6)))
        self.assertNotIn("谢拉格", ConversionTrials("三谢还是六谢", (first, "六谢")).members)
        self.assertFalse(ConversionTrials("画个三维图，层数怎么变？").members)

    def test_shared_level_is_replaced_for_one_route_or_both(self):
        first = "六叙400层，双方副约各90层，叙转谢还是转维？"
        expected = {"叙拉古": 400, "谢拉格": 90, "维多利亚": 90}
        self.assertEqual(requested_conversion_layers(first), expected)
        self.assertEqual(requested_conversion_layers("那700叙呢", (first,)), dict(expected, 叙拉古=700))
        self.assertEqual(requested_conversion_layers("只把维多利亚改成80层，其他不变", (first,)),
                         dict(expected, 维多利亚=80))
        self.assertEqual(requested_conversion_layers("两边副约改成80层，主约不动", (first,)),
                         dict(expected, 谢拉格=80, 维多利亚=80))
        for q in ("副盟约分别按60层、90层", "副约各按60层和90层", "副约每回合各加10层", "不要副约各80层"):
            self.assertFalse(requested_conversion_layers(q), q)

    def test_reset_secondary_levels_keeps_explicit_primary_and_new_values(self):
        first = "六叙拉古400层，谢拉格90层，维多利亚80层，转谢还是转维？"
        for q in ("那700叙呢？副约层数不用之前的，按常用示例算。", "副盟约恢复默认，改成700叙"):
            trials = ConversionTrials(q, (first,))
            self.assertEqual(trials.requested, {"叙拉古": 700})
            self.assertFalse(trials.observe(compare_secondary_conversion(primary_layers=400)))
            self.assertTrue(trials.observe(compare_secondary_conversion(primary_layers=700)))
        self.assertEqual(requested_conversion_layers("维多利亚改为120层，谢拉格层数不用之前的。", (first,)),
                         {"叙拉古": 400, "维多利亚": 120})
        self.assertEqual(requested_conversion_layers("不要重置副约层数，改成700叙", (first,)),
                         {"叙拉古": 700, "谢拉格": 90, "维多利亚": 80})

    def test_followup_uses_the_same_player_inputs_as_a_linked_or_revised_task(self):
        from stronghold.question_edits import linked_question, linked_snapshot
        first = "六叙拉古400层，谢拉格90层，维多利亚80层，比较转职。"
        snapshot = linked_snapshot(first, "默认按100层谢", "初算考虑了60层维")
        expected = {"叙拉古": 700, "谢拉格": 90, "维多利亚": 80}
        q = "那700叙呢？"
        for text, chain in ((q, (first,)), (linked_question(snapshot, q), ()), (revised_question(first, q), ())):
            trials = ConversionTrials(text, chain)
            self.assertEqual(trials.requested, expected)
            self.assertFalse(trials.observe(compare_secondary_conversion(primary_layers=700)))
            self.assertIn("谢拉格 90 层", trials.note())
            self.assertTrue(trials.observe(compare_secondary_conversion(
                primary_layers=700, kjerag_layers=90, victoria_layers=80)))
        self.assertEqual(requested_conversion_layers("那维多利亚改成120层呢", (first, q)),
                         dict(expected, 维多利亚=120))
        for reset in ("上次的数据不用了，换一局。", "300到700叙呢", "改成80维和100维各算一次"):
            self.assertFalse(requested_conversion_layers(reset, (first,)), reset)
        self.assertEqual(requested_conversion_layers("新一局，叙拉古500层", (first,)), {"叙拉古": 500})

    def test_relative_followups_require_one_named_base_and_undo_only_the_latest_change(self):
        first = "六叙拉古400层，谢拉格90层，维多利亚80层。"
        add = "多叠70叙呢"
        self.assertEqual(requested_conversion_layers("再少叠20层维", (first, add)),
                         {"叙拉古": 470, "谢拉格": 90, "维多利亚": 60})
        self.assertEqual(requested_conversion_layers("不加了", (first, add)), requested_conversion_layers(first))
        self.assertEqual(requested_conversion_layers("不减了", (first, add))["叙拉古"], 470)
        self.assertEqual(requested_conversion_layers(revised_question(first, "谢拉格少90层"))["谢拉格"], 0)
        for q in ("再少70叙呢", "再叠70层叙", "叙拉古再加70层"):
            self.assertFalse(requested_conversion_layers(q))
            self.assertFalse(requested_conversion_layers(q, ("六叙300/400层",)))

    def test_numeric_corrections_apply_to_a_unique_literal_in_the_same_task(self):
        from stronghold.question_edits import ambiguous_replacement, question_turns
        base = "六叙拉古400层，三谢100层，三维80层，防御1400，种子4000"
        edit = "刚才说错了，把 400 改成 700"
        self.assertFalse(ambiguous_replacement(base, edit))
        changed = revised_question(base, edit)
        self.assertEqual(requested_conversion_layers(changed), {"叙拉古": 700, "谢拉格": 100, "维多利亚": 80})
        changed = revised_question(changed, "把700改成720，其他不变")
        self.assertEqual(question_turns(changed, ("上道题400层",)), ["上道题400层", base.replace("400层", "720层")])
        self.assertEqual(requested_conversion_layers(revised_question("400叙，100层谢", edit)),
                         {"叙拉古": 700, "谢拉格": 100})
        for q in ("400.5秒", "负数-400", "1400层", "S400", "维多利亚400层，法抗400"):
            self.assertEqual(question_turns(revised_question(q, edit)), [q, edit])
        for q in ("把400改成700吗", "把400层改成700秒", "把400改成700和800"):
            self.assertEqual(question_turns(revised_question(base, q)), [base, q])

    def test_revisions_keep_unmodified_layers_and_never_restore_a_superseded_point(self):
        original = "转职试算，叙拉古400层，谢拉格100层，维多利亚80层。"
        first = revised_question(original, "把维多利亚改成120层，其他不变。")
        second = revised_question(first, "谢拉格改成90层。")
        self.assertEqual(requested_conversion_layers(second), {"叙拉古": 400, "谢拉格": 90, "维多利亚": 120})
        self.assertFalse(requested_conversion_layers(revised_question(first, "维多利亚改成60到100层")))
        trials = ConversionTrials(first)
        self.assertFalse(trials.observe(compare_secondary_conversion(primary_layers=400, victoria_layers=80)))
        self.assertTrue(trials.observe(compare_secondary_conversion(primary_layers=400, victoria_layers=120)))
        for text in ("把维多利亚从80层改成120层，其他不变", "维多利亚80层换成120层",
                     "请把三维由 80 层改为 120 层"):
            changed = revised_question(original, text)
            self.assertEqual(requested_conversion_layers(changed), requested_conversion_layers(first))
            self.assertFalse(ConversionTrials(changed).observe(
                compare_secondary_conversion(primary_layers=400, victoria_layers=80)))

    def test_layer_checks_use_explicit_single_values_only(self):
        self.assertEqual(requested_conversion_layers("那700叙呢？"), {"叙拉古": 700})
        self.assertEqual(requested_conversion_layers("这局六叙，150层谢、60层维，寒冷伤害占50%。"),
                         {"谢拉格": 150, "维多利亚": 60})
        self.assertEqual(requested_conversion_layers("维多利亚改到 85 层，其余不变。"), {"维多利亚": 85})
        for question in ("六叙三谢", "先不用维多利亚60层", "维多利亚改成80%", "维60层和80层",
                         "谢拉格至少90层", "维多利亚改为60到80层", "取消谢拉格60层", "60–80维",
                         "维多利亚60层，比80层怎么样？", "维多利亚60层、90层各算一次", "再叠80层维"):
            with self.subTest(question=question):
                self.assertFalse(requested_conversion_layers(question))

    def test_trial_needs_the_requested_layers_in_one_calculation(self):
        trials = ConversionTrials("谢拉格75层，维多利亚90层，比较一下。")
        self.assertIsNone(trials.observe({"error": "没有计算"}))
        self.assertFalse(trials.note())
        for kwargs in ({"kjerag_layers": 75}, {"victoria_layers": 90}):
            self.assertFalse(trials.observe(compare_secondary_conversion(**kwargs)))
        self.assertIn("没有一组", trials.note())
        self.assertTrue(trials.observe(compare_secondary_conversion(kjerag_layers=75, victoria_layers=90)))
        self.assertFalse(trials.note())
        main = ConversionTrials("那700叙呢")
        self.assertFalse(main.observe(compare_secondary_conversion()))
        self.assertIn("300 层", main.note())
        self.assertTrue(main.observe(compare_secondary_conversion(primary_layers=700)))
        self.assertFalse(main.note())

    def test_preview_matches_named_examples_and_the_separate_ratio_calculation(self):
        result = compare_secondary_conversion(victoria_layers=80, deployment_limit=7)
        preview = boundary_text(result)
        for fact in ("300层", "贝洛内", "64.04%", "荒芜拉普兰德", "72.50%", "重锤", "部署位不足"):
            self.assertIn(fact, preview)
        self.assertNotIn("58.18%", preview)
        del result["worked_examples"]  # Battle warm-up has no example panel.
        preview = boundary_text(result)
        self.assertNotIn("None", preview)
        self.assertNotIn("300层", preview)
        self.assertIn("只比副盟约倍率", preview)
        self.assertIn("58.18%", preview)

    def test_preview_keeps_zero_and_distinguishes_no_crossing(self):
        profile = dict(base_attack=880, damage_type="arts", mitigation_stat=30)
        preview = boundary_text(compare_secondary_conversion(primary_layers=0, hit_profile=profile))
        for fact in ("叙拉古6人0层", "法抗 30", "面板 880", "重锤加攻 15%"):
            self.assertIn(fact, preview)
        self.assertIn("始终更高", boundary_text(compare_secondary_conversion(victoria_layers=220)))
        self.assertIn("所有占比", boundary_text(compare_secondary_conversion(kjerag_member=False, victoria_equipped=False)))
        self.assertIn("都为 0", boundary_text(compare_secondary_conversion(baseline_damage=0)))

    def test_known_coverage_including_zero_uses_damage_not_unconditional_range(self):
        for share, expected in ((0, "125"), (1, "235"), (0.375, "166.25"), (None, "125–235")):
            with self.subTest(share=share):
                result = compare_secondary_conversion(baseline_damage=100, cold_damage_share=share)
                table = build_components("compare_secondary_conversion", result)[0]
                self.assertEqual(table["rows"][1][-1], expected)
                self.assertEqual("占比未知" in table["note"], share is None)
        zero = compare_secondary_conversion(baseline_damage=0, cold_damage_share=.1)
        table = build_components("compare_secondary_conversion", zero)[0]
        self.assertEqual({r[-1] for r in table["rows"]}, {"0"})

    def test_default_conditional_results_and_equipment(self):
        result = compare_secondary_conversion()
        baseline, kjerag, victoria = result["modeled_cases"]
        self.assertEqual(baseline["id"], "no_conversion")
        self.assertEqual(baseline["multiplier"], 1)
        self.assertIsNone(kjerag["multiplier"])
        self.assertEqual(kjerag["bounds"], {"min": 1.25, "max": 2.35})
        self.assertEqual(victoria["multiplier"], 2.05)
        self.assertNotIn("damage", baseline)
        self.assertAlmostEqual(result["crossover"]["cold_damage_share"], 8 / 11)
        self.assertFalse(result["scenario"]["kjerag_cold_wave_active"])
        self.assertEqual(result["equipment"]["victoria"]["wearer_covenants_after_conversion"], ["叙拉古", "维多利亚"])
        self.assertEqual(result["equipment"]["victoria"]["slots_used"], 2)
        self.assertEqual(result["equipment"]["victoria"]["weapon_effect_parameters"]["attack_percent_add"], 15)
        self.assertEqual(result["equipment"]["kjerag"]["weapon_effect_parameters"]["cold_on_damage_nominal_chance_pct"], 12)
        sample = next(row for row in result["sensitivity"]["ice_hit_window"]["examples"] if row["prior_eligible_rolls"] == 7)
        self.assertAlmostEqual(sample["chance_of_cold_at_hit"], 1 - 0.88 ** 7)

    def test_measured_damage_gear_scaling_and_eligible_share(self):
        result = compare_secondary_conversion(
            cold_damage_share=0.8, eligible_damage_share=0.75, baseline_damage=1000,
            victoria_output_multiplier=0.9, kjerag_partner_quality="进阶", victoria_partner_quality="进阶",
            deployment_limit=7,
        )
        baseline, kjerag, victoria = result["modeled_cases"]
        self.assertEqual(baseline["damage"], 1000)
        self.assertEqual(kjerag["damage"], 1847.5)
        self.assertEqual(victoria["damage"], 1608.75)
        self.assertAlmostEqual(result["crossover"]["cold_damage_share"], (1.60875 - 1.1875) / 0.825)
        self.assertEqual(result["equipment"]["victoria"]["weapon_effect_parameters"]["attack_percent_add"], 25)
        self.assertEqual(result["equipment"]["kjerag"]["weapon_effect_parameters"]["cold_on_damage_nominal_chance_pct"], 20)
        sample = next(row for row in result["sensitivity"]["ice_hit_window"]["examples"] if row["prior_eligible_rolls"] == 6)
        self.assertAlmostEqual(sample["chance_of_cold_at_hit"], 0.737856)
        self.assertEqual(result["roster_constraints"]["slots_if_only_carry_overlaps"], {"kjerag": 8, "victoria": 8})
        self.assertEqual(result["roster_constraints"]["fits_if_only_carry_overlaps"], {"kjerag": False, "victoria": False})

    def test_default_worked_examples_and_report_include_hammer_damage(self):
        result = compare_secondary_conversion()
        bellone, lappland = result["worked_examples"]["rows"]
        self.assertEqual(bellone["damage"], {"no_conversion": 5280, "kjerag": 11246.4, "victoria": 11193})
        self.assertEqual(lappland["damage"], {"no_conversion": 1386, "kjerag": 2952.18, "victoria": 3078.075})
        self.assertAlmostEqual(bellone["crossover"]["cold_damage_share"], 0.79080579)
        self.assertAlmostEqual(lappland["crossover"]["cold_damage_share"], 0.88257576)
        report = build_components("compare_secondary_conversion", result)
        self.assertEqual(report[0]["rows"][0], ["贝洛内三技能单次平均伤害", "5,280.0", "11,246.4", "11,193.0", "79.08%"])
        for example in (bellone, lappland):
            at_crossing = next(row for row in example["coverage"]
                               if row["cold_damage_share"] == example["crossover"]["cold_damage_share"])
            self.assertEqual(at_crossing["kjerag_damage"], at_crossing["victoria_damage"])
        self.assertNotIn("2.05 倍", str(report))

    def test_custom_hit_profile_applies_hammer_in_attack_layer_once(self):
        profile = {"base_attack": 1000, "attack_bonus_percent": 100, "damage_type": "physical", "mitigation_stat": 1200}
        result = compare_secondary_conversion(hit_profile=profile, victoria_partner_quality="进阶")
        scenario = result["hit_profile"]
        self.assertEqual(scenario["baseline_attack"], 2000)
        self.assertEqual(scenario["victoria_attack"], 2250)
        self.assertEqual(scenario["victoria_attack_percent_add"], 25)
        no_conversion, _, victoria = result["modeled_cases"]
        self.assertEqual(no_conversion["damage"], 800)
        self.assertEqual(victoria["damage"], 2152.5)

        result = compare_secondary_conversion(hit_profile=profile, victoria_output_multiplier=1.1)
        self.assertEqual(result["modeled_cases"][2]["damage"], 1804)
        self.assertTrue(result["hit_profile"]["victoria_output_multiplier_provided"])
        self.assertNotIn("worked_examples", result)

    def test_threshold_or_equipment_absence_turns_off_bonuses(self):
        result = compare_secondary_conversion(kjerag_members=2, victoria_equipped=False)
        _, kjerag, victoria = result["modeled_cases"]
        self.assertEqual(kjerag["multiplier"], 1)
        self.assertEqual(victoria["multiplier"], 1)
        self.assertEqual(result["crossover"], {"status": "tie_all", "cold_damage_share": None})
        result = compare_secondary_conversion(kjerag_member=False)
        self.assertEqual(result["crossover"]["status"], "victoria_always_higher")
        result = compare_secondary_conversion(victoria_member=False)
        self.assertEqual(result["crossover"]["status"], "kjerag_always_higher")

    def test_scan_and_no_attainable_crossovers(self):
        result = compare_secondary_conversion()
        pairs = {(row["kjerag_layers"], row["victoria_layers"]): row for row in result["sensitivity"]["layers"]}
        self.assertEqual(len(pairs), 4)
        self.assertEqual(pairs[(100, 200)]["status"], "victoria_always_higher")
        self.assertAlmostEqual(pairs[(200, 100)]["cold_damage_share"], 8 / 21)
        p80 = next(row for row in result["sensitivity"]["coverage"] if row["cold_damage_share"] == 0.8)
        self.assertEqual(p80["kjerag_multiplier"], 2.13)
        self.assertEqual(p80["victoria_multiplier"], 2.05)
        edge = compare_secondary_conversion(victoria_layers=140, kjerag_layers=102)
        self.assertEqual(edge["crossover"], {"status": "tie_at_one", "cold_damage_share": 1})

    def test_invalid_numbers_and_types(self):
        for values in (
            {"cold_damage_share": 1.1}, {"kjerag_members": -1}, {"victoria_layers": None},
            {"baseline_damage": float("nan")}, {"victoria_output_multiplier": float("inf")},
            {"victoria_equipped": 1}, {"deployment_limit": 0},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                compare_secondary_conversion(**values)
