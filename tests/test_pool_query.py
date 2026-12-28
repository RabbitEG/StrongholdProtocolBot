import unittest
from collections import Counter
from fractions import Fraction
from itertools import combinations, permutations
from math import comb

from stronghold.ban_pool import lookup_ban_pool
from stronghold.ban_questions import ban_arguments, is_ban_query, shop_acquisition_request
from stronghold.operator_aliases import OperatorAliases
from stronghold.pool_query import query_pool
from stronghold.pool_state import BanRules, Bond, ban_states, snapshot
from stronghold.shop_probability import answer_shop_acquisition
from stronghold.store import KnowledgeStore


def operators(**fields):
    return {"operators": fields}


def event(metric, **comparison):
    return {"count": metric, **comparison}


class ExactPoolTests(unittest.TestCase):
    def setUp(self):
        # Membership, mode and basic attack properties live in the packaged snapshot.
        self.store = KnowledgeStore("/nonexistent/stronghold-test.sqlite3")

    def test_shop_acquisition_and_average_refresh_use_distinct_outcomes_from_retention(self):
        aliases = OperatorAliases(
            (row["name"] for row in snapshot()["operators"]), terms={"策略·复奏": "strategy"},
            strategy_titles={"复奏": "二重奏"},
        )
        banned = "在Ban精准，不屈，远见，突袭和坚守的情况下，"
        question = banned + "我能在7回合抓到华法林的概率有多大，策略是复奏"
        self.assertIsNone(ban_arguments(question))
        self.assertFalse(is_ban_query(question, operators=True))
        request = shop_acquisition_request(aliases.expand(question), aliases)
        self.assertEqual((request.operator, request.round_number, request.strategy), ("华法琳", 7, "复奏"))
        self.assertEqual(set(request.banned_covenants), {"精准", "不屈", "远见", "突袭", "坚守"})
        report = answer_shop_acquisition(self.store, request)
        self.assertIn("9.25%", report.conclusion)
        self.assertIn("100.00%", "\n".join(report.appendix))
        two_offers = (1 - (1 - Fraction(3, 15)) ** 2 + 1 - (1 - Fraction(3, 16)) ** 2) / 2
        self.assertIn(f"{float(two_offers):.2%}", "\n".join(report.analysis))
        self.assertIn("第 6 回合升 4 本花 9", "\n".join(report.analysis))
        self.assertIn("53.98%", "\n".join(report.analysis))
        for phrase in ("四本平均D多少下能看到华法林", "四本平均刷新多少下能看到华法林"):
            request = shop_acquisition_request(banned + phrase, aliases)
            self.assertTrue(request.average)
            average = answer_shop_acquisition(self.store, request)
            self.assertIn("10.8 排普通商店", average.conclusion)
            self.assertIn("9.8 次", "\n".join(average.analysis))

    def test_weighted_draw_matches_ordered_outcomes_and_presence_truth_table(self):
        rules = BanRules(
            (Bond("A", True, 1), Bond("B", True, 2), Bond("C", True, 4),
             Bond("D", False, 3), Bond("E", False, 7), Bond("F", False, 1)),
            frozenset({"F"}), 2, 1,
        )
        requirements = tuple(rules.mask(names) for names in (("A", "B"), ("C",), ("D", "F"), ()))
        states = ban_states(rules, requirements)
        expected = Counter()
        for first, second in permutations((("A", 1), ("B", 2), ("C", 4)), 2):
            for add, weight in (("D", 3), ("E", 7)):
                expected[frozenset((first[0], second[0], add, "F"))] += (
                    Fraction(first[1], 7) * Fraction(second[1], 7 - first[1]) * Fraction(weight, 10)
                )
        self.assertEqual(len(states), len(expected))
        total = sum(state.weight for state in states)
        for state in states:
            banned = frozenset(rules.names(state.disabled))
            self.assertEqual(Fraction(state.weight, total), expected[banned])
            valid = [not {"A", "B"} <= banned, "C" not in banned, "D" not in banned, True]
            self.assertEqual(state.present, sum(1 << index for index, keep in enumerate(valid) if keep))

    def test_chongyue_is_a_personal_yan_pick_only(self):
        public = query_pool(self.store, {"catalog": {"acquisition": "自选"}})
        self.assertNotIn("重岳", [row["name"] for row in public["catalog"]])
        for pick, tier in (({"name": "重岳"}, 5), ({"name": "重岳", "tier": 6}, 6)):
            result = query_pool(self.store, {"personal": {"picks": [pick]}, "catalog": {"names": "重岳"}})
            row, = result["catalog"]
            self.assertEqual((row["tier"], row["covenants"], row["traits"]), (tier, ["炎"], []))
            self.assertEqual((row["profession"], row["branch"]), ("WARRIOR", "fighter"))

    def test_registered_reinforcements_default_to_tier_five_and_respect_slots(self):
        picks = [{"name": "维什戴尔"}, {"name": "莫菲斯"}]
        result = query_pool(self.store, {"personal": {"picks": picks}, "catalog": {"acquisition": "自选"}})
        self.assertEqual([(row["name"], row["tier"], row["covenants"]) for row in result["catalog"]], [
            ("维什戴尔", 5, ["协防干员"]),
            ("莫菲丝", 5, ["维多利亚"]),
        ])
        with self.assertRaisesRegex(ValueError, "5 阶自选超出"):
            query_pool(self.store, {"personal": {"picks": [*picks, {"name": "赤刃明霄陈"}]}})
        sixth = query_pool(self.store, {
            "personal": {"picks": [*picks, {"name": "赤刃明霄陈", "tier": 6}]},
            "catalog": {"names": "赤刃明霄陈"},
        })["catalog"][0]
        self.assertEqual((sixth["tier"], sixth["covenants"]), (6, ["炎"]))

    def test_named_conditions_against_independent_combinations_and_hypergeometric_count(self):
        addons = "精准 迅捷 灵巧 坚守 助力 远见 奇迹 突袭 不屈 聚合 奥术".split()
        # Independently enumerate the six *active* add-ons rather than using the engine's bans.
        active = [set(keep) for keep in combinations(addons, 6)]
        first_two = [keep for keep in active if keep & {"精准", "远见"} and keep & {"奥术", "精准"}]
        all_add = sum(bool(keep & {"灵巧", "聚合"}) and "奇迹" in keep for keep in first_two)
        cores = comb(10, 5)
        sargon_active = comb(9, 5)
        result = lookup_ban_pool(self.store, query={
            "events": {"五人同在": event(operators(names=["空弦", "华法琳", "佩佩", "霍尔海雅", "阿米娅"]), relation="all")},
        })
        self.assertEqual(result["universe_states"], cores * comb(11, 5))
        item = result["events"]["五人同在"]
        self.assertEqual(item["mass_numerator"], all_add * sargon_active)
        self.assertEqual(item["mass_denominator"], cores * len(active))

        result = query_pool(self.store, {
            "given": event(operators(names=["空弦", "霍尔海雅"]), relation="all"),
            "events": {"华法琳": event(operators(names="华法琳"), relation="all")},
        })["events"]["华法琳"]
        self.assertEqual(result["mass_denominator"], len(first_two) * cores)
        self.assertEqual(result["mass_numerator"], sum(bool(keep & {"灵巧", "聚合"}) for keep in first_two) * cores)

        sargon_names = ["艾丝黛尔", "泡泡", "森蚺", "鸿雪"]
        result = query_pool(self.store, {
            "known_banned": ["灵巧"],
            "events": {"萨尔贡": event(operators(names=[*sargon_names, "佩佩"]), at_least=2)},
        })["events"]["萨尔贡"]
        self.assertEqual(result["mass_denominator"], cores * comb(10, 4))
        self.assertEqual(result["mass_numerator"], sargon_active * comb(10, 4))

        style = operators(names=[*sargon_names, "华法琳", "阿米娅"])
        result = query_pool(self.store, {"events": {
            "全留": event(style, relation="all"),
            "至少三人": event(style, at_least=3),
        }})["events"]
        hua_and_amiya = sum(bool(keep & {"灵巧", "聚合"}) and "奇迹" in keep for keep in active)
        self.assertEqual(result["全留"]["mass_numerator"], sargon_active * hua_and_amiya)
        self.assertEqual(result["至少三人"]["mass_numerator"], sargon_active * len(active))

    def test_completed_bans_zero_anti_air_and_paginated_ranking(self):
        metric = operators(tier=5, anti_air=True)
        result = query_pool(self.store, {"metric": metric, "combinations": {"where": event(metric, exactly=0)}})
        self.assertGreaterEqual(result["metric"]["min"], 1)
        self.assertIn("可露希尔", result["metric"]["selected"])
        self.assertEqual(result["combinations"]["total"], 0)

        banned = "精准 迅捷 灵巧 远见 奥术 乌萨斯 萨尔贡 叙拉古 炎 维多利亚".split()
        result = query_pool(self.store, {"known_banned": banned, "roster": {"tier": 4}})
        self.assertEqual(result["condition_states"], 1)
        self.assertEqual(len(result["roster"]["certain"]), 14)
        self.assertEqual(len(result["roster"]["absent"]), 13)

        options = {"mode": "标准模拟", "combinations": {"limit": 2, "score": [{"count": metric, "weight": -1}]}}
        first = query_pool(self.store, options)["combinations"]
        options["combinations"]["offset"] = first["next_offset"]
        second = query_pool(self.store, options)["combinations"]
        self.assertEqual(first["total"], comb(8, 2))
        self.assertLessEqual(second["items"][0]["score"], first["items"][-1]["score"])
        self.assertFalse({tuple(item["disabled"]) for item in first["items"]} &
                         {tuple(item["disabled"]) for item in second["items"]})

    def test_mode_fixed_off_and_undefined_conditional_probability(self):
        query = {"mode": "标准模拟", "known_active": ["投资人"],
                 "events": {"某干员留池": event(operators(names="可露希尔"), relation="all")}}
        result = query_pool(self.store, query)
        self.assertEqual(result["condition_states"], 0)
        self.assertIsNone(result["events"]["某干员留池"]["probability"])
        self.assertIn("投资人", result["sampling"]["fixed_off"])
        self.assertNotIn("投资人", result["sampling"]["exempt"])
        with self.assertRaisesRegex(ValueError, "选组"):
            query_pool(self.store, {"mode": "规程等级1"})
        result = query_pool(self.store, {"mode": "规程等级1", "solo_policy": "first_group"})
        self.assertEqual(result["universe_states"], comb(8, 4) * comb(8, 2))
        self.assertEqual(result["sampling"]["draws"], {"core": 4, "addon": 2})
        with self.assertRaisesRegex(ValueError, "只有"):
            query_pool(self.store, {"version": "2.0.0"})

    def test_nested_sets_custom_pool_and_prototype_are_separate(self):
        query = {
            "personal": {"picks": [{"name": "假设自选甲", "tier": 5, "covenants": ["萨尔贡", "投资人"]}],
                         "owned_presets": []},
            "known_active": ["萨尔贡"],
            "roster": {"any": [{"names": "假设自选甲"}, {"all": [{"names": "佩佩"}, {"not": {"tier": 6}}]}]},
            "events": {
                "互补": {"not": {"any": [
                    event(operators(names="假设自选甲"), relation="none"),
                    event(operators(names="佩佩"), exactly=0),
                ]}},
            },
        }
        result = query_pool(self.store, query)
        self.assertEqual(result["events"]["互补"]["fraction"], "1")
        self.assertEqual({row["name"]: row["form"] for row in result["roster"]["certain"]},
                         {"假设自选甲": "自选", "佩佩": "原型"})
        self.assertNotIn("假设自选甲", [row["name"] for row in query_pool(self.store, {"catalog": {"tier": 5}})["catalog"]])
        for key in ("tier", "anti_air"):
            with self.assertRaises(ValueError):
                query_pool(self.store, {"catalog": {key: "任意"}})
        with self.assertRaisesRegex(ValueError, "特质资料"):
            query_pool(self.store, {"catalog": {"trait_category": ["持续叠加"]}})
