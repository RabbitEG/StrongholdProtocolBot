import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lxml import html

from stronghold import ingest
from stronghold.store import SCHEMA


def add_source(connection, title, kind):
    connection.execute("INSERT INTO sources(title, kind, url, revision) VALUES (?, ?, ?, 1)",
                       (title, kind, "https://example.invalid/" + title))
    return 1


class SnapshotReplacementTest(unittest.TestCase):
    def test_partial_refresh_preserves_existing_database_and_full_refresh_replaces_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "knowledge.sqlite3"
            with sqlite3.connect(path) as connection:
                connection.executescript(SCHEMA)
                connection.execute("INSERT INTO metadata VALUES ('operator_coverage', ?)", (json.dumps("roster"),))
                for title, kind in ((ingest.LOG, "patch"), (ingest.ROSTER, "roster"), ("Old", "operator")):
                    add_source(connection, title, kind)
            old_contents = path.read_bytes()

            class FakeWiki:
                fail = True

                def __init__(self, delay):
                    pass

                def fetch(self, title, kind):
                    if title == "Old" and self.fail:
                        raise ingest.SourceUnavailable("temporary failure")
                    return ingest.Source(title, kind, 1, html.fromstring("<div>text</div>"))

            def save_metadata(connection, source, all_operators):
                connection.execute("INSERT INTO metadata VALUES ('operator_coverage', ?)",
                                   (json.dumps("roster" if all_operators else "selected"),))

            with patch.object(ingest, "Wiki", FakeWiki), \
                 patch.object(ingest, "BASE_PAGES", {ingest.LOG: "patch", ingest.ROSTER: "roster"}), \
                 patch.object(ingest, "BOSSES", ()), \
                 patch.object(ingest, "EXAMPLE_OPERATORS", ()), \
                 patch.object(ingest, "REINFORCEMENT_PAGES", {}), \
                 patch.object(ingest, "roster_operators", return_value=["Old"]), \
                 patch.object(ingest, "_save_metadata", side_effect=save_metadata), \
                 patch.object(ingest, "_insert_source", side_effect=add_source_from_object), \
                 patch.object(ingest, "_index_mechanics"):
                with self.assertRaisesRegex(RuntimeError, "覆盖比原资料库少"):
                    ingest.refresh(path, 0, all_operators=True)
                self.assertEqual(path.read_bytes(), old_contents)
                FakeWiki.fail = False
                ingest.refresh(path, 0, all_operators=True)
            with sqlite3.connect(path) as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM sources").fetchone()[0], 3)
                self.assertEqual(json.loads(connection.execute(
                    "SELECT value FROM metadata WHERE key='operator_coverage'").fetchone()[0]), "roster")

    def test_incremental_update_cannot_silently_remove_a_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"k.sqlite3"
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA)
                add_source(db,"甲","operator")
            with self.assertRaises(RuntimeError):
                with ingest._upgrade_snapshot(path) as new:
                    new.execute("DELETE FROM sources")
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM sources").fetchone()[0],1)

    def test_revision_and_content_diff_and_safe_rollback(self):
        from stronghold.knowledge_versions import compare, restore, identity
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"k.sqlite3"
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA)
                add_source(db,"甲","operator")
                add_source(db,"乙","mechanic")
            original=identity(path)
            with ingest._upgrade_snapshot(path) as new:
                new.execute("UPDATE sources SET revision=2 WHERE id=1")
                new.execute("INSERT INTO passages VALUES (1,2,'a','b','c','text')")
            backup=path.parent/".knowledge-history"/(original+".sqlite3")
            self.assertEqual(len(compare(backup,path)['changes']),2)
            current=identity(path)
            with self.assertRaises(ValueError):
                restore(path,original,original)
            self.assertEqual(identity(path),current)
            restore(path,original,current)
            self.assertEqual(identity(path),original)
            self.assertTrue(backup.with_name(current+'.sqlite3').exists())

    def test_selected_refresh_cannot_replace_roster_snapshot_even_when_sources_match(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "knowledge.sqlite3"
            with sqlite3.connect(path) as old, sqlite3.connect(":memory:") as new:
                old.executescript(SCHEMA)
                new.executescript(SCHEMA)
                old.execute("INSERT INTO metadata VALUES ('operator_coverage', ?)", (json.dumps("roster"),))
                new.execute("INSERT INTO metadata VALUES ('operator_coverage', ?)", (json.dumps("selected"),))
                old.commit()
                with self.assertRaisesRegex(RuntimeError, "干员覆盖由 roster 降为 selected"):
                    ingest._validate_snapshot_replacement(new, path)


def add_source_from_object(connection, source):
    return add_source(connection, source.title, source.kind)
