import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stronghold.analysis_partial import partial_analysis_text
from stronghold.ban_pool import lookup_ban_pool, parse_covenant_names, summarize_ban_pool
from stronghold.pool_state import snapshot
from stronghold.store import KnowledgeStore, SCHEMA, insert_roster_entry


class BanPoolTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(directory) / "knowledge.sqlite3"
        self.store = KnowledgeStore(path)
        connection = sqlite3.connect(path)
        self.addCleanup(connection.close)
        self.connection = connection
        connection.executescript(SCHEMA)
        connection.executemany("INSERT INTO metadata VALUES (?, ?)", [
            (key, json.dumps(value)) for key, value in
            (("season", "卫戍协议·规程"), ("sequence", "Ⅰ"), ("patch", "1.0.1"))
        ])
        source = connection.execute(
            "INSERT INTO sources (title, kind, url, revision) VALUES (?, ?, ?, ?)",
            ("干员数据库", "roster", "https://prts.wiki/w/reference", 1),
        ).lastrowid
        for name, covenants in (
            ("棘刺", ["伊比利亚", "奥术"]),
            ("薇薇安娜", ["莱塔尼亚", "卡西米尔", "奥术"]),
            ("老鲤", ["炎", "投资人"]),
            ("迷迭香", ["精准", "助力"]),
            ("溯光星源", ["奥术", "迅捷"]),
            ("可露希尔", ["投资人"]),
            ("“暴躁铁皮”", ["协防干员"]),
        ):
            passage = connection.execute(
                "INSERT INTO passages (source_id, section, anchor, subject, text) VALUES (?, ?, '', ?, ?)",
                (source, "Ⅴ阶干员", name, name),
            ).lastrowid
            insert_roster_entry(connection, passage, {
                "tier": 5, "names": [name], "covenants": covenants, "trait_status": "unsplit",
            })
        connection.commit()

    def test_rules_and_probabilities_use_candidate_weights(self):
        result = lookup_ban_pool(self.store, covenants=["阿", "精奥", "投资人"])
        self.assertEqual(len(result["core"]["candidates"]), 10)
        self.assertEqual(len(result["addon"]["candidates"]), 11)
        self.assertEqual(result["core"]["draw_count"], result["addon"]["draw_count"])
        self.assertEqual(result["core"]["draw_count"], 5)
        self.assertEqual(set(result["addon"]["exempt"]), {"投资人", "调和", "协防干员", "独行", "绝技"})
        probabilities = result["probabilities"]
        self.assertEqual(probabilities["individual"]["阿戈尔"], 0.5)
        self.assertAlmostEqual(probabilities["individual"]["精准"], 5 / 11)
        self.assertEqual(probabilities["individual"]["投资人"], 0)
        self.assertAlmostEqual(probabilities["none"], (1 / 2) * (6 / 11) * (5 / 10))
        self.assertEqual(probabilities["all"], 0)

    def test_roster_applies_core_precedence_and_checks_all_memberships(self):
        result = lookup_ban_pool(self.store, tier=5, banned_covenants=["精灵奥迅远", "乌萨斯萨尔贡叙拉古炎维"])
        self.assertTrue(result["complete_ban_list"])
        self.assertEqual(result["banned_covenants"]["addon"], ["精准", "迅捷", "灵巧", "远见", "奥术"])
        roster = result["roster"]
        self.assertEqual(roster["base_count"], 6)
        self.assertEqual([row["name"] for row in roster["retained"]], ["棘刺", "薇薇安娜", "迷迭香", "可露希尔"])
        self.assertEqual([row["name"] for row in roster["excluded"]], ["老鲤", "溯光星源"])
        self.assertEqual([row["name"] for row in roster["special_acquisition"]], ["“暴躁铁皮”"])
        self.assertIn("5 阶常驻调配池剩 4 / 6 人", summarize_ban_pool(result))

    def test_validation_and_versioned_retrieval(self):
        with self.assertRaisesRegex(ValueError, "不认识盟约简称"):
            parse_covenant_names("奥术蛇")
        with self.assertRaisesRegex(ValueError, "不会进入终极模拟"):
            lookup_ban_pool(self.store, tier=5, banned_covenants=["投资人"])
        with self.assertRaisesRegex(ValueError, "最.*5"):
            lookup_ban_pool(self.store, tier=5, banned_covenants=["精灵奥迅远助"])
        excerpt = self.store.search("ban位怎么禁用", limit=1)
        self.assertEqual(len(excerpt), 1)
        self.assertIn("11 选 5 禁", excerpt[0]["text"])
        self.assertIn("免禁 投资人", excerpt[0]["text"])
        self.assertEqual(self.store.search("ban位怎么禁用", base_game_only=True), [])
        self.connection.execute("UPDATE metadata SET value = ? WHERE key = 'patch'", ('"1.0.2"',))
        self.connection.commit()
        self.assertEqual(self.store.search("ban位怎么禁用"), [])
        with self.assertRaisesRegex(ValueError, "版本无法匹配"):
            lookup_ban_pool(self.store)

    def test_income_and_ban_references_share_the_search_limit(self):
        query = "Ban 炎谢奥远，第10轮到15轮每回合期望经济是多少？"
        rows = self.store.search(query, limit=2)
        self.assertEqual([row["subject"] for row in rows], ["基础收入", "Ban位"])
        self.assertEqual(self.store.search(query, limit=1), rows[:1])
        self.assertEqual(self.store.search(query, limit=0), [])
        self.assertTrue(rows[0]["url"].endswith("/config.json"))
        self.assertIn("终极模拟", rows[0]["text"])
        self.assertIn("免费刷新", rows[0]["text"])
        self.assertIn("其余候选仍可能被禁", rows[1]["text"])
        pool = lookup_ban_pool(self.store, banned_covenants=["炎谢奥远"], covenants=["奇迹", "聚合"])
        self.assertFalse(pool["complete_ban_list"])
        for chance in pool["probabilities"]["individual"].values():
            self.assertGreater(chance, 0)
            self.assertLess(chance, 1)
        excerpt = partial_analysis_text("", [("search_reference", {"matches": rows})])
        self.assertIn("第8至15回合每回合11", excerpt)

    def test_income_uses_round_numbers_and_pinned_shop_config(self):
        data = snapshot()
        shop = dict(data["ultimate_shop"], income=[0, 3, 4, 4, 7], refresh_price=2)
        with patch("stronghold.ban_pool.snapshot", return_value=dict(data, ultimate_shop=shop)):
            for query in ("基础资金", "每轮收入表", "终极模拟第 3 轮给多少钱", "每回合的期望经济", "每轮多少块"):
                with self.subTest(query=query):
                    row, = self.store.search(query)
                    self.assertIn("第1回合3", row["text"])
                    self.assertIn("第2至3回合每回合4", row["text"])
                    self.assertIn("第4回合7", row["text"])
                    self.assertNotIn("第0回合", row["text"])
                    self.assertIn("付费刷新每次2", row["text"])

    def test_income_leaves_room_for_ordinary_search_hits(self):
        self.connection.execute(
            "INSERT INTO passage_search(rowid, heading, content) SELECT id, subject, text FROM passages"
        )
        self.connection.commit()
        ordinary, = self.store.search("棘刺", limit=1)
        self.assertEqual(ordinary["subject"], "棘刺")
        hits = self.store.search("棘刺每回合经济", limit=2)
        self.assertEqual(hits[1:], [ordinary])
        self.assertEqual(self.store.search("棘刺每回合伤害", limit=1), [ordinary])

    def test_income_reference_stays_in_scope(self):
        for query in ("独立模拟每回合收入", "标准模拟基础资金", "规程等级12每轮经济", "序列Ⅱ基础收入",
                      "第8回合伤害期望", "铃兰的技能", "买装备要多少钱"):
            with self.subTest(query=query):
                self.assertEqual(self.store.search(query), [])
        self.assertEqual(self.store.search("基础资金", base_game_only=True), [])
        for key, value in self.connection.execute("SELECT key, value FROM metadata").fetchall():
            with self.subTest(key=key):
                self.connection.execute("UPDATE metadata SET value = ? WHERE key = ?", ('"unknown"', key))
                self.connection.commit()
                self.assertEqual(self.store.search("每回合收入"), [])
                self.connection.execute("UPDATE metadata SET value = ? WHERE key = ?", (value, key))
                self.connection.commit()
