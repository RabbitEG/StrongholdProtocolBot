from collections import Counter
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import json
import re
import sqlite3
import tempfile
import unittest

from stronghold.ban_codes import CORE, MODE, VERSION, _HAN_FILE, _ROLE_FILE, decode, han_book
from stronghold.operator_index import PATH, lookup, publish
from stronghold.pool_state import ban_states, determining_covenants, resolve_mode, snapshot
from stronghold.store import KnowledgeStore


class HanPoolTest(unittest.TestCase):
    def test_bijection_sources_and_all_shop_states(self):
        self.assertEqual(sha256(_HAN_FILE.read_bytes()).hexdigest(),
                         "254886ec6a53c82f0f3ef02df59d7779e40bd90d421e4724bcd0f93ed5541cfe")
        (big, small), _ = han_book()
        _, _, rules = resolve_mode(MODE, VERSION)
        ops = [o for o in snapshot(VERSION)["operators"] if not o["special"]]
        bits = {op["name"]: 1 << i for i, op in enumerate(ops)}
        self.assertFalse({a.operator for a in big.values()} & {a.operator for a in small.values()})
        self.assertEqual(len({p.char for p in (*big.values(), *small.values())}), 714)
        self.assertEqual(sum(p.source == "acg" for p in small.values()), 172)
        for side, group in enumerate([big, small]):
            for part in group.values():
                self.assertRegex(part.char, "^[一-鿿]$")
                if part.source == "acg":
                    self.assertEqual(side, 1)
                    self.assertFalse(part.operator or part.faction)
                    continue
                self.assertIn(part.char, part.operator)
                self.assertEqual(part.source == "excluded", part.operator in bits)
                if side == 1:
                    self.assertIn(part.source, {"excluded","external"})
                    self.assertEqual(part.faction, "")
                elif part.source != "excluded":
                    self.assertEqual(part.source, "faction")
                    self.assertIn(part.faction, CORE)
        self.assertEqual(sum(p.source == "excluded" for p in big.values()), 177)
        self.assertEqual(sum(p.source == "excluded" for p in small.values()), 54)
        requirements = tuple(rules.mask(determining_covenants(o["covenants"],rules)) for o in ops)
        states = {s.disabled: s.present for s in ban_states(rules, requirements)}
        memberships = {o["name"]: set(determining_covenants(o["covenants"], rules)) for o in ops}
        seen = set()
        for a, first in big.items():
            for b, second in small.items():
                match = decode(first.char + second.char)
                self.assertEqual(match.code, a+b)
                self.assertEqual(match.han, first.char + second.char)
                if first.source == "faction":
                    self.assertIn(first.faction, match.core)
                mask = rules.mask(match.names)
                for part, banned in ((first, match.core), (second, match.addon)):
                    name = part.out_of_pool
                    self.assertFalse(states[mask] & bits[name], (match.code, name))
                    self.assertEqual(bool(part.example), part.source != "excluded")
                    self.assertTrue(memberships[name] <= set(banned))
                seen.add(mask)
        self.assertEqual(len(seen), 116424)
        self.assertEqual(seen, states.keys())

    @unittest.skipUnless(_ROLE_FILE.exists(), "private character directory not installed")
    def test_role_sources_use_best_available_ranks(self):
        (core, addon), _ = han_book()
        table = json.loads(_HAN_FILE.read_text(encoding="utf8"))
        used = {p.char for p in (*core.values(), *addon.values()) if p.source != "acg"}
        used.update(table["reserved_role_chars"])
        # Characters of immune operators also stay reserved for Arknights.
        used.update("".join(op["name"] for op in snapshot(VERSION)["operators"] if not op["special"]))
        ranked = {}
        for row in sorted(json.loads(_ROLE_FILE.read_bytes())["Y"], key=lambda row: row["rank"]):
            for ch in re.findall("[一-鿿]", row["character"]):
                if ch not in used:
                    ranked.setdefault(ch, f"{row['character']}（{row['work']}，借字）")
        actual = [(p.char, p.origin()) for p in addon.values() if p.source == "acg"]
        self.assertCountEqual(actual, list(ranked.items())[:172])  # keep previous short codes in place

    @unittest.skipUnless(PATH.exists(), "local PRTS directory not installed")
    def test_directory_provenance(self):
        with closing(sqlite3.connect(PATH.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            by_name = {row["name"]:row for row in db.execute("SELECT * FROM operators")}
            self.assertGreaterEqual(len(by_name),443)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            names = "".join(name.partition("(")[0] for name in by_name)
            assigned = {p.char for side in han_book()[0] for p in side.values() if p.source != "acg"}
            self.assertEqual(set(re.findall("[一-鿿]", names)) - assigned, set("镜匠莺械塞"))
            for side in han_book()[0]:
                for part in side.values():
                    if part.source == "acg":
                        continue
                    row = by_name[part.operator]
                    if part.source == "faction":
                        self.assertIn(part.faction, row["factions"].split(","))
        self.assertEqual(lookup("银灰")["nation"], "谢拉格")
        self.assertIsNone(lookup("不存在的名字"))
        full = lookup("棘刺", details=True)
        if full.get("game_profile"):
            self.assertIn("至高之术", full["skill_names"])
            self.assertEqual(len(full["skill_data"]),3)
        result = KnowledgeStore().operator_profile("重岳")
        self.assertFalse(result["roster"])
        self.assertEqual(result["main_game"]["nation"], "炎")
        self.assertNotIn("atk", result["main_game"])

    @unittest.skipUnless(PATH.exists(), "local PRTS directory not installed")
    def test_star_priority_and_maximum_available_excluded_characters(self):
        from stronghold.ban_codes import _CORE
        with closing(sqlite3.connect(PATH.as_uri() + "?mode=ro", uri=True)) as db:
            directory = {n: (stars, set(factions.split(",")) & set(CORE))
                         for n, stars, factions in db.execute("SELECT name,stars,factions FROM operators")
                         if "(" not in n}
        pool = {op["name"]: set(op["covenants"]) & set(CORE)
                for op in snapshot(VERSION)["operators"] if not op["special"]}
        (core, addon), _ = han_book()
        self.assertEqual(Counter(directory[p.operator][0] for p in core.values() if p.source == "faction"),
                         {6: 35, 5: 40})
        available = set(re.findall("[一-鿿]", "".join(n for n, bonds in pool.items() if bonds)))
        self.assertEqual(available - {p.char for p in addon.values()},
                         {p.char for p in core.values() if p.source == "excluded"})
        for key, part in core.items():
            if part.source == "excluded":
                self.assertTrue(pool[part.operator] and pool[part.operator] <= set(_CORE[key]))
        self.assertEqual(decode("引进").code, "MEGN")

    def test_partial_refresh_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "operators.sqlite3"
            path.write_bytes(b"original")
            with self.assertRaises(ValueError):
                publish([{"name":"银灰"}], 1, path)
            self.assertEqual(path.read_bytes(), b"original")
