import json
import unittest
from pathlib import Path

from stronghold.static_loadouts import describe


FOLDER = (
    Path(__file__).resolve().parents[1]
    / "data/engine-research/upstreams/Stronghold-Protocol/data/versions/act3autochess-v3_1_1"
)


@unittest.skipUnless((FOLDER / "chess.json").is_file(), "缺少本机引擎数据")
class StaticLoadoutTests(unittest.TestCase):
    def test_empty_module_entries_do_not_become_extra_talents(self):
        for name, module in (("浊心斯卡蒂", "新生代"), ("耀骑士临光", "骑士家族")):
            with self.subTest(name=name):
                data = self.resolve(name, name + "带" + module + "模组")
                rows = data["当前潜能天赋及已计潜能参数"]
                self.assertTrue(rows)
                self.assertTrue(all(desc or bb for desc, bb in rows))
                self.assertTrue(any(bb for desc, bb in rows if not desc))

    def test_static_profile_form_is_local_to_each_actor(self):
        from types import SimpleNamespace
        from stronghold.static_hits import facts, ENGINE_COMMIT

        engine = SimpleNamespace(root=FOLDER.parents[2], commit=ENGINE_COMMIT)
        bundles = facts(engine, {"锏", "逻各斯"}, "普通锏无模组一潜，精锐逻各斯带来自河谷的笔盒满潜", {}, {})[
            "干员"
        ]
        self.assertEqual(
            {(b["干员"], b["精锐"], b["基础攻击"]) for b in bundles},
            {("锏", False, 495), ("逻各斯", True, 726)},
        )

    @classmethod
    def setUpClass(cls):
        rows = json.loads((FOLDER / "chess.json").read_text())
        cls.units = {
            v["name"]: v
            for v in rows.values()
            if v.get("isGolden") and v.get("visible") and not v.get("isDiy")
        }
        cls.normal = {
            v["name"]: v
            for v in rows.values()
            if not v.get("isGolden") and v.get("visible") and not v.get("isDiy")
        }

    def resolve(self, name, question):
        return describe(self.units[name], question, FOLDER)

    def test_none_and_named_module_are_derived_from_base(self):
        plain = self.resolve("锏", "锏无模组满潜满练的攻击力")
        alternate = self.resolve("锏", "锏选择新合同模组的攻击力")
        default = self.resolve("锏", "锏的攻击力")
        self.assertEqual((plain["基础攻击"], alternate["基础攻击"], default["基础攻击"]), (611, 691, 661))
        self.assertEqual(plain["满练攻击未计局内加成"], 672.1)
        self.assertEqual(alternate["满练攻击未计局内加成"], 760.1)
        self.assertIsNone(plain["模组特性"])
        self.assertIn("无视敌人70点", alternate["模组特性"])
        self.assertTrue(any("攻击力+8%" in desc for desc, _ in alternate["当前潜能天赋及已计潜能参数"]))
        self.assertFalse(any("攻击力+8%" in desc for desc, _ in plain["当前潜能天赋及已计潜能参数"]))

    def test_normal_form_future_module_id_is_not_active(self):
        u = self.normal["锏"]
        for question in ("普通锏满潜", "普通锏一潜"):
            with self.subTest(question=question):
                r = describe(u, question, FOLDER)
                self.assertEqual(r["模组"], "无模组")
                self.assertIsInstance(r["基础攻击"], (int, float))

    def test_potential_correctly_changes_panel_and_module_talent(self):
        r = self.resolve("锏", "锏一潜新合同模组，满练")
        self.assertEqual(r["潜能"], 1)
        self.assertEqual(r["基础攻击"], 668)
        self.assertIsNone(r["满潜天赋及已计潜能参数"])
        self.assertTrue(
            any(bb and bb.get("def_penetrate") == 0.33 for _, bb in r["当前潜能天赋及已计潜能参数"])
        )
        self.assertTrue(any(bb and bb.get("atk_scale") == 1.6 for _, bb in r["当前潜能天赋及已计潜能参数"]))

    def test_logos_alternate_module_and_clementia_no_module(self):
        r = self.resolve("逻各斯", "逻各斯带来自河谷的笔盒模组")
        self.assertEqual(r["基础攻击"], 726)
        self.assertIn("凋亡损伤", r["模组特性"])
        self.assertTrue(any(bb and bb.get("prob") == 0.6 for _, bb in r["当前潜能天赋及已计潜能参数"]))
        c = self.resolve("克莱门莎", "克莱门莎一潜无模组")
        self.assertEqual(c["基础攻击"], 867)
        self.assertEqual(c["模组"], "无模组")
        self.assertTrue(
            any(bb and bb.get("t1_atk_scale") == 1.35 for _, bb in c["当前潜能天赋及已计潜能参数"])
        )

    def test_cultivation_and_ambiguous_comparison(self):
        r = self.resolve("锏", "锏无模组练度1")
        self.assertEqual(r["当前练度攻击未计局内加成"], 641.55)
        self.assertIsNone(r["满练攻击未计局内加成"])
        for text, tier, multiplier in (
            ("锏无模组无自持练度", 0, 1),
            ("锏无模组练度档位为2", 2, 1.1),
            ("锏无模组自持精二1级", 2, 1.1),
        ):
            with self.subTest(text=text):
                r = self.resolve("锏", text)
                self.assertEqual((r["练度档位"], r["练度攻击倍率"]), (tier, multiplier))
        for q in ("锏无模组和新合同对比", "锏1潜到6潜对比", "锏低练度"):
            with self.subTest(q=q):
                r = self.resolve("锏", q)
                self.assertIsNone(r["基础攻击"])
                self.assertTrue(r["配置待核验"])
        compare = self.resolve("锏", "锏无模组和新合同对比")
        self.assertEqual({row["基础攻击"] for row in compare["各模组面板候选"]}, {611, 691})

    def test_unknown_module_level_is_not_filled_with_level_three(self):
        r = self.resolve("锏", "锏使用新合同模组等级1")
        self.assertIsNone(r["基础攻击"])
        self.assertTrue(r["配置待核验"])

    def test_other_actors_condition_is_not_automatically_shared(self):
        r = self.resolve("锏", "锏和逻各斯分别计算，逻各斯无模组一潜")
        self.assertIsNone(r["基础攻击"])

    def test_multi_actor_normal_and_elite_choices_are_scoped(self):
        q = "普通锏无模组一潜，精锐逻各斯带来自河谷的笔盒满潜，分别算面板。"
        a = describe(self.normal["锏"], q, FOLDER)
        b = describe(self.units["逻各斯"], q, FOLDER)
        self.assertEqual((a["基础攻击"], a["潜能"], a["模组"]), (495, 1, "无模组"))
        self.assertEqual((b["基础攻击"], b["潜能"], b["模组"]), (726, 6, "来自河谷的笔盒"))

    def test_uncertain_conditions_never_silently_assume_full_and_default(self):
        for q in (
            "锏潜能2、3比较",
            "锏潜能未知",
            "锏没有满练",
            "锏模组不清楚",
            "锏不限制模组",
            "锏1级新合同模组",
            "锏带不存在的模组",
        ):
            with self.subTest(q=q):
                r = self.resolve("锏", q)
                self.assertIsNone(r["基础攻击"])
                self.assertTrue(r["配置待核验"])

    def test_skill_or_layer_lists_do_not_create_phantom_potential_range(self):
        for q in ("锏比较S1和2技能", "锏S1和S2，阿戈尔1和2层", "锏比较1/2技能"):
            with self.subTest(q=q):
                r = self.resolve("锏", q)
                self.assertEqual(r["潜能"], 6)
                self.assertEqual(r["基础攻击"], 661)

    def test_operator_name_inside_module_name_is_not_another_actor(self):
        r = self.resolve("帕拉斯", "帕拉斯故乡的山岩一潜")
        self.assertEqual((r["潜能"], r["基础攻击"]), (1, 733))


if __name__ == "__main__":
    unittest.main()
