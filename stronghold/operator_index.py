"""Local PRTS operator-directory snapshot, independent of the Stronghold roster."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sqlite3

PATH = Path(__file__).resolve().parents[1] / "data" / "operators.sqlite3"
GAME_DIR = PATH.parents[1] / "private" / "operators"
URL = "https://prts.wiki/w/干员一览"
# Keep every data-* field from the directory. PRTS rarity is zero-based.
FIELDS = {
    'char-id': 'char_id', 'zh': 'name', 'id': 'number', 'en': 'en', 'ja': 'ja',
    'nation': 'nation', 'group': 'organization', 'team': 'team', 'logo': 'logo',
    'ingame-faction': 'factions', 'ingame-hidden-faction': 'hidden_factions',
    'rarity': 'stars', 'profession': 'profession', 'subprofession': 'branch',
    'race': 'race', 'sex': 'sex', 'birth-place': 'birthplace', 'position': 'position',
    'tag': 'tags', 'obtain-method': 'obtain_method', 'sortid': 'sort_id',
    'hp': 'hp', 'atk': 'atk', 'def': 'defense', 'res': 'resistance', 'cost': 'cost',
    'block': 'block', 're-deploy': 'redeploy', 'interval': 'attack_interval',
    'potential': 'potential', 'trust': 'trust', 'phy': 'physical_strength',
    'flex': 'mobility', 'tolerance': 'resilience', 'plan': 'tactical_acumen',
    'skill': 'combat_skill', 'adapt': 'arts_adaptability',
}


def parse(body):
    rows = []
    for node in body.xpath('.//*[@data-char-id and @data-zh]'):
        row = {column: node.get('data-' + key) for key, column in FIELDS.items()}
        if None in row.values() or not row['name'] or not row['char_id']:
            raise ValueError("PRTS 干员一览字段不完整")
        row['stars'] = int(row['stars']) + 1
        row['sort_id'] = int(row['sort_id'])
        if not 1 <= row['stars'] <= 6:
            raise ValueError("PRTS 星级超出范围")
        rows.append(row)
    return rows


def import_game_data(db, folder):
    """Optional CN game tables, keyed by char_id rather than localized names."""
    folder = Path(folder)
    if (folder / "character_table.json").exists():
        from .operator_data import import_tables
        return import_tables(db, folder)

    def load(stem):
        with (folder / (stem + '.jsonl')).open(encoding='utf8') as f:
            return dict(json.loads(line) for line in f)

    def dump(value):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'))

    operators = load("character_table") | load("char_patch_table")
    skills = load("skill_table") | load("patch_skills")
    db.execute("CREATE TABLE game_data (char_id TEXT PRIMARY KEY REFERENCES operators, profile TEXT NOT NULL)")
    db.execute("CREATE TABLE skills (skill_id TEXT PRIMARY KEY, title TEXT NOT NULL, data TEXT NOT NULL)")
    db.execute("CREATE TABLE operator_skills (char_id TEXT REFERENCES operators, slot INTEGER, "
               "skill_id TEXT REFERENCES skills, PRIMARY KEY(char_id,slot))")
    db.executemany("INSERT INTO skills VALUES (?,?,?)",
                   ((k, v['levels'][0]['name'], dump(v)) for k,v in skills.items()))
    for char_id, name, stars in db.execute("SELECT char_id,name,stars FROM operators").fetchall():
        op = operators.get(char_id)
        if op is None:
            continue
        if op['name'] != name.partition('(')[0] or op['rarity'] != f'TIER_{stars}':
            raise ValueError(f"PRTS 与本篇游戏数据不一致，请核对 {name}")
        db.execute("INSERT INTO game_data VALUES (?,?)", (char_id, dump(op)))
        db.executemany("INSERT INTO operator_skills VALUES (?,?,?)",
                       ((char_id, n, s['skillId']) for n, s in enumerate(op['skills'], 1)))


def publish(rows, revision, path=PATH, *, game_dir=None):
    """Build separately and atomically replace after checking coverage."""
    from .pool_state import snapshot
    from .operator_data import preserve_coverage
    names = {row["name"] for row in rows}
    native = {o["name"] for o in snapshot()["operators"] if not o["special"]}
    if len(names) != len(rows) or len(names) < 443 or not native <= names:
        raise ValueError("干员一览缺失或重复，保留旧库")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix=".operators-") as folder:
        tmp = Path(folder) / path.name
        tmp.touch(mode=0o600)
        with closing(sqlite3.connect(tmp)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            columns = ",".join(k + (" INTEGER" if k in ("stars", "sort_id") else " TEXT")
                               + " NOT NULL" for k in FIELDS.values())
            db.execute(f"CREATE TABLE operators ({columns}, PRIMARY KEY(char_id), UNIQUE(name))")
            db.execute("CREATE TABLE snapshot (source TEXT, revision INTEGER, fetched TEXT)")
            db.execute("INSERT INTO snapshot VALUES (?,?,?)", (URL, revision, datetime.now(timezone.utc).isoformat()))
            db.execute("CREATE TABLE membership (char_id TEXT REFERENCES operators, faction TEXT, hidden INTEGER,"
                       "PRIMARY KEY(faction,hidden,char_id))")
            db.executemany("INSERT INTO operators VALUES (" + ",".join(":"+c for c in FIELDS.values()) + ")", rows)
            db.executemany("INSERT INTO membership VALUES (?,?,?)", (
                (row['char_id'], token.strip(), hidden) for row in rows
                for hidden, key in enumerate(('factions', 'hidden_factions'))
                for token in row[key].split(',') if token.strip()))
            db.execute("CREATE INDEX membership_operator ON membership(char_id)")
            if game_dir is not None:
                import_game_data(db, game_dir)
            preserve_coverage(db, path)
        tmp.replace(path)


def lookup(name, path=PATH, *, full=False, details=False):
    """Never use the main-game panels as Stronghold battle stats."""
    if not path.is_file():
        return None
    fields = "*" if full else ("name,char_id,stars,profession,branch,nation,organization,team,"
                               "factions,hidden_factions,race,birthplace")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(f"SELECT {fields},source,revision FROM operators CROSS JOIN snapshot WHERE name=?",
                         (name.strip(),)).fetchone()
        if not row:
            return None
        result = dict(row)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='game_data'").fetchone():
            cols = "slot,title,data" if details else "slot,title"
            skills = db.execute(f"SELECT {cols} FROM operator_skills JOIN skills USING(skill_id) "
                                "WHERE char_id=? ORDER BY slot", (row["char_id"],)).fetchall()
            result["skill_names"] = [s['title'] for s in skills]
            if details:
                data = db.execute("SELECT profile FROM game_data WHERE char_id=?", (row["char_id"],)).fetchone()
                result["game_profile"] = json.loads(data[0]) if data else None
                result["skill_data"] = [json.loads(s["data"]) for s in skills]
        return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description="同步或查询 PRTS 干员一览")
    opts = parser.add_mutually_exclusive_group(required=True)
    opts.add_argument("--refresh", action="store_true")
    opts.add_argument("--sync-cn", action="store_true", help="按同一提交同步国服表和 PRTS，校验后更新")
    opts.add_argument("--name")
    opts.add_argument("--faction")
    parser.add_argument("--details", action="store_true", help="查干员时附上本篇面板、天赋和各级技能原始数据")
    parser.add_argument("--game-dir", type=Path, default=GAME_DIR, help="国服 excel 表目录，可与 --refresh 同用")
    parser.add_argument("--db", type=Path, default=PATH, help="另建或查询指定资料库")
    args = parser.parse_args()
    if args.refresh or args.sync_cn:
        from .ingest import Wiki
        source = Wiki(1).fetch("干员一览", "catalog")
        rows = parse(source.body)
        if args.sync_cn:
            from .operator_update import downloaded
            with downloaded(args.game_dir / "cache") as (folder, commit):
                publish(rows, source.revision, args.db, game_dir=folder)
                print(f"国服资料提交 {commit}")
        else:
            game_dir = args.game_dir
            available = any((game_dir / name).is_file() for name in ("character_table.json", "character_table.jsonl"))
            if not available and game_dir != GAME_DIR:
                raise ValueError("指定的国服资料目录缺少角色表")
            publish(rows, source.revision, args.db, game_dir=game_dir if available else None)
        print(f"已导入 {len(rows)} 条干员记录，PRTS 修订号 {source.revision}。")
    elif args.name:
        print(json.dumps(lookup(args.name, args.db, full=True, details=args.details), ensure_ascii=False, indent=2))
    else:
        with closing(sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            for name, hidden in db.execute("SELECT name,hidden FROM membership JOIN operators USING(char_id)"
                                           " WHERE faction=? ORDER BY hidden,stars DESC,name", (args.faction,)):
                print(name, "隐藏势力" if hidden else "所属势力")


if __name__ == "__main__":
    main()
