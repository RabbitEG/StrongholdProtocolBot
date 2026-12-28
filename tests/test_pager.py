import unittest

from stronghold.pool_query import query_pool
from stronghold.store import KnowledgeStore


def pager(**options):
    return {"pager": {"target": "云迹", "shop_level": 2, **options}}


class PagerTests(unittest.TestCase):
    store = KnowledgeStore("/nonexistent/stronghold-test.sqlite3")

    def test_full_ban_space(self):
        base = [{"count": {"operators": {"names": ["云迹", "逻各斯", "锏"]}}, "relation": "all"},
                {"count": {"operators": {"names": ["星源", "复奏"]}}, "at_least": 1}]
        active = {"count": {"active_bonds": ["叙拉古", "莱塔尼亚"]}, "at_least": 1}
        investors = {"count": {"operators": {"covenants": ["投资人"]}}, "exactly": 3}
        for clauses, expected in [(base+[active], (54481, 0, 15747, 13545)), (base, (67031, 9800, 25547, 23620))]:
            result = query_pool(self.store, {"given": {"all": clauses}, "events": {
                "low": pager(), "all": pager(carriers={}), "union": {"any": [pager(), investors]}}})
            events = result["events"]
            self.assertEqual((result["condition_states"], *(events[k]["matching_states"] for k in events)), expected)
            self.assertEqual(events["all"]["routes"]["灵巧"]["matching_states"], 15747 if len(clauses)==3 else 20097)
            self.assertEqual(events["all"]["佩戴者范围对照"]["matching_states"], expected[1])
            self.assertEqual(events["low"]["佩戴者范围对照"]["matching_states"], expected[2])
            self.assertIn("星极", events["low"]["routes"]["奇迹"]["candidate_pool"])

    def test_same_name_and_original_first_bond(self):
        # Four eligible names including the wearer. A non-first bond cannot select this route.
        spec = {"known_active": ["奇迹", "叙拉古"], "events": {
            "four": pager(carriers={"names":["星极"]}),
            "three": pager(carriers={"names":["星极"]}, exhausted=["复奏"]),
            "secondary": pager(carriers={"names":["星源"]}, exhausted=["复奏"]),
            "self": pager(target="星极", carriers={"names":["星极"]}, exhausted=["复奏"], allow_target_carrier=True),
            "need_first": pager(target="星极", carriers={"names":["星极"]}, exhausted=["复奏"]),
            "lower": pager(shop_level=1)}}
        result = query_pool(self.store, spec)
        self.assertEqual([v["probability"] for v in result["events"].values()], [0,1,0,1,0,0])

    def test_banned_first_bond_still_matches_surviving_cards(self):
        result = query_pool(self.store, {"known_active":["聚合", "奇迹", "叙拉古"], "known_banned":["灵巧","精准"],
            "events":{"higher":pager(carriers={"names":["华法琳"]}), "lower":pager(),
                      "positive":{"count":{"active_bonds":["灵巧","奇迹"]},"exactly":1}}})
        self.assertEqual([v["probability"] for v in result["events"].values()], [1,0,1])

    def test_review_rejects_retention_as_substitute_and_accepts_nested_events(self):
        from stronghold.pool_delivery import review
        from stronghold.ban_pool import lookup_ban_pool, describe_pool_queries
        question = "二本寻呼模块稳定出星源的概率"
        metric = {"active_bonds": ["奇迹", "灵巧"]}
        lookup = lookup_ban_pool(self.store, query={"metric": metric})
        self.assertIn("未禁盟约", describe_pool_queries([lookup]).text())
        def check(result):
            return review(question, {"星源"}, [("lookup_ban_pool", result)])
        self.assertIn("pager", check(lookup).missing)
        actual = lookup_ban_pool(self.store, query={"events": {"组合": {"all": [
            pager(target="星源"), {"count": metric, "at_least": 1}]}}})
        self.assertFalse(check(actual).missing)
        self.assertTrue(check(actual).derived)

    def test_union_of_events_from_all_starts_and_symmetric_bond_counts(self):
        result = query_pool(self.store, {"events": {
            "global": {"any": [{"all": [
                {"count": {"operators": {"names": ["云迹", "逻各斯", "锏"]}}, "relation": "all"},
                {"count": {"operators": {"names": ["星源", "复奏"]}}, "at_least": 1},
                pager()]}, {"count": {"operators": {"covenants": ["投资人"]}}, "exactly": 3}]},
            "active": {"count": {"active_bonds": ["叙拉古", "莱塔尼亚"]}, "at_least": 1},
            "ban": {"count": {"bonds": ["叙拉古", "莱塔尼亚"]}, "at_most": 1}}})
        self.assertEqual(result["events"]["global"]["matching_states"], 34692)
        self.assertEqual(result["events"]["active"]["probability"], result["events"]["ban"]["probability"])
