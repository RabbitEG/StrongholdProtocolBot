"""CN table update regressions. No live API, production database or assets."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stronghold import operator_data as data, operator_index as index, operator_update as update


class DownloadTest(unittest.TestCase):
    def test_caches_by_verified_content_and_does_not_mix_revisions(self):
        with TemporaryDirectory() as work:
            cache = Path(work)
            blobs = {k: json.dumps({"table": k}).encode() for k in data.REQUIRED}
            listing = [{"name": k+".json", "type": "file", "size": len(b), "sha": update._git_blob(b)}
                       for k, b in blobs.items()]
            by_sha = {update._git_blob(v): v for v in blobs.values()}
            calls = []
            def fetch(where, limit, *, blob=False):
                calls.append(where)
                if blob:
                    return by_sha[where.rsplit("/", 1)[-1]]
                if where.startswith("commits?"):
                    return json.dumps([{"sha": "e"*40}]).encode()
                self.assertTrue(where.endswith("?ref="+"e"*40))
                return json.dumps(listing).encode()
            with patch.object(update, "_fetch", fetch):
                for n in range(2):
                    with update.downloaded(cache) as (snapshot, rev):
                        self.assertEqual(rev, "e"*40)
                        self.assertTrue(all((snapshot/(k+".json")).read_bytes() == b for k,b in blobs.items()))
                    self.assertFalse(snapshot.exists())
                self.assertEqual(sum(s.startswith("git/") for s in calls), len(blobs))
                key = next(iter(by_sha))
                (cache/key).write_bytes(b"broken")
                with update.downloaded(cache):
                    self.assertEqual((cache/key).read_bytes(), by_sha[key])
                (cache/key).write_bytes(b"stale")
                by_sha[key] = b"wrong"
                with self.assertRaisesRegex(ValueError, "校验失败"):
                    with update.downloaded(cache):
                        self.fail("damaged response was used")
                self.assertFalse(list(cache.glob("index-*")))

    def test_revision_must_be_a_full_content_id(self):
        with self.assertRaisesRegex(ValueError, "版本号"), update.downloaded(Path("."), revision="../../untrusted"):
            self.fail("unsafe path was accepted")


class IdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "operators.sqlite3"

    def test_missing_previous_mapping_or_table_is_rejected(self):
        with closing(sqlite3.connect(self.path)) as old, closing(sqlite3.connect(":memory:")) as new:
            for db in (old, new):
                db.execute("CREATE TABLE operators (char_id,name,stars,profession,branch)")
                db.execute("INSERT INTO operators VALUES ('char_1','A',4,'医疗','医师')")
                db.commit()
            old.execute("CREATE TABLE operator_skills (char_id,slot,skill_id)")
            old.execute("INSERT INTO operator_skills VALUES ('char_1',1,'id1')")
            old.commit()
            with self.assertRaisesRegex(ValueError, "缺少原有"):
                data.preserve_coverage(new, self.path)
            new.execute("CREATE TABLE operator_skills (char_id,slot,skill_id)")
            new.execute("INSERT INTO operator_skills VALUES ('char_1',1,'id2')")
            with self.assertRaisesRegex(ValueError, "归属改变"):
                data.preserve_coverage(new, self.path)
            new.execute("UPDATE operator_skills SET skill_id='id1'")
            data.preserve_coverage(new, self.path)
            new.execute("UPDATE operators SET branch='其他'")
            with self.assertRaisesRegex(ValueError, "归属改变"):
                data.preserve_coverage(new, self.path)

    def test_partial_or_corrupt_tables_never_replace_a_live_directory(self):
        with closing(sqlite3.connect(self.path)) as old:
            old.execute("CREATE TABLE operators (char_id,name,stars,profession,branch)")
        before = self.path.read_bytes()
        from stronghold.pool_state import snapshot
        names = {u["name"] for u in snapshot()["operators"] if not u["special"]}
        names.update("样本" + str(i) for i in range(443))
        rows = [dict(dict.fromkeys(index.FIELDS.values(), ""), name=name, char_id=f"char_{i}", stars=4, sort_id=i)
                for i, name in enumerate(sorted(names))]
        # Other tables can exist in the directory but missing ones may not be skipped.
        profile = self.path.with_name("character_table.json")
        profile.write_text("{}")
        with self.assertRaisesRegex(ValueError, "文件缺失"):
            index.publish(rows, 1, self.path, game_dir=self.path.parent)
        self.assertEqual(before, self.path.read_bytes())
        profile.write_text('{"id":1,"id":2}')
        with self.assertRaisesRegex(ValueError, "重复字段"):
            index.publish(rows, 1, self.path, game_dir=self.path.parent)
        self.assertEqual(before, self.path.read_bytes())

    def test_unsupported_templates_and_missing_catalog_do_not_fall_back_to_base(self):
        self.assertIsNone(data.by_id(self.path, "char_001_demo"))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE names (name TEXT)")
        self.assertIsNone(data.by_id(self.path, "char_001_demo"))
        self.assertIsNone(data.by_id(self.path, "not-an-id"))

