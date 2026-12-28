"""Validate worker reuse, in-memory aggregation and checkpoint isolation."""
import gzip
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stronghold.battle_archive import save_battle_run
from stronghold.battle_clock import clock_for
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.battle_workers import resident_battles, _Worker
from stronghold.settings import load_config
from stronghold.simulation_pool import open_simulation_pool, use_simulation_pool


class ArchiveRoundTripTests(unittest.TestCase):
    def test_full_archive_preserves_order_and_unicode(self):
        result = {"complete": False, "plans": [{"label": f"克{n}", "points": [{"x": n}]} for n in range(350)],
                  "other": {"values": [None, False, 0, "甲\n乙"]}}
        with tempfile.TemporaryDirectory() as tmp:
            name = save_battle_run(Path(tmp), "{}", result, {"甲": [1]}, {})
            with gzip.open(Path(tmp) / name) as stream:
                self.assertEqual(json.load(stream), {"arguments": "{}", "skill_preferences": {"甲": [1]},
                                                      "player_skills": {}, "result": result})
            self.assertEqual((Path(tmp) / name).stat().st_mode & 0o777, 0o600)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class ResidentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()

    def setUp(self):
        self.pool = open_simulation_pool(2)
        if not self.pool:
            self.skipTest("需要两个可用的 CPU")
        self.addCleanup(self.pool.close)

    @staticmethod
    def arguments():
        return dict(time_s=8, trials=5, seed=900, aggregation=True,
                    plans=[dict(label=f"S{i}", units=[dict(name="贝洛内", skill=i)]) for i in (1, 2, 3)])

    def test_split_seed_memory_results_equal_file_assembly(self):
        args = self.arguments()
        baseline = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(baseline.get("complete"))
        with use_simulation_pool(self.pool), patch.object(BattleEngine, "_run_batches",
                                                         side_effect=AssertionError("unexpected disk spill")):
            measured = self.engine.run(BATTLE_NAME, args)
        self.assertEqual(measured, baseline)

    def test_reuse_resets_validation_counters_and_seeds(self):
        args = self.arguments()
        args.update(target={"kind": "fixed"}, trials=1, aggregation=False)
        payload = dict(operation="experiment", input=args, clock=clock_for(args), player_skills=None)
        with use_simulation_pool(self.pool), resident_battles(self.engine, payload) as workers:
            first = workers.run(payload)
            invalid = workers.run(dict(payload,input=dict(args, plans=[])))
            self.assertEqual((invalid["failure_stage"], invalid["simulations"]), ("preflight",0))
            workers.run(dict(payload, input=dict(args, seed=1, trials=3)))
            self.assertEqual(first, workers.run(payload))
            self.assertEqual(len(workers.workers), 1)
            self.assertEqual(workers.workers[0].starts, 1)
            child = workers.workers[0].process
        self.assertIsNotNone(child.poll())

    def test_partial_simulation_preserves_successful_blocks(self):
        args = self.arguments()
        payload = dict(operation="experiment", input=args, clock=clock_for(args))
        manifest = dict(ranges=[[0, 2], [2, 4]], simulations=4, axes={"trials": 2})

        def sample(worker, data, limit):
            if json.loads(data)["batch"]["start"] == 2:
                return b'{"error":"failed"}'
            return b'{"blocks":[{"start":0,"summary":{}}]}'

        with use_simulation_pool(self.pool), resident_battles(self.engine, payload) as workers:
            with patch.object(_Worker, "exchange", sample):
                result = workers.run(payload, manifest)
        self.assertFalse(result["complete"])
        self.assertEqual(result["simulations"], 2)
        self.assertEqual(result["partial_blocks"], [{"start": 0, "summary": {}}])
        self.assertEqual(result["batch_progress"]["failed"], [dict(start=2, end=4, reason="failed")])

    def test_large_sweep_spills_without_replaying_any_sample(self):
        args = self.arguments()
        payload = dict(operation="experiment", input=args, clock=clock_for(args))
        manifest = dict(ranges=[[i, i + 1] for i in range(121)], simulations=121, axes={"trials": 1})
        calls = []

        def sample(worker, data, limit):
            start = json.loads(data)["batch"]["start"]
            calls.append(start)
            if start == 51:
                raise ValueError("single segment over limit")
            return json.dumps({"blocks": [{"start": start}]}).encode()

        def invoke(engine, request, parts=None):
            if parts is None:
                self.assertEqual(request["batch"], dict(mode="sample", start=51, end=52))
                return {"blocks": [{"start": 51}]}
            self.assertEqual(json.loads((parts / "index.json").read_bytes()), manifest["ranges"])
            for i in range(121):
                self.assertEqual(json.loads((parts / f"{i}.json").read_bytes()), {"blocks": [{"start": i}]})
            return dict(complete=True, simulations=121)

        with use_simulation_pool(self.pool), resident_battles(self.engine, payload) as workers:
            with patch.object(_Worker, "exchange", sample), patch.object(BattleEngine, "_invoke", invoke), \
                    patch("stronghold.battle_workers._MAX_ASSEMBLY", 100), self.assertLogs("stronghold.battle_workers"):
                result = workers.run(payload, manifest)
        self.assertTrue(result["complete"])
        self.assertEqual(sorted(calls), list(range(121)))

    def test_matrix_uses_one_shared_pool_across_groups(self):
        gear = ["进阶精准狙击镜","进阶可靠怀表","进阶加速维式重锤","进阶灵巧涡轮手套",
                "进阶维式重锤","进阶阿戈尔重刃","进阶迅捷作战粮","进阶奥术法阵","汲取者之镰"]
        args = dict(plans=[dict(label="基准", units=[dict(name="贝洛内",skill=1)])],
                    matrix=dict(equipment=dict(slot="贝洛内",pool=gear,choose=2,top=5)),
                    target={"kind":"fixed"}, time_s=8,seed=771,trials=1)
        control = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(control.get("complete"),control.get("warnings"))
        with use_simulation_pool(self.pool), self.assertLogs("stronghold.battle_workers", level="INFO") as events:
            actual = self.engine.run(BATTLE_NAME, args)
        self.assertEqual(control, actual)
        self.assertEqual(len(events.output),1)
        self.assertIn("starts=2 jobs=2",events.output[0])

    def test_broken_engine_pipe_restarts_with_same_input(self):
        args = dict(self.arguments(),target={"kind":"fixed"},trials=1,aggregation=False)
        payload = dict(operation="experiment",input=args,clock=clock_for(args))
        original = _Worker.exchange
        failed = []
        def interrupt(worker, data, limit):
            if not failed:
                failed.append(True)
                raise EOFError()
            return original(worker, data, limit)
        with use_simulation_pool(self.pool), resident_battles(self.engine, payload) as workers:
            with patch.object(_Worker,"exchange",interrupt):
                result = workers.run(payload)
            self.assertTrue(result["complete"])
            self.assertEqual(result["simulations"], 3)
