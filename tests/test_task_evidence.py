import gzip
import json
import os
import tempfile
import unittest
from pathlib import Path

from stronghold.task_evidence import EvidenceStore


class TaskEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = EvidenceStore(self.root, 42, "patch=1.0.1;engine=abc")

    def test_local_review_does_not_date_old_records_by_the_time_a_file_was_copied(self):
        import hashlib
        from unittest.mock import patch
        with patch("stronghold.task_evidence.time_ns", return_value=2_000_000_000):
            self.store.save("calculate_python", "{}", dict(result=5))
        path, = self.store.directory.glob("*.json.gz")
        self.assertEqual(self.store.proposal_evidence(2)[1][0]["timing"], "先后未知")
        data = json.loads(gzip.decompress(path.read_bytes()))
        del data["sha256"], data["saved_ns"]
        raw = json.dumps(data, ensure_ascii=False, separators=(",",":")).encode()
        path.write_bytes(gzip.compress(raw[:-1] + b',"sha256":"' + hashlib.sha256(raw).hexdigest().encode() + b'"}'))
        os.utime(path, (100, 100))
        summary, rows = self.store.proposal_evidence(2)
        self.assertIn('"result":5', summary)
        self.assertEqual(rows[0]["timing"], "先后未知")
        self.assertIsNone(rows[0]["saved_at"])

    def test_restart_and_normalized_arguments(self):
        self.store.save("calculate_python", '{"b":2,"a":1}', {"result": {"value": 123}})
        resumed = EvidenceStore(self.root, 42, "patch=1.0.1;engine=abc")
        self.assertEqual(resumed.lookup("calculate_python", '{"a": 1, "b": 2}'), {"result": {"value": 123}})
        self.assertEqual(resumed.previous(), [("calculate_python", '{"a":1,"b":2}', {"result": {"value": 123}})])
        self.assertIn('"value":123', resumed.summary())
        self.assertIn('"a":1', resumed.summary())

    def test_new_task_new_version_and_inputs_never_reuse(self):
        self.store.save("calculate_python", '{"x":1}', {"value": 7})
        self.assertIsNone(EvidenceStore(self.root, 43, self.store.version).lookup("calculate_python", '{"x":1}'))
        self.assertIsNone(EvidenceStore(self.root, 42, "new-engine").lookup("calculate_python", '{"x":1}'))
        self.assertIsNone(self.store.lookup("calculate_python", '{"x":2}'))
        self.assertIsNone(self.store.lookup("another_tool", '{"x":1}'))

    def test_replay_order_survives_timestamp_ties_and_clock_changes_after_resume(self):
        from unittest.mock import patch
        with patch("stronghold.task_evidence.time_ns", side_effect=[400, 400, 200, 100]):
            for n in (3, 1, 2):
                self.store.save("step", json.dumps({"n": n}), {"value": n})
            for path in self.store.directory.glob("*.json.gz"):
                os.utime(path, ns=(50, 50))
            resumed = EvidenceStore(self.root, 42, self.store.version)
            self.assertEqual([r["value"] for _, _, r in resumed.previous()], [3, 1, 2])
            resumed.save("step", '{"n":4}', {"value": 4})
            self.assertEqual([r["value"] for _, _, r in self.store.previous()], [3, 1, 2, 4])

    def test_error_and_partial_results_never_replace_completed_result(self):
        name, args = "run_battle_experiment", '{"plans":[]}'
        self.store.save(name, args, {"complete": True, "simulations": 10})
        for incomplete in ({"error": "failed"}, {"complete": False, "partial_blocks": [1]},
                           {"simulations": 10}, {"complete": True, "batch_progress": {"total": 3, "completed": 2}},
                           {"complete": True, "plans": [{"points": [{"complete": False}]}]}):
            self.store.save(name, args, incomplete)
            self.assertEqual(self.store.lookup(name, args), {"complete": True, "simulations": 10})
        self.assertEqual(len(self.store.previous()), 1)
        other = EvidenceStore(self.root, 3, self.store.version)
        other.save(name, args, {"complete": False, "partial_blocks": [1]})
        self.assertIsNone(other.lookup(name, args))
        self.assertEqual(other.previous(), [])

    def test_repeat_save_deduplicates_and_uses_latest(self):
        self.store.save("calculate_python", '{"x":1}', {"value": 1})
        self.store.save("calculate_python", '{ "x": 1 }', {"value": 2})
        self.assertEqual(self.store.lookup("calculate_python", '{"x":1}'), {"value": 2})
        self.assertEqual(len(self.store.previous()), 1)

    def test_same_program_distinct_samples_survive_without_reordering_duplicates(self):
        name, args = "calculate_python", '{"code":"same","inputs":{"n":10}}'
        other = '{"inputs": {"n": 10}, "code": "same"}'
        def sample(n):
            return dict(execution="isolated_python", result={"count": n, "size": 10})
        self.assertTrue(self.store.save(name, args, sample(5)))
        self.assertTrue(self.store.save(name, other, sample(6)))
        self.assertFalse(self.store.save(name, args, dict(result={"size":10, "count":5}, execution="isolated_python")))
        self.assertFalse(self.store.save(name, args, sample(6)))
        self.assertFalse(self.store.save(name, args, dict(sample(7), partial_sources=["incomplete"])))
        resumed = EvidenceStore(self.root, self.store.task_id, self.store.version)
        self.assertIsNone(resumed.lookup(name, args))
        self.assertEqual(resumed.previous(), [(name, args, sample(5)), (name, args, sample(6))])
        self.assertIn('"count":5', resumed.summary())
        self.assertIn('"count":6', resumed.summary())
        self.assertNotIn('"count":7', resumed.summary())
        self.assertEqual(len(resumed.diagnostics()), 1)
        self.assertEqual(len(list(resumed.for_review(name))), 2)
        self.assertFalse(EvidenceStore(self.root, self.store.task_id, "new").previous())

    def test_alternate_sample_is_bound_to_result_and_input(self):
        name, args = "calculate_python", '{"code":"same"}'
        first = dict(execution="isolated_python", result={"count": 8})
        self.store.save(name, args, first)
        self.store.save(name, args, dict(first, result={"count": 9}))
        variant, = self.store.directory.glob("*.*.json.gz")
        swapped = variant.with_name(variant.name.split(".")[0] + "." + "a"*64 + ".json.gz")
        variant.rename(swapped)
        self.assertEqual(self.store.previous(), [(name, args, first)])
        self.assertEqual(self.store.lookup(name, args), first)

    def test_concurrent_trials_publish_each_distinct_result_once(self):
        from concurrent.futures import ThreadPoolExecutor
        def save(n):
            return self.store.save("calculate_python", '{"code":"same"}',
                                   dict(execution="isolated_python", result={"n": n}))
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(save, [1, 2, 3, 1, 2, 3, 1, 2])), 3)
        self.assertCountEqual([r["result"]["n"] for _, _, r in self.store.previous()], [1, 2, 3])
        self.assertFalse(list(self.store.directory.glob(".evidence-*")))

    def test_partial_statistics_never_replace_complete_ones_or_become_review_methods(self):
        name, args = "calculate_python", '{"code":"private_program","battle_result_ids":[1]}'
        partial = dict(execution="isolated_python", result={"mean": 773, "padding": "字" * 5600},
                       partial_sources=[{"usable": ["a"]}], additional_sources=[{"usable": ["b"]}])
        self.assertFalse(self.store.save(name, args, partial))
        self.assertIsNone(self.store.lookup(name, args))
        self.assertEqual(self.store.previous(), [])
        self.assertFalse(self.store.summary())
        self.assertEqual(list(self.store.for_review(name)), [])
        diagnostic, = self.store.diagnostics()
        self.assertIn("统计范围", diagnostic["reason"])
        self.assertNotIn("private_program", str(diagnostic))
        self.assertNotIn("mean", str(diagnostic))
        complete = dict(execution="isolated_python", result={"mean": 312})
        source = self.store.save_record("run_battle_experiment", "{}", dict(complete=True, battle_result_id=1))
        self.assertTrue(self.store.save(name, args, dict(complete, _dependencies=[source])))
        self.assertFalse(self.store.save(name, args, partial))
        self.assertEqual(self.store.lookup(name, args), complete)
        self.assertNotIn("773", self.store.summary())
        self.assertEqual(len(self.store.diagnostics()), 1)

    def test_unavailable_source_excludes_only_dependent_programs_across_readers(self):
        name, args = "calculate_python", '{"code":"derived","battle_result_ids":[3]}'
        battle = "run_battle_experiment"
        src = self.store.save_record(battle, "{}", dict(complete=True, battle_result_id=3))
        token = self.store.save_record(name, args, dict(execution="isolated_python", result={"measured":321}, _dependencies=[src]))
        self.assertEqual(self.store.inspect_record(token)["result"], dict(execution="isolated_python", result={"measured":321}))
        self.store.save(name, '{"code":"direct"}', dict(execution="isolated_python", result={"other":17}))
        self.assertIn('"measured":321', self.store.summary())
        self.assertNotIn("_dependencies", self.store.summary())
        self.assertEqual(len(list(self.store.for_review(name))), 2)
        original, = self.store.directory.glob("*.battle-3.json.gz")
        self.store.save(battle, '{"different":true}', dict(complete=True, battle_result_id=3))
        for failure in ("duplicate", "damaged", "missing"):
            with self.subTest(failure=failure):
                if failure == "damaged":
                    for path in self.store.directory.glob("*.battle-3.json.gz"):
                        if path != original:
                            path.unlink()
                    original.write_bytes(b"incomplete")
                if failure == "missing":
                    original.unlink()
                resumed = EvidenceStore(self.root, 42, self.store.version)
                self.assertNotIn("measured", resumed.summary())
                self.assertNotIn("measured", resumed.proposal_evidence(0)[0])
                self.assertEqual(len(resumed.proposal_evidence(0)[1]), 1)
                with self.assertRaises(ValueError):
                    resumed.inspect_record(token)
                self.assertIsNone(resumed.lookup(name, args))
                self.assertIsNone(resumed.lookup(battle, "{}"))
                self.assertEqual(list(resumed.for_review(name)), [({"code":"direct"}, 2)])
                self.assertEqual(resumed.last_battle_id, 3)
                self.assertEqual(resumed.previous()[0][2]["result"], {"other":17})

    def test_older_unnumbered_inputs_still_validate_only_in_the_original_order(self):
        import hashlib
        args = '{"time_s":10}'
        self.store.save("run_battle_experiment", args, {"complete":True})
        self.store.save("calculate_python", '{"battle_result_ids":[1]}',
                        dict(result={"ok":1}, _dependencies=[hashlib.sha256(args.encode()).hexdigest()]))
        self.store.save("calculate_python", '{"battle_result_ids":[2]}',
                        dict(result={"wrong":1}, _dependencies=[hashlib.sha256(args.encode()).hexdigest()]))
        self.assertEqual(self.store.previous()[-1][2], {"result":{"ok":1}})
        self.assertNotIn("wrong", self.store.summary())

    def test_recheck_older_checkpoints_that_admitted_partial_statistics(self):
        from unittest.mock import patch
        name, args = "calculate_python", '{"code":"private_program"}'
        with patch("stronghold.task_evidence._reusable", return_value=True):
            self.store.save(name, args, dict(execution="isolated_python", result={"mean": 773},
                                             partial_sources=[{"usable": ["a"]}]))
        self.assertIsNone(self.store.lookup(name, args))
        self.assertFalse(self.store.previous())
        self.assertFalse(self.store.summary())
        self.assertFalse(list(self.store.for_review(name)))

    def test_failure_details_are_scoped_bounded_and_exclude_failed_code_and_output(self):
        self.store.save("calculate_python", '{"code":"private_source"}',
                        dict(error="private_stderr",result=dict(value="private_value")))
        self.store.save("run_battle_experiment",'{"time_s":45,"sample_every_s":0.2,"target":{"kind":"fixed","resistance":30}}',
                        dict(error="请增大采样间隔",complete=False,partial_blocks=["private_rows"]))
        rows = self.store.diagnostics()
        self.assertEqual(len(rows),2)
        self.assertNotIn("private_",str(rows))
        battle = next(r for r in rows if r["tool"]=="run_battle_experiment")
        self.assertIn("采样间隔",battle["reason"])
        self.assertEqual(battle["parameters"],dict(time_s=45,sample_every_s=0.2,target={"resistance":30}))
        self.assertFalse(self.store.previous())
        self.assertFalse(self.store.summary())
        self.assertFalse(EvidenceStore(self.root,43,self.store.version).diagnostics())
        self.assertFalse(EvidenceStore(self.root,42,"different").diagnostics())
        for i in range(10):
            self.store.save("compute",json.dumps({"seed":i}),{"complete":False})
        self.assertEqual(len(self.store.diagnostics()),8)

    def test_failed_checkpoint_validation_is_separate_from_successful_reuse(self):
        args = '{"time_s":30}'
        name = "run_battle_experiment"
        self.store.save(name,args,{"error":"sample"})
        failed = next(self.store.directory.glob("*.partial.json.gz"))
        self.assertIsNone(self.store.lookup(name,args))
        self.store.save(name,args,{"complete":True,"simulations":4})
        self.assertEqual(len(self.store.diagnostics()),1)
        self.assertEqual(len(self.store.previous()),1)
        success = next(p for p in self.store.directory.iterdir() if p != failed)
        data = failed.read_bytes()
        failed.write_bytes(success.read_bytes())
        self.assertFalse(self.store.diagnostics())
        failed.write_bytes(data[:15])
        self.assertFalse(self.store.diagnostics())
        self.assertEqual(self.store.lookup(name,args)["simulations"],4)

    def test_invalid_or_ambiguous_json_is_rejected(self):
        for arguments in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":1e9999}', '[]', 'not-json'):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.store.save("compute", arguments, {"value": 1})
        with self.assertRaises(ValueError):
            self.store.save("../evil", '{}', {"value": 1})
        with self.assertRaises(ValueError):
            self.store.save("compute", '{}', {"value": float("nan")})
        self.assertFalse(self.store.directory.exists())

    def test_corrupt_or_modified_records_are_ignored(self):
        self.store.save("compute", '{"x":1}', {"value": 1})
        path = next(self.store.directory.glob("*.json.gz"))
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            data = json.load(stream)
        data["arguments"] = '{"x":2}'
        with gzip.open(path, "wt", encoding="utf-8") as stream:
            json.dump(data, stream)
        self.assertIsNone(self.store.lookup("compute", '{"x":1}'))
        self.assertEqual(self.store.previous(), [])
        path.write_bytes(b"corrupt gzip")
        self.assertIsNone(self.store.lookup("compute", '{"x":1}'))

    def test_recompressed_modified_result_is_rejected(self):
        self.store.save("compute", "{}", {"value": 1})
        path = next(self.store.directory.glob("*.json.gz"))
        data = json.loads(gzip.decompress(path.read_bytes()))
        data["result"]["value"] = 2
        path.write_bytes(gzip.compress(json.dumps(data).encode()))
        self.assertIsNone(self.store.lookup("compute", "{}"))

    def test_empty_summary_and_private_permissions(self):
        self.assertEqual(self.store.summary(), "")
        self.store.save("compute", '{}', {"value": 1})
        path = next(self.store.directory.glob("*.json.gz"))
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.store.directory.stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main()
