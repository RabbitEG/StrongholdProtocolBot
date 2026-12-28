"""Per-seed skill windows and credited non-natural SP in real battles."""
import copy
import unittest
from stronghold.battle_clock import clock_for
from stronghold.battle_engine import BattleEngine, BATTLE_NAME, CATALOG_NAME
from stronghold.settings import load_config
from stronghold.skill_selection import LINEUP_SKILLS
from tests.run_engine_acceptance import held_out
from tests.test_skill_axis import args as axis_args


def one_plan(module=None, record=True):
    a=held_out()
    a.update(time_s=90,seed=51,trials=3)
    a["plans"]=[a["plans"][1]]
    a["target"].update(defense=1200,resistance=35)
    for unit in a["plans"][0]["units"]:
        unit.update(elite=True,potential=6,cultivate=3)
    if module is not None:
        a["plans"][0]["units"][0]["module"]=module
    if record is not None:
        a["record_skill_times"]=record
    return a


def fight(r):
    return r["plans"][0]["points"][0]["fights"][0]


class PerSeedSkillTimesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine=BattleEngine.configured()
        if cls.engine is None:
            raise unittest.SkipTest("需要本地战斗引擎")

    def test_actual_module_refund_and_default_compatibility(self):
        with_module=self.engine.run(BATTLE_NAME,one_plan())
        no_module=self.engine.run(BATTLE_NAME,one_plan("none"))
        legacy=self.engine.run(BATTLE_NAME,one_plan(record=None))
        false=self.engine.run(BATTLE_NAME,one_plan(record=False))
        for r in (with_module,no_module,legacy,false):
            self.assertTrue(r.get("complete"),r)
        unit=fight(with_module)["units"]["逻各斯"]
        rows=unit["skill_times_by_seed"]
        self.assertEqual(len(rows),len(with_module["seeds"]))
        self.assertEqual({k:rows[0][k] for k in ("start","end")},unit["times_first_seed"])
        self.assertTrue(all(row["opening_extra_sp"].get("trait",0)>0 for row in rows))
        self.assertTrue(all(row["extra_sp"].get("trait",0)>=row["opening_extra_sp"]["trait"] for row in rows))
        self.assertTrue(all(not row["extra_sp"].get("trait",0)
                            for row in fight(no_module)["units"]["逻各斯"]["skill_times_by_seed"]))
        self.assertNotIn("skill_times_by_seed",fight(legacy)["units"]["逻各斯"])
        self.assertEqual(legacy,false)
        self.assertNotEqual(rows[0]["start"],rows[1]["start"])

    def test_catalog_module_metadata_uses_actual_records(self):
        result = self.engine.run(CATALOG_NAME, {"operators": ["逻各斯", "维什戴尔", "荒芜拉普兰德"]})
        self.assertNotIn("error", result)
        ops = {row["name"]: row for row in result["operators"] if row["elite"]}
        logos = {m["id"]: m for m in ops["逻各斯"]["modules"]}
        self.assertEqual(ops["逻各斯"]["default_module"], "uniequip_003_logos")
        self.assertEqual((logos["uniequip_002_logos"]["name"], logos["uniequip_002_logos"]["type"]),
                         ("来自河谷的笔盒", "CCR-D"))
        self.assertIn("凋亡损伤", logos["uniequip_002_logos"]["trait"])
        self.assertEqual((logos["uniequip_003_logos"]["name"], logos["uniequip_003_logos"]["type"]),
                         ("《语义范式百科》", "CCR-Y"))
        self.assertIn("精英或领袖", logos["uniequip_003_logos"]["trait"])
        external = ops["维什戴尔"]["modules"][0]
        self.assertEqual((external["name"], external["type"], external["level"]), ("“祖宗发射器”", "BOM-X", 1))
        self.assertEqual(ops["荒芜拉普兰德"]["modules"][0]["type"], "FUN-X")

    def test_panel_reports_active_and_default_module_for_chess_and_self_selected(self):
        for name, default_id, alternate_id, default_type, alternate_type in (
            ("逻各斯", "uniequip_003_logos", "uniequip_002_logos", "CCR-Y", "CCR-D"),
            ("能天使", "uniequip_002_angel", "uniequip_003_angel", "MAR-X", "MAR-Y"),
        ):
            for requested, expected_id, expected_default, expected_type in (
                (None, default_id, True, default_type),
                (alternate_id, alternate_id, False, alternate_type),
                ("none", None, None, None),
            ):
                with self.subTest(name=name, requested=requested):
                    unit = dict(name=name, skill=3)
                    if requested is not None:
                        unit["module"] = requested
                    args = dict(plans=[dict(label="验证", units=[unit])],
                                target=dict(kind="fixed"), time_s=20, trials=1)
                    result = self.engine.run(BATTLE_NAME, args)
                    self.assertTrue(result.get("complete"), result)
                    panel = fight(result)["panels_first_seed"][name]
                    if expected_id is None:
                        self.assertNotIn("module_info", panel)
                    else:
                        info = panel["module_info"]
                        self.assertEqual((info["id"], info["default"], info["type"]),
                                         (expected_id, expected_default, expected_type))
                        self.assertTrue(info["name"] and info["trait"])
        normal = self.engine.run(BATTLE_NAME, dict(
            plans=[dict(label="普通", units=[dict(name="逻各斯", skill=3, elite=False)])],
            target=dict(kind="fixed"), time_s=20, trials=1))
        self.assertTrue(normal.get("complete"), normal)
        self.assertNotIn("module_info", fight(normal)["panels_first_seed"]["逻各斯"])

    def test_split_seed_blocks_preserve_seed_order(self):
        a=one_plan()
        direct=self.engine.run(BATTLE_NAME,a)
        self.assertTrue(direct.get("complete"),direct)
        payload=dict(operation="experiment",input=a,skill_preferences={},player_skills=None,
                     lineup_skills=LINEUP_SKILLS,clock=clock_for(a))
        manifest=dict(ranges=[[0,1],[1,3]],simulations=3,axes={})
        batch=self.engine._run_batches(payload,manifest)
        self.assertTrue(batch.get("complete"),batch)
        self.assertEqual(batch["seeds"],direct["seeds"])
        for slot,unit in fight(direct)["units"].items():
            self.assertEqual(unit["skill_times_by_seed"],fight(batch)["units"][slot]["skill_times_by_seed"])

    def test_axis_nested_garrison_recording(self):
        a=axis_args()
        a.update(record_skill_times=True, trials=1)
        a.pop("matrix",None)
        # The extra fourth operator is killed by a marker during battleStart,
        # causing a garrison refund to the adjacent units.
        a["plans"][0]["units"].append(dict(name="归溟幽灵鲨",slot="G",skill=2,elite=True,
                                             row=11,col=6,dir="UP"))
        a["plans"][0]["units"][0].update(slot="C",row=10,col=4,dir="RIGHT")
        a["plans"][0]["units"][1].update(slot="M",row=11,col=7,dir="LEFT")
        a["plans"][0]["units"][2].update(slot="S",row=11,col=5,dir="DOWN")
        a["plans"][0]["units"][-1].update(row=10,col=5,dir="DOWN")
        a["plans"][0]["focus"]=["C"]
        a["skill_axis"]=["C","M","S"]
        a["target"]=dict(kind="round15_profile",boss_ids=["boss_8"],state_ids=["boss_8:base"])
        a["time_s"]=120
        r=self.engine.run(BATTLE_NAME,a)
        self.assertTrue(r.get("complete"),r)
        z=fight(r)
        gains=z["skill_axis"]["first_seed"]["garrison_sp"]
        self.assertTrue(gains)
        for slot in ("C","S"):
            expected=sum(row[3] for row in gains if row[0]==slot)
            observed=z["units"][slot]["skill_times_by_seed"][0]["extra_sp"].get("garrison",0)
            self.assertAlmostEqual(observed,expected,places=3)

    def test_preflight_rejects_non_bool_and_oversized_evidence(self):
        a=one_plan()
        a["record_skill_times"]="yes"
        self.assertIn("record_skill_times",self.engine.run(BATTLE_NAME,a).get("error",""))
        a=one_plan()
        a["time_s"]=600
        a["trials"]=128
        a["plans"]=[dict(a["plans"][0],label=str(i)) for i in range(5)]
        self.assertIn("拆批",self.engine.run(BATTLE_NAME,a).get("error",""))
