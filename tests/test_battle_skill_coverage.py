import unittest

from stronghold.battle_engine import ENGINE_COMMIT, missing_battle_skills


def skill_plan(skill, *, deployed=True, panel_skill=None):
    return {
        "focus": ["输出位"],
        "roster": [{"name": "浊心斯卡蒂", "uid": "辅助位", "skillIndex": skill - 1}],
        "points": [{
            "complete": True,
            "fights": [{
                "seed_values": [1250],
                "timeline": [{"t": 0}, {"t": 60}],
                "units": {"辅助位": {"first_deploy_s": 0 if deployed else None}},
                "panels_first_seed": {"辅助位": {"skill": {"number": panel_skill or skill}}},
            }],
        }],
    }


class BattleSkillCoverageTests(unittest.TestCase):
    def test_every_selected_skill_must_have_a_separate_run(self):
        requested = {"浊心斯卡蒂": (1, 2, 3)}
        result = {"complete": True, "engine_commit": ENGINE_COMMIT, "plans": [skill_plan(1), skill_plan(3)]}
        self.assertEqual(missing_battle_skills(result, requested), {"浊心斯卡蒂": (2,)})
        result["plans"].append(skill_plan(2))
        self.assertEqual(missing_battle_skills(result, requested), {})

    def test_same_scenario_with_multiple_skills_is_not_a_controlled_comparison(self):
        requested = {"浊心斯卡蒂": (1, 2)}
        plan = skill_plan(1)
        plan["roster"].append({"name": "浊心斯卡蒂", "uid": "重复位", "skillIndex": 1})
        fight = plan["points"][0]["fights"][0]
        fight["units"]["重复位"] = {"first_deploy_s": 0}
        fight["panels_first_seed"]["重复位"] = {"skill": {"number": 2}}
        result = {"complete": True, "engine_commit": ENGINE_COMMIT, "plans": [plan]}
        self.assertEqual(missing_battle_skills(result, requested), requested)

    def test_planned_but_unconfirmed_skills_are_missing(self):
        no_samples = skill_plan(1)
        no_samples["points"][0]["fights"][0]["seed_values"] = []
        result = {
            "complete": True, "engine_commit": ENGINE_COMMIT,
            "plans": [no_samples, skill_plan(2, deployed=False), skill_plan(3, panel_skill=1)],
        }
        requested = {"浊心斯卡蒂": (1, 2, 3)}
        self.assertEqual(missing_battle_skills(result, requested), requested)
        result["complete"] = False
        result["plans"] = [skill_plan(1), skill_plan(2), skill_plan(3)]
        self.assertEqual(missing_battle_skills(result, requested), requested)
