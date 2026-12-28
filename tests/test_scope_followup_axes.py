import unittest

from stronghold.battle_scope import requested_battle_scope
from stronghold.battle_inputs import BattleInputs
from tests import test_battle_scope_attribution as source


class FollowupAxesTests(unittest.TestCase):
    def test_new_match_clears_old_grids_and_values_in_the_same_turn(self):
        from stronghold.conversion_analysis import requested_conversion_layers
        from stronghold.observation_grid import ObservationGrid
        from stronghold.question_edits import linked_question, revised_question
        old = "六叙400/600层，三谢90层，固定靶防御300/700，打30/60秒，种子17。"
        q = "上一局按六叙450层，新一局只看三维120层。"
        for text, prior in ((q, (old,)), (linked_question(old, q), ()), (revised_question(old, q), ())):
            inputs = BattleInputs.parse(text, previous_questions=prior, followup=True)
            self.assertEqual(inputs.layers, {"维多利亚": (120, 3)})
            self.assertEqual(requested_conversion_layers(text, prior), {"维多利亚": 120})
            self.assertFalse(inputs.fixed or inputs.seeds or inputs.time)
            self.assertFalse(self.scope(text, *prior).cells)
            self.assertFalse(ObservationGrid.parse(text, inputs, prior))

    def test_restart_veto_and_explicit_same_setup_keep_the_unchanged_inputs(self):
        from stronghold.conversion_analysis import requested_conversion_layers
        old = "六叙400层，谢90维80，固定靶防御450，打90秒，种子17。"
        for prefix in ("不要换一局", "这局不重开", "没有换局", "重开一局，其他条件照旧", "别重置之前的条件"):
            q = prefix + "，谢改成120层"
            inputs = BattleInputs.parse(q, previous_question=old, followup=True)
            self.assertEqual(requested_conversion_layers(q, (old,)),
                             {"叙拉古": 400, "谢拉格": 120, "维多利亚": 80}, prefix)
            self.assertEqual((inputs.defense, inputs.time, inputs.seeds), (450, (90, False), (17,)), prefix)

    def test_repeating_a_bond_can_specify_two_levels_with_another_bond_fixed(self):
        from stronghold.battle_scope import layer_turns, player_layer_axes
        for q in ("谢90层维80层还是维120层", "90谢80维或120维", "谢90维80和维120分别测",
                  "谢90维80/120层", "谢90层，维80层与维120层"):
            scope = self.scope(q)
            self.assertEqual(set(scope.cells), {"维多利亚80层", "维多利亚120层"}, q)
            self.assertEqual(BattleInputs.parse(q).with_scope(scope).layers, {"谢拉格": (90, None)}, q)
            self.assertEqual(player_layer_axes(layer_turns(q)), {"谢拉格": (90,), "维多利亚": (80, 120)}, q)
        q = "六叙410层三奥术130层还是三奥术160层"
        self.assertEqual(set(self.scope(q).cells), {"奥术130层", "奥术160层"})
        self.assertEqual(BattleInputs.parse(q).layers, {"叙拉古": (410, 6)})
        for q in ("三谢90层还是六谢120层", "维80层还是谢120层", "谢90层还是维80秒"):
            self.assertNotIn("/", layer_turns(q)[0])

    def test_compact_layer_runs_keep_direction_and_units_across_checks(self):
        from stronghold.battle_scope import layer_turns, player_layer_axes
        from stronghold.conversion_analysis import requested_conversion_layers
        expected = {"叙拉古": 480, "谢拉格": 75, "维多利亚": 85}
        for text in ("六叙480谢75维85", "480叙75谢85维", "叙480 谢75 维85打60秒",
                     "叙拉古480层谢拉格75层维多利亚85层", "480层叙75层谢85层维"):
            self.assertEqual(requested_conversion_layers(text), expected, text)
            self.assertEqual({k: v[0] for k, v in BattleInputs.parse(text).layers.items()}, expected, text)
            self.assertEqual(player_layer_axes(layer_turns(text)), {k: (v,) for k, v in expected.items()}, text)
        self.assertEqual(BattleInputs.parse("6叙480谢75维85").layers["叙拉古"], (480, 6))
        self.assertEqual(BattleInputs.parse("110层乌95层奥术").layers,
                         {"乌萨斯": (110, None), "奥术": (95, None)})
        for text in ("谢75维85秒", "谢75维85防御", "3谢6维", "维80~120层"):
            self.assertFalse(requested_conversion_layers(text), text)
            self.assertFalse(BattleInputs.parse(text).layers, text)

    def test_named_change_replaces_only_the_old_level_in_the_same_task(self):
        from stronghold.question_edits import revised_question, layer_replacement
        from stronghold.conversion_analysis import requested_conversion_layers
        edit = "前面的 400 叙不算了，改成 500，保留 700。"
        first = "六叙拉古400层，双方副约各90层，叙转谢还是转维？"
        q = revised_question(first, edit)
        self.assertEqual(requested_conversion_layers(q), {"叙拉古": 500, "谢拉格": 90, "维多利亚": 90})
        self.assertEqual(BattleInputs.parse(q).layers["叙拉古"], (500, 6))
        q = revised_question("六叙拉古400/700层，固定靶防御400法抗45打90秒。", edit)
        inputs = BattleInputs.parse(q)
        self.assertEqual((inputs.layers, inputs.defense, inputs.time), ({}, 400, (90, False)))
        self.assertEqual(set(self.scope(q).cells), {"叙拉古500层", "叙拉古700层"})
        q = revised_question("三奥术100/200层，固定靶90秒。", "100层奥术改成125层，保留200层")
        self.assertFalse(BattleInputs.parse(q).layers)
        self.assertEqual(set(self.scope(q).cells), {"奥术125层", "奥术200层"})
        for q in ("400叙改成500维", "别把400叙改成500", "400叙改成500吗", "400叙改成500秒",
                  "400叙改成500，保留400", "400层改成500", "6叙改成3叙"):
            self.assertIsNone(layer_replacement(q), q)

    def setUp(self):
        self.fixture = source.BattleScopeAttributionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.skills = {"塔露拉": (3,)}

    def scope(self, current, *previous):
        return requested_battle_scope(current, self.root, self.skills.keys(), self.skills, previous=previous)

    def test_level_shorthand_keeps_discrete_points_and_interval_distinct(self):
        old = "六叙拉古400层"
        self.assertEqual(self.scope("700叙和400叙都测", old).cells,
                         {"叙拉古700层": {"s": 700}, "叙拉古400层": {"s": 400}})
        self.assertEqual(self.scope("300到700叙呢", old).range_axes, {"s": (300, 700)})
        self.assertEqual(self.scope("60维和80维", old).cells,
                         {"叙拉古400层、维多利亚60层": {"s": 400, "v": 60},
                          "叙拉古400层、维多利亚80层": {"s": 400, "v": 80}})

    def test_reset_only_one_of_two_grids(self):
        old = "六叙300/400层，三奥术200/250层，塔露拉S3伤害。"
        self.assertEqual(set(self.scope("奥术层数恢复默认，其他不变", old).cells),
                         {"叙拉古300层", "叙拉古400层"})

    def test_delta_moves_one_fixed_axis_without_collapsing_or_guessing_another(self):
        old = "六叙400层，三奥术200/250层，塔露拉S3伤害。"
        scope = self.scope("那再少70叙呢", old)
        self.assertEqual(set(scope.cells), {"叙拉古330层、奥术200层", "叙拉古330层、奥术250层"})
        self.assertEqual(scope.activations, {"s": 6, "a": 3})
        self.assertEqual(set(self.scope("不减了", old, "那再少70叙呢").cells),
                         {"叙拉古400层、奥术200层", "叙拉古400层、奥术250层"})
        self.assertEqual(self.scope("少叠10层奥术", old).cells, {"叙拉古400层": {"s": 400}})

    def test_latest_single_level_replaces_old_grid_and_accepts_measurement(self):
        old = "三奥术分别测200/250层；塔露拉S3固定靶打90秒伤害。"
        scope = self.scope("其余不变，只算奥术300层。", old)
        self.assertEqual(scope.cells, {"奥术300层": {"a": 300}})
        self.assertEqual(scope.activations, {"a": 3})
        r = self.fixture.result("塔露拉", 3, layers=(300,))
        r["plans"][0]["points"][0]["bonds"] = {"a": {"count": 3, "layers": 300}}
        scope.observe(r)
        self.assertFalse(scope.pending())

    def test_replacing_one_axis_preserves_other_axis(self):
        old = "六叙300/400层，三奥术200/250层，塔露拉S3伤害。"
        scope = self.scope("只算奥术300层。", old)
        self.assertEqual(set(scope.cells), {"叙拉古300层、奥术300层", "叙拉古400层、奥术300层"})
        self.assertEqual(scope.activations, {"s": 6, "a": 3})

    def test_addition_does_not_replace_and_replacement_does_not_add(self):
        old = "三奥术200/250层，塔露拉S3伤害。"
        for q in ("再测奥术300层", "奥术再测300层", "追加奥术300层", "再测300层"):
            with self.subTest(q=q):
                self.assertEqual(set(self.scope(q, old).cells), {"奥术200层", "奥术250层", "奥术300层"})
        for q in ("只算奥术300层", "奥术改为300层", "只算300层"):
            with self.subTest(q=q):
                self.assertEqual(set(self.scope(q, old).cells), {"奥术300层"})

    def test_multiple_followups_apply_oldest_to_newest(self):
        old = "六叙300/400层，三奥术200/250层，塔露拉S3伤害。"
        scope = self.scope("奥术改成400/500层", old, "其余不变，奥术改300层")
        self.assertEqual(
            set(scope.cells),
            {
                "叙拉古300层、奥术400层",
                "叙拉古300层、奥术500层",
                "叙拉古400层、奥术400层",
                "叙拉古400层、奥术500层",
            },
        )

    def test_unrelated_edit_keeps_axes_but_cancel_removes_only_target_axis(self):
        old = "六叙300/400层，三奥术200/250层，塔露拉S3伤害。"
        self.assertEqual(len(self.scope("防御改成1500", old).cells), 4)
        for q in ("取消奥术层数", "奥术层数改成任意"):
            with self.subTest(q=q):
                self.assertEqual(set(self.scope(q, old).cells), {"叙拉古300层", "叙拉古400层"})

    def test_a_new_threshold_does_not_become_an_old_fixed_grid(self):
        old = "三奥术200/250层，塔露拉S3伤害。"
        scope = self.scope("奥术300层以上伤害如何？", old)
        self.assertFalse(scope.cells)
        self.assertFalse(scope.grid_axes)
        self.assertTrue(scope.pending())

    def test_range_replaces_fixed_or_grid_without_accepting_one_point(self):
        for old in ("三奥术200层，塔露拉S3伤害。", "三奥术200/250层，塔露拉S3伤害。"):
            for q in (
                "奥术300层以上伤害如何？",
                "奥术至少300层如何？",
                "奥术超过300层如何？",
                "奥术300至500层伤害如何？",
            ):
                with self.subTest(old=old, q=q):
                    scope = self.scope(q, old)
                    inputs = BattleInputs.parse(q, followup=True, previous_questions=(old,))
                    self.assertNotIn("奥术", inputs.layers)
                    self.assertFalse(scope.cells)
                    self.assertTrue(scope.pending())
                    r = self.fixture.result("塔露拉", 3, layers=(400,))
                    r["plans"][0]["points"][0]["bonds"] = {"a": {"count": 3, "layers": 400}}
                    scope.observe(r)
                    self.assertTrue(scope.pending())

    def test_finite_range_completes_only_after_representative_points(self):
        scope = self.scope("奥术300至500层伤害如何？", "三奥术200层，塔露拉S3伤害。")
        result = self.fixture.result("塔露拉", 3, layers=(300, 400, 500))
        for plan, n in zip(result["plans"], (300, 400, 500)):
            plan["points"][0]["bonds"] = {"a": {"count": 3, "layers": n}}
        scope.observe(result)
        self.assertFalse(scope.pending())

        scope = self.scope("奥术0~500层伤害如何？", "三奥术200层，塔露拉S3伤害。")
        result = self.fixture.result("塔露拉", 3, layers=(0, 100, 200, 300, 400, 500))
        for plan, n in zip(result["plans"], (0, 100, 200, 300, 400, 500)):
            plan["points"][0]["bonds"] = {"a": {"count": 3, "layers": n}}
        scope.observe(result)
        self.assertFalse(scope.pending())

        scope = self.scope("奥术0~1层伤害如何？", "三奥术200层，塔露拉S3伤害。")
        result = self.fixture.result("塔露拉", 3, layers=(0, 1))
        for plan, n in zip(result["plans"], (0, 1)):
            plan["points"][0]["bonds"] = {"a": {"count": 3, "layers": n}}
        scope.observe(result)
        self.assertFalse(scope.pending())

    def test_open_range_accepts_three_arbitrary_comparable_points(self):
        scope = self.scope("奥术300层以上如何？", "三奥术200层，塔露拉S3伤害。")
        result = self.fixture.result("塔露拉", 3, layers=(300, 370, 800))
        for plan, n in zip(result["plans"], (300, 370, 800)):
            plan["points"][0]["bonds"] = {"a": {"count": 3, "layers": n}}
        scope.observe(result)
        self.assertFalse(scope.pending())

    def test_explicit_step_and_starting_battle_are_not_confused(self):
        scope = self.scope("奥术0~20层每10层算伤害", "三奥术200层，塔露拉S3伤害。")
        self.assertEqual(set(scope.cells), {"奥术0层", "奥术10层", "奥术20层"})
        followup = self.scope("防御改成1000", "奥术0~20层每10层算伤害")
        self.assertEqual(set(followup.cells), {"奥术0层", "奥术10层", "奥术20层"})
        scope = self.scope("叙300层起手", "六叙200/250层")
        self.assertFalse(scope.range_axes)
        self.assertEqual(scope.cells, {"叙拉古300层": {"s": 300}})

    def test_range_keeps_other_axis_and_later_fixed_edit_replaces_it(self):
        old = "六叙300/400层，三奥术200/250层，塔露拉S3伤害。"
        middle = "奥术至少300层如何？"
        scope = self.scope(middle, old)
        self.assertEqual(set(scope.cells), {"叙拉古300层", "叙拉古400层"})
        self.assertTrue(scope.range_unresolved)
        final = self.scope("只算奥术350层", old, middle)
        self.assertFalse(final.range_unresolved)
        self.assertEqual(set(final.cells), {"叙拉古300层、奥术350层", "叙拉古400层、奥术350层"})
        added = self.scope("再测奥术350层", old, middle)
        self.assertTrue(added.range_unresolved)

    def test_unnamed_fixed_followup_can_replace_the_only_ranged_axis(self):
        scope = self.scope("只算350层", "三奥术200/250层", "奥术300层以上")
        self.assertFalse(scope.range_unresolved)
        self.assertEqual(scope.cells, {"奥术350层": {"a": 350}})

    def test_damage_threshold_does_not_change_layer_condition(self):
        old = "三奥术200层，塔露拉S3伤害。"
        q = "奥术伤害超过300万吗？"
        inputs = BattleInputs.parse(q, followup=True, previous_questions=(old,))
        self.assertEqual(inputs.layers["奥术"][0], 200)
        self.assertFalse(self.scope(q, old).range_unresolved)

    def test_explicit_alternative_levels_replace_the_old_grid(self):
        old = "三奥术200/250层，塔露拉S3伤害。"
        scope = self.scope("比较奥术300层还是400层", old)
        self.assertEqual(set(scope.cells), {"奥术300层", "奥术400层"})

    def test_explicitly_removed_level_is_not_reintroduced(self):
        old = "三奥术200/250/300层，塔露拉S3伤害。"
        self.assertEqual(set(self.scope("不再测奥术300层", old).cells), {"奥术200层", "奥术250层"})
        self.assertEqual(set(self.scope("排除奥术200层", old).cells), {"奥术250层", "奥术300层"})

    def test_same_turn_without_previous_keeps_existing_parser(self):
        scope = requested_battle_scope(
            "三奥术200/250层，塔露拉S3伤害。", self.root, self.skills.keys(), self.skills
        )
        self.assertEqual(set(scope.cells), {"奥术200层", "奥术250层"})

    def test_large_grid_shrinks_when_one_axis_is_fixed(self):
        levels = "/".join(map(str, range(1, 18)))
        old = f"六叙{levels}层，三奥术{levels}层，塔露拉S3伤害。"
        scope = self.scope("奥术固定300层", old)
        self.assertEqual(len(scope.cells), 17)
        self.assertFalse(scope.grid_axes)
        self.assertTrue(all(c["a"] == 300 for c in scope.cells.values()))

    def test_explicitly_narrow_all_major_covenants_to_one(self):
        old = "所有大盟约300/400层，塔露拉S3伤害。"
        scope = self.scope("只看叙拉古400层", old)
        self.assertEqual(scope.cells, {"叙拉古400层": {"s": 400}})


if __name__ == "__main__":
    unittest.main()
