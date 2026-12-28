"""Explicit conditions must be present in the same observation."""
import unittest

from stronghold.battle_inputs import BattleInputs


def battle():
    return dict(target_kind="fixed", targets={"fixed":{"stats":{"def":1000,"res":45}}},
                clock={"speed":1.5, "real_s":100, "battle_s":150}, window_s=150, seeds=[42,43],
                layer_names={"a":"奥术", "s":"叙拉古"},
                plans=[dict(points=[dict(bonds={"a":{"count":3,"active":True,"layers":200},
                                               "s":{"count":6,"active":True,"layers":400}})])])


class BattleInputTests(unittest.TestCase):
    def test_explicit_headcounts_match_both_word_orders_but_not_limits_or_purchases(self):
        from stronghold.question_edits import MemberCount, member_counts
        for text in ("三名叙拉古", "有3人叙拉古", "场上有3位叙拉古干员", "叙拉古一共三名",
                     "换成三人叙拉古", "现在有3位叙拉古", "现有三名叙拉古", "叙拉古人数为3人",
                     "叙拉古改成3人", "叙拉古改为3名", "叙拉古换成3位"):
            self.assertEqual(member_counts(text), {"叙拉古":MemberCount(3,True)}, text)
            got = BattleInputs.parse(text, previous_question="六叙400层，固定靶打150秒", followup=True)
            self.assertEqual(got.layers, {"叙拉古":(400,3)}, text)
            self.assertTrue(got.members["叙拉古"].exact)
        for text in ("三维图", "至少有两名叙拉古", "再买两位叙拉古", "替下三名叙拉古",
                     "拆除两名叙拉古", "第三名叙拉古", "换掉一名谢拉格", "维多利亚两名额",
                     "叙拉古两人以上", "队里有两名叙拉古以上", "谢拉格三人以下",
                     "尚缺两位维多利亚", "别改成两名叙拉古", "谢拉格第二名", "原先只有三名谢拉格",
                     "之前有两名谢拉格", "不要只有两名谢拉格"):
            self.assertFalse(member_counts(text),text)
        self.assertEqual(member_counts("三叙"), {"叙拉古":MemberCount(3,False)})
        self.assertEqual(member_counts("场上有3位叙拉古和两名谢拉格"),
                         {"叙拉古":MemberCount(3,True), "谢拉格":MemberCount(2,True)})

    def test_tier_followup_keeps_level_and_honors_explicit_headcount(self):
        first = "六叙拉古400层，固定靶打150秒"
        tier = BattleInputs.parse("那改成三叙，层数不变呢？", previous_question=first, followup=True)
        exact = BattleInputs.parse("叙拉古改成三人", previous_question=first, followup=True)
        self.assertEqual(tier.layers, {"叙拉古": (400, 3)})
        self.assertTrue(tier.gap(battle()))
        extra = dict(battle(), complete=True)
        extra["plans"][0]["points"][0]["bonds"]["s"]["count"] = 4
        self.assertFalse(tier.gap(extra))
        self.assertFalse(tier.measurement_note([extra]))
        self.assertTrue(exact.gap(extra))
        self.assertIn("实测为 4 人", exact.measurement_note([extra]))
        for q in ("不改成三叙", "只改层数，400叙", "继续六叙"):
            self.assertEqual(BattleInputs.parse(q, previous_question=first, followup=True).layers,
                             {"叙拉古": (400, 6)})

    def test_resets_use_only_named_destinations_and_preserve_unrelated_inputs(self):
        base = "六叙拉古400层，谢拉格90层，维多利亚80层，三奥术200层，固定靶法抗45"
        for question in ("副约按默认，改成700叙", "那700叙呢？副约层数不用之前的。"):
            result = BattleInputs.parse(question, previous_question=base + "，转谢还是转维？", followup=True)
            self.assertEqual(result.layers, {"叙拉古": (700, 6), "奥术": (200, 3)})
            self.assertEqual(result.resistance, 45)
        item = BattleInputs.parse("谢拉格层数恢复默认，其他不变", previous_question=base, followup=True)
        self.assertEqual(item.layers, {"叙拉古": (400, 6), "奥术": (200, 3), "维多利亚": (80, None)})
        self.assertEqual(BattleInputs.parse("副约按默认", previous_question=base, followup=True).layers,
                         BattleInputs.parse(base).layers)

    def test_increment_preserves_other_conditions_and_does_not_turn_a_rate_into_a_total(self):
        first = "六叙400层，三奥术200层，固定靶防御1000法抗45，打90秒"
        for q, level in (("少叠70叙呢", 330), ("叙拉古再加70层", 470), ("不再叠70叙", 400),
                         ("改成70叙", 70), ("少叠400叙", 0)):
            item = BattleInputs.parse(q, previous_question=first, followup=True)
            self.assertEqual(item.layers, {"叙拉古": (level, 6), "奥术": (200, 3)}, q)
            self.assertEqual((item.defense, item.resistance, item.time), (1000, 45, (90, False)))
        for q in ("少叠450叙", "每回合再叠70叙"):
            self.assertEqual(BattleInputs.parse(q, previous_question=first, followup=True).layers,
                             {"奥术": (200, 3)})
        self.assertFalse(BattleInputs.parse("少叠70叙", previous_question=first).layers)

    def test_followup_shorthand_updates_level_only(self):
        previous = "六叙拉古400层，固定靶防御1000法抗45"
        for q in ("那700叙呢？", "那叙700呢？", "换成700层叙，其他不变", "叙拉古 700 吧"):
            item = BattleInputs.parse(q, previous_question=previous, followup=True)
            self.assertEqual(item.layers, {"叙拉古": (700, 6)}, q)
            self.assertTrue(item.gap(battle()), q)
            right = battle()
            right["plans"][0]["points"][0]["bonds"]["s"]["layers"] = 700
            self.assertFalse(item.gap(right), q)
        for q in ("六叙三谢", "S2700叙", "700维度", "400.75叙", "60维和80维"):
            self.assertFalse(BattleInputs.parse(q).layers, q)

    def test_note_reports_only_known_scalars_absent_from_every_completed_run(self):
        item = BattleInputs.parse("固定靶防御1000、法抗55，打满90现实秒")
        one = dict(battle(), complete=True)
        other = dict(battle(), complete=True)
        other["clock"]["real_s"] = 90
        other["targets"]["fixed"]["stats"]["res"] = 55
        note = item.measurement_note([one,dict(other,complete=False)])
        self.assertIn("90 现实秒", note)
        self.assertIn("100 现实秒", note)
        self.assertIn("法抗 55",note)
        self.assertNotIn("防御",note)
        self.assertFalse(item.measurement_note([one,other]))
        self.assertFalse(item.measurement_note([dict(one,clock={},targets={})]))
        self.assertFalse(item.measurement_note([]))

    def test_explicit_single_window_and_multi_window_are_distinct(self):
        for q in (
            "克莱门莎S3对固定靶，战斗时长为90秒，防御800，计算累计伤害",
            "克莱门莎S3对固定靶，持续战斗90秒，计算累计伤害",
            "克莱门莎S3对固定靶，作战时间设为90秒",
            "技能30秒开，战斗时长为90秒",
        ):
            with self.subTest(q=q):
                item = BattleInputs.parse(q)
                self.assertEqual(item.time, (90, False))
                wrong = battle()
                wrong["window_s"] = 160
                self.assertIn("90 战斗秒", item.gap(wrong))
        for q in (
            "持续战斗90/120秒", "战斗时长为60、90、120秒",
            "分别打60秒和90秒", "分别战斗60秒与90秒",
            "比较90秒和120秒的作战结果",
        ):
            with self.subTest(q=q):
                self.assertIsNone(BattleInputs.parse(q).time)
        self.assertEqual(BattleInputs.parse("种子42，60战斗秒，杂兵每批可打5秒").time, (60, False))
        self.assertEqual(BattleInputs.parse("技能持续30秒，战斗90秒").time, (90, False))
        self.assertIsNone(BattleInputs.parse("技能持续30秒，冷却50秒").time)

    def test_dummy_rank_change_is_not_an_actual_leader(self):
        root = "普通固定靶，1200防御，法抗35，打90战斗秒"
        for q in ("其余不变，换成领袖固定靶", "改为BOSS级固定靶", "换成领袖靶"):
            result = BattleInputs.parse(q, previous_questions=(root,), followup=True)
            self.assertEqual((result.fixed,result.rank,result.defense,result.resistance),
                             (True,"BOSS",1200,35),q)
        for q in ("不改固定靶，只改法抗为45", "只把法抗改成45"):
            result = BattleInputs.parse(q,previous_questions=(root,),followup=True)
            self.assertEqual((result.fixed,result.rank,result.defense), (True,"NORMAL",1200))
        result = BattleInputs.parse("换成实际领袖",previous_questions=(root,),followup=True)
        self.assertFalse(result.fixed)
        self.assertIsNone(result.rank)
        self.assertIsNone(result.defense)

    def test_multiple_followups_merge_in_chronological_order(self):
        first = "三奥术200层，固定靶防御1200法抗35，打90战斗秒，种子51和52"
        second = "其余不变，法抗改成65"
        third = "其余不变，奥术改成300层"
        item = BattleInputs.parse("其余不变，防御改为1500", followup=True,
                                  previous_questions=(first,second,third))
        self.assertEqual((item.fixed,item.time,item.defense,item.resistance,item.layers,item.seeds),
                         (True,(90,False),1500,65,{"奥术":(300,3)},(51,52)))
        item = BattleInputs.parse("其他不变，时间改成120战斗秒", followup=True,
                                  previous_questions=(first,second,third,"其余不变，防御改为1500"))
        self.assertEqual((item.time,item.defense,item.resistance,item.layers,item.seeds),
                         ((120,False),1500,65,{"奥术":(300,3)},(51,52)))

    def test_parent_chain_reset_and_multiple_levels_persist(self):
        first = "三奥术200层，固定靶防御1200法抗35，打90战斗秒，种子51和52"
        chain = (first, "其他条件不变，测试奥术300/400层和防御1000/2000",
                 "其余不变，法抗改成65")
        item = BattleInputs.parse("其余不变，种子改成67和68", previous_questions=chain, followup=True)
        self.assertNotIn("奥术",item.layers)
        self.assertIsNone(item.defense)
        self.assertEqual((item.resistance,item.time,item.seeds),(65,(90,False),(67,68)))
        fixed = BattleInputs.parse("其余不变，奥术改成500层，防御改成1500",
                                   previous_questions=(*chain,"其余不变，种子改成67和68"),followup=True)
        self.assertEqual(fixed.layers, {"奥术":(500,None)})
        self.assertEqual((fixed.defense,fixed.resistance,fixed.seeds),(1500,65,(67,68)))

    def test_new_target_reset_never_resurrects_fixed_target(self):
        chain = ("三奥术200层，固定靶防御1200法抗35，打90战斗秒",
                 "其余不变，换成第15回合的胄", "其余不变，奥术改成300层")
        item = BattleInputs.parse("种子改成12", previous_questions=chain, followup=True)
        self.assertFalse(item.fixed)
        self.assertIsNone(item.defense)
        self.assertIsNone(item.resistance)
        self.assertEqual((item.time,item.layers,item.seeds), ((90,False),{"奥术":(300,3)},(12,)))

    def test_chain_is_ignored_for_independent_question(self):
        chain = ("固定靶防御1200法抗35，打90战斗秒", "其余不变，法抗改成65")
        item = BattleInputs.parse("三奥术500层谁强", previous_questions=chain, followup=False)
        self.assertEqual(item, BattleInputs.parse("三奥术500层谁强"))
        with self.assertRaises(ValueError):
            BattleInputs.parse("其他不变", previous_question=chain[-1], previous_questions=chain, followup=True)

    def test_other_event_times_and_numbers_do_not_replace_window(self):
        chain = ("三奥术200层，打90战斗秒", "法抗改成65")
        for q in ("其他不变，技能在30战斗秒开启", "其他不变，50战斗秒触发效果",
                  "其他不变，装备加100攻击", "其他不变，伤害20万"):
            item = BattleInputs.parse(q, previous_questions=chain, followup=True)
            self.assertEqual(item.time,(90,False),q)

    def test_followup_inherits_unmodified_explicit_conditions(self):
        original = "三奥术200层，固定靶防御力1200、法抗35，打90战斗秒，种子51和52"
        item = BattleInputs.parse("其余条件不变，只把法抗改成65", previous_question=original, followup=True)
        self.assertEqual((item.fixed, item.time, item.defense, item.resistance, item.layers, item.seeds),
                         (True, (90, False), 1200, 65, {"奥术": (200, 3)}, (51, 52)))
        good = battle()
        good["window_s"] = 90
        good["clock"]["real_s"] = 60
        good["seeds"] = [51, 52]
        good["targets"]["fixed"]["stats"] = {"def":1200, "res":65}
        self.assertFalse(item.gap(good))
        for change in ("seconds", "seed", "layers", "defense", "resistance", "target"):
            import copy
            wrong=copy.deepcopy(good)
            if change == "seconds": wrong["window_s"] = 100
            if change == "seed": wrong["seeds"] = [52,53]
            if change == "layers": wrong["plans"][0]["points"][0]["bonds"]["a"]["layers"] = 500
            if change == "defense": wrong["targets"]["fixed"]["stats"]["def"] = 1000
            if change == "resistance": wrong["targets"]["fixed"]["stats"]["res"] = 35
            if change == "target": wrong["target_kind"] = "round15_profile"
            self.assertTrue(item.gap(wrong), change)

    def test_new_question_never_inherits_and_named_overrides(self):
        original = "三奥术200层，固定靶防御1200法抗35，打90战斗秒，种子51和52"
        self.assertEqual(BattleInputs.parse("算火山的输出", previous_question=original, followup=False),
                         BattleInputs.parse("算火山的输出"))
        item = BattleInputs.parse("其他不变，奥术改成300层，防御改为1500，改成120战斗秒",
                                  previous_question=original, followup=True)
        self.assertEqual(item.layers, {"奥术": (300,3)})
        self.assertEqual((item.defense, item.resistance, item.time), (1500,35,(120,False)))
        self.assertEqual(item.seeds, (51,52))
        changed_seeds = BattleInputs.parse("其他不变，种子改成67和68", previous_question=original, followup=True)
        self.assertEqual(changed_seeds.seeds, (67,68))
        changed_layers = BattleInputs.parse("其余不变，奥术改成300", previous_question=original, followup=True)
        self.assertEqual(changed_layers.layers, {"奥术": (300,3)})
        variable_seeds = BattleInputs.parse("其余不变，测试不同种子", previous_question=original, followup=True)
        self.assertEqual(variable_seeds.seeds, ())

    def test_changed_target_and_variable_conditions_do_not_keep_old_values(self):
        original = "三奥术200层，固定靶防御1200法抗35，打90战斗秒，种子51和52"
        item = BattleInputs.parse("其余不变，换成第15回合的胄", previous_question=original, followup=True)
        self.assertFalse(item.fixed)
        self.assertIsNone(item.defense)
        self.assertIsNone(item.resistance)
        self.assertEqual(item.layers, {"奥术": (200,3)})
        leader_result = battle()
        leader_result["target_kind"] = "round15_profile"
        leader_result["window_s"] = 90
        leader_result["seeds"] = [51, 52]
        self.assertFalse(item.gap(leader_result))
        item = BattleInputs.parse("其他条件不变，不打固定靶了", previous_question=original, followup=True)
        self.assertFalse(item.fixed)
        self.assertIsNone(item.defense)
        self.assertIsNone(item.resistance)
        variable = BattleInputs.parse("其余不变，测试不同防御和不同奥术层数",
                                      previous_question=original, followup=True)
        self.assertIsNone(variable.defense)
        self.assertNotIn("奥术", variable.layers)
        self.assertEqual(variable.resistance,35)
        for q in ("其他不变，改测奥术300/400层", "其他不变，改测300/400层奥术",
                  "其他不变，奥术300、400层"):
            item = BattleInputs.parse(q, previous_question=original, followup=True)
            self.assertNotIn("奥术", item.layers, q)
            self.assertEqual((item.defense,item.resistance,item.time), (1200,35,(90,False)))
        item = BattleInputs.parse("其他不变，分别测试防御1000/2000和法抗35/65，打90/120战斗秒",
                                  previous_question=original, followup=True)
        self.assertIsNone(item.defense)
        self.assertIsNone(item.resistance)
        self.assertIsNone(item.time)
        self.assertEqual(item.layers, {"奥术":(200,3)})

    def test_match_actual_values_and_report_wrong_ones(self):
        valid = ["六叙400层，三奥术200层，防御1000，法术抗性45的固定靶打150战斗秒",
                 "150战斗秒、种子42和43", "打100现实秒，1000防45法抗固定靶",
                 "打固定靶150秒，种子42到43", "三奥术200层时，逻各斯S1和S3打固定靶150秒"]
        invalid = ["三奥术500层", "500层叙拉古", "六叙300层", "三奥术200层，六叙300层",
                   "固定靶防御力2000", "打零防零抗的训练靶", "固定目标法抗0", "固定靶1200防45抗",
                   "打150现实秒", "打100战斗秒", "打固定靶100秒", "种子42到45", "种子44和45"]
        for q in valid:
            self.assertFalse(BattleInputs.parse(q).gap(battle()), q)
        for q in invalid:
            self.assertTrue(BattleInputs.parse(q).gap(battle()), q)

    def test_do_not_turn_an_alternative_into_a_fixed_requirement(self):
        for question in ["克莱门莎追精锐还是40层灵巧？", "选普通吃40层灵巧还是精锐没覆盖",
                         "六叙300/400/500层谁赢", "奥术0、250、500层三档，谁更高",
                         "技能持续30秒，冷却50秒", "技能持续30战斗秒，打150战斗秒",
                         "攻击后防御降低20%，敌人法抗降低15", "非固定靶，试试两个领袖",
                         "开局30秒不能攻击，比较后面输出", "400层叙拉古时，奥术多少层能反超",
                         "从60战斗秒到180战斗秒每20秒取一个点", "固定靶0/500/1000防"]:
            self.assertFalse(BattleInputs.parse(question).gap(battle()), question)

    def test_mixed_condition_rows_and_inactive_bond(self):
        request = BattleInputs.parse("六叙400层，三奥术200层，一共150战斗秒")
        result = battle()
        point = result["plans"][0]["points"][0]
        point["bonds"]["a"]["active"] = False
        self.assertTrue(request.gap(result))
        other = battle()["plans"][0]["points"][0]
        other["bonds"]["s"]["layers"] = 200
        result["plans"][0]["points"].append(other)
        self.assertTrue(request.gap(result))
        result["plans"][0]["points"].append(battle()["plans"][0]["points"][0])
        self.assertFalse(request.gap(result))
        result["plans"].append({"points":[other]})
        self.assertTrue(request.gap(result))

    def test_training_target_is_required(self):
        result = battle()
        result["target_kind"] = "round15_profile"
        self.assertTrue(BattleInputs.parse("打固定靶").gap(result))

    def test_rank_and_clock_are_independent(self):
        from stronghold.battle_clock import clock_for, clock_label
        result = battle()
        result["clock"] = clock_for({"time_s":150, "boss_round":True})
        result["targets"]["fixed"]["rank"] = "NORMAL"
        self.assertFalse(BattleInputs.parse("普通固定靶，100现实秒").gap(result))
        self.assertTrue(BattleInputs.parse("领袖固定靶，100现实秒").gap(result))
        self.assertIn("普通敌人固定靶", clock_label(result))
        self.assertIn("20 帧", clock_label(result))
        result["targets"]["fixed"]["rank"] = "BOSS"
        self.assertFalse(BattleInputs.parse("固定领袖靶，100现实秒").gap(result))
        self.assertTrue(BattleInputs.parse("普通靶，100现实秒").gap(result))
        self.assertIn("领袖固定靶", clock_label(result))

    def test_add_exposure_does_not_override_the_clock_or_seed(self):
        request = BattleInputs.parse("种子42，60战斗秒，杂兵每批可打5秒")
        self.assertEqual(request.seeds, (42,))
        self.assertEqual(request.time, (60, False))

    def test_alternatives_and_compact_numerals(self):
        self.assertEqual(BattleInputs.parse("比较300层叙拉古和200层乌萨斯").layers, {})
        self.assertEqual(BattleInputs.parse("六叙400层对比转谢和转维").layers, {"叙拉古":(400,6)})
        for q in ("固定靶防御1,200法抗35", "打1,200防35抗固定靶", "固定靶防御力1200，法抗35",
                  "三奥术200层，固定靶防御力1,200、法抗35，90战斗秒，种子51和52"):
            inputs = BattleInputs.parse(q)
            self.assertEqual((inputs.defense, inputs.resistance), (1200,35), q)
        self.assertEqual(BattleInputs.parse("固定靶法抗-10").resistance, -10)
        self.assertFalse(BattleInputs.parse("三奥术200层，六叙400层").gap(battle()))
