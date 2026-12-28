import unittest

from stronghold.equipment_rules import evaluate_equipment


def item(name, quality="基础"):
    return {"name": name, "quality": quality}


class EquipmentRulesTest(unittest.TestCase):
    def test_multi_transfer_defaults_and_real_capacity(self):
        targets = ["维多利亚", "奥术", "莱塔尼亚", "谢拉格"]
        result = evaluate_equipment(wearer="大丑", transfer_covenants=targets, wearer_covenants=["协防干员"])
        self.assertEqual((result["slot_capacity"], result["slots_used"]), (6, 5))
        self.assertEqual(result["equipped"], [item(n) for n in
                         ("变形同构体", "维式重锤", "奥术法阵", "莱塔尼亚小鼓", "谢拉格不融冰")])
        self.assertEqual(result["conversion"]["granted_covenants"], targets)
        self.assertEqual(result["conversion"]["covenants_after_equipping"], ["协防干员", *targets])
        effects = [g["verified_terms"] for g in result["item_effects"]]
        self.assertEqual([effects[1]["attack_percent_add"], effects[2]["resistance_add"],
                          effects[3]["sp_per_defeat_in_range"], effects[4]["cold_on_damage_nominal_chance_pct"]],
                         [15, 20, 2, 12])
        for kwargs, bonds in [({"wearer":"“暴躁铁皮”", "elite":False}, targets), ({"wearer":"锏"}, targets[:2])]:
            with self.assertRaisesRegex(ValueError, "最多"):
                evaluate_equipment(**kwargs, transfer_covenants=bonds)
        mixed = evaluate_equipment(wearer="暴躁铁皮", elite=False, equipped=[item("蛋"), item("战栗维式重锤","进阶")],
                                   transfer_covenants=targets[:3])
        self.assertEqual(mixed["slots_used"], 4)
        self.assertEqual(mixed["item_effects"][1]["verified_terms"]["attack_percent_add"], 35)
        self.assertEqual(evaluate_equipment(wearer="大丑", equipped=result["equipped"][1:])["conversion"]["granted_covenants"], [])

    def test_slot_preview_never_equips_an_overflow(self):
        targets = ["谢拉格", "莱塔尼亚", "奥术", "维多利亚"]
        args = dict(wearer="大丑", elite=False, transfer_covenants=targets)
        result = evaluate_equipment(check_slots=True, **args)
        preview = result["slot_check"]
        self.assertEqual((result["slot_capacity"], preview["needed"], preview["short_by"]), (4, 5, 1))
        self.assertFalse(preview["fits"])
        self.assertEqual([g["partner_for"] for g in preview["items"]], [None, *targets])
        for field in ("equipped", "slots_used", "conversion", "item_effects"):
            self.assertNotIn(field, result)
        with self.assertRaisesRegex(ValueError, "最多"):
            evaluate_equipment(**args)

    def test_slot_preview_respects_existing_pieces_and_partner_grades(self):
        args = dict(wearer="“暴躁铁皮”", check_slots=True, elite=False,
                    equipped=[item("蛋"), item("战栗维式重锤", "进阶"), item("可靠怀表")],
                    transfer_covenants=["维多利亚", "奥术", "奥术"])
        result = evaluate_equipment(**args)
        preview = result["slot_check"]
        self.assertTrue(preview["fits"])
        self.assertEqual((preview["needed"], preview["spare_slots"]), (4, 0))
        self.assertEqual(result["item_effects"][1]["verified_terms"]["attack_percent_add"], 35)
        self.assertEqual([g["name"] for g in preview["items"]], ["变形同构体", "战栗维式重锤", "可靠怀表", "奥术法阵"])
        self.assertEqual(evaluate_equipment(**dict(args, wearer="锏"))["slot_check"]["short_by"], 2)

    def test_slot_preview_refuses_invalid_loadouts_and_inventory_transitions(self):
        for changes in (dict(equipped=[item("不存在的装备")]), dict(check_slots="no"),
                        dict(equipped=[item("变形同构体", "进阶")]), dict(equipped=[item("盟约之币")]),
                        dict(equipped=[item("奥术法阵")]*2), dict(equipped=[item("蛋")]*2),
                        dict(acquired=[item("维式重锤")]), dict(shadow_equipped=[item("炎国短刀")])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                evaluate_equipment(**dict({"check_slots":True, "transfer_covenants":["炎","奥术"]}, **changes))

    def test_slot_report_separates_planned_and_actual_equipment(self):
        from stronghold.report_components import build_components
        args = dict(wearer="暴躁铁皮", check_slots=True, transfer_covenants=["奥术","维多利亚","炎","精准"])
        def table(elite):
            result = evaluate_equipment(**args, elite=elite)
            return build_components("evaluate_equipment", result)[0]
        a, b = table(False), table(True)
        self.assertNotEqual(a["id"], b["id"])
        self.assertIn("缺 1 格", a["title"])
        self.assertIn("剩 1 格", b["title"])
        self.assertNotIn("15%", str(a))
        self.assertIn("攻击力 +15%", str(b["rows"]))
        self.assertNotIn("40%", str(b))
        self.assertFalse(build_components("evaluate_equipment", evaluate_equipment()))

    def test_transfer_slot_request_tracks_the_same_wearer(self):
        import json
        from stronghold import equipment_fit as fit
        from stronghold.operator_aliases import OperatorAliases
        from stronghold.store import KnowledgeStore
        store = KnowledgeStore()
        aliases = OperatorAliases(store.operator_names(), terms=store.game_term_names(),
                                  strategy_titles=store.strategy_titles())
        question = "暴躁铁皮同时转谢、莱、奥、维，普通档装备格够吗？"
        after = "升到精锐还剩几格？只看基础维式重锤自己的加攻。"
        first = fit.read(question, (), aliases)
        second = fit.read(after, (question,), aliases)
        self.assertEqual(first["wearer"], "“暴躁铁皮”")
        self.assertFalse(first["elite"])
        self.assertEqual(second, dict(first, elite=True))
        self.assertEqual(first["transfer_covenants"], ["谢拉格", "莱塔尼亚", "奥术", "维多利亚"])
        self.assertEqual(json.loads(fit.bind("{}", second)), second)
        initial = evaluate_equipment(**first)
        results = [("evaluate_equipment", initial)]
        self.assertFalse(fit.inspect(first, results))
        self.assertTrue(fit.inspect(second, results))
        self.assertFalse(fit.inspect(second, results + [("evaluate_equipment", evaluate_equipment(**second))]))
        for change in (dict(elite=False), dict(transfer_covenants=["炎"]), dict(wearer="锏")):
            self.assertEqual(json.loads(fit.bind(json.dumps(change), second)), change)
        for text in ("换成锏，精锐够几格？","升精锐后打领袖的伤害是多少？","另问，精锐还能带几件？",
                     "转谢还是转维，精锐各剩几格？","换进阶战栗维式重锤，普通档够几格？"):
            self.assertFalse(fit.read(text, (question,), aliases), text)
        for text in ("暴躁铁皮策略转谢维，普通档几格？","锏和大丑转谢维，普通档几格？",
                     "大丑转谢维，普通档和精锐各剩几格？","大丑转维奥莱谢和未知，普通档够几格？"):
            self.assertFalse(fit.read(text, (), aliases), text)

    def test_slot_preview_needs_a_persistent_possible_set(self):
        for pieces in ([item("终极维式重锤","进阶")], [item("不退者之盾"), item("不退者力场")]):
            with self.assertRaises(ValueError):
                evaluate_equipment(check_slots=True, equipped=pieces)

    def test_basic_transfer_autofill_declines_ambiguous_inventory(self):
        from stronghold import equipment_fit as fit
        from stronghold.operator_aliases import OperatorAliases
        from stronghold.store import KnowledgeStore
        store = KnowledgeStore()
        aliases = OperatorAliases(store.operator_names(), terms=store.game_term_names(),
                                  strategy_titles=store.strategy_titles())
        for text in ("另带一个怀表", "已经穿了个怀表", "带两个变形同构体", "两件球", "不带变形同构体",
                     "只穿维式重锤", "穿金锤", "额外加一件", "带着一件装备", "拿掉奥术法阵"):
            self.assertFalse(fit.read("普通档大丑转维奥，格子够吗？" + text, (), aliases), text)
        first = "锏转奥术和谢拉格，格子够吗？"
        self.assertEqual(fit.read(first, (), aliases)["transfer_covenants"], ["奥术", "谢拉格"])
        self.assertFalse(fit.read("升成精锐还剩几格？", (first,"现在是另一个局面。"), aliases))

    def test_only_the_partner_can_upgrade_when_converting(self):
        for name in ("变形同构体", "蛋", "转职器"):
            with self.assertRaisesRegex(ValueError, "只有基础件"):
                evaluate_equipment(equipped=[item(name, "进阶"), item("维式重锤", "进阶")])
        with self.assertRaises(ValueError):
            evaluate_equipment(acquired=[item("进阶变形同构体")])
        legal = evaluate_equipment(equipped=[item("蛋"), item("维式重锤", "进阶")])
        self.assertEqual(legal["conversion"]["granted_covenant"], "维多利亚")
        self.assertEqual(legal["item_effects"][1]["verified_terms"]["attack_percent_add"], 25)
        normal = evaluate_equipment(equipped=[item("精准狙击镜", "进阶"), item("维式重锤", "进阶")])
        self.assertEqual(normal["slots_used"], 2)

    def test_conversion_retains_partner_attributes_and_deduplicates_covenant(self):
        result = evaluate_equipment(equipped=[item("转职球"), item("阿戈尔重刃", "进阶")],
                                    wearer_covenants=["精准", "阿戈尔"])
        self.assertEqual(result["slots_used"], 2)
        self.assertEqual(result["conversion"]["granted_covenant"], "阿戈尔")
        self.assertEqual(result["conversion"]["covenants_after_equipping"], ["精准", "阿戈尔"])
        self.assertTrue(result["conversion"]["partner_retains_own_effects"])
        self.assertEqual(result["item_effects"][1]["verified_terms"], {"attack_percent_add": 60, "attack_speed_add": -10})

    def test_scope_uses_strict_center_distance_and_multiplies_different_grades(self):
        equipped = [item("精准狙击镜"), item("精准狙击镜", "进阶")]
        outside = evaluate_equipment(equipped=equipped, target_center_distance=3.01)["precision_scope"]
        boundary = evaluate_equipment(equipped=equipped, target_center_distance=3)["precision_scope"]
        unknown = evaluate_equipment(equipped=equipped)["precision_scope"]
        self.assertEqual(outside["actual_damage_multiplier"], 1.95)
        self.assertEqual(boundary["actual_damage_multiplier"], 1)
        self.assertEqual(unknown["combined_multiplier_if_active"], 1.95)
        self.assertIsNone(unknown["actual_damage_multiplier"])

    def test_acquiring_base_duplicate_removes_worn_copy_and_returns_advanced(self):
        result = evaluate_equipment(equipped=[item("精准狙击镜"), item("阿戈尔重刃")],
                                    acquired=[item("精准狙击镜")], target_center_distance=4)
        self.assertEqual(result["equipped"], [item("阿戈尔重刃")])
        self.assertEqual(result["reserve"], [item("精准狙击镜", "进阶")])
        self.assertEqual(result["acquisitions"][0]["consumed_existing_from"], "equipped")
        self.assertEqual(result["precision_scope"]["actual_damage_multiplier"], 1)

    def test_fusion_consumes_components_and_only_final_item_can_apply_when_worn(self):
        result = evaluate_equipment(equipped=[item("天马之盔")], acquired=[item("天马之枪")])
        self.assertEqual(result["slots_used"], 0)
        self.assertEqual(result["item_effects"], [])
        self.assertEqual(result["reserve"], [item("天马之耀", "进阶")])
        self.assertEqual(result["acquisitions"][0]["event"], "具名合成")
        final = evaluate_equipment(equipped=result["reserve"])
        self.assertEqual(final["slots_used"], 1)
        self.assertEqual(final["item_effects"][0]["verified_terms"]["attack_percent_add"], 50)
        self.assertEqual(final["item_effects"][0]["verified_terms"]["max_hp_percent_add"], 60)

    def test_shadow_morph_does_not_convert_and_shadow_scope_is_conditional(self):
        result = evaluate_equipment(equipped=[item("精准狙击镜")], target_center_distance=4,
                                    shadow_equipped=[item("变形同构体"), item("精准狙击镜")],
                                    wearer_covenants=["阿戈尔"])
        self.assertEqual(result["conversion"]["covenants_after_equipping"], ["阿戈尔"])
        self.assertFalse(result["item_effects"][1]["effect_can_apply"])
        self.assertEqual(result["precision_scope"]["actual_damage_multiplier"], 1.69)

    def test_deploy_bonuses_keep_their_own_use_conditions(self):
        gear = [item("灵巧涡轮手套", "进阶"), item("迅捷作战粮")]
        result = evaluate_equipment(equipped=gear, same_covenant_allies=2,
                                    seconds_since_actual_deploy=21.5, wearer_lost_hp_since_deploy=False)
        self.assertEqual(result["item_effects"][0]["verified_terms"]["attack_speed_current_bonus"], 60)
        self.assertEqual(result["item_effects"][1]["verified_terms"]["deploy_sp_total"], 9)
        lost = evaluate_equipment(equipped=gear, seconds_since_actual_deploy=10, wearer_lost_hp_since_deploy=True)
        self.assertEqual(lost["item_effects"][0]["verified_terms"]["attack_speed_current_bonus"], 0)
        self.assertIsNone(lost["item_effects"][1]["verified_terms"]["deploy_sp_total"])

    def test_nonmergeable_and_unconfirmed_inventory_are_distinguished(self):
        result = evaluate_equipment(equipped=[item("变形同构体")], acquired=[item("变形同构体")])
        self.assertEqual(result["slots_used"], 1)
        self.assertEqual(result["reserve"], [item("变形同构体")])
        uncertain = evaluate_equipment(reserve=[item("未知物品")], acquired=[item("未知物品"), item("精准狙击镜")])
        self.assertEqual([event["event"] for event in uncertain["acquisitions"]], ["触发顺序待确认", "前序未确定"])
        self.assertEqual(uncertain["reserve"], [item("未知物品")])

    def test_basics_cannot_be_claimed_as_a_stable_double_scope_loadout(self):
        result = evaluate_equipment(equipped=[item("精准狙击镜"), item("精准狙击镜")], target_center_distance=4)
        self.assertEqual(result["precision_scope"]["combined_multiplier_if_active"], 1.69)
        self.assertIsNone(result["precision_scope"]["actual_damage_multiplier"])
        self.assertTrue(any("自动合并" in warning for warning in result["warnings"]))
        with self.assertRaises(ValueError):
            evaluate_equipment(equipped=[item("精准狙击镜")] * 3)
