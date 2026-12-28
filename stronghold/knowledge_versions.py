"""Offline comparison and reversible activation of a PRTS SQLite snapshot."""

import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile


def identity(path):
    if not path.is_file():
        return None
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _index(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("资料库完整性核验失败")
        sources = {}
        has_roster = db.execute("SELECT 1 FROM sqlite_master WHERE name='roster_entries'").fetchone()
        hashes = {}
        keys = {}
        for pk, kind, title, rev in db.execute("SELECT id,kind,title,revision FROM sources"):
            keys[pk] = (kind, title)
            hashes[pk] = hashlib.sha256()
            sources[keys[pk]] = {"revision": rev, "passages": 0}
        query = (
            "SELECT p.source_id,p.section,p.anchor,p.subject,p.text"
            + (
                ",r.names,r.tier,r.covenants,r.initial_trait,r.elite_trait,r.trait_category,r.trait_status"
                if has_roster
                else ""
            )
            + " FROM passages p "
            + ("LEFT JOIN roster_entries r ON r.passage_id=p.id " if has_roster else "")
            + "ORDER BY p.id"
        )
        for pk, *row in db.execute(query):
            hashes[pk].update(json.dumps(row, ensure_ascii=False).encode())
            sources[keys[pk]]["passages"] += 1
        for pk, h in hashes.items():
            sources[keys[pk]]["sha256"] = h.hexdigest()
        patch = db.execute("SELECT value FROM metadata WHERE key='patch'").fetchone()
        return sources, json.loads(patch[0]) if patch else None


def compare(before, after):
    old, prev = _index(before)
    new, patch = _index(after)
    changes = [
        dict(kind=k[0], title=k[1], before=old.get(k), after=new.get(k))
        for k in sorted(old.keys() | new.keys())
        if old.get(k) != new.get(k)
    ]
    return dict(
        before=identity(before), after=identity(after), previous_patch=prev, patch=patch, changes=changes
    )


def activate(database, staging, expected):
    """Publish once under a local writer lock. Abort if the base changed during import."""
    history = database.parent / ".knowledge-history"
    history.mkdir(mode=0o700, exist_ok=True)
    with (history / "writer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if expected != identity(database) or any(
            Path(str(database) + ext).exists() for ext in ("-wal", "-journal")
        ):
            raise ValueError("资料库已变化或有写入，请重新核对。")
        if expected:
            backup = history / (expected + ".sqlite3")
            if not backup.exists():
                with tempfile.NamedTemporaryFile(dir=history) as stream:
                    with database.open("rb") as src:
                        shutil.copyfileobj(src, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                    os.link(stream.name, backup)
            if identity(backup) != expected:
                raise ValueError("旧资料备份校验不通过，未切换。")
            diff = compare(backup, staging)
            (history / (expected + "-" + diff["after"] + ".json")).write_text(
                json.dumps(diff, ensure_ascii=False, indent=2)
            )
        staging.replace(database)


def restore(database, revision, current):
    if not re.fullmatch("[0-9a-f]{64}", revision) or not current:
        raise ValueError("请提供完整的旧版和当前资料摘要")
    backup = database.parent / ".knowledge-history" / (revision + ".sqlite3")
    with tempfile.TemporaryDirectory(dir=database.parent) as tmp:
        candidate = Path(tmp) / "recover.sqlite3"
        shutil.copyfile(backup, candidate)
        if identity(candidate) != revision:
            raise ValueError("指定备份的摘要不符。")
        activate(database, candidate, current)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--compare", type=Path)
    options.add_argument("--restore", nargs=2, metavar=("BACKUP_SHA256", "CURRENT_SHA256"))
    args = parser.parse_args()
    if args.restore:
        restore(args.db, *args.restore)
    print(
        json.dumps(
            compare(args.db, args.compare) if args.compare else {"sha256": identity(args.db)},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
