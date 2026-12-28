import unittest
from math import comb, fsum
from stronghold import equipment_shop, pool_delivery
from stronghold.ban_pool import lookup_ban_pool, describe_pool_queries
from stronghold.ban_questions import shop_acquisition_request, ban_arguments
from stronghold.operator_aliases import OperatorAliases
from stronghold.pool_state import snapshot
from stronghold.store import KnowledgeStore
from stronghold.equipment_shop import _wait

STORE = KnowledgeStore("/nonexistent/equipment-shop-test.sqlite3")
BANS = ["炎","萨尔贡","乌萨斯","卡西米尔","伊比利亚","精准","迅捷","远见","聚合","突袭"]


def odds(target="电话", level=2, *, bans=(), **options):
    query = {"equipment_shop":dict(target=target, level=level, **options)}
    if bans:
        query["known_banned"] = list(bans)
    return lookup_ban_pool(STORE, query=query)["equipment_shop"]


class EquipmentShopTest(unittest.TestCase):
    def test_counting_operator_gains_for_equipment(self):
        shop = lookup_ban_pool(STORE, query={"equipment_shop": {"target": "可靠怀表", "level": 4}})
        for question in ("想合金可靠怀表，抓取甲的期望次数？",
                         "靠乙的特质拿炎国短刀，平均抓几次乙？",
                         "抓几次甲才能拿到可靠怀表？",
                         "期望抓丙多少次才能凑齐装备？"):
            with self.subTest(question=question):
                self.assertFalse(equipment_shop.relevant(question))
                review = pool_delivery.review(question, set(), [("lookup_ban_pool", shop)])
                self.assertIsNone(review.exact())
                self.assertIn("特质", review.missing)
                self.assertNotIn("query.equipment_shop", review.missing)

    def test_direct_equipment_search_still_uses_shop(self):
        for question in ("四本刷到可靠怀表的期望次数？", "抓取炎国短刀的期望次数？",
                         "金狙击镜期望几刷？", "抓取甲后，商店出装备的概率？"):
            with self.subTest(question=question):
                self.assertTrue(equipment_shop.relevant(question))
                self.assertIn("query.equipment_shop", pool_delivery.review(question, set(), []).missing)

    def test_using_equipment_to_draw_a_card_is_not_an_operator_gift(self):
        for question in ("用电话抓取甲的期望次数？", "用寻呼模块抓几次乙？"):
            self.assertFalse(equipment_shop.operator_gift(question), question)

    def test_versioned_shop(self):
        cfg = snapshot()["ultimate_shop"]
        self.assertEqual(list(cfg["item_slots"].values()), [1]*6)
        pool = cfg["equipment"]
        sizes = [sum(i["tier"] == t and "copies" in i for i in pool.values()) for t in range(1,7)]
        self.assertEqual(sizes, [7,9,14,13,12,6])
        self.assertEqual(pool["简易通讯机"]["copies"],5)
        self.assertEqual(pool["寻呼模块"]["copies"],7)

    def test_one_tier_geometric(self):
        r = odds("维式重锤", 1, rows=[0,1,4,5])
        self.assertEqual(r["distribution"],"几何分布")
        self.assertEqual(r["expected_refreshes"],7)
        self.assertEqual(r["quantiles"]["50"],5)
        for row in r["rows"]:
            n = row["n"]
            self.assertAlmostEqual(row["cdf"], 1-(6/7)**n)
            self.assertAlmostEqual(row["pmf"], (6/7)**(n-1)/7 if n else 0)

    def test_fixed_pool_from_names_and_occupancy(self):
        d = snapshot()
        core = {b for b,big,_ in d["bonds"] if big}
        left = [row for row in d["operators"] if not row["special"]
                and (set(row["covenants"]) & core or set(row["covenants"])) - set(BANS)]
        a = sum(24 for row in left if row["tier"] == 1)
        b = sum(28 for row in left if row["tier"] == 2) - 4
        r = odds(bans=BANS, operator_taken={"星极":4})
        self.assertEqual(r["states"],1)
        self.assertAlmostEqual(r["per_refresh"], b/(a+b)/9)
        self.assertAlmostEqual(odds(bans=BANS,operator_taken={"星极":4},missed_rows=50)["per_refresh"], r["per_refresh"])
        with self.assertRaises(ValueError):
            odds(bans=BANS,operator_taken={"灰喉":1})

    def test_item_stock_is_a_gate(self):
        base = odds(bans=BANS)["per_refresh"]
        self.assertEqual(odds(bans=BANS,item_taken={"电话":4})["per_refresh"],base)
        self.assertAlmostEqual(odds(bans=BANS,item_taken={"不屈弹射器":6})["per_refresh"],base*9/8)
        self.assertFalse(odds(item_taken={"电话":5})["possible"])
        self.assertFalse(odds(item_taken={"电话":4},copies=2)["possible"])
        empty = {n:i["copies"] for n,i in snapshot()["ultimate_shop"]["equipment"].items()
                 if i["tier"]==2 and "copies" in i}
        self.assertAlmostEqual(odds("维式重锤",2,bans=BANS,item_taken=empty)["per_refresh"],1/7)

    def test_unavailable_not_silently_higher_tier(self):
        for name in ("灼燃维式重锤", "蛋", "人事录"):
            r = odds(name,4)
            self.assertFalse(r["possible"])
            self.assertEqual(r["per_refresh"],0)
            self.assertIsNone(r["expected_refreshes"])

    def test_mix_and_observed_misses(self):
        r = _wait({.1:1, .5:1},1,1,[1,4])
        self.assertAlmostEqual(r["expected_refreshes"], (9*10+5*2)/14)
        self.assertAlmostEqual(r["per_refresh"], (.9*.1+.5*.5)/1.4)
        self.assertAlmostEqual(r["rows"][1]["cdf"], 1-(.9**5+.5**5)/1.4)
        self.assertEqual(r["distribution"],"混合几何分布")
        self.assertTrue(_wait({.1:1,.5:1},100000,1,[2])["expected_refreshes"]>9.99)
        r=odds("寻呼模块",4)
        self.assertGreater(r["expected_refreshes"],1/r["per_refresh"])
        self.assertEqual(r["quantiles"]["90"],104)
        self.assertEqual(r["states"],116424)

    def test_several_copies_and_empirical_probability(self):
        r = odds(p_override=.2,copies=2,rows=[0,1,2,3,20])
        self.assertEqual(r["expected_refreshes"],10)
        self.assertEqual(r["distribution"],"负二项分布")
        for row in r["rows"]:
            n = row["n"]
            expected = fsum(comb(n,j)*.2**j*.8**(n-j) for j in range(2,n+1))
            self.assertAlmostEqual(row["cdf"],expected)
        self.assertFalse(odds(p_override=0)["possible"])
        self.assertEqual(odds(p_override=1,copies=2)["quantiles"]["99"],2)
        with self.assertRaises(ValueError):
            odds(p_override=1,missed_rows=1)

    def test_zero_rate_world_prevents_unconditional_expectation(self):
        r = _wait({0:1,.5:3},0,1,[3])
        self.assertAlmostEqual(r["never"],.25)
        self.assertIsNone(r["expected_refreshes"])
        self.assertEqual(r["quantiles"]["50"],2)
        self.assertIsNone(r["quantiles"]["80"])

    def test_search_for_item_not_its_operator_draw(self):
        question = "四本刷到一个寻呼模块的概率，多刷几次能有九成把握？"
        self.assertIsNone(shop_acquisition_request(question,OperatorAliases()))
        self.assertIsNone(ban_arguments(question))
        result = lookup_ban_pool(STORE,query={"equipment_shop":{"target":"寻呼模块","level":4}})
        text = describe_pool_queries([result]).text()
        self.assertIn("104 刷",text)
        self.assertIn("社区",text)
