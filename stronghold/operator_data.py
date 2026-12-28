"""Main-game CN profiles. Character, alternate template and simulation IDs stay separate."""
from contextlib import closing
from pathlib import Path
import hashlib
import json
import re
import sqlite3

PROFESSIONS = {
    "PIONEER": "先锋", "WARRIOR": "近卫", "TANK": "重装", "SNIPER": "狙击",
    "CASTER": "术师", "MEDIC": "医疗", "SUPPORT": "辅助", "SPECIAL": "特种",
}
REQUIRED = ("character_table", "char_patch_table", "skill_table", "uniequip_table",
            "battle_equip_table", "range_table", "char_meta_table")
ATTRIBUTES = ("maxHp", "atk", "def", "magicResistance", "cost", "blockCnt", "baseAttackTime", "respawnTime")


def _dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _unique(items):
    result = {}
    for k, value in items:
        if k in result:
            raise ValueError(f"国服表中出现重复字段 {k}")
        result[k] = value
    return result


def _require(condition, key, problem):
    if not condition:
        raise ValueError(f"国服干员资料校验失败，{key} {problem}")


def _read(folder):
    tables, versions = {}, {}
    for stem in REQUIRED:
        path = folder / (stem + ".json")
        _require(path.is_file() and not path.is_symlink() and path.stat().st_size < 100_000_000, stem, "文件缺失或无效")
        buf = path.read_bytes()
        tables[stem] = json.loads(buf, object_pairs_hook=_unique)
        versions[stem] = hashlib.sha256(buf).hexdigest()
    return tables, versions


def _validate_profile(key, profile, ranges, skills, regular):
    phases = profile["phases"]
    _require(phases and profile["description"] and profile["favorKeyFrames"], key, "缺少阶段、特性或信赖")
    _require(len(profile["potentialRanks"] or []) == profile["maxPotentialLevel"], key, "潜能档位不齐")
    stars = int(profile["rarity"].removeprefix("TIER_"))
    if regular:
        _require(len(phases) == min(3, max(1, stars - 1)), key, "精英阶段不齐")
        _require(profile["talents"] and any(t["candidates"] for t in profile["talents"]), key, "天赋缺失")
        _require(len(profile["skills"]) >= (3 if stars == 6 else min(2, max(0, stars - 2))), key, "技能缺失")
    for phase in phases:
        frames = phase["attributesKeyFrames"]
        _require(phase["rangeId"] in ranges and [x["level"] for x in frames] == [1, phase["maxLevel"]], key, "面板成长或范围缺失")
        _require(all(type(f["data"].get(k)) in (int, float) for f in frames for k in ATTRIBUTES), key, "面板字段缺失")
    for s in profile["skills"]:
        sid = s["skillId"]
        _require(sid in skills and skills[sid]["skillId"] == sid, key, "无法关联技能")
        levels = skills[sid]["levels"]
        _require(not regular or len(levels) == (7 if stars == 3 else 10), sid, "可用技能等级不齐")
        _require(len(levels) in (7, 10) and all(l["name"] and l["spData"] and l["description"] for l in levels),
                 sid, "技能等级或描述缺失")


def import_tables(db, folder):
    """Populate a new unpublished database. No network or reuse of old table rows."""
    tables, versions = _read(Path(folder))
    chars, patch = tables["character_table"], tables["char_patch_table"]
    operators = {i: row for i, row in chars.items() if i.startswith("char_")}
    parents = {}
    for base, info in patch["infos"].items():
        _require(base in operators and base in info["tmplIds"], base, "转职本体缺失")
        for tid in info["tmplIds"]:
            if tid != base:
                _require(tid not in parents and tid not in operators, tid, "转职编号重复")
                parents[tid] = base
    _require(set(parents) == set(patch["patchChars"]), "转职", "模板不齐")
    operators.update(patch["patchChars"])
    directory = {row[0]: row[1:] for row in db.execute(
        "SELECT char_id,name,stars,profession,branch FROM operators")}
    playable = {i for i, p in operators.items() if not p["isNotObtainable"]}
    delta = sorted(playable ^ directory.keys())
    _require(not delta, ",".join(delta[:5]), "国服与 PRTS 可获得干员或转职名单不一致")
    equipment, effects = tables["uniequip_table"], tables["battle_equip_table"]
    skills, ranges = tables["skill_table"], tables["range_table"]
    groups = {}
    for owner, members in tables["char_meta_table"]["spCharGroups"].items():
        for member in members:
            _require(member not in groups, member, "异格分组重复")
            groups[member] = owner
    db.execute("CREATE TABLE cn_sources (table_name TEXT PRIMARY KEY, sha256 TEXT NOT NULL)")
    db.executemany("INSERT INTO cn_sources VALUES (?,?)", versions.items())
    provenance = Path(folder) / "source.json"
    if provenance.is_file():
        manifest = json.loads(provenance.read_bytes())
        _require(re.fullmatch("[0-9a-f]{40}", manifest["commit"]), "资料", "提交号无效")
        for stem in REQUIRED:
            data = (Path(folder) / (stem + ".json")).read_bytes()
            blob = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
            _require(blob == manifest["files"][stem + ".json"] and hashlib.sha256(data).hexdigest() == versions[stem],
                     stem, "版本清单不匹配")
        db.execute("CREATE TABLE cn_version (revision TEXT NOT NULL)")
        db.execute("INSERT INTO cn_version VALUES (?)", (manifest["commit"],))
    db.execute("CREATE TABLE forms (char_id TEXT PRIMARY KEY, base_id TEXT NOT NULL, family TEXT NOT NULL, "
               "kind TEXT NOT NULL, name TEXT NOT NULL, profession TEXT NOT NULL, branch TEXT NOT NULL)")
    db.execute("CREATE INDEX forms_name ON forms(name)")
    db.execute("CREATE INDEX forms_family ON forms(family)")
    db.execute("CREATE TABLE game_data (char_id TEXT PRIMARY KEY REFERENCES forms, profile TEXT NOT NULL)")
    db.execute("CREATE TABLE skills (skill_id TEXT PRIMARY KEY, title TEXT NOT NULL, data TEXT NOT NULL)")
    db.execute("CREATE TABLE operator_skills (char_id TEXT REFERENCES forms, slot INTEGER, "
               "skill_id TEXT REFERENCES skills, PRIMARY KEY(char_id,slot))")
    db.execute("CREATE TABLE modules (module_id TEXT PRIMARY KEY, char_id TEXT REFERENCES forms, "
               "position INTEGER NOT NULL, special INTEGER NOT NULL, info TEXT NOT NULL, effects TEXT NOT NULL)")
    db.execute("CREATE INDEX modules_owner ON modules(char_id,position)")
    db.execute("CREATE TABLE attack_ranges (range_id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    db.executemany("INSERT INTO attack_ranges VALUES (?,?)", ((k, _dump(v)) for k, v in ranges.items()))
    links = []
    for key, profile in operators.items():
        _validate_profile(key, profile, ranges, skills, key in playable)
        _require(profile["profession"] in PROFESSIONS and profile["subProfessionId"] in equipment["subProfDict"],
                 key, "无法关联职业或分支")
        prof = PROFESSIONS[profile["profession"]]
        branch = equipment["subProfDict"][profile["subProfessionId"]]["subProfessionName"]
        base = parents.get(key, key)
        kind = "mode" if key not in playable else "template" if key in parents else "normal"
        name = profile["name"] + (f"({prof})" if kind == "template" else "")
        if key in playable:
            expected = (name, int(profile["rarity"].removeprefix("TIER_")), prof, branch)
            _require(directory[key] == expected, key, "姓名、星级、职业或分支与目录不一致")
        db.execute("INSERT INTO forms VALUES (?,?,?,?,?,?,?)",
                   (key, base, groups.get(base, base), kind, name, prof, branch))
        db.execute("INSERT INTO game_data VALUES (?,?)", (key, _dump(profile)))
        links.extend((key, slot, s["skillId"]) for slot, s in enumerate(profile["skills"], 1))
    db.executemany("INSERT INTO skills VALUES (?,?,?)", (
        (sid, skills[sid]["levels"][0]["name"], _dump(skills[sid])) for sid in sorted({s[2] for s in links})))
    db.executemany("INSERT INTO operator_skills VALUES (?,?,?)", links)
    db.execute("CREATE TABLE module_tokens (token_id TEXT PRIMARY KEY, char_id TEXT REFERENCES forms, "
               "name TEXT NOT NULL, phases TEXT NOT NULL)")
    db.execute("CREATE INDEX token_owner ON module_tokens(char_id)")
    tokens = {}
    assigned = set()
    for owner, ids in equipment["charEquip"].items():
        _require(owner in operators, owner, "未知模组归属")
        for pos, mid in enumerate(ids):
            meta = equipment["equipDict"][mid]
            _require(mid not in assigned and meta["uniEquipId"] == mid and
                     (meta.get("tmplId") or meta["charId"]) == owner and meta["charId"] == parents.get(owner, owner),
                     mid, "模组编号、干员或转职形态不一致")
            assigned.add(mid)
            if meta["type"] == "INITIAL":
                _require(mid not in effects, mid, "基础占位含战斗效果")
                continue
            _require(meta["type"] == "ADVANCED" and mid in effects and
                     [p["equipLevel"] for p in effects[mid]["phases"]] == [1, 2, 3], mid, "模组升级阶段不齐")
            for phase in effects[mid]["phases"]:
                for token in phase["tokenAttributeBlackboard"]:
                    _require(token in chars and token in (operators[owner]["displayTokenDict"] or {})
                             and tokens.setdefault(token, owner) == owner,
                             mid, "召唤物或装置不属于当前干员")
            info = {k: v for k, v in meta.items() if k not in ("uniEquipDesc", "missionList", "itemCost")}
            db.execute("INSERT INTO modules VALUES (?,?,?,?,?,?)",
                       (mid, owner, pos, int(meta["isSpecialEquip"]), _dump(info), _dump(effects[mid])))
    for token, owner in tokens.items():
        phases = chars[token]["phases"]
        _require([ph["maxLevel"] for ph in phases] == [ph["maxLevel"] for ph in operators[owner]["phases"]]
                 and all([f["level"] for f in ph["attributesKeyFrames"]] == [1, ph["maxLevel"]] for ph in phases),
                 token, "召唤物成长阶段不齐")
        db.execute("INSERT INTO module_tokens VALUES (?,?,?,?)", (token, owner, chars[token]["name"], _dump(phases)))
    _require(assigned == equipment["equipDict"].keys() and
             {r[0] for r in db.execute("SELECT module_id FROM modules")} == effects.keys(),
             "模组", "存在未关联的模组或战斗效果")
    _require(not db.execute("PRAGMA foreign_key_check").fetchone(), "数据库", "存在悬空关联")


def preserve_coverage(db, old_file):
    """Reject an incomplete update before replacing a previously usable file."""
    if not old_file.exists():
        return
    with closing(sqlite3.connect(old_file.resolve().as_uri() + "?mode=ro", uri=True)) as old:
        keys = {
            "operators": "char_id,name,stars,profession,branch",
            "forms": "char_id,base_id,kind,name,profession,branch",
            "game_data": "char_id",
            "operator_skills": "char_id,slot,skill_id",
            "modules": "module_id,char_id,special",
            "module_tokens": "token_id,char_id,name",
        }
        for table, columns in keys.items():
            if not old.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                continue
            query = f"SELECT {columns} FROM {table}"
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                raise ValueError(f"缺少原有资料表 {table}，保留旧库")
            missing = set(old.execute(query)) - set(db.execute(query))
            if missing:
                sample = sorted(missing)[0][0]
                raise ValueError(f"{table} 有 {len(missing)} 项资料缺失或归属改变，请核对 {sample}，保留旧库")
        if old.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='game_data'").fetchone():
            for key, profile in old.execute("SELECT char_id,profile FROM game_data"):
                previous = json.loads(profile)
                current = json.loads(db.execute("SELECT profile FROM game_data WHERE char_id=?", (key,)).fetchone()[0])
                def counts(p):
                    return [len(t.get("candidates") or []) for t in p.get("talents") or []]
                before, after = counts(previous), counts(current)
                if (len(after) < len(before) or any(a < b for a, b in zip(after, before)) or
                        len(current.get("potentialRanks") or []) < len(previous.get("potentialRanks") or [])):
                    raise ValueError(f"{key} 天赋分档或潜能缺失，请复核，保留旧库")


def read_form(db, char_id):
    """Read a single form with the same identity across stats, skills and modules."""
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT f.*,g.profile FROM forms f JOIN game_data g USING(char_id) WHERE f.char_id=?",
                     (char_id,)).fetchone()
    if row is None:
        return None
    op = dict(row)
    op["profile"] = json.loads(op["profile"])
    op["skills"] = [json.loads(r["data"]) for r in db.execute(
        "SELECT data FROM operator_skills JOIN skills USING(skill_id) WHERE char_id=? ORDER BY slot", (char_id,))]
    op["modules"] = [dict(info=json.loads(r["info"]), phases=json.loads(r["effects"])["phases"])
                     for r in db.execute("SELECT info,effects FROM modules WHERE char_id=? ORDER BY position", (char_id,))]
    op["tokens"] = {t["token_id"]: dict(name=t["name"], phases=json.loads(t["phases"])) for t in db.execute(
        "SELECT token_id,name,phases FROM module_tokens WHERE char_id=?", (char_id,))}
    op["directory"] = dict(db.execute("SELECT * FROM operators WHERE char_id=?", (char_id,)).fetchone() or {})
    return op


def by_id(path, char_id):
    if not path.is_file() or not re.fullmatch(r"char_[a-zA-Z0-9_]+", char_id):
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forms'").fetchone():
            return None
        return read_form(db, char_id)

