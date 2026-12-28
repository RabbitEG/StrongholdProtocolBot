from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from stronghold.equipment_rules import equipment_hint, evaluate_equipment
from stronghold.operator_aliases import OperatorAliases
from stronghold.store import SCHEMA, KnowledgeStore, index_tokens


class EquipmentHintTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from stronghold.assistant import Assistant

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = KnowledgeStore(Path(directory.name) / "fixture.sqlite3")
        with closing(sqlite3.connect(self.store.path)) as db:
            db.executescript(SCHEMA)
            for i, (subject, kind) in enumerate((
                ("伊比利亚骨刺刀", "equipment"), ("炎国短刀", "equipment"), ("奥术", "alliance"),
            ), 1):
                db.execute("INSERT INTO sources VALUES (?, ?, ?, '', 1)", (i, subject, kind))
                db.execute("INSERT INTO passages VALUES (?, ?, '', '', ?, ?)", (i, i, subject, subject))
                db.execute("INSERT INTO passage_search(rowid, heading, content) VALUES (?, ?, '')",
                           (i, " ".join(index_tokens(subject))))
            db.commit()
        self.bot = Assistant(None, self.store, public_search=False)
        self.aliases = self.bot._operator_aliases(None)

    def test_contracted_suffix_retrieves_both_subjects_without_changing_identity(self):
        question = "骨刀的效果相当于多少层奥术"
        result = self.bot._search(question, 2, core=True, aliases=self.aliases)
        self.assertEqual({hit["subject"] for hit in result["matches"]}, {"伊比利亚骨刺刀", "奥术"})
        self.assertEqual(result["equipment_hint"]["names"], ["伊比利亚骨刺刀"])
        self.assertEqual(self.aliases.expand(question), question)
        self.assertEqual(self.aliases.name_for_tool("骨刀", kind="equipment"), "骨刀")
        self.assertEqual(self.aliases.exact("骨刀"), ())

    async def test_alias_tool_suggests_without_claiming_an_exact_alias(self):
        result = await self.bot._call_tool(
            "lookup_operator_alias", json.dumps({"query": "骨刀"}), core=True, remaining_simulation_trials=0,
            model_wait=None, reference_limit=2, aliases=self.aliases, provider=None,
        )
        self.assertEqual(result["equipment_hint"]["names"], ["伊比利亚骨刺刀"])
        self.assertEqual(result["aliases"], [])
        self.assertEqual(result["operators"], [])
        self.assertNotIn("terms", result)

    def test_other_suffixes_and_quality_do_not_invent_references(self):
        for query, name in (("进阶狙镜的属性", "精准狙击镜"), ("装备 储罐", "驮兽储蓄罐"),
                            ("请问金骨刀效果", "伊比利亚骨刺刀")):
            with self.subTest(query=query):
                self.assertEqual(equipment_hint(query, self.aliases)["names"], [name])
        result = self.bot._search("储罐", 2, core=True, aliases=self.aliases)
        self.assertEqual(result["matches"], [])
        self.assertEqual(result["equipment_hint"]["names"], ["驮兽储蓄罐"])

    def test_ambiguous_suffix_does_not_select_one_item(self):
        aliases = OperatorAliases(terms={"测试骨刃刀": "equipment", "测试骨战刀": "alliance"})
        result = self.bot._search("骨刀", 2, core=True, aliases=aliases)
        self.assertEqual(set(result["equipment_hint"]["names"]), {"伊比利亚骨刺刀", "测试骨刃刀"})
        self.assertEqual(result["matches"], [])

    def test_exact_names_scoped_aliases_and_unrelated_text_take_precedence(self):
        for query in ("骨", "刀骨", "骨刺刀", "伊比利亚骨刺刀", "奥术的效果", "排骨刀法", "狙击镜"):
            with self.subTest(query=query):
                self.assertIsNone(equipment_hint(query, self.aliases))
        aliases = OperatorAliases(overrides={"骨刀": "炎国短刀"}, terms=self.store.game_term_names())
        result = self.bot._search("骨刀的效果", 2, core=True, aliases=aliases)
        self.assertNotIn("equipment_hint", result)
        self.assertEqual([hit["subject"] for hit in result["matches"]], ["炎国短刀"])
        self.assertEqual(self.bot._search("骨刀", 2, core=False, aliases=self.aliases), {"matches": []})


class ReferenceStoreTests(unittest.TestCase):
    def test_quoted_unit_and_directive_share_a_short_name(self):
        unit, strategy = "“暴躁铁皮”", "策略·森蚺"
        names = OperatorAliases(self.store.operator_names(), terms=self.store.game_term_names(),
                                strategy_titles=self.store.strategy_titles())
        self.assertEqual(names.exact("暴躁铁皮"), (unit, strategy))
        self.assertEqual(names.name_for_tool("暴躁铁皮", kind="operator"), unit)
        self.assertEqual(names.name_for_tool("暴躁铁皮", kind="strategy"), strategy)
        self.assertEqual(names.expand("暴躁铁皮"), "暴躁铁皮")
        self.assertEqual(names.expand("暴躁铁皮转了维奥莱谢，有没有限伤"), unit+"转了维奥莱谢,有没有限伤")
        self.assertEqual(names.expand("暴躁铁皮策略怎么解锁"), strategy+"怎么解锁")
        self.assertEqual(names.expand("暴躁铁皮的初始生命"), strategy+"的初始生命")
        self.assertEqual(names.expand("森蚺策略给的暴躁铁皮S1"), strategy+"给的"+unit+"s1")
        self.assertEqual(self.store.mentioned_operators("精锐暴躁铁皮带什么装备"), {unit})
        self.assertEqual(self.store.mentioned_operators("暴躁铁皮怎么解锁"), set())
        self.assertEqual(names.expand(unit+"的输出"), unit+"的输出")

    def test_title_collision_respects_custom_aliases(self):
        options = dict(terms={"策略·甲": "strategy"}, strategy_titles={"甲": "开拓者"})
        names = OperatorAliases(["“开拓者”"], **options)
        self.assertEqual(names.expand("开拓者的装备"), "“开拓者”的装备")
        override = OperatorAliases(["“开拓者”", "乙"], {"开拓者": "乙"}, **options)
        self.assertEqual(override.expand("开拓者的装备"), "乙的装备")

    def setUp(self):
        self.store = KnowledgeStore()
        if not self.store.path.is_file():
            self.skipTest("Run python -m stronghold.ingest to build the PRTS snapshot")

    def test_contracted_equipment_keeps_both_actual_sources_at_limit_two(self):
        from stronghold.assistant import Assistant

        bot = Assistant(None, self.store, public_search=False)
        aliases = bot._operator_aliases(None)
        for question in ("骨刀的效果相当于多少层奥术", "金骨刀要多少层奥术", "骨刀相当于多少层奥术"):
            with self.subTest(question=question):
                result = bot._search(question, 2, core=True, aliases=aliases)
                hits = {hit["subject"]:hit for hit in result["matches"]}
                self.assertEqual(set(hits), {"伊比利亚骨刺刀", "奥术"})
                self.assertEqual(hits["伊比利亚骨刺刀"]["kind"], "equipment")
                self.assertIn("25%", hits["伊比利亚骨刺刀"]["text"])
                self.assertIn("0.4", hits["奥术"]["text"])
                self.assertEqual(aliases.exact("骨刀"), ())

    def test_chinese_skill_aliases_rank_matching_skill_first(self):
        cases = [
            ("雅雅 S3", "霍尔海雅", "S3"),
            ("火羊 S2", "艾雅法拉", "S2"),
            ("奶羊 S1", "纯烬艾雅法拉", "S1"),
            ("异拉 S2", "荒芜拉普兰德", "S2"),
            ("克莱门莎三技能", "克莱门莎", "S3"),
            ("红蒂2技能", "浊心斯卡蒂", "S2"),
            ("红蒂技能2", "浊心斯卡蒂", "S2"),
        ]
        for query, title, skill in cases:
            with self.subTest(query=query):
                first = self.store.search(query, limit=1)[0]
                self.assertEqual(first["title"], title)
                self.assertIn(f"/ {skill} /", first["section"])

    def test_chongyue_self_selected_skill_profiles(self):
        for n, (title, initial, elite) in enumerate((("冲盈", 5, 4), ("拂尘", 12, 11), ("我无", 11, 10)), 1):
            profile = self.store.operator_profile("重岳", n)
            self.assertFalse(profile["roster"])
            self.assertEqual(profile["self_selected"]["covenants"], ["炎"])
            skill, = profile["skills"]
            self.assertEqual((skill["title"], skill["rank_4"]["sp_cost"], skill["rank_7"]["sp_cost"]),
                             (title, initial, elite))

    def test_operator_mentions_keep_original_and_alternate_forms_distinct(self):
        self.assertEqual(self.store.mentioned_operators("雅雅怎么开技能"), {"霍尔海雅"})
        self.assertEqual(self.store.mentioned_operators("纯烬艾雅法拉什么时候开技"), {"纯烬艾雅法拉"})
        self.assertEqual(self.store.mentioned_operators("小羊和纯爱对比"), {"艾雅法拉", "纯烬艾雅法拉"})
        aliases = OperatorAliases(self.store.operator_names())
        self.assertEqual({row["alias"] for row in aliases.list("艾雅法拉")}, {"小羊", "火羊"})

    def test_requested_operator_and_strategy_aliases(self):
        aliases = OperatorAliases(self.store.operator_names(), terms=self.store.game_term_names(),
                                  strategy_titles=self.store.strategy_titles())
        for alias, name in (
            ("拉狗", "拉普兰德"), ("乌拉", "荒芜拉普兰德"), ("异拉", "荒芜拉普兰德"),
            ("红蒂", "浊心斯卡蒂"), ("蒂蒂", "斯卡蒂"), ("52", "乌尔比安"), ("歌蒂", "歌蕾蒂娅"),
            ("鲨鲨", "幽灵鲨"), ("归鲨", "归溟幽灵鲨"), ("ff0", "华法琳"),
            ("弦宝", "空弦"), ("ew", "维什戴尔"), ("火陈", "赤刃明霄陈"),
        ):
            with self.subTest(alias=alias):
                self.assertEqual(aliases.name_for_tool(alias, kind="operator"), name)
                self.assertEqual(aliases.expand(f"{alias}的伤害"), f"{name}的伤害")
        self.assertEqual(aliases.name_for_tool("歌蒂策略", kind="strategy"), "策略·歌蕾蒂娅")
        self.assertEqual(aliases.expand("歌蒂策略的效果"), "策略·歌蕾蒂娅的效果")
        self.assertEqual(aliases.expand("歌蒂和歌蒂策略"), "歌蕾蒂娅和策略·歌蕾蒂娅")
        self.assertEqual(aliases.expand("52S3的伤害"), "乌尔比安s3的伤害")
        for text in ("种子51和52", "种子取52、53", "seed=52", "层数分别为20、52、90", "种子 [51, 52]"):
            self.assertEqual(aliases.expand(text), text)
            self.assertNotIn("乌尔比安", aliases.mentioned(text))
        self.assertEqual(aliases.expand("种子51和52。52的伤害"), "种子51和52。乌尔比安的伤害")
        self.assertEqual(aliases.expand("ff0S1和ewS3的伤害"), "华法琳s1和维什戴尔s3的伤害")
        for text in ("new", "news", "renew", "ff01", "newS3", "ff0s30"):
            with self.subTest(text=text):
                self.assertEqual(aliases.expand(text), text)
        for text in ("52层阿戈尔", "52秒输出", "52%增伤", "152层", "0.52倍"):
            with self.subTest(text=text):
                self.assertEqual(aliases.expand(text), text)
                self.assertNotIn("乌尔比安", aliases.mentioned(text))

    def test_global_and_group_aliases_follow_scope_precedence(self):
        aliases = OperatorAliases(
            self.store.operator_names(),
            {"共同简称": "空弦", "ＧＲＯＵＰ": "幽灵鲨"},
            global_aliases={"共同简称": "华法琳", "ＦＦ０": "空弦", "全局简称": "华法琳"},
        )
        self.assertEqual(aliases.name_for_tool("共同简称"), "空弦")
        self.assertEqual(aliases.name_for_tool("ff0"), "空弦")
        self.assertEqual(aliases.name_for_tool("GROUP"), "幽灵鲨")
        self.assertEqual(aliases.matches("共同简称技能")[0]["source"], "本群")
        self.assertEqual(aliases.list("ff0")[0]["source"], "全局")
        self.assertEqual(aliases.matches("鲨鲨技能")[0]["source"], "内置")
        self.assertIn("全局简称", {row["alias"] for row in aliases.list()})

    def test_covenant_combinations_match_operators_without_rewriting_bond_queries(self):
        combinations = self.store.covenant_operator_aliases()
        if "不屈乌萨斯" not in combinations:
            self.skipTest("需要包含折桠的模式名册")
        aliases = OperatorAliases(self.store.operator_names(), terms=self.store.game_term_names(),
                                  covenant_aliases=combinations)
        self.assertEqual(aliases.name_for_tool("zheya", kind="operator"), "折桠")
        for name in ("不屈乌萨斯", "乌萨斯不屈", "不屈+乌萨斯"):
            self.assertEqual(aliases.name_for_tool(name, kind="operator"), "折桠")
        self.assertEqual(aliases.expand("不屈乌萨斯的特质是什么？"), "折桠的特质是什么?")
        self.assertEqual(self.store.mentioned_operators("不屈乌萨斯的特质是什么？"), {"折桠"})
        self.assertEqual(aliases.expand("凑不屈乌萨斯打领袖"), "凑不屈乌萨斯打领袖")
        self.assertEqual(aliases.name_for_tool("乌萨斯", kind="alliance"), "乌萨斯")
        self.assertEqual(aliases.expand("奥术乌萨斯S2"), "奥术乌萨斯S2")
        self.assertEqual(set(aliases.exact("奥术乌萨斯")), {"真理", "塔露拉"})
        with self.assertRaisesRegex(ValueError, "确认干员全名"):
            aliases.name_for_tool("奥术乌萨斯", kind="operator")

    def test_fuzzy_operator_slots_use_full_name_and_preserve_the_form(self):
        aliases = OperatorAliases(self.store.operator_names())
        for spelling, expected in (
            ("雅雅", "霍尔海雅"), ("霍尔海娅", "霍尔海雅"), ("hehy", "霍尔海雅"),
            ("阿雅法拉", "艾雅法拉"), ("ai ya fa la", "艾雅法拉"), ("AYFL", "艾雅法拉"),
            ("灵芝", "灵知"), ("纯浸艾雅法拉", "纯烬艾雅法拉"),
        ):
            with self.subTest(spelling=spelling):
                self.assertEqual(aliases.name_for_tool(spelling), expected)
        self.assertEqual(aliases.skill_subjects("请问霍尔海娅第三技能")[0], "请问霍尔海雅第三技能")
        self.assertEqual(aliases.skill_subjects("今天看到了一只灵芝")[0], "今天看到了一只灵芝")
        with self.assertRaisesRegex(ValueError, "确认干员全名"):
            aliases.name_for_tool("aiyafal")

    def test_fuzzy_operator_keeps_exact_priority_and_same_tier_ambiguity(self):
        aliases = OperatorAliases(["安洁莉娜", "安洁丽纳", "博土"], {"安洁莉哪": "安洁莉娜"})
        self.assertEqual(aliases.name_for_tool("安洁莉哪"), "安洁莉娜")
        self.assertEqual(aliases.fuzzy("博士"), [])
        self.assertEqual(aliases.fuzzy("博"), [])
        expected = {"安洁莉娜", "安洁丽纳"}
        self.assertEqual({row["operator"] for row in aliases.fuzzy("安洁丽娜")}, expected)
        with self.assertRaisesRegex(ValueError, "确认干员全名"):
            aliases.name_for_tool("安洁丽娜")
        text, matches = aliases.skill_subjects("安洁丽娜S3")
        self.assertEqual(text, "安洁丽娜s3")
        self.assertEqual({row["operator"] for row in matches["安洁丽娜"]}, expected)

    def test_partial_alias_does_not_expand_all_targets_of_an_ambiguous_alias(self):
        aliases = OperatorAliases(["贝洛内", "佩佩", "帕拉斯"], {"贝选": "贝洛内/佩佩"})
        self.assertEqual(aliases.exact("贝贝"), ("贝洛内",))
        self.assertEqual(aliases.exact("贝选"), ("贝洛内", "佩佩"))
        self.assertEqual([row["operator"] for row in aliases.fuzzy("贝", partial=True)], ["贝洛内"])
        self.assertEqual([row["operator"] for row in aliases.fuzzy("拉斯", partial=True)], ["帕拉斯"])

    def test_comparison_keeps_skills_with_their_operators(self):
        hits = self.store.search("红蒂S3对比斯卡蒂S2", limit=2)
        self.assertEqual({(item["title"], item["section"].split(" / ")[1]) for item in hits},
                         {("浊心斯卡蒂", "S3"), ("斯卡蒂", "S2")})

    def test_strategy_alias_prioritizes_the_correct_reference_with_shared_names(self):
        terms = self.store.game_term_names()
        titles = self.store.strategy_titles()
        if titles.get("复奏") != "二重奏":
            self.skipTest("需要包含复奏策略的资料快照")
        aliases = OperatorAliases(self.store.operator_names(), {"申请": "策略·复奏"}, terms=terms, strategy_titles=titles)
        self.assertEqual(aliases.exact("复奏"), ("复奏", "策略·复奏"))
        self.assertEqual(aliases.exact("复奏策略"), ("策略·复奏",))
        self.assertEqual(aliases.name_for_tool("复奏", kind="operator"), "复奏")
        self.assertEqual(aliases.name_for_tool("复奏", kind="strategy"), "策略·复奏")
        self.assertEqual(aliases.exact("二重奏"), ("策略·复奏",))
        self.assertEqual(aliases.expand("复奏的效果"), "策略·复奏的效果")
        self.assertEqual(aliases.expand("复奏S1"), "复奏S1")
        self.assertEqual(self.store.mentioned_operators("复奏的初始生命"), set())
        for portrait, directive in titles.items():
            with self.subTest(portrait=portrait, directive=directive):
                self.assertIn(f"策略·{portrait}", aliases.exact(portrait))
                self.assertIn(f"策略·{portrait}", aliases.exact(directive))
        hits = self.store.search(aliases.expand("申请的效果"))
        self.assertEqual(hits[0]["kind"], "strategy")
        self.assertIn("二重奏", hits[0]["text"])
        self.assertFalse(any(hit["kind"] == "operator" and hit["subject"] == "复奏" for hit in hits))
        mixed = self.store.search(aliases.expand("申请和复奏S1"), limit=2)
        self.assertEqual([(hit["kind"], hit["subject"]) for hit in mixed], [("strategy", "复奏"), ("operator", "复奏")])
        self.assertIn("/ S1 /", mixed[1]["section"])

    def test_glossary_retains_both_erosion_forms_and_current_revision(self):
        hits = self.store.search("侵蚀损伤", limit=6)
        glossary = {item["subject"]: item for item in hits if item["kind"] == "glossary"}
        self.assertIn("侵蚀损伤", glossary)
        self.assertIn("侵蚀损伤·我方", glossary)
        self.assertIn("2000", glossary["侵蚀损伤·我方"]["text"])
        self.assertGreater(glossary["侵蚀损伤·我方"]["revision"], 0)

    def test_enemy_health_preserves_mode_and_hidden_round(self):
        result = self.store.search("终极模拟 隐秘核心 假想敌：胄", limit=1)[0]
        self.assertIn("终极模拟", result["section"])
        self.assertIn("隐秘核心第15回合", result["text"])
        if self.store.status()["patch"] == "1.0.1":
            self.assertIn("10,773,000", result["text"])
            self.assertNotIn("6,840,000", result["text"])

    def test_operator_profile_returns_mode_trait_and_base_skill_ranks(self):
        result = self.store.operator_profile("红蒂", 3)
        trait = result["roster"][0]
        self.assertEqual(trait["names"][0], "浊心斯卡蒂")
        self.assertIn("阿戈尔", trait["covenants"])
        self.assertTrue(trait["initial_trait"] and trait["elite_trait"])
        skill = result["skills"][0]
        self.assertEqual(skill["trigger"], {"sp_recovery": "自动回复", "activation": "手动触发"})
        self.assertEqual(skill["rank_4"]["sp_cost"], 39)
        self.assertEqual(skill["rank_7"]["sp_cost"], 38)
        self.assertEqual(skill["rank_7"]["listed_duration_s"], 20)

    def test_roster_data_preserves_multiline_and_unlisted_elite_traits(self):
        split = self.store.roster("海沫")[0]
        unlisted = self.store.roster("角峰")[0]
        self.assertIn("至多为4", split["initial_trait"])
        self.assertIn("继承初始状态海沫的特质叠加次数", split["elite_trait"])
        self.assertEqual(unlisted["trait_status"], "unsplit")
        self.assertIn("每次触发后升级", unlisted["initial_trait"])
        self.assertIsNone(unlisted["elite_trait"])

    def test_equipment_conversion_links_to_the_cached_advanced_bonus(self):
        result = evaluate_equipment(equipped=[
            {"name": "蛋"},
            {"name": "阿戈尔重刃", "quality": "进阶"},
        ])
        self.assertIn("攻击力+60%", result["equipment_references"]["阿戈尔重刃"]["text"])

    def test_equipment_and_alliance_aliases_resolve_by_type(self):
        aliases = OperatorAliases(self.store.operator_names(), {"挂冰": "谢拉格"}, terms=self.store.game_term_names())
        self.assertEqual(aliases.expand("红蒂带蛋转谢"), "浊心斯卡蒂带变形同构体转谢")
        self.assertEqual(aliases.expand("蛋怎么用"), "变形同构体怎么用")
        for phrase in ("吃鸡蛋", "带蛋糕", "有个彩蛋", "你完蛋了"):
            self.assertEqual(aliases.expand(phrase), phrase)
        self.assertEqual(aliases.name_for_tool("蛋", kind="equipment"), "变形同构体")
        self.assertEqual(aliases.name_for_tool("挂冰", kind="alliance"), "谢拉格")
        with self.assertRaisesRegex(ValueError, "本字段"):
            aliases.name_for_tool("蛋", kind="operator")


if __name__ == "__main__":
    unittest.main()


class DirectiveAliasTests(unittest.TestCase):
    def test_registered_alias_keeps_default_and_resolves_unit_in_combat(self):
        from stronghold import static_hits

        unit, strategy = "“开拓者”", "策略·甲"
        for local in (False, True):
            saving = {"小车": strategy, "车": strategy}
            names = OperatorAliases([unit, "乙"], saving if local else {}, terms={strategy: "strategy"},
                                    strategy_titles={"甲": unit}, global_aliases={"小车": "乙"} if local else saving)
            for suffix in ("S1", "的装备", "普攻伤害", "会触发限伤吗", "转谢", "有没有限伤"):
                with self.subTest(local=local, suffix=suffix):
                    self.assertEqual(names.expand("小车"+suffix),unit+suffix.lower())
                    self.assertEqual(names.mentioned("小车"+suffix),{unit})
                    self.assertEqual(names.matches("小车"+suffix)[0]["source"],"本群" if local else "全局")
            q = names.expand("小车转谢有没有限伤")
            self.assertEqual(static_hits.metric(q, actor=unit in names.mentioned(q)), "hit")
            self.assertIs(static_hits.requested_limit(q),True)
            for suffix in ("", "怎么解锁", "的初始生命", "有没有解锁条件", "的效果", "转换规则"):
                self.assertEqual(names.expand("小车"+suffix),strategy+suffix)
            self.assertEqual(names.expand("小车开局给的小车S1"),strategy+"开局给的"+unit+"s1")
            self.assertEqual(names.expand("车的技能"),unit+"的技能")
            self.assertEqual(names.expand("列车的技能"),"列车的技能")
            self.assertEqual(names.exact("小车"),(strategy,))
            self.assertEqual(names.list("小车")[0]["targets"],[strategy])
            self.assertEqual(names.tool_candidates("小车"),(unit,strategy))
            self.assertEqual(names.name_for_tool("小车",kind="operator"),unit)
            self.assertEqual(names.name_for_tool("小车",kind="strategy"),strategy)
            self.assertEqual(names.name_for_tool("小车"),strategy)

    def test_unrelated_directive_and_overridden_alias_do_not_gain_a_unit(self):
        names = OperatorAliases(["“开拓者”","乙"], {"小车":"乙","申请":"策略·乙"},
                                terms={"策略·甲":"strategy","策略·乙":"strategy"},
                                strategy_titles={"甲":"开拓者","乙":"补给"},
                                global_aliases={"小车":"策略·甲"})
        self.assertEqual(names.expand("小车转维"),"乙转维")
        self.assertEqual(names.expand("申请转维"),"策略·乙转维")
        self.assertEqual(names.expand("开拓者转维"),"“开拓者”转维")
        for term in ("申请", "甲策略", "策略·甲"):
            with self.assertRaisesRegex(ValueError,"本字段"):
                names.name_for_tool(term,kind="operator")


class TypedDirectiveTools(unittest.IsolatedAsyncioTestCase):
    async def test_alias_lookup_shows_both_while_profile_names_only_the_unit(self):
        import json
        from stronghold.assistant import Assistant

        store = KnowledgeStore()
        unit, strategy = "“暴躁铁皮”", "策略·森蚺"
        if unit not in store.operator_names():
            self.skipTest("需要含同名干员和指令的本地资料")
        aliases = OperatorAliases(store.operator_names(),terms=store.game_term_names(),
                                  strategy_titles=store.strategy_titles(),global_aliases={"小车":strategy})
        bot = Assistant(None,store,public_search=False)
        async def lookup(tool, **params):
            return await bot._call_tool(tool,json.dumps(params),core=True,remaining_simulation_trials=0,
                                        model_wait=None,reference_limit=3,aliases=aliases,provider=None)
        found = await lookup("lookup_operator_alias",query="小车")
        self.assertEqual(found["operators"],[unit])
        self.assertEqual(found["terms"][0]["name"],strategy)
        self.assertEqual(found["aliases"][0]["targets"],[unit,strategy])
        profile = await lookup("lookup_operator",name="小车")
        self.assertTrue(profile["roster_match_count"])
        self.assertEqual(profile["operator_aliases"],[{"alias":"小车","targets":[unit],"source":"全局"}])
