import unittest
from itertools import combinations
from unittest.mock import Mock

from stronghold import ban_codes
from stronghold.ban_pool import BAN_POOL_TOOL, describe_ban_pool, lookup_ban_pool
from stronghold.ban_questions import is_ban_query


class BanCodeLookupTests(unittest.TestCase):
    def setUp(self):
        self.store = Mock()
        self.store.status.return_value = {"season": "卫戍协议·规程", "sequence": "Ⅰ", "patch": "1.0.1"}
        self.store.roster.return_value = []

    def lookup(self, **kwargs):
        return lookup_ban_pool(self.store, **kwargs)

    def test_known_bans_retained_with_other_metrics(self):
        names = ["精准", "灵巧", "迅捷", "奥术", "远见"]
        expected = self.lookup(code="寻")["ban_code"]
        queried = self.lookup(banned_covenants=names, covenants=names)
        self.assertEqual(queried["probabilities"]["all"], 1)
        self.assertEqual(queried["ban_code"], expected)
        self.assertEqual(self.lookup(query={"known_banned": names})["ban_code"], expected)
        self.assertNotIn("ban_code", self.lookup(covenants=names))

    def test_names_only_and_reverse(self):
        self.assertTrue(is_ban_query("ban精灵迅奥远的代号字是什么"))
        self.assertIn("code", BAN_POOL_TOOL["parameters"]["properties"])
        result = self.lookup(banned_covenants=["精准", "灵巧", "迅捷", "奥术", "远见"])
        self.assertEqual(result, self.lookup(banned_covenants=["精灵迅奥远"]))
        self.assertEqual(result, self.lookup(code="寻"))
        self.assertIn("寻澜", describe_ban_pool(result).text())
        info = result["ban_code"]
        self.assertNotIn("number", info)
        self.assertEqual(info["parts"][0]["letters"], "AV")
        self.assertEqual(info["parts"][0]["position"], "小盟约次字")
        self.assertEqual(len(info["parts"]), 1)

    def test_all_side_letters_and_characters(self):
        for i, names in enumerate((ban_codes.CORE, ban_codes.ADDON)):
            for banned in combinations(names, 5):
                info = ban_codes.lookup_names(reversed(banned))
                part, = info["parts"]
                self.assertEqual(tuple(part["banned"]), banned)
                self.assertIn(part, ban_codes.lookup_code(part["han"])["parts"])
                self.assertIn(part, ban_codes.lookup_code(part["letters"].lower())["parts"])
                expected = ban_codes.encode(banned, ban_codes.ADDON[:5]) if not i else ban_codes.encode(ban_codes.CORE[:5], banned)
                self.assertEqual(part["han"], expected.han[i])

    def test_short_code_ambiguity_and_full_ids(self):
        info = self.lookup(code="av")["ban_code"]
        self.assertTrue(info["ambiguous"])
        self.assertEqual(len(info["parts"]), 2)
        self.assertNotIn("number", info)
        full = self.lookup(banned_covenants=["炎萨维谢阿", "精灵迅奥远"])
        for code in ("AAAV", "仁寻", "#000018", "18"):
            self.assertEqual(full, self.lookup(code=code))
        self.assertIn("仁寻", describe_ban_pool(full).text())

    def test_incomplete_exempt_and_invalid(self):
        for names in ("精灵迅奥", "精灵精灵奥", "精灵迅奥远助", "精灵迅奥投资人", "炎萨灵迅奥"):
            with self.assertRaises(ValueError):
                self.lookup(banned_covenants=[names])
        for code in ("", "0", "IO", "寻盐盐", "?", "#116425"):
            with self.assertRaises(ValueError):
                self.lookup(code=code)
        with self.assertRaises(ValueError):
            self.lookup(code="寻", tier=5)

    def test_explicit_lookup_independent_of_bound_game(self):
        with ban_codes.match_scope("AAAA"):
            self.assertEqual(self.lookup(code="寻"), self.lookup(banned_covenants=["精灵迅奥远"]))
