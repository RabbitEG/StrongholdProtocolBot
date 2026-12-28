import unittest

from stronghold.ban_pool import lookup_ban_pool


class ReadingTests(unittest.TestCase):
    def test_all_zhiyi(self):
        result = lookup_ban_pool(pinyin="zhiyi")["readings"]
        self.assertEqual({row["han"] for row in result["matches"]},
                         {a + b for a in "止知至" for b in "衣医义依"})

    def test_mixed_literal_position_no_reversal(self):
        for query, names in [
            ("魔han", []), ("引han", ["引韩", "引寒"]), ("余xuàn", ["余绚"]), ("yu2 绚", ["御绚", "余绚"]),
            ("君rui", []), ("雪峰", []), ("峰雪", []), ("昔涟", []),
        ]:
            info = lookup_ban_pool(pinyin=query, position="pair")["readings"]
            self.assertEqual([row["han"] for row in info["matches"]], names)
            self.assertEqual(info["count"], len(names))
            for row in info["matches"]:
                match = lookup_ban_pool(code=str(row["number"]))["ban_code"]
                self.assertEqual((match["han"], match["code"]), (row["han"], row["code"]))

    def test_position_and_zero_matches(self):
        for sound, position, expected in [
            ("jun", "first", ""), ("jun", "second", "君"), ("RUI", "second", "叡芮"),
            ("bo", "first", ""), ("bō", "second", "伯卜波"), ("rui", "first", "锐"),
        ]:
            result = lookup_ban_pool(pinyin=sound, position=position)
            self.assertNotIn("error", result)
            self.assertEqual({r["han"] for r in result["readings"]["matches"]}, set(expected))

    def test_split_syllables_and_short_codes(self):
        from stronghold.ban_pool import describe_ban_pool
        pairs = lookup_ban_pool(pinyin="xī'àn")["readings"]["matches"]
        self.assertEqual(pairs, lookup_ban_pool(pinyin="xian", position="pair")["readings"]["matches"])
        self.assertTrue(pairs)
        self.assertIn("ban_code", lookup_ban_pool(code="ru"))
        self.assertIn("readings", lookup_ban_pool(pinyin="ru"))
        self.assertIn("未查到", describe_ban_pool(lookup_ban_pool(code="峰雪")).text())
        self.assertIn("叡", describe_ban_pool(lookup_ban_pool(pinyin="rui", position="second")).text())

    def test_invalid_inputs(self):
        for args in ({"pinyin": "han", "code": "AA"}, {"position": "first"},
                     {"pinyin": "a b c"}, {"pinyin": "君rui", "position": "first"},
                     {"pinyin": "*"}, {"pinyin": "a" * 120}):
            with self.assertRaises(ValueError):
                lookup_ban_pool(**args)

    def test_unknown_han_is_a_measured_miss_not_a_failed_search(self):
        from stronghold.ban_pool import describe_ban_pool
        from stronghold.ban_codes import decode
        for query in ("雪峰", "博", "昔涟", "寻盐"):
            with self.assertRaises(ValueError):
                decode(query)
            result = lookup_ban_pool(code=query)
            self.assertEqual(result["ban_code"]["parts"], [])
            self.assertIn(query, describe_ban_pool(result).text())


class BanCommandTests(unittest.IsolatedAsyncioTestCase):
    async def command(self, text):
        from types import SimpleNamespace
        from stronghold.ban_upload import BanUploads
        job = SimpleNamespace(user_id="test", command=SimpleNamespace(name="ban", argument=text))
        return await BanUploads(None, "bot", "group").command(job, str, None)

    async def test_first_homophone_before_retired_code(self):
        text = await self.command("引金")
        self.assertIn("作战记录「因进」· CZGN · #030174", text)
        self.assertIn("精准、坚守、助力、远见、聚合", text)
        self.assertIn("同音", text)
        self.assertNotIn("HXAY", text)
        self.assertIn("作战记录「毫列」", await self.command("HXAY"))

    async def test_current_names_and_ids_take_precedence(self):
        for key in ("银进", "hrgn", "#077298"):
            self.assertTrue((await self.command(key)).startswith("作战记录「银进」· HRGN"))
        self.assertIn("无效", await self.command("史泉"))
        self.assertIn("无效", await self.command("makinoraye"))
        self.assertIn("编号范围", await self.command("#999999"))

    async def test_phonetic_queries(self):
        for key, match in (("阴金", "因进"), ("yinjin", "因进"), ("yīn jīn", "因进"),
                           ("银jin", "银进"), ("昔涟", "夕连"), ("雪峰", "雪蜂")):
            with self.subTest(key=key):
                self.assertIn(f"作战记录「{match}」", await self.command(key))
