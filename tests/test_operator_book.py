"""Identity and delivery checks against the isolated CN snapshot."""
import json
import unittest
from unittest.mock import patch

from stronghold import operator_book as book, operator_card, qq
from stronghold.operator_aliases import OperatorAliases
from stronghold.operator_index import PATH
from stronghold.operator_profile import ProfileError
from stronghold.report_layout import capture_report, record_operator_sheet
from stronghold.report_snapshot import dump_report, load_report


class OperatorBookTest(unittest.TestCase):
    def setUp(self):
        self.book = book.catalog(PATH)
        self.assertIsNotNone(self.book)

    def read(self, name, **kwargs):
        return book.lookup(PATH, None, name, **kwargs)

    def test_nicknames_template_and_english(self):
        for name, expected in {"水陈":"假日威龙陈", "火陈":"赤刃明霄陈", "阿能":"能天使",
                               "EW":"维什戴尔", "w":"W", "奶羊":"纯烬艾雅法拉", "剑兔":"阿米娅(近卫)",
                               "阿米娅（医疗）":"阿米娅(医疗)", "医疗阿米娅":"阿米娅(医疗)",
                               "Logos":"逻各斯", "引星棘刺":"引星棘刺", "暴躁铁皮":"“暴躁铁皮”"}.items():
            with self.subTest(name=name):
                self.assertEqual(self.read(name)["name"], expected)

    def test_unknown_and_ambiguous_names(self):
        with self.assertRaises(ProfileError):
            self.read("无此姓名甲乙丙")
        for term, count in (("异格陈",2), ("Sharp",2), ("暮落",2), ("Amiya",3)):
            self.assertEqual(len(self.read(term)["candidates"]), count)
        versions = self.read("Sharp")["candidates"]
        self.assertEqual({len(self.read(c["id"])["skills"]) for c in versions}, {1, 3})
        with self.assertRaises(ProfileError):
            book.run(PATH, None, {"name":"星熊","irrelevant":True})

    def test_alias_override_is_local_and_cannot_replace_full_name(self):
        aliases = OperatorAliases(overrides={"小羊":"能天使", "艾雅法拉":"银灰", "临时名":"锡兰/暴雨"})
        self.assertEqual(book.lookup(PATH, aliases, "小羊")["name"], "能天使")
        self.assertEqual(self.read("小羊")["name"], "艾雅法拉")
        self.assertEqual(book.lookup(PATH, aliases, "艾雅法拉")["name"], "艾雅法拉")
        self.assertEqual(len(book.lookup(PATH, aliases, "临时名")["candidates"]), 2)

    def test_pool_does_not_join_by_reused_prototype(self):
        expected = {"斯卡蒂":"常驻", "阿米娅":"非常驻", "近卫阿米娅":"非常驻", "奶兔":"常驻",
                    "char_609_acguad":"非常驻", "ew":"已登记自选", "暴躁铁皮":"特殊"}
        for name, kind in expected.items():
            self.assertEqual(self.read(name)["stronghold"]["kind"], kind)
        self.assertEqual(self.read("医兔")["stronghold"]["covenants"], ["奇迹"])
        self.assertNotIn("tier", self.read("能天使")["stronghold"])

    def test_continuation_carries_only_actor_identity(self):
        context = book.previous_forms(self.book, ["医疗阿米娅在卫戍里要几块？", "升到六本呢？"], None)
        self.assertEqual(context[0]["name"], "阿米娅(医疗)")
        self.assertIn("阿米娅(近卫)", context[0]["related"])
        self.assertEqual(set(context[0]), {"name","branch","related"})
        self.assertIn("能天使", book.hint(self.book, "阿能什么情况", None))
        self.assertIn("领主·Sharp", book.hint(self.book, "领主·Sharp的资料卡", None))
        self.assertFalse(book.hint(self.book, "卫戍协议里红蒂精锐的模组是什么", None))
        self.assertFalse(book.hint(self.book, "什么情况啊", None))
        self.assertFalse(book.hint(self.book, "精二红蒂和精二魔王谁更适合阿戈尔阵容？精二魔王带2", None))
        self.assertFalse(book.hint(self.book, "精二红蒂和魔王怎么配，比较输出和攻速", None))
        self.assertTrue(book.hint(self.book, "本篇红蒂精二80和90级，攻击差多少", None))

    def test_preserve_game_description_and_separate_correction(self):
        for rank, charges in ((7,1),(8,2),(10,2)):
            s = self.read("暴雨",skill=1,rank=rank)["skills"][0]
            self.assertEqual(s["charges"],charges)
            self.assertEqual(s["duration"],4)
            self.assertIn("不足一半",s["text"])
            self.assertIn("恰好一半",s["correction"]["clarification"])
            self.assertEqual(s["correction"]["revision"],446376)
        self.assertNotIn("correction", self.read("暴雨",skill=2)["skills"][0])

    def test_module_changes_are_matched_to_the_correct_summon_and_rank(self):
        base = self.read("令", module="Y", module_level=1)
        full = self.read("令", module="Y", module_level=3)
        for x in (base,full):
            actors = x["module"]["summons"]
            self.assertEqual([a["skill"] for a in actors], [1,2,3])
            self.assertEqual([a["with_module"]["cost"] for a in actors], [9,6,18])
            self.assertEqual([a["bonus"]["cost"] for a in actors], [-3,-3,-5])
            self.assertNotIn("cost", x["stats"]["module"])
        self.assertNotIn("atk",base["module"]["summons"][0]["bonus"])
        self.assertEqual([t["bonus"]["atk"] for t in full["module"]["summons"]],[45,35,60])
        self.assertIn("弦惊",operator_card.plain(full))

    def test_card_snapshot_text_and_offline_escaping(self):
        x = book.run(PATH,None,{"name":"结城理","card":True})
        body = operator_card.plain(x,citations=False)
        self.assertIn("<替身>", body)
        self.assertNotIn("PRTS",body)
        with capture_report(True, show_citations=False) as report:
            record_operator_sheet(x, "说明<script>不执行</script>", body)
            stored = json.loads(json.dumps(dump_report(report, [])))
        report, charts = load_report(stored)
        with patch.object(qq, "_render_documents", return_value=qq._ReplyImages([])) as render:
            reply = qq._render_reply(report, "资料卡", body, charts, "结尾 <b>", image_limit=2)
        pages = "".join(render.call_args.args[0])
        self.assertNotIn("<script>", pages)
        self.assertIn("&lt;替身&gt;",pages)
        self.assertIn("结尾 &lt;b&gt;",pages)
        self.assertIn("结城理",reply.title)
        self.assertNotIn("PRTS",pages)
        self.assertTrue(all(s["name"] in pages for s in x["skills"]))
