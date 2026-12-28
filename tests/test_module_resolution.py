"""Real-engine checks for selecting a known active module."""

import unittest
from stronghold.settings import load_config
from stronghold.battle_engine import BattleEngine, BATTLE_NAME


def unit(module=None, **extra):
    d = {"name": "逻各斯", "skill": 3, **extra}
    if module is not None:
        d["module"] = module
    return d


class ModuleResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        if cls.engine is None:
            raise unittest.SkipTest("需要本地战斗引擎")

    def run_plans(self, units):
        return self.engine.run(
            BATTLE_NAME,
            dict(
                plans=[dict(label=str(i), units=[u]) for i, u in enumerate(units)],
                target=dict(kind="fixed"),
                time_s=20,
                trials=1,
            ),
        )

    def test_names_codes_and_ids_resolve_to_observed_module(self):
        alternatives = [
            None,
            "Y",
            "CCR-Y",
            "《语义范式百科》",
            "语义范式百科",
            "Δ",
            "CCR-Δ",
            "CCR-D",
            "来自河谷的笔盒",
            "uniequip_003_logos",
            "uniequip_002_logos",
            "none",
            "无模组",
            "不带模组",
            "",
        ]
        result = self.run_plans([unit(x) for x in alternatives])
        self.assertTrue(result.get("complete"), result)
        expected = (
            ["uniequip_003_logos"] * 5
            + ["uniequip_002_logos"] * 4
            + ["uniequip_003_logos", "uniequip_002_logos", None, None, None, None]
        )
        for plan, id in zip(result["plans"], expected, strict=True):
            info = plan["points"][0]["fights"][0]["panels_first_seed"]["逻各斯"].get("module_info")
            self.assertEqual(info["id"] if info else None, id, plan["label"])

    def test_self_selected_and_unsupported_normal_form(self):
        def angel(module, elite=True):
            return dict(name="能天使", skill=3, module=module, elite=elite)

        result = self.run_plans([angel("Y"), angel("MAR-X"), angel("欢迎光临，企鹅物流"), angel("无模组")])
        self.assertTrue(result.get("complete"), result)
        infos = [
            p["points"][0]["fights"][0]["panels_first_seed"]["能天使"].get("module_info")
            for p in result["plans"]
        ]
        self.assertEqual(
            [i["id"] if i else None for i in infos],
            ["uniequip_003_angel", "uniequip_002_angel", "uniequip_003_angel", None],
        )
        self.assertFalse(infos[0]["default"])
        normal = self.run_plans([angel("Y", elite=False)])
        self.assertIn("普通自选形态不能启用模组", normal.get("error", ""))
        no_module = self.run_plans([angel("无模组", elite=False)])
        self.assertTrue(no_module.get("complete"), no_module)

    def test_unknown_does_not_fall_back_to_default(self):
        result = self.run_plans([unit("不存在的模组")])
        self.assertIn("没有模组", result.get("error", ""))
        self.assertIn("CCR-Y", result.get("error", ""))
        self.assertEqual(result.get("simulations"), 0)

    def test_potential_is_applied_for_owned_chess_and_self_selected(self):
        for name, skill in [("逻各斯", 3), ("能天使", 3), ("维什戴尔", 2)]:
            with self.subTest(name=name):
                result = self.run_plans([dict(name=name, skill=skill, potential=p) for p in (1, 2, 6)])
                self.assertTrue(result.get("complete"), result)
                panels = [p["points"][0]["fights"][0]["panels_first_seed"][name] for p in result["plans"]]
                self.assertEqual([x["potential"] for x in panels], [1, 2, 6])
                self.assertGreater(panels[2]["base"]["attack"], panels[0]["base"]["attack"])

    def test_locked_prototype_cannot_silently_ignore_potential(self):
        bad = self.run_plans([dict(name="领主·Sharp", potential=1)])
        self.assertIn("固定原型", bad.get("error", ""))
        self.assertIn("潜能6", bad.get("error", ""))
        valid = self.run_plans([dict(name="领主·Sharp", potential=6)])
        self.assertTrue(valid.get("complete"), valid)
        panel = valid["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["领主·Sharp"]
        self.assertEqual(panel["potential"], 6)
