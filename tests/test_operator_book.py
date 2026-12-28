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

    def test_query_index_distinguishes_versions_and_repeat_training(self):
        forms = self.book.form_index("卫戍里阿米娅用什么形态？", (), None)
        self.assertEqual(len(forms), 3)
        self.assertEqual([f["职业"] for f in forms if f["卫戍身份"]["kind"] == "常驻"], ["医疗"])
        self.assertTrue(all(f["最高练度"] == "精2 80级" for f in forms))
        forms = self.book.form_index("要单技能的", ["Sharp的资料卡"], None)
        self.assertEqual({f["技能数"] for f in forms}, {1,3})
        for info in forms:
            self.assertIn("临时角色", info)
            self.assertEqual(info["来源"], "上文候选")
            self.assertEqual(self.read(info["id"], trust=None)["trust"], 0)
        forms = self.book.form_index("克洛丝精二专三", (), None)
        self.assertEqual([f["最高练度"] for f in forms], ["精1 55级"])
        self.assertTrue(book.mixed("这里用的是哪个形态"))
        self.assertFalse(book.mixed("升精锐加多少攻击"))

    def test_same_name_selection_and_delivery_guidance(self):
        for name in ["Sharp","暮落"]:
            for option in self.read(name)["candidates"]:
                result = self.read(option["label"])
                self.assertEqual(result["id"],option["id"])
                self.assertEqual(len(result["skills"]),option["skills"])
        guide = book.answer_guide
        results = [(book.TOOL_NAME,self.read("暮落"))]
        clarification = guide(results, "暮落的干员卡", [])
        self.assertIn("关键区别并问选谁", clarification)
        self.assertIn("候选", results[0][1]["clarify"])
        for text in (book.GUIDE, results[0][1]["clarify"], clarification):
            self.assertNotRegex(text, r"completion|answered|partial")
        results.append((book.TOOL_NAME,dict(self.read("char_4025_aprot2"),card=True)))
        sheet = guide(results, "要本篇的", [])
        self.assertIn("自动附上", sheet)
        self.assertNotRegex(sheet, r"completion|answered|partial")
        self.assertIn("常驻资格",guide(results,"那另一版呢",["能在常驻池刷到吗"]))
        self.assertNotIn("常驻资格",guide(results,"那另一版呢",["信赖加成呢"]))
        self.assertEqual(self.read("术兔")["potential_by_rank"]["4"],"攻击力+30")
        self.assertEqual(self.book.form_index("看她的模组",["令什么情况？"],None)[0]["名称"],"令")

    def test_panel_comparison_and_card_layout(self):
        from stronghold.report_layout import layout_instructions
        a,b = self.read("火陈"),self.read("水陈")
        self.assertFalse(book.panel_differences([a,a]))
        diff = book.panel_differences([a,b,b])
        self.assertEqual(diff["局外面板差异"]["攻击"], {"甲":770,"乙":853,"较高":"乙","相差":83})
        self.assertEqual(book.panel_differences([b,a])["局外面板差异"]["攻击"]["较高"],"甲")
        self.assertFalse(book.panel_differences([a,b,self.read("陈")]))
        self.assertNotIn("本篇干员查询",layout_instructions([],dossier=True))
        with capture_report(True):
            dossier = layout_instructions([], dossier=True)
            self.assertIn("本篇干员查询", dossier)
            self.assertNotRegex(dossier, r"completion|answered|partial")
            self.assertNotIn("本篇干员查询",layout_instructions([]))

    def test_comparison_includes_identity_without_importing_battle_values(self):
        self.assertTrue(book.refers_to_actor("那她回到本篇精二时呢？"))
        self.assertFalse(book.refers_to_actor("换个问题，水陈本篇精二满级面板"))
        self.assertFalse(book.refers_to_actor("她打领袖用什么装备？"))
        results=[(book.TOOL_NAME,self.read(n)) for n in ["近卫阿米娅","奶兔"]]
        note=book.panel_note(results,"基础攻击差多少",["她常驻吗"])
        for key in ("卫戍非常驻","卫戍常驻","基础657","基础532","+45（信赖）"):
            self.assertIn(key,note)
        self.assertFalse(book.panel_note(results,"怎么用技能",[]))
        self.assertNotIn("卫戍",book.panel_note(results,"哪个攻击高",[]))
        self.assertFalse(book.panel_note(results[:1],"攻击差多少",[]))

    def test_roster_resolves_exact_template_without_switching_temporary_actors(self):
        from stronghold.store import KnowledgeStore
        store = KnowledgeStore(PATH.with_name("knowledge.sqlite3"))
        medical = store.operator_profile("阿米娅")["main_game"]
        self.assertEqual(medical["char_id"],"char_1037_amiya3")
        self.assertEqual(medical["skill_names"],["哀恸共情","慈悲愿景"])
        for name in ("斯卡蒂","克莱门莎","浊心斯卡蒂"):
            self.assertEqual(store.operator_profile(name)["main_game"]["name"], name)
        self.assertEqual(self.read("阿米娅")["profession"], "术师")
        forms = self.book.form_index("那近卫版呢？比较满级的基础攻击",["奶兔什么情况"], None)
        self.assertEqual({f["职业"]: f["最高等级基础攻击（未加信赖）"] for f in forms},
                         {"近卫":657,"术师":612,"医疗":532})
        self.assertEqual({f["职业"]:f["满信赖攻击加成"] for f in forms},
                         {"近卫":45,"术师":70,"医疗":45})
        self.assertIn("基础攻击532",operator_card.plain(self.read("医疗阿米娅")))

    def test_panel_gap_advice_matches_both_quoted_values(self):
        results=[(book.TOOL_NAME,self.read(n,trust=0)) for n in ("术兔","奶兔")]
        def review(text):
            return book.panel_review(results,"分别多少攻击？",[],text)
        self.assertIn("612 − 532 = 80",review("攻击612和532，前者高79点。"))
        self.assertFalse(review("攻击612和532，前者高80点。"))
        self.assertFalse(review("攻击612和532，相差约15%。"))
        self.assertFalse(review("攻击612，比刚才低70点。"))
        self.assertFalse(book.refers_to_actor("其他干员的资料卡呢"))
        self.assertIn("攻击相差80",book.panel_note(results,"分别多少攻击？",[]))

    def test_compare_to_previous_keeps_module_only_probe_separate(self):
        results = [(book.TOOL_NAME,self.read("白面鸮",level=50,module=m)) for m in ("X",None)]
        q = "现在攻击比刚刚多了多少"
        prev = ["白面鸮精二49攻击多少"]
        self.assertFalse(book.panel_note(results,q,prev))
        self.assertIn("上一问",book.answer_guide(results,q,prev))
        self.assertIn("攻击相差47",book.panel_note(results,"装卸模组攻击差多少",[]))
        self.assertTrue(book.panel_review(results,q,prev,"天\ufffd赋"))

    def test_panel_review_single_measurement(self):
        r = [(book.TOOL_NAME,self.read("白面鸮",level=49))]
        self.assertIn("尚不能装",book.answer_guide(r,"X模组能装吗",[]))
        self.assertTrue(book.panel_review(r,"X模组能装吗",[],"已经能装，还差一级"))
        self.assertFalse(book.panel_review(r,"X模组能装吗",[],"不能，差一级"))
        self.assertTrue(book.panel_review(r,"攻击差多少",["换等级"],"攻击力降到365"))
        self.assertFalse(book.panel_review(r,"攻击差多少",["换等级"],"攻击力降到364"))

    def test_mode_skill_sources_share_the_same_template(self):
        from stronghold.store import KnowledgeStore
        store = KnowledgeStore(PATH.with_name("knowledge.sqlite3"))
        names = {1:"哀恸共情",2:"慈悲愿景"}
        self.assertEqual(store.skill_titles(("阿米娅",))["阿米娅"],names)
        self.assertEqual([s["title"] for s in store.operator_profile("阿米娅")["skills"]],list(names.values()))
        slot, = store.skill_profiles("阿米娅",2)
        self.assertEqual([slot["rank_4"]["sp_cost"],slot["rank_7"]["sp_cost"]],[28,25])
        self.assertFalse(store.skill_profiles("阿米娅",3))
        missing = store.operator_profile("阿米娅",3)
        self.assertEqual(missing["卫戍对应形态"]["技能数量"],2)
        self.assertIn("超出",missing["技能范围说明"])
        for row in store.search("阿米娅二技能",limit=4):
            self.assertNotIn("精神爆发",row["section"])
        self.assertIn("精神爆发",store.search("阿米娅二技能",limit=1,base_game_only=True)[0]["section"])

    def test_current_bonus_differs_from_full_trust(self):
        info = self.read("红蒂", elite=2,level=67,trust=75)
        self.assertEqual(info["effective_trust_percent"],74)
        self.assertEqual(info["stats"]["trust"], {"atk":37,"def":22})
        self.assertEqual(info["full_trust_bonus"], {"atk":50,"def":30})
        self.assertEqual(info["level_caps"], {"精0":50,"精1":80,"精2":90})
        self.assertEqual(self.read("红蒂", trust=200)["effective_trust_percent"], 100)
        self.assertNotIn("effective_trust_percent",self.read("char_508_aguard"))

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
