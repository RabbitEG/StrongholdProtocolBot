from copy import deepcopy
import unittest

from stronghold.task_context import TaskRun


def result(ref=1, labels=("旧方案",)):
    return dict(
        battle_result_id=ref,
        model="L1",
        metric="leader_damage",
        window_s=160,
        seeds=[42, 43],
        _partial_verified=True,
        targets={"b": {"label": "甲"}},
        engine_commit="rev",
        rules_revision="R",
        plans=[
            dict(
                label=label,
                focus=["a"],
                layers={"x": 300},
                placements={"b": {"a": [0, 1, "UP"]}},
                roster=[
                    dict(
                        uid="a",
                        name="测试",
                        skillIndex=0,
                        moduleId="M",
                        potential=5,
                        cultivate=3,
                        items=[label],
                    )
                ],
                points=[{"fights": [{"panels_first_seed": {"a": {"elite": True, "skill": {"number": 2}}}}]}],
            )
            for label in labels
        ],
    )


class BaselineTest(unittest.TestCase):
    def setUp(self):
        self.run = TaskRun(None, None)
        self.run.remember_baseline(result())
        self.final = result(2, ("修订甲", "修订乙"))
        self.run.remember_baseline(self.final)

    def test_final_selection_uses_measured_panel(self):
        self.run.select_baseline({"baseline": {"battle_result_id": 2, "plan_label": "修订乙"}})
        base = self.run.plan["baseline"]
        self.assertEqual(base["label"], "修订乙")
        self.assertEqual(base["units"][0]["skillIndex"], 1)
        self.assertTrue(base["units"][0]["elite"])
        self.assertEqual(base["units"][0]["potential"], 5)

    def test_unknown_choice_does_not_silently_use_first(self):
        self.run.select_baseline({"baseline": {"battle_result_id": 2, "plan_label": "无"}})
        self.assertNotIn("baseline", self.run.plan)

    def test_equipment_only(self):
        from stronghold.task_baseline import mismatch, lock_equipment

        self.run.select_baseline({"baseline": {"battle_result_id": 2, "plan_label": "修订甲"}})
        base = self.run.plan["baseline"]
        self.assertTrue(lock_equipment("其它不变，仅换装备再算一下"))
        self.assertFalse(lock_equipment("不是只换装备，还要变技能"))
        trial = deepcopy(self.final)
        self.assertFalse(mismatch(base, trial))
        trial["plans"][1]["placements"]["b"]["a"][0] = 2
        self.assertIn("站位", mismatch(base, trial))
        trial = deepcopy(self.final)
        trial["seeds"] = [44]
        self.assertIn("种子", mismatch(base, trial))
        trial = deepcopy(self.final)
        trial["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["a"]["elite"] = False
        self.assertIn("阵容", mismatch(base, trial))

    def test_actual_window_clock_and_rules_are_preserved(self):
        from stronghold.task_baseline import measured, mismatch

        prior = result()
        prior["clock"] = dict(boss_round=True, fps=20, speed=1.5, battle_s=160, real_s=160/1.5)
        prior["rules"] = dict(manual_cooldown_s=2, tocka_respects_cooldown=False, element_threshold=2000,
                              hit_limit=True, fin_shield_percent=70)
        prior["plans"][0]["effective_output_s"] = 160
        prior["aggregation"] = {"weights": {"b": 1}}
        base = measured(prior, prior["plans"][0])
        self.assertEqual(base["target_details"], prior["targets"])
        for change, expected in (
            (lambda x: x["plans"][0].update(effective_output_s=80), "实际计伤时长"),
            (lambda x: x["clock"].update(fps=30), "仿真时钟"),
            (lambda x: x["clock"].update(speed=2), "仿真时钟"),
            (lambda x: x["rules"].update(manual_cooldown_s=3), "战斗规则"),
            (lambda x: x["rules"].update(hit_limit=False), "战斗规则"),
            (lambda x: x["aggregation"]["weights"].update(b=0.5), "目标汇总权重"),
        ):
            with self.subTest(expected=expected):
                trial = deepcopy(prior)
                change(trial)
                self.assertEqual(mismatch(base, trial), expected)
        # This evidence toggle changes only output details, not the battle.
        trial = deepcopy(prior)
        trial["rules"]["record_skill_times"] = True
        self.assertFalse(mismatch(base, trial))

    def test_effective_loadout_compares_actual_values_and_old_baselines_still_work(self):
        from stronghold.task_baseline import measured, mismatch
        prior = result()
        panel = prior["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["a"]
        panel.update(module="default-id", potential=5)
        prior["plans"][0]["roster"][0]["moduleId"] = None
        base = measured(prior, prior["plans"][0])
        trial = deepcopy(prior)
        trial["plans"][0]["roster"][0]["moduleId"] = "default-id"
        self.assertFalse(mismatch(base, trial))
        trial["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["a"]["module"] = "another"
        self.assertIn("阵容", mismatch(base, trial))
        # Old snapshots did not record actual module, clock or damage window.
        legacy = deepcopy(base)
        for key in ("clock", "battle_rules", "effective_output_s", "aggregation", "target_details"):
            legacy.pop(key, None)
        for u in legacy["units"]:
            u.pop("effective_module_id", None)
            u.pop("effective_potential", None)
        self.assertFalse(mismatch(legacy, prior))

    def test_specific_rank_uses_display_order_not_generation_order(self):
        from stronghold.task_baseline import resolve

        r = result(3, ("E1", "E2", "E3"))
        r["matrix"] = {"rankings": {"b": {"rows": [{"label": "E3"}, {"label": "E1"}, {"label": "E2"}]}}}
        self.run.remember_baseline(r)
        self.run.select_baseline({"baseline": {"battle_result_id": 3, "plan_label": "E2"}}, {3})
        self.assertEqual(resolve(self.run.plan, "上表第2行只换装备")["label"], "E1")
        self.assertEqual(resolve(self.run.plan, "继续")["label"], "E2")

    def test_ambiguous_choice_and_named_row(self):
        from stronghold.task_baseline import resolve

        self.run.select_baseline({}, [2])
        self.assertEqual(resolve(self.run.plan, "哪个强")["待选择方案数"], 2)
        self.assertEqual(resolve(self.run.plan, "修订乙只换装备")["label"], "修订乙")
