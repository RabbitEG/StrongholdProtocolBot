"""Export PRTS source revisions and the structured roster, without article text."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def export_index(database: Path) -> dict:
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        version = {
            row["key"]: json.loads(row["value"]) for row in connection.execute(
                "SELECT key, value FROM metadata WHERE key IN "
                "('season', 'sequence', 'patch', 'patch_date', 'fetched_at', 'calculator_baseline') ORDER BY key"
            )
        }
        sources = [dict(row) for row in connection.execute(
            "SELECT kind, title, revision, url FROM sources ORDER BY kind, title"
        )]
        roster = []
        for row in connection.execute(
            "SELECT r.tier, r.names, r.covenants, r.trait_category, r.trait_status, s.revision AS source_revision "
            "FROM roster_entries AS r JOIN passages AS p ON r.passage_id = p.id "
            "JOIN sources AS s ON p.source_id = s.id ORDER BY r.tier, r.names"
        ):
            entry = dict(row)
            entry["names"] = json.loads(entry["names"])
            entry["covenants"] = json.loads(entry["covenants"])
            roster.append(entry)
    return {"schema_version": 1, "version": version, "sources": sources, "roster": roster}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(export_index(args.database), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
