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
