import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stronghold.battle_engine import BATTLE_NAME, BattleEngine, _run_battle_part
from stronghold.battle_scope import requested_battle_scope
from stronghold.settings import load_config


class BatchErrorTests(unittest.TestCase):
    def test_unfinished_batch_reports_which_scenes_survived(self):
        engine = BattleEngine(Path("/engine"), Path("/node"))
        manifest = {"ranges": [[0, 1], [1, 2]], "simulations": 2, "axes": {"plans": ["A"]}}
        def invoke(_, payload):
            if payload["batch"]["start"]:
                return {"error": "引擎异常"}
            return {"blocks": [{"start": 0, "summary": {"seed_values": [42]}}]}
        with patch.object(BattleEngine, "_invoke", invoke):
            result = engine._run_batches({}, manifest)
        self.assertEqual(result["failure_stage"], "simulation")
        self.assertEqual(result["simulations"], 1)
        self.assertEqual(result["batch_progress"]["failed"], [{"start": 1, "end": 2, "reason": "引擎异常"}])
        self.assertEqual(result["partial_blocks"][0]["summary"]["seed_values"], [42])
        self.assertFalse(result.get("complete"))

    def test_split_resource_failure_preserves_range_and_real_error(self):
        engine = BattleEngine(Path("/engine"), Path("/node"))
        def invoke(_, payload):
            part = payload["batch"]
            if part["end"] - part["start"] == 2:
                raise ValueError("本地计算超过 100 秒，请分批运行")
            if part["start"] == 10:
                return {"blocks": []}
            return {"error": "战斗中断"}

        with tempfile.TemporaryDirectory() as directory, patch.object(BattleEngine, "_invoke", invoke):
            rows = _run_battle_part((engine, {}, Path(directory), 10, 12))
            self.assertEqual(rows, [(10, 11, None), (11, 12, "战斗中断")])
            self.assertTrue((Path(directory) / "10.json").exists())


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class EngineBatchTests(unittest.TestCase):
    def test_preflight_reports_all_rejected_rosters_before_running(self):
        load_config()
        engine = BattleEngine.configured()
        args = {"target": {"kind": "fixed"}, "time_s": 6, "trials": 1, "plans": [
            {"label": label, "units": [{"name": "贝洛内"}], "require_bonds": {label: 6}}
            for label in ("阿戈尔", "炎")
        ]}
        result = engine.run(BATTLE_NAME, args)
        self.assertEqual(result["failure_stage"], "preflight")
        self.assertEqual(result["simulations"], 0)
        self.assertEqual([r["plan"] for r in result["rejected_plans"]], ["阿戈尔", "炎"])

    def test_all_requested_main_bond_layers_must_be_observed_in_arcane_scan(self):
        load_config()
        engine = BattleEngine.configured()
        skills = {"荒芜拉普兰德": (2,), "贝洛内": (1,), "斥罪": (1,)}
        units = [{"name": name, "skill": slot[0]} for name, slot in skills.items()]
        units += [{"name": name} for name in ("忍冬", "伺夜", "铃兰", "卡达")]
        question = "荒芜拉普兰德多少奥术能在六叙300/400/500层时伤害占比超过贝洛内和斥罪？"
        scope = requested_battle_scope(question, engine.root, skills.keys(), skills)
        args = {"time_s": 7, "seed": 42, "trials": 2, "target": {"kind": "fixed"},
                "sweep": {"bond": "奥术", "values": [0, 100]},
                "plans": [{"label": f"六叙{level}", "units": units, "focus": list(skills),
                           "layers": {"叙拉古": level}} for level in (300, 400, 500)]}
        result = engine.run(BATTLE_NAME, args, player_skills=skills)
        self.assertTrue(result.get("complete"), result.get("warnings") or result.get("error"))
        scope.observe(dict(result, plans=result["plans"][:2]))
        self.assertEqual(scope.pending(), ["叙拉古500层"])
        scope.observe(result)
        self.assertEqual(scope.pending(), [])

    def test_split_seed_cell_matches_unsplit_fights_and_weighted_output(self):
        load_config()
        engine = BattleEngine.configured()
        plans = [{"label": f"S{skill}", "units": [{"name": "贝洛内", "skill": skill}]} for skill in (1, 2, 3)]
        args = {"time_s": 8, "trials": 5, "seed": 900, "aggregation": True, "plans": plans}
        result = engine.run(BATTLE_NAME, args)
        self.assertNotIn("error", result)
        self.assertEqual(result["simulations"], 225)
        self.assertEqual(result["batch_progress"]["completed_simulations"], 225)
        self.assertEqual(result["batch_progress"]["completed"], 2)
        # The 192-scene boundary splits a five-seed fight in this last plan.
        reference = engine.run(BATTLE_NAME, dict(args, plans=plans[2:]))
        self.assertEqual(result["plans"][2], reference["plans"][0])
        self.assertEqual(result["seeds"], reference["seeds"])
        self.assertEqual(result["aggregation"], reference["aggregation"])
